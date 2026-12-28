"""Действия с дефектом из Telegram для WeldTeam: кнопки под карточкой, вопросы по одному, итог
«Подтвердить / Отмена». Правила — те же, что на сайте (defect_flow.perform_action): «✋ Взять» —
без фото; «✓ Закрыть» — с фото точки, «→ Дальше» / «🔧 В ОТО» — с фото шильдика (2026-12-15)."""
import json
import sqlite3
import time
from pathlib import Path

import pytest

from app import defect_flow as df
from app import nameplates, stage_photos
from app import tg_actions as ta
from app.notifications import bot_reply, enqueue_stage_arrival
from tests.conftest import NAMEPLATE_JPEG

# Действия этапа здесь — по-старому, текстом (флаг require_cause_checklist = 0): модуль проверяет
# маршрут, права, фото и учёт; чек-лист причин 4M — tests/test_defect_checklist.py.
pytestmark = pytest.mark.usefixtures('no_checklist')


@pytest.fixture(autouse=True)
def _no_dialogs():
    ta._DIALOGS.clear()
    yield
    ta._DIALOGS.clear()


def _db(app):
    return sqlite3.connect(app.config['DB_PATH'])


def _link(db, login, chat):
    wid = db.execute('SELECT UniqueID FROM worker WHERE login=?', (login,)).fetchone()[0]
    db.execute('UPDATE worker SET tg_chat_id=? WHERE UniqueID=?', (chat, wid))
    db.commit()
    return wid


def _press(db, chat, data, mid=10):
    return ta.handle_callback(db, {'id': 'cb', 'data': data, 'message': {'chat': {'id': chat}, 'message_id': mid}})


def _say(db, chat, text):
    return bot_reply(db, {'message': {'chat': {'id': chat}, 'text': text}})


def _photo(db, chat, data=NAMEPLATE_JPEG, as_file=False):
    """Человек присылает снимок: фото (Telegram даёт несколько размеров) или картинку файлом.
    → (ответ бота, какие file_id бот скачивал)."""
    msg = {'chat': {'id': chat}}
    if as_file:
        msg['document'] = {'file_id': 'doc1', 'mime_type': 'image/png'}
    else:
        msg['photo'] = [{'file_id': 'small', 'width': 90, 'height': 60}, {'file_id': 'big', 'width': 1280, 'height': 960}]
    asked = []

    def fetch(fid):
        asked.append(fid)
        return data
    return bot_reply(db, {'message': msg}, fetch_file=fetch), asked


def _take(db, did, chat='970'):
    """«✋ Взять» — сразу, без фото: без взятия действовать нельзя никому, кроме админа (2026-12-10)."""
    assert _press(db, chat, f'act:claim:{did}')['toast'] == 'Взято в работу'


def _plates(app):
    return sorted(Path(nameplates.folder(app.config['DB_PATH'])).iterdir())


def _spots(app, db, did=None):
    """Фото дефекта: (файлы в папке фото, строки defect_photo (stage_dept, path))."""
    rows = db.execute('SELECT stage_dept, path FROM defect_photo' + (' WHERE defect_id=?' if did else ''),
                      (did,) if did else ()).fetchall()
    return sorted(Path(stage_photos.folder(app.config['DB_PATH'])).iterdir()), rows


def _state(db, did):
    return db.execute('SELECT status, current_stage_dept, assigned_worker_id, return_count FROM defects WHERE UniqueID=?',
                      (did,)).fetchone()


@pytest.fixture()
def env(register_client, app):
    """WeldTeam (чат 970) и Производство (971); дефект на этапе WeldTeam, станция не MB/UB (VIN не нужен)."""
    otk = register_client(department='ОТК', login='x_otk@weldteam.kz')
    register_client(department='WeldTeam', login='x_wt@weldteam.kz', surname='Сварщиков', name='Ержан')
    register_client(department='Производство', login='x_pr@weldteam.kz')
    db = _db(app)
    wt, pr = _link(db, 'x_wt@weldteam.kz', '970'), _link(db, 'x_pr@weldteam.kz', '971')

    def defect(station='GW-EC2-30', g=99000):
        did = otk.post('/api/defects/register_manual', json={'g_num': g, 'problem_code': 'CR'}).get_json()['defect_id']
        db.execute('UPDATE defects SET snap_brand=?, snap_station_name=? WHERE UniqueID=?', ('GWM', station, did))
        df.act_pass(db, did, pr)                                   # Производство → WeldTeam
        db.commit()
        return did
    yield {'db': db, 'wt': wt, 'pr': pr, 'defect': defect}
    db.close()


