"""Telegram начальникам участков: новый дефект и повтор на точке, окончательное закрытие и итог
дня — по зонам ответственности, на любом этапе. Отметка «начальник участка» на «Пользователях».
Сеть не нужна: проверяется очередь notification_outbox."""
import json
import sqlite3
from datetime import date, datetime, timedelta
from datetime import time as dtime

from app import defect_flow as df
from app.notifications import (
    _duration,
    enqueue_area_event,
    enqueue_stage_arrival,
    process_area_summaries,
    process_outbox,
)

ADMIN_EMAIL = 'al.galimov@astana-motors.kz'
CHERY = 1                     # brand.UniqueID в справочнике новой базы


def _db(app):
    return sqlite3.connect(app.config['DB_PATH'])


def _wid(db, login):
    return db.execute('SELECT UniqueID FROM worker WHERE login=?', (login,)).fetchone()[0]


def _mark(db, login, chat, zones=(), role='head'):
    wid = _wid(db, login)
    db.execute('UPDATE worker SET area_role=?, tg_chat_id=? WHERE UniqueID=?', (role, chat, wid))
    for brand_id, seg in zones:
        db.execute('INSERT INTO worker_area (worker_id, brand_id, segment) VALUES (?,?,?)', (wid, brand_id, seg))
    return wid


def _setup(app, register_client):
    """УЗК-регистратор (без Telegram). Начальники Производства: UB (601), MB (602), весь цех (603),
    UB без Telegram. Рядовой Производства с зоной UB (605) — не начальник."""
    otk = register_client(department='ОТК', login='h_otk@weldteam.kz', surname='Контролёров', name='Олег')
    for lg in ('h_ub', 'h_mb', 'h_all', 'h_notg', 'w_ub'):
        register_client(department='Производство', login=f'{lg}@weldteam.kz', surname='Начальников', name='Пётр')
    db = _db(app)
    ids = {'otk': _wid(db, 'h_otk@weldteam.kz'),
           'ub': _mark(db, 'h_ub@weldteam.kz', '601', [(CHERY, 'UB')]),
           'mb': _mark(db, 'h_mb@weldteam.kz', '602', [(CHERY, 'MB')]),
           'all': _mark(db, 'h_all@weldteam.kz', '603'),
           'notg': _mark(db, 'h_notg@weldteam.kz', None, [(CHERY, 'UB')]),
           'w': _mark(db, 'w_ub@weldteam.kz', '605', [(CHERY, 'UB')], role=None)}
    db.commit()
    return otk, ids, db


def _defect_at(db, otk, station, g=97100, code='CR'):
    """Дефект на станции station (снимок ставим руками: в новой базе нет Weld Balance). Очередь чистим."""
    did = otk.post('/api/defects/register_manual',
                   json={'g_num': g, 'problem_code': code, 'comment': 'Трещина у края'}).get_json()['defect_id']
    db.execute('UPDATE defects SET snap_brand=?, snap_station_name=? WHERE UniqueID=?', ('Chery', station, did))
    db.execute('DELETE FROM notification_outbox')
    db.commit()
    return did


def _rows(db, kind=None):
    sql = 'SELECT chat_id, kind, text FROM notification_outbox'
    args = ()
    if kind:
        sql += ' WHERE kind=?'
        args = (kind,)
    return sorted(db.execute(sql + ' ORDER BY chat_id, id', args).fetchall())


# ── новый дефект ─────────────────────────────────────────────────────────────
def test_new_defect_goes_to_heads_of_its_zone(register_client, app):
    otk, ids, db = _setup(app, register_client)
    did = _defect_at(db, otk, 'CH-UB-90')
    assert enqueue_area_event(db, did, 'new') == 2
    db.commit()
    rows = _rows(db)
    # начальник UB и начальник всего цеха; не MB, не без Telegram, не рядовой
    assert [r[0] for r in rows] == ['601', '603']
    assert {r[1] for r in rows} == {'area_new'}
    text = rows[0][2]
    assert f'Новый дефект #{did}' in text and 'CR — Трещина' in text
    assert '📍 Участок <b>UB</b>' in text                     # дефект по пистолету — без точки
    assert 'Станция <code>CH-UB-90</code>' in text
    assert 'Выявил: Контролёров О. (УЗК)' in text
    assert 'Сейчас у отдела: <b>Производство</b>' in text
    assert text.startswith('🆕 <b>Новый дефект')
    db.close()


