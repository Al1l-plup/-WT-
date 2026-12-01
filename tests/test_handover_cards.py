"""Карточка «у вас во входящих»: кто передал дефект на этап и что написал (комментарий, причина
возврата, задача ОТО, контрмера ОТО). ИТО с зонами получает только дефекты своих участков."""
import sqlite3
from datetime import datetime, timedelta

import pytest

from app import defect_flow as df
from app.notifications import _compose_stage_card, _defect_card, enqueue_stage_arrival

CHERY = 1


def _db(app):
    return sqlite3.connect(app.config['DB_PATH'])


def _wid(db, login, chat=None):
    wid = db.execute('SELECT UniqueID FROM worker WHERE login=?', (login,)).fetchone()[0]
    if chat:
        db.execute('UPDATE worker SET tg_chat_id=? WHERE UniqueID=?', (chat, wid))
        db.commit()
    return wid


def _card(db, did):
    c = _defect_card(db, did)
    return _compose_stage_card(db, c, c['stage'])


@pytest.fixture()
def env(register_client, app):
    otk = register_client(department='ОТК', login='h_otk@weldteam.kz', surname='Ахметова', name='Дина')
    register_client(department='WeldTeam', login='h_wt@weldteam.kz', surname='Иванов', name='Сергей')
    register_client(department='Производство', login='h_pr@weldteam.kz', surname='Петров', name='Алексей')
    register_client(department='ОТО', login='h_oto@weldteam.kz', surname='Жумабаев', name='Нурлан')
    db = _db(app)
    ids = {k: _wid(db, f'h_{k}@weldteam.kz') for k in ('otk', 'wt', 'pr', 'oto')}

    def at_weldteam(g, station='GW-EC2-30'):
        did = otk.post('/api/defects/register_manual', json={'g_num': g, 'problem_code': 'CR'}).get_json()['defect_id']
        db.execute('UPDATE defects SET snap_brand=?, snap_station_name=? WHERE UniqueID=?', ('GWM', station, did))
        df.act_pass(db, did, ids['pr'], 'по нашей части всё в норме')
        db.commit()
        return did
    yield {'db': db, 'ids': ids, 'at_weldteam': at_weldteam}
    db.close()


def test_first_stage_and_close_have_no_handover(env, register_client):
    db = env['db']
    did = env['at_weldteam'](96000)
    db.execute("DELETE FROM defect_stage WHERE defect_id=? AND left_at IS NOT NULL", (did,))  # как будто первый этап
    db.commit()
    assert 'Передал' not in _card(db, did)
    did = env['at_weldteam'](96001)
    df.act_close(db, did, 'WeldTeam', env['ids']['wt'], 'износ', 'заменили колпачок', '')
    text = _card(db, did)
    assert '🛠 Закрыл: WeldTeam, Иванов С.' in text and 'Передал' not in text   # у УЗК — своя строка


def test_pass_shows_who_and_comment(env):
    db = env['db']
    did = env['at_weldteam'](96002)
    text = _card(db, did)                                      # Производство → WeldTeam
    assert '📨 Передал: Производство, Петров А.' in text and '📝 <i>по нашей части всё в норме</i>' in text
    df.act_pass(db, did, env['ids']['wt'], 'клещи <в норме> & ток')
    text = _card(db, did)                                      # WeldTeam → ИТО
    assert '📥 <b>Дефект' in text and '📨 Передал: WeldTeam, Иванов С.' in text
    assert '📝 <i>клещи &lt;в норме&gt; &amp; ток</i>' in text   # текст из базы экранирован
    assert text.index('📨 Передал') < text.index('➡️ Этап')


def test_oto_request_and_answer(env):
    db = env['db']
    did = env['at_weldteam'](96003)
    df.act_delegate_oto(db, did, 'WeldTeam', env['ids']['wt'], 'искрят клещи, проверить пневматику')
    text = _card(db, did)
    assert text.startswith(f'🔧 <b>Дефект #{did}: заявка в ОТО</b>')
    assert '📨 Передал: WeldTeam, Иванов С.' in text and '📝 Что сделать: <i>искрят клещи, проверить пневматику</i>' in text
    df.act_oto_countermeasure(db, did, env['ids']['oto'], 'заменили шланг')
    text = _card(db, did)                                      # вернулось WeldTeam
    assert '🔧 ОТО выполнил: Жумабаев Н.' in text and '🧰 Контрмера ОТО: <i>заменили шланг</i>' in text