def _confirm(db, chat, did):
    out = _press(db, chat, f'ok:{did}')
    return out['toast'], out['send'][0][1]


def test_weldteam_stage_card_has_action_buttons(env):
    db, did = env['db'], env['defect']()
    db.execute('DELETE FROM notification_outbox')
    enqueue_stage_arrival(db, did, 'WeldTeam')
    enqueue_stage_arrival(db, did, 'Производство')
    rows = dict(db.execute('SELECT chat_id, buttons FROM notification_outbox').fetchall())
    wt_buttons = [b['callback_data'] for row in json.loads(rows['970'])['inline_keyboard'] for b in row if 'callback_data' in b]
    assert wt_buttons == [f'act:{a}:{did}' for a in ('claim', 'close', 'pass', 'bounce', 'delegate_oto')]
    assert rows['971'] is None or 'callback_data' not in rows['971']       # Производству — без действий


def test_claim_and_close_with_confirm(env, app):
    db, did = env['db'], env['defect'](g=99042)
    # «Взять» — сразу, без фото (2026-12-15)
    out = _press(db, '970', f'act:claim:{did}')
    assert out['toast'] == 'Взято в работу' and 'Взято в работу' in out['send'][0][1]
    assert _state(db, did)[2] == env['wt'] and _plates(app) == []

    out = _press(db, '970', f'act:close:{did}')
    assert 'контрмеру' in out['send'][0][1] and json.loads(out['send'][0][2])['force_reply']
    assert 'Причина' in _say(db, '970', 'заменили колпачок')[1]
    text = _say(db, '970', '-')[1]                                        # причина не выявлена
    assert 'точку после контрмеры' in text                                # последним — фото точки
    assert _say(db, '970', 'вот она')[1] == ta.NEED_SPOT_PHOTO           # текст вместо фото не принимаем
    (chat, text, markup), asked = _photo(db, '970')
    assert asked == ['big']                                               # самый крупный размер
    assert 'Подтвердите' in text and 'заменили колпачок' in text and 'VIN' not in text and 'Фото точки' in text
    assert _spots(app, db) == ([], [])                                    # до «Подтвердить» — только в памяти
    assert [b['callback_data'] for b in json.loads(markup)['inline_keyboard'][0]] == [f'ok:{did}', f'no:{did}']
    out = _press(db, '970', f'ok:{did}')
    toast, msg = out['toast'], out['send'][0][1]
    assert toast == 'Готово' and 'Закрыто отделом' in msg
    assert '🏷 Мои бренды' in out['send'][0][2]                          # кнопки внизу чата — снова на месте
    assert _state(db, did)[:2] == ('pending_otk', 'ОТК')
    author = db.execute("SELECT author FROM change_log WHERE table_name='defects' ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert author == 'Сварщиков Ержан (Telegram)'
    files, rows = _spots(app, db, did)                                    # фото точки — на этапе WeldTeam
    assert [tuple(r) for r in rows] == [('WeldTeam', files[0].name)] and files[0].read_bytes() == NAMEPLATE_JPEG
    assert _plates(app) == []                                             # закрыли — шильдик не нужен


def test_close_on_mb_station_asks_vin(env):
    db, did = env['db'], env['defect'](station='GW-MB-190', g=99001)
    _take(db, did)
    _press(db, '970', f'act:close:{did}')
    _say(db, '970', 'отрегулировали ток')
    assert 'VIN' in _say(db, '970', 'износ колпачка')[1]
    assert 'обязательно' in _say(db, '970', '-')[1]                        # VIN без ответа не принимаем
    assert 'точку после контрмеры' in _say(db, '970', '1234')[1]
    assert 'Подтвердите' in _photo(db, '970')[0][1]
    _confirm(db, '970', did)
    assert db.execute('SELECT vin FROM defects WHERE UniqueID=?', (did,)).fetchone()[0] == '1234'


def test_pass_bounce_and_oto(env, app):
    db, defect = env['db'], env['defect']
    did = defect(g=99002)
    _take(db, did)
    _press(db, '970', f'act:pass:{did}')
    assert 'шильдик сварочного пистолета G.99002' in _say(db, '970', 'проверили клещи — в норме')[1]
    assert _say(db, '970', 'вот он')[1] == ta.NEED_PLATE_PHOTO
    assert 'Фото шильдика' in _photo(db, '970')[0][1]
    assert 'Передано отделу «ИТО»' in _confirm(db, '970', did)[1] and _state(db, did)[1] == 'ИТО'
    plate = db.execute('SELECT nameplate_path, dept, released_at FROM defect_claim WHERE defect_id=?', (did,)).fetchone()
    assert plate[1] == 'WeldTeam' and plate[2] and [f.name for f in _plates(app)] == [plate[0]]

    did = defect(g=99003)
    _take(db, did)
    out = _press(db, '970', f'act:bounce:{did}')
    depts = [row[0]['text'] for row in json.loads(out['send'][0][2])['inline_keyboard']]
    assert depts[0] == 'Производство' and depts[-1] == '✖ Отмена'
    assert 'причину возврата' in _press(db, '970', f'bto:{did}:0')['send'][0][1]
    assert 'Подтвердите' in _say(db, '970', 'не та точка')[1]               # вернуть — без фото
    assert 'Возвращено отделу «Производство»' in _confirm(db, '970', did)[1]
    assert _state(db, did)[1] == 'Производство' and _state(db, did)[3] == 1

    did = defect(g=99004)
    _take(db, did)
    _press(db, '970', f'act:delegate_oto:{did}')
    assert 'шильдик' in _say(db, '970', 'искрят клещи G-167')[1]
    _photo(db, '970')
    assert 'передана в ОТО' in _confirm(db, '970', did)[1] and _state(db, did)[:2] == ('at_oto', 'ОТО')
    assert len(_plates(app)) == 2


def test_cancel_stale_and_not_weldteam(env):
    db, did = env['db'], env['defect'](g=99005)
    _take(db, did)
    _press(db, '970', f'act:pass:{did}')
    assert _press(db, '970', f'no:{did}')['toast'] == 'Отменено'
    assert 'Нажмите' in _say(db, '970', 'что-то')[1]                       # диалога больше нет — обычный ответ
    assert _state(db, did)[1] == 'WeldTeam'                               # ничего не поменялось

    _press(db, '970', f'act:pass:{did}')
    assert _say(db, '970', '/cancel')[1] == 'Действие отменено.'

    df.act_pass(db, did, env['wt'], 'передали с сайта')                    # ушёл дальше, кнопка устарела
    db.commit()
    out = _press(db, '970', f'act:close:{did}')
    assert 'уже у «ИТО»' in out['toast'] and not ta._DIALOGS

    did2 = env['defect'](g=99006)
    assert 'для специалистов WeldTeam' in _press(db, '971', f'act:close:{did2}')['toast']
    assert 'не подключён' in _press(db, '999', f'act:close:{did2}')['toast']


def test_defect_view_command(env):
    db, did = env['db'], env['defect'](g=99007)
    chat, text, markup = _say(db, '970', f'/d{did}')
    assert f'#{did}' in text and f'act:close:{did}' in markup                # WeldTeam на своём этапе — с действиями
    chat, text, markup = _say(db, '971', f'/d{did}')
    assert f'#{did}' in text and (markup is None or 'act:' not in markup)     # Производство — только посмотреть
    assert _say(db, '970', '/d999999')[1] == 'Дефект не найден'


# ── Фото при сохранении этапа: точка при «✓ Закрыть», шильдик при «→ Дальше» / «🔧 В ОТО» ──
def test_photo_without_question_is_explained(env, app):
    db, did = env['db'], env['defect']()
    (chat, text, _kb), asked = _photo(db, '970')
    assert text == ta.PHOTO_NOT_EXPECTED and asked == [] and _plates(app) == []
    _take(db, did)
    _press(db, '970', f'act:pass:{did}')                                  # ждём комментарий, а не фото
    assert _photo(db, '970')[0][1] == ta.PHOTO_NOT_EXPECTED


def _to_plate_step(db, did):
    _take(db, did)
    _press(db, '970', f'act:pass:{did}')
    _say(db, '970', 'параметры в норме')


def test_not_an_image_or_no_download_keeps_waiting(env, app):
    db, did = env['db'], env['defect']()
    _to_plate_step(db, did)
    assert ta.NEED_PLATE_PHOTO in _photo(db, '970', data=b'%PDF-1.4')[0][1]       # не картинка
    assert ta.NEED_PLATE_PHOTO in _photo(db, '970', data=None)[0][1]              # Telegram не отдал файл
    (chat, text, _kb), asked = _photo(db, '970', data=b'\x89PNG\r\n\x1a\n' + b'\x00' * 8, as_file=True)
    assert asked == ['doc1'] and 'Подтвердите' in text                    # прислали ещё раз — файлом
    assert _plates(app) == []
    assert _confirm(db, '970', did)[0] == 'Готово'
    assert [f.suffix for f in _plates(app)] == ['.png']


def test_defect_moved_on_while_waiting_for_photo(env, app):
    db, did = env['db'], env['defect']()
    _to_plate_step(db, did)
    df.act_pass(db, did, env['wt'])                                       # пока снимали — дефект ушёл дальше
    db.commit()
    (chat, text, _kb), asked = _photo(db, '970')
    assert 'действовать отсюда нельзя' in text and asked == [] and _plates(app) == []
    assert ta._DIALOGS == {}


def test_cancel_after_photo_leaves_no_files(env, app):
    db, defect = env['db'], env['defect']
    did = defect(g=99060)
    _to_plate_step(db, did)
    _photo(db, '970')
    assert _press(db, '970', f'no:{did}')['toast'] == 'Отменено'
    did2 = defect(g=99061)
    _take(db, did2)
    _press(db, '970', f'act:close:{did2}')
    _say(db, '970', 'заменили колпачок')
    _say(db, '970', '-')
    _photo(db, '970')
    _press(db, '970', f'no:{did2}')
    assert _plates(app) == [] and _spots(app, db) == ([], [])
    assert _state(db, did)[1] == _state(db, did2)[1] == 'WeldTeam'


def test_refused_action_removes_saved_photos(env, app):
    """Снимок записан, а действие не прошло (дефект перехватил другой) — ни файла, ни строки фото."""
    db, did = env['db'], env['defect'](g=99062)
    _take(db, did)
    _press(db, '970', f'act:close:{did}')
    _say(db, '970', 'заменили колпачок')
    _say(db, '970', '-')
    _photo(db, '970')
    db.execute('UPDATE defects SET assigned_worker_id=? WHERE UniqueID=?', (env['pr'], did))
    db.commit()
    toast, msg = _confirm(db, '970', did)
    assert 'в работе у другого' in toast and msg.startswith('⚠️')
    assert _spots(app, db) == ([], []) and _state(db, did)[:2] == ('in_review', 'WeldTeam')


def test_photo_already_there_is_not_asked_again(env, app):
    """Фото точки уже на этапе (сняли на сайте) или шильдик снят при взятии по старому правилу —
    второй раз бот не просит."""
    db, defect = env['db'], env['defect']
    did = defect(g=99063)
    _take(db, did)
    stage_photos.save_bytes(db, app.config['DB_PATH'], did, env['wt'], NAMEPLATE_JPEG)
    db.commit()
    _press(db, '970', f'act:close:{did}')
    _say(db, '970', 'заменили колпачок')
    assert 'Подтвердите' in _say(db, '970', '-')[1]
    assert 'Закрыто отделом' in _confirm(db, '970', did)[1]

    did2 = defect(g=99064)
    _take(db, did2)
    db.execute("UPDATE defect_claim SET nameplate_path='old.jpg' WHERE defect_id=? AND released_at IS NULL", (did2,))
    db.commit()
    _press(db, '970', f'act:pass:{did2}')
    assert 'Подтвердите' in _say(db, '970', 'параметры в норме')[1]
    assert 'Передано отделу' in _confirm(db, '970', did2)[1]


def test_no_photo_questions_when_rules_are_off(env, app):
    db, did = env['db'], env['defect']()
    db.execute("UPDATE defect_config SET value='0' WHERE key IN ('require_nameplate_photo', 'require_close_photo')")
    db.commit()
    _take(db, did)
    _press(db, '970', f'act:pass:{did}')
    assert 'Подтвердите' in _say(db, '970', 'параметры в норме')[1]
    assert 'Передано отделу' in _confirm(db, '970', did)[1] and _plates(app) == []


def test_download_never_leaks_token(monkeypatch, caplog):
    import urllib.error

    from app import notifications as nt

    def boom(*a, **k):
        raise urllib.error.URLError('нет сети')
    monkeypatch.setattr(nt.urllib.request, 'urlopen', boom)
    assert nt._download_tg_file('SECRET-TOKEN', 'f1') is None
    assert 'SECRET-TOKEN' not in caplog.text


def test_download_takes_file_by_path(monkeypatch):
    import io

    from app import notifications as nt
    seen = []

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def fake(url, timeout=None):
        seen.append(url.split('/bot', 1)[1].split('/', 1)[1] if '/file/' not in url else url.rsplit('/', 2)[-2:])
        if 'getFile' in url:
            return Resp(json.dumps({'ok': True, 'result': {'file_path': 'photos/file_7.jpg'}}).encode())
        return Resp(NAMEPLATE_JPEG)
    monkeypatch.setattr(nt.urllib.request, 'urlopen', fake)
    assert nt._download_tg_file('T', 'f1') == NAMEPLATE_JPEG
    assert seen == ['getFile?file_id=f1', ['photos', 'file_7.jpg']]
    assert nt._download_tg_file('T', 'f1', max_bytes=4) is None                # больше предела — не берём


def test_actions_need_claim_first(env):
    """Закрыть / Дальше / Вернуть / В ОТО — только взявшему: бот говорит об этом сразу, а не после ответов."""
    db, did = env['db'], env['defect'](g=99050)
    for action in ('close', 'pass', 'bounce', 'delegate_oto'):
        out = _press(db, '970', f'act:{action}:{did}')
        assert 'Сначала возьмите' in out['toast'] and '✋ Взять' in out['send'][0][1] and not ta._DIALOGS
    db.execute('UPDATE defects SET assigned_worker_id=? WHERE UniqueID=?', (env['pr'], did))   # взял другой
    db.commit()
    assert 'в работе у другого' in _press(db, '970', f'act:close:{did}')['toast']
    assert _state(db, did)[:2] == ('in_review', 'WeldTeam')


def test_started_answer_survives_restart(client, app):
    """Сервер перезапустили посреди ответа — бот продолжает с того же вопроса, снимок просит заново."""
    db = _db(app)
    ask = [['countermeasure', 'Что сделали?'], ['spot_photo', 'Фото точки'], ['vin', 'VIN']]
    ta._DIALOGS[501] = {'did': 7, 'action': 'close', 'data': {'countermeasure': 'Заменили электрод', 'spot_photo': '📷'},
                        'steps': ask, 'i': 2, 'ts': time.time(), 'mid': 10, 'photos': {'spot_photo': NAMEPLATE_JPEG}}
    ta._DIALOGS[502] = {'did': 8, 'action': 'close', 'data': {}, 'steps': ask, 'i': 0, 'ts': time.time() - 3600, 'mid': 11}
    ta.remember(db)
    ta._DIALOGS.clear()                                                    # перезапуск
    ta.restore(db)
    assert list(ta._DIALOGS) == [501]                                      # час назад — уже не нужен
    dlg = ta._DIALOGS[501]
    assert dlg['data'] == {'countermeasure': 'Заменили электрод'} and dlg['steps'][dlg['i']][0] == 'spot_photo'
    ta.cancel(501)
    ta.remember(db)
    assert db.execute('SELECT COUNT(*) FROM bot_dialog').fetchone()[0] == 0
    db.close()