def test_registration_gives_head_one_message_even_if_defect_is_in_his_inbox(register_client, app):
    """Боевой путь. Станция не известна → дефект виден всем (как в «Моих входящих»). Начальник из
    Производства — ещё и адресат пинга этапа: у него одно подробное сообщение, а не два."""
    otk, ids, db = _setup(app, register_client)
    did = otk.post('/api/defects/register_manual',
                   json={'g_num': 97200, 'problem_code': 'CR', 'comment': 'Трещина у края'}).get_json()['defect_id']
    per_chat = {}
    for chat, kind, text in db.execute('SELECT chat_id, kind, text FROM notification_outbox WHERE defect_id=?', (did,)):
        per_chat.setdefault(chat, []).append((kind, text))
    assert sorted(per_chat) == ['601', '602', '603', '605']
    assert all(len(v) == 1 for v in per_chat.values())
    kind, text = per_chat['603'][0]
    assert kind == 'area_new'
    assert '💬 <i>Трещина у края</i>' in text and 'Мои входящие' in text
    assert per_chat['605'][0][0] == 'stage'                  # рядовому — обычный пинг этапа
    db.close()


def test_repeat_on_point_messages_heads(register_client, app):
    """Повтор на той же точке: долит в открытый — «Повтор на точке», переоткрыл закрытый — «снова открыт»."""
    otk, ids, db = _setup(app, register_client)
    spot = db.execute('SELECT UniqueID FROM spot ORDER BY UniqueID LIMIT 1').fetchone()[0]
    first = df.register_occurrence(db, problem_code='CR', spot_id=spot, registered_by=ids['otk'])
    db.execute('DELETE FROM notification_outbox')
    again = df.register_occurrence(db, problem_code='LP', spot_id=spot, registered_by=ids['otk'], comment='Опять')
    db.commit()
    assert again['repeat'] == 'merged' and again['defect_id'] == first['defect_id']
    texts = [t for chat, _k, t in _rows(db, 'area_new') if chat == '603']
    assert len(texts) == 1
    assert 'Повтор на точке' in texts[0] and 'Выявлений на этой точке: <b>2</b>' in texts[0]
    assert '<i>Вид: LP. Опять</i>' in texts[0]

    db.execute("UPDATE defects SET status='closed', current_stage_dept=NULL WHERE UniqueID=?", (first['defect_id'],))
    db.execute('UPDATE defect_stage SET left_at=?, outcome=? WHERE defect_id=? AND left_at IS NULL',
               (datetime.now().isoformat(timespec='seconds'), 'otk_approved', first['defect_id']))
    db.execute('DELETE FROM notification_outbox')
    third = df.register_occurrence(db, problem_code='CR', spot_id=spot, registered_by=ids['otk'])
    db.commit()
    assert third['repeat'] == 'reopened'
    texts = [t for chat, _k, t in _rows(db, 'area_new') if chat == '603']
    assert len(texts) == 1 and 'снова открыт' in texts[0] and 'Выявлений на этой точке: <b>3</b>' in texts[0]
    db.close()


# ── закрытие ─────────────────────────────────────────────────────────────────
def test_closed_defect_message_after_otk_approval(register_client, app):
    otk, ids, db = _setup(app, register_client)
    did = _defect_at(db, otk, 'CH-UB-90')
    df.act_close(db, did, 'Производство', ids['w'], 'Износ электрода', 'Заменили колпачок', '1234')
    db.execute('DELETE FROM notification_outbox')
    df.act_otk_approve(db, did, ids['otk'])
    db.commit()
    rows = _rows(db)
    assert [r[0] for r in rows] == ['601', '603'] and {r[1] for r in rows} == {'area_closed'}
    text = rows[0][2]
    assert f'Дефект #{did} закрыт' in text
    assert 'Закрыл: Производство, Начальников П.' in text
    assert 'Причина: <i>Износ электрода</i>' in text and 'Контрмера: <i>Заменили колпачок</i>' in text
    assert 'VIN: <code>1234</code>' in text and 'Согласовал УЗК: Контролёров О.' in text
    assert 'От регистрации до закрытия' in text
    db.close()


