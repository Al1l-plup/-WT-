"""Роли на участке в Telegram: начальник, мастер, оператор. Сотрудник без входа на сайт
(оператор без почты) подключается ссылкой-приглашением от администратора; /stop отключает."""
import json
import sqlite3

from app.notifications import enqueue_area_event, enqueue_stage_arrival, link_from_update

ADMIN_EMAIL = 'al.galimov@astana-motors.kz'
CHERY = 1


def _db(app):
    return sqlite3.connect(app.config['DB_PATH'])


def _set(db, login, chat, role, zones=()):
    wid = db.execute('SELECT UniqueID FROM worker WHERE login=?', (login,)).fetchone()[0]
    db.execute('UPDATE worker SET area_role=?, tg_chat_id=? WHERE UniqueID=?', (role, chat, wid))
    for brand_id, seg in zones:
        db.execute('INSERT INTO worker_area (worker_id, brand_id, segment) VALUES (?,?,?)', (wid, brand_id, seg))
    return wid


def _defect(db, otk, station, g):
    did = otk.post('/api/defects/register_manual', json={'g_num': g, 'problem_code': 'CR'}).get_json()['defect_id']
    db.execute('UPDATE defects SET snap_brand=?, snap_station_name=? WHERE UniqueID=?', ('Chery', station, did))
    db.execute('DELETE FROM notification_outbox')
    db.commit()
    return did


def _chats(db, kind):
    return sorted(r[0] for r in db.execute('SELECT chat_id FROM notification_outbox WHERE kind=?', (kind,)))


def test_roles_get_what_they_need(register_client, app):
    """Оператор — новые дефекты и повторы своей станции, без пингов этапа, напоминаний и закрытий;
    оператор без станций — ничего. Мастер — пинги этапа. Начальник — всё по зонам."""
    otk = register_client(department='ОТК', login='r_otk@weldteam.kz')
    for key in ('op', 'op_nozone', 'master', 'head'):
        register_client(department='Производство', login=f'r_{key}@weldteam.kz')
    db = _db(app)
    _set(db, 'r_op@weldteam.kz', '801', 'operator', [(CHERY, 'BS L-20')])
    _set(db, 'r_op_nozone@weldteam.kz', '802', 'operator')
    _set(db, 'r_master@weldteam.kz', '803', 'master', [(CHERY, 'BS L-20')])
    _set(db, 'r_head@weldteam.kz', '804', 'head', [(CHERY, 'BS')])
    db.commit()

    did = _defect(db, otk, 'CH-BS L-20', 97800)
    enqueue_area_event(db, did, 'new')
    assert _chats(db, 'area_new') == ['801', '804']
    op_buttons = db.execute("SELECT buttons FROM notification_outbox WHERE chat_id='801'").fetchone()[0]
    assert op_buttons is None                      # адрес сайта в тестах не задан — кнопок нет вовсе

    db.execute('DELETE FROM notification_outbox')
    enqueue_stage_arrival(db, did, 'Производство')
    enqueue_stage_arrival(db, did, 'Производство', reminder=True)
    assert set(_chats(db, 'stage')) == {'803', '804'}       # операторам — ни пинга этапа, ни напоминания

    db.execute('DELETE FROM notification_outbox')
    enqueue_area_event(db, did, 'closed')
    assert _chats(db, 'area_closed') == ['804']             # закрытие — начальнику, не оператору

    db.execute('DELETE FROM notification_outbox')
    db.commit()
    other = _defect(db, otk, 'CH-BS L-40', 97801)
    enqueue_area_event(db, other, 'new')
    assert _chats(db, 'area_new') == ['804']                # чужая станция — оператору нет
    db.close()


def test_operator_with_site_gets_only_open_button(register_client, app, monkeypatch):
    monkeypatch.setenv('WELDTEAM_SITE_URL', 'http://10.0.0.5:8090')
    otk = register_client(department='ОТК', login='b_otk@weldteam.kz')
    register_client(department='Производство', login='b_op@weldteam.kz')
    db = _db(app)
    _set(db, 'b_op@weldteam.kz', '811', 'operator', [(CHERY, 'BS L-20')])
    db.commit()
    did = _defect(db, otk, 'CH-BS L-20', 97810)
    enqueue_area_event(db, did, 'new')
    buttons = json.loads(db.execute("SELECT buttons FROM notification_outbox WHERE chat_id='811'").fetchone()[0])
    assert [b['text'] for b in buttons['inline_keyboard'][0]] == ['Открыть дефект']
    db.close()


