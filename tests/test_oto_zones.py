"""ОТО делится по зонам так же, как ИТО: зоны (участки, станции или «весь бренд») задаются при
регистрации, в «Личном кабинете» и у администратора; по ним — уведомления этапа и «Мои входящие».
Список отделов с зонами один — app/constants.py: страницы берут его оттуда, а не пишут свой."""
import pathlib
import sqlite3

from app.constants import ZONE_DEPTS
from app.notifications import enqueue_stage_arrival

CHERY, GWM = 1, 2


def _db(app):
    return sqlite3.connect(app.config['DB_PATH'])


def _wid(db, login, chat=None):
    wid = db.execute('SELECT UniqueID FROM worker WHERE login=?', (login,)).fetchone()[0]
    if chat:
        db.execute('UPDATE worker SET tg_chat_id=? WHERE UniqueID=?', (chat, wid))
        db.commit()
    return wid


def test_oto_is_a_zone_department():
    assert ZONE_DEPTS == ('Производство', 'ИТО', 'ОТО')


def test_oto_sets_own_zones_and_whole_brand(register_client, app):
    oto = register_client(department='ОТО', login='oz_self@x.kz')
    assert oto.get('/api/profile').get_json()['has_zones'] is True
    r = oto.put('/api/profile', json={'surname': 'А', 'name': 'Б', 'areas': {str(GWM): ['*'], str(CHERY): ['MB']}})
    assert r.status_code == 200, r.get_json()
    rows = set(_db(app).execute('SELECT brand_id, segment FROM worker_area WHERE worker_id=?',
                                (_wid(_db(app), 'oz_self@x.kz'),)))
    assert rows == {(GWM, '*'), (CHERY, 'MB')}


def test_oto_zones_at_registration(anon_client, app):
    r = anon_client.post('/register', data={'surname': 'Жумабаев', 'name': 'Нурлан', 'department': 'ОТО',
                                            'login': 'oz_reg@x.kz', 'password': 'pass1', 'password2': 'pass1',
                                            f'area_{GWM}': '*'})
    assert r.status_code == 302
    db = _db(app)
    assert set(db.execute('SELECT brand_id, segment FROM worker_area WHERE worker_id=?',
                          (_wid(db, 'oz_reg@x.kz'),))) == {(GWM, '*')}


def test_oto_by_brand_splits_pings_and_inbox(register_client, app):
    """ОТО с «весь бренд» GWM получает и видит во «Входящих» только дефекты GWM; ОТО без зон — все."""
    otk = register_client(department='ОТК', login='oz_otk@x.kz')
    oto_gwm = register_client(department='ОТО', login='oz_gwm@x.kz')
    register_client(department='ОТО', login='oz_all@x.kz')
    db = _db(app)
    _wid(db, 'oz_gwm@x.kz', '971')
    _wid(db, 'oz_all@x.kz', '972')
    assert oto_gwm.put('/api/profile', json={'surname': 'А', 'name': 'Б', 'areas': {str(GWM): ['*']}}).status_code == 200

    def at_oto(brand, station, g):
        did = otk.post('/api/defects/register_manual', json={'g_num': g, 'problem_code': 'CR'}).get_json()['defect_id']
        db.execute("UPDATE defects SET snap_brand=?, snap_station_name=?, status='at_oto', current_stage_dept='ОТО' "
                   'WHERE UniqueID=?', (brand, station, did))
        db.commit()
        return did
    gwm, chery = at_oto('GWM', 'GW-EC1-10', 94000), at_oto('Chery', 'CH-MB-180', 94001)
    db.execute('DELETE FROM notification_outbox')
    for did in (gwm, chery):
        enqueue_stage_arrival(db, did, 'ОТО')
    db.commit()
    got = {}
    for chat, did in db.execute('SELECT chat_id, defect_id FROM notification_outbox'):
        got.setdefault(chat, set()).add(did)
    assert got['971'] == {gwm} and got['972'] == {gwm, chery}
    mine = {d['UniqueID'] for d in oto_gwm.get('/api/defects/all').get_json()['open'] if d.get('mine')}
    assert gwm in mine and chery not in mine
    db.close()


def test_admin_gives_oto_whole_brand(register_client, app):
    admin = register_client(department='WeldTeam', login=app.config['ADMIN_EMAIL'])   # админ — по почте (тестовая база)
    register_client(department='ОТО', login='oz_adm@x.kz')
    data = admin.get('/api/admin/users').get_json()
    assert data['zone_depts'] == list(ZONE_DEPTS)
    uid = next(u['UniqueID'] for u in data['users'] if u['login'] == 'oz_adm@x.kz')
    r = admin.put(f'/api/admin/users/{uid}/areas', json={'areas': {str(CHERY): ['*', 'MB']}})
    assert r.status_code == 200 and r.get_json()['areas'] == {str(CHERY): ['*']}   # «весь бренд» покрывает MB


def test_pages_take_zone_departments_from_one_list():
    """Свои списки отделов на страницах расходились: ИТО добавляли по частям."""
    tpl = pathlib.Path('app/templates')
    reg = (tpl / 'register.html').read_text(encoding='utf-8')
    users = (tpl / 'users.html').read_text(encoding='utf-8')
    assert 'ZONE_DEPTS.includes(d)' in reg and "d !== 'Производство'" not in reg
    assert 'ZONE_DEPTS.includes(u.department)' in users and "u.department === 'ИТО'" not in users