def test_duration_wording():
    t0 = datetime(2026, 11, 30, 8, 0)
    start = t0.isoformat(timespec='seconds')
    assert _duration(start, t0 + timedelta(seconds=40)) == 'меньше минуты'
    assert _duration(start, t0 + timedelta(minutes=15)) == '15 мин'
    assert _duration(start, t0 + timedelta(hours=5, minutes=10)) == '5 ч 10 мин'
    assert _duration(start, t0 + timedelta(days=2, hours=3)) == '2 дн 3 ч'
    assert _duration('не дата', t0) == ''


def test_area_message_failure_does_not_break_registration(register_client, app, monkeypatch):
    """Telegram — побочный канал: ошибка при постановке сообщения начальникам не мешает регистрации."""
    otk, _ids, db = _setup(app, register_client)

    def boom(*_a, **_kw):
        raise RuntimeError('сбой очереди')
    monkeypatch.setattr('app.notifications.enqueue_area_event', boom)
    r = otk.post('/api/defects/register_manual', json={'g_num': 97300, 'problem_code': 'CR'})
    assert r.status_code == 200
    did = r.get_json()['defect_id']
    assert db.execute('SELECT status FROM defects WHERE UniqueID=?', (did,)).fetchone()[0] == 'in_review'
    assert not _rows(db, 'area_new')
    db.close()


# ── итог дня ─────────────────────────────────────────────────────────────────
def _at(hh, mm):
    return datetime.combine(date.today(), dtime(hh, mm))


def test_day_summary_once_after_time_and_by_zone(register_client, app):
    otk, ids, db = _setup(app, register_client)
    ub = _defect_at(db, otk, 'CH-UB-90', g=97400)
    mb = _defect_at(db, otk, 'CH-MB-150', g=97401, code='LP')

    assert process_area_summaries(db, now_dt=_at(16, 0), at='16:30') == 0      # ещё рано
    assert process_area_summaries(db, now_dt=_at(16, 31), at='16:30') == 3     # UB, MB, весь цех
    rows = {chat: text for chat, _k, text in _rows(db, 'area_summary')}
    assert sorted(rows) == ['601', '602', '603']
    ub_text = rows['601']
    assert 'Итог дня' in ub_text and 'Chery: UB' in ub_text
    assert 'Выявлено: <b>1</b> (новых 1, повторов 0)' in ub_text and 'По кодам:</b> CR 1' in ub_text
    assert f'#{ub} CR' in ub_text and f'#{mb} ' not in ub_text
    assert 'Открыто: <b>1</b>' in ub_text
    assert 'весь цех' in rows['603'] and 'Выявлено: <b>2</b>' in rows['603']

    assert process_area_summaries(db, now_dt=_at(17, 0), at='16:30') == 0     # второй раз за день — нет
    assert len(_rows(db, 'area_summary')) == 3
    db.close()


def test_quiet_day_summary_is_not_sent(register_client, app):
    _otk, _ids, db = _setup(app, register_client)
    assert process_area_summaries(db, now_dt=_at(17, 0), at='16:30') == 0
    statuses = [r[0] for r in db.execute("SELECT status FROM notification_outbox WHERE kind='area_summary'")]
    assert statuses == ['skipped'] * 3                     # отметка «посчитано», в Telegram не уходит
    assert process_area_summaries(db, now_dt=_at(17, 5), at='16:30') == 0
    assert db.execute("SELECT COUNT(*) FROM notification_outbox WHERE kind='area_summary'").fetchone()[0] == 3
    db.close()


def test_day_summary_can_be_switched_off(register_client, app):
    otk, _ids, db = _setup(app, register_client)
    _defect_at(db, otk, 'CH-UB-90')
    for off in ('', 'off', '25:99'):
        assert process_area_summaries(db, now_dt=_at(23, 0), at=off) == 0
    assert not _rows(db, 'area_summary')
    db.close()