def test_staff_without_login_invited_to_telegram(register_client, app, monkeypatch):
    """Оператор без почты: администратор добавляет его, задаёт станцию, даёт ссылку-приглашение;
    человек нажимает Start — уведомления по станции идут; /stop — отключает."""
    monkeypatch.setenv('WELDTEAM_SITE_URL', 'http://10.0.0.5:8090')
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    otk = register_client(department='ОТК', login='s_otk@weldteam.kz')
    r = admin.post('/api/admin/staff', json={'surname': 'Операторов', 'name': 'Иван', 'department': 'Производство',
                                             'area_role': 'operator'})
    assert r.status_code == 200
    sid = r.get_json()['id']
    staff = {u['UniqueID']: u for u in admin.get('/api/admin/users').get_json()['staff']}
    assert staff[sid]['area_role'] == 'operator' and staff[sid]['tg_connected'] == 0
    assert admin.put(f'/api/admin/users/{sid}/areas', json={'areas': {'1': ['BS L-20']}}).status_code == 200

    assert admin.post(f'/api/admin/users/{sid}/tg-invite').status_code == 503      # бот не настроен
    app.config.update(TG_BOT_TOKEN='x', TG_BOT_USERNAME='defects_test_bot')
    link = admin.post(f'/api/admin/users/{sid}/tg-invite').get_json()['link']
    assert link.startswith('https://t.me/defects_test_bot?start=')

    db = _db(app)
    chat, reply = link_from_update(db, {'message': {'chat': {'id': 4242}, 'text': '/start ' + link.split('=', 1)[1]}})
    assert chat == 4242 and 'Операторов Иван' in reply and 'Роль: Оператор' in reply and 'BS L-20' in reply
    assert db.execute('SELECT tg_chat_id FROM worker WHERE UniqueID=?', (sid,)).fetchone()[0] == '4242'

    did = _defect(db, otk, 'CH-BS L-20', 97820)
    enqueue_area_event(db, did, 'new')
    row = db.execute("SELECT kind, buttons FROM notification_outbox WHERE chat_id='4242'").fetchone()
    assert row == ('area_new', None)               # без входа на сайт — без кнопок на сайт

    chat, reply = link_from_update(db, {'message': {'chat': {'id': 4242}, 'text': '/stop'}})
    assert 'отключены' in reply
    assert db.execute('SELECT tg_chat_id FROM worker WHERE UniqueID=?', (sid,)).fetchone()[0] is None
    db.close()


def test_staff_and_invite_admin_only_and_validated(register_client, app):
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    worker = register_client(department='Производство', login='v_worker@weldteam.kz')
    assert worker.post('/api/admin/staff', json={'surname': 'А', 'name': 'Б'}).status_code == 403
    assert worker.post('/api/admin/users/1/tg-invite').status_code == 403
    assert admin.post('/api/admin/staff', json={'surname': '', 'name': 'Б'}).status_code == 400
    assert admin.post('/api/admin/staff', json={'surname': 'А', 'name': 'Б', 'area_role': 'boss'}).status_code == 400
    assert admin.post('/api/admin/staff', json={'surname': 'А', 'name': 'Б', 'department': 'Склад'}).status_code == 400

    db = _db(app)
    wid = db.execute("SELECT UniqueID FROM worker WHERE login='v_worker@weldteam.kz'").fetchone()[0]
    db.execute("UPDATE worker SET tg_chat_id='9' WHERE UniqueID=?", (wid,))
    db.commit()
    assert admin.post(f'/api/admin/users/{wid}/tg-unlink').status_code == 200
    assert db.execute('SELECT tg_chat_id FROM worker WHERE UniqueID=?', (wid,)).fetchone()[0] is None
    db.close()


def test_start_without_code_and_unknown_stop(app):
    db = _db(app)
    assert 'Нужна ссылка' in link_from_update(db, {'message': {'chat': {'id': 1}, 'text': '/start'}})[1]
    assert 'не подключён' in link_from_update(db, {'message': {'chat': {'id': 1}, 'text': '/stop'}})[1]
    assert 'Нужна ссылка' in link_from_update(db, {'message': {'chat': {'id': 1}, 'text': 'привет'}})[1]
    assert link_from_update(db, {'message': {'chat': {'id': 1}}}) == (None, None)      # не текст — молчим
    db.close()
