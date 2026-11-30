"""Действия с дефектом из Telegram для WeldTeam: кнопки под карточкой, вопросы по одному, итог
«Подтвердить / Отмена». Правила — те же, что на сайте (defect_flow.perform_action)."""
import json
import sqlite3

import pytest

from app import defect_flow as df
from app import tg_actions as ta
from app.notifications import bot_reply, enqueue_stage_arrival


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


def test_claim_and_close_with_confirm(env):
    db, did = env['db'], env['defect']()
    out = _press(db, '970', f'act:claim:{did}')
    assert out['toast'] == 'Взято в работу' and _state(db, did)[2] == env['wt']

    out = _press(db, '970', f'act:close:{did}')
    assert 'контрмеру' in out['send'][0][1] and json.loads(out['send'][0][2])['force_reply']
    assert 'Причина' in _say(db, '970', 'заменили колпачок')[1]
    chat, text, markup = _say(db, '970', '-')                             # причина не выявлена
    assert 'Подтвердите' in text and 'заменили колпачок' in text and 'VIN' not in text
    assert [b['callback_data'] for b in json.loads(markup)['inline_keyboard'][0]] == [f'ok:{did}', f'no:{did}']
    out = _press(db, '970', f'ok:{did}')
    toast, msg = out['toast'], out['send'][0][1]
    assert toast == 'Готово' and 'Закрыто отделом' in msg
    assert '🏷 Мои бренды' in out['send'][0][2]                          # кнопки внизу чата — снова на месте
    assert _state(db, did)[:2] == ('pending_otk', 'ОТК')
    author = db.execute("SELECT author FROM change_log WHERE table_name='defects' ORDER BY id DESC LIMIT 1").fetchone()[0]
    assert author == 'Сварщиков Ержан (Telegram)'


def test_close_on_mb_station_asks_vin(env):
    db, did = env['db'], env['defect'](station='GW-MB-190', g=99001)
    _press(db, '970', f'act:close:{did}')
    _say(db, '970', 'отрегулировали ток')
    assert 'VIN' in _say(db, '970', 'износ колпачка')[1]
    assert 'обязательно' in _say(db, '970', '-')[1]                        # VIN без ответа не принимаем
    assert 'Подтвердите' in _say(db, '970', '1234')[1]
    _confirm(db, '970', did)
    assert db.execute('SELECT vin FROM defects WHERE UniqueID=?', (did,)).fetchone()[0] == '1234'


def test_pass_bounce_and_oto(env):
    db, defect = env['db'], env['defect']
    did = defect(g=99002)
    _press(db, '970', f'act:pass:{did}')
    _say(db, '970', 'проверили клещи — в норме')
    assert 'Передано отделу «ИТО»' in _confirm(db, '970', did)[1] and _state(db, did)[1] == 'ИТО'

    did = defect(g=99003)
    out = _press(db, '970', f'act:bounce:{did}')
    depts = [row[0]['text'] for row in json.loads(out['send'][0][2])['inline_keyboard']]
    assert depts[0] == 'Производство' and depts[-1] == '✖ Отмена'
    assert 'причину возврата' in _press(db, '970', f'bto:{did}:0')['send'][0][1]
    _say(db, '970', 'не та точка')
    assert 'Возвращено отделу «Производство»' in _confirm(db, '970', did)[1]
    assert _state(db, did)[1] == 'Производство' and _state(db, did)[3] == 1

    did = defect(g=99004)
    _press(db, '970', f'act:delegate_oto:{did}')
    _say(db, '970', 'искрят клещи G-167')
    assert 'передана в ОТО' in _confirm(db, '970', did)[1] and _state(db, did)[:2] == ('at_oto', 'ОТО')


def test_cancel_stale_and_not_weldteam(env):
    db, did = env['db'], env['defect'](g=99005)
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