# ── отметка на «Пользователях» ───────────────────────────────────────────────
def test_admin_sets_area_role(register_client):
    """Роль на участке ставит только администратор: начальник, мастер, оператор или пусто."""
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    register_client(department='Производство', login='chief@weldteam.kz')

    def user():
        return next(u for u in admin.get('/api/admin/users').get_json()['users'] if u['login'] == 'chief@weldteam.kz')
    u = user()
    assert u['area_role'] is None and u['tg_connected'] == 0
    for role in ('head', 'master', 'operator'):
        assert admin.put(f'/api/admin/users/{u["UniqueID"]}', json={'area_role': role}).status_code == 200
        assert user()['area_role'] == role
    assert admin.put(f'/api/admin/users/{u["UniqueID"]}', json={'area_role': 'boss'}).status_code == 400
    assert admin.put(f'/api/admin/users/{u["UniqueID"]}', json={'area_role': None}).status_code == 200
    assert user()['area_role'] is None

    worker = register_client(department='Производство')
    assert worker.put(f'/api/admin/users/{u["UniqueID"]}', json={'area_role': 'head'}).status_code == 403


# ── оформление: разметка, кнопки, запасной путь ──────────────────────────────
def test_buttons_and_escaping(register_client, app, monkeypatch):
    """Кнопки ведут на карточку дефекта и во входящие; адрес можно дать со «/defects» на конце.
    Текст из базы экранируется — «<» и «&» в комментарии не ломают разметку."""
    monkeypatch.setenv('WELDTEAM_SITE_URL', 'http://10.0.0.5:8090/defects/')
    otk, ids, db = _setup(app, register_client)
    did = otk.post('/api/defects/register_manual',
                   json={'g_num': 97500, 'problem_code': 'CR', 'comment': 'Зазор <2 мм & брызги'}).get_json()['defect_id']
    text, mode, buttons = db.execute("SELECT text, parse_mode, buttons FROM notification_outbox "
                                     "WHERE defect_id=? AND chat_id='603'", (did,)).fetchone()
    assert mode == 'HTML'
    assert 'Зазор &lt;2 мм &amp; брызги' in text and '<2' not in text
    assert json.loads(buttons) == {'inline_keyboard': [[
        {'text': 'Открыть дефект', 'url': f'http://10.0.0.5:8090/defects#d{did}'},
        {'text': 'Мои входящие', 'url': 'http://10.0.0.5:8090/defects#mine'}]]}

    db.execute('DELETE FROM notification_outbox')
    df.act_close(db, did, 'Производство', ids['w'], 'причина', 'контрмера', '1')
    df.act_otk_approve(db, did, ids['otk'])
    db.commit()
    buttons = db.execute("SELECT buttons FROM notification_outbox WHERE kind='area_closed' AND chat_id='603'").fetchone()[0]
    assert [b['text'] for b in json.loads(buttons)['inline_keyboard'][0]] == ['Открыть дефект']   # закрыт — не во входящих
    db.close()


def test_no_site_url_no_buttons(register_client, app, monkeypatch):
    monkeypatch.delenv('WELDTEAM_SITE_URL', raising=False)
    otk, _ids, db = _setup(app, register_client)
    did = _defect_at(db, otk, 'CH-UB-90')
    enqueue_area_event(db, did, 'new')
    assert {r[0] for r in db.execute('SELECT buttons FROM notification_outbox')} == {None}
    db.close()


def _outbox_row(db, text, parse_mode='HTML', buttons='{"inline_keyboard": []}'):
    db.execute("INSERT INTO notification_outbox (created_at, chat_id, text, status, attempts, kind, parse_mode, buttons) "
               "VALUES ('2026-11-30T08:00:00', '700', ?, 'pending', 0, 'area_new', ?, ?)", (text, parse_mode, buttons))
    db.commit()


def test_outbox_sends_markup_and_falls_back(app):
    """Разметка и кнопки уходят в Telegram; не принял кнопку — шлём без неё; не принял разметку —
    простым текстом. Сообщение важнее оформления."""
    db = _db(app)
    calls = []

    def sender(token, chat, text, parse_mode=None, reply_markup=None):
        calls.append((text, parse_mode, reply_markup))
        if reply_markup:
            return (False, 'HTTP 400: Bad Request: BUTTON_URL_INVALID')
        if parse_mode and 'сломано' in text:
            return (False, "HTTP 400: Bad Request: can't parse entities")
        return (True, None)

    _outbox_row(db, '<b>Новый дефект</b>')
    assert process_outbox(db, token='x', sender=sender) == 1
    assert calls == [('<b>Новый дефект</b>', 'HTML', '{"inline_keyboard": []}'), ('<b>Новый дефект</b>', 'HTML', None)]

    calls.clear()
    _outbox_row(db, '<b>сломано &amp; всё</b>', buttons=None)
    assert process_outbox(db, token='x', sender=sender) == 1
    assert calls[-1] == ('сломано & всё', None, None)
    assert db.execute("SELECT COUNT(*) FROM notification_outbox WHERE status='sent'").fetchone()[0] == 2
    db.close()