def test_bounce_and_otk_reject(env):
    db = env['db']
    did = env['at_weldteam'](96004)
    df.act_bounce(db, did, env['ids']['wt'], 'Производство', 'не та точка')
    db.commit()
    text = _card(db, did)
    assert '↩️ Вернул: WeldTeam, Иванов С.' in text and '📝 Причина: <i>не та точка</i>' in text
    did = env['at_weldteam'](96005)
    df.act_close(db, did, 'WeldTeam', env['ids']['wt'], 'износ', 'заменили колпачок', '')
    df.act_otk_reject(db, did, env['ids']['otk'], 'трещина осталась')
    text = _card(db, did)
    assert '❌ УЗК не согласовал: Ахметова Д.' in text and '📝 Причина: <i>трещина осталась</i>' in text


def test_reminder_keeps_handover_but_old_stop_is_not_handover(env):
    db = env['db']
    did = env['at_weldteam'](96006)
    c = _defect_card(db, did)
    assert '📨 Передал' in _compose_stage_card(db, c, 'WeldTeam', reminder=True)
    # дефект «не решён» стоял два часа и его открыли заново — это не передача
    old = (datetime.now() - timedelta(hours=2)).isoformat(timespec='seconds')
    db.execute('UPDATE defect_stage SET left_at=? WHERE defect_id=? AND left_at IS NOT NULL', (old, did))
    assert 'Передал' not in _card(db, did)


def test_handover_card_is_what_gets_queued(env):
    db = env['db']
    did = env['at_weldteam'](96007)
    _wid(db, 'h_oto@weldteam.kz', '990')
    db.execute('DELETE FROM notification_outbox')
    df.act_delegate_oto(db, did, 'WeldTeam', env['ids']['wt'], 'проверить пневматику')
    text = db.execute("SELECT text FROM notification_outbox WHERE chat_id='990'").fetchone()[0]
    assert 'заявка в ОТО' in text and 'Что сделать: <i>проверить пневматику</i>' in text


def test_ito_zones_split_pings_by_area(register_client, app):
    """ИТО делится по участкам так же, как Производство: зоны в «Личном кабинете» → уведомления
    этапа и «Мои входящие» только по своим участкам; без зон — весь отдел."""
    otk = register_client(department='ОТК', login='z_otk@weldteam.kz')
    ito_mb = register_client(department='ИТО', login='z_ito1@weldteam.kz', surname='Смагулов', name='Ерлан')
    register_client(department='ИТО', login='z_ito2@weldteam.kz')
    db = _db(app)
    _wid(db, 'z_ito1@weldteam.kz', '981')
    _wid(db, 'z_ito2@weldteam.kz', '982')
    r = ito_mb.put('/api/profile', json={'surname': 'Смагулов', 'name': 'Ерлан', 'areas': {str(CHERY): ['MB']}})
    assert r.status_code == 200, r.get_json()

    def at_ito(station, g):
        did = otk.post('/api/defects/register_manual', json={'g_num': g, 'problem_code': 'CR'}).get_json()['defect_id']
        db.execute('UPDATE defects SET snap_brand=?, snap_station_name=? WHERE UniqueID=?', ('Chery', station, did))
        db.execute("UPDATE defects SET current_stage_dept='ИТО' WHERE UniqueID=?", (did,))
        db.commit()
        return did
    mb, ec = at_ito('CH-MB-180', 95000), at_ito('CH-EC2-30', 95001)
    db.execute('DELETE FROM notification_outbox')
    for did in (mb, ec):
        enqueue_stage_arrival(db, did, 'ИТО')
    db.commit()
    got = {}
    for chat, did in db.execute('SELECT chat_id, defect_id FROM notification_outbox'):
        got.setdefault(chat, set()).add(did)
    assert got['981'] == {mb} and got['982'] == {mb, ec}        # с зоной MB — только MB; без зон — всё
    mine = {d['UniqueID'] for d in ito_mb.get('/api/defects/all').get_json()['open'] if d.get('mine')}
    assert mb in mine and ec not in mine                       # на сайте «Мои входящие» — так же
    db.close()