def test_day_summary_shows_current_state(register_client, app):
    """В списке дня — состояние на сейчас: закрыт днём и открыт снова — значит у отдела, а не «закрыт»."""
    otk, ids, db = _setup(app, register_client)
    did = _defect_at(db, otk, 'CH-UB-90', g=97600)
    df.act_close(db, did, 'Производство', ids['w'], 'причина', 'контрмера', '1')
    df.act_otk_approve(db, did, ids['otk'])
    db.commit()

    def summary():
        db.execute("DELETE FROM notification_outbox WHERE kind='area_summary'")
        process_area_summaries(db, now_dt=_at(17, 0), at='16:30')
        return db.execute("SELECT text FROM notification_outbox WHERE kind='area_summary' AND chat_id='603'").fetchone()[0]
    assert f'#{did} CR · CH-UB-90 — ✅ закрыт' in summary()
    df.reopen(db, did, ids['all'], 'вернули')
    db.commit()
    text = summary()
    assert f'#{did} CR · CH-UB-90 — у «Производство»' in text and 'Закрыто: <b>1</b>' in text
    db.close()


def test_heads_and_masters_by_side_station_and_brand(register_client, app):
    """Кому придёт дефект — по зоне до станции. Начальники (всё по своей зоне): сторона BS-L, участок
    BS целиком, одна станция BS L-20, BS другого бренда. Мастер (рядовой Производства, станция
    BS L-20) получает пинг этапа только по своей станции, сообщений начальника — нет."""
    otk = register_client(department='ОТК', login='z_otk@weldteam.kz')
    people = {'side': ('701', [(CHERY, 'BS-L')]), 'whole': ('702', [(CHERY, 'BS')]),
              'station': ('703', [(CHERY, 'BS L-20')]), 'gwm': ('704', [(2, 'BS')])}
    for key in (*people, 'master'):
        register_client(department='Производство', login=f'z_{key}@weldteam.kz')
    db = _db(app)
    for key, (chat, zones) in people.items():
        _mark(db, f'z_{key}@weldteam.kz', chat, zones)
    _mark(db, 'z_master@weldteam.kz', '705', [(CHERY, 'BS L-20')], role=None)
    db.commit()

    def who_gets(station, brand='Chery', g=0):
        did = otk.post('/api/defects/register_manual', json={'g_num': 97700 + g, 'problem_code': 'CR'}).get_json()['defect_id']
        db.execute('UPDATE defects SET snap_brand=?, snap_station_name=? WHERE UniqueID=?', (brand, station, did))
        db.execute('DELETE FROM notification_outbox')
        enqueue_area_event(db, did, 'new')
        heads = sorted(r[0] for r in db.execute("SELECT chat_id FROM notification_outbox WHERE kind='area_new'"))
        db.execute('DELETE FROM notification_outbox')
        enqueue_stage_arrival(db, did, 'Производство')
        stage = sorted(r[0] for r in db.execute("SELECT chat_id FROM notification_outbox WHERE kind='stage'"))
        db.commit()
        return heads, '705' in stage

    assert who_gets('CH-BS L-20', g=1) == (['701', '702', '703'], True)    # левая сторона, станция L-20
    assert who_gets('CH-BS L-40', g=2) == (['701', '702'], False)           # та же сторона, другая станция
    assert who_gets('CH-BS R-20', g=3) == (['702'], False)                  # правая сторона — только «BS целиком»
    assert who_gets('CH-MB-150', g=4) == ([], False)                        # другой участок — никому
    assert who_gets('GW-BS L-20', brand='GWM', g=5) == (['704'], False)     # другой бренд — только его начальнику
    db.close()
