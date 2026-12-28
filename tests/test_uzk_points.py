"""УЗК: точки разных клещей одним нажатием, запись без номера клещей,
повтор отправки без связи, «Не вышел» и итог смены."""
import json
import sqlite3
from datetime import date

import pytest

from tests.test_defects_multi_point import _guns
from tests.test_studs import ADMIN_EMAIL
from tests.test_weld_map3d import _a13t

DAY = date.today().isoformat()


@pytest.fixture()
def db(app):
    con = sqlite3.connect(app.config['DB_PATH'])
    con.row_factory = sqlite3.Row
    yield con
    con.close()


def _body(app, spots, part=2):
    """3D-кузов A13T: точки spots в парте part."""
    import pathlib
    d = pathlib.Path(app.config['DB_PATH']).parent / 'weldmap3d' / 'A13T'
    d.mkdir(parents=True, exist_ok=True)
    pts = [{'no': n, 'station': 'EC1-10', 'pos': [i, 0, 0], 'unit': 'FF', 'b': 0, 'approx': 0, 'parts': [part]} for i, n in enumerate(spots)]
    (d / 'points.json').write_text(json.dumps({'model': 'A13T', 'title': 'Chery A13T', 'points': pts}), encoding='utf-8')
    (d / 'geo.json').write_text('[]')
    (d / 'geo.bin').write_bytes(b'\x00' * 8)


def _chery(c):
    return next(b['id'] for b in c.get('/api/uzk/parts').get_json()['brands'] if b['brand'] == 'Chery')


def _take(c, part=2):
    r = c.post('/api/uzk/parts', json={'brand_id': _chery(c), 'part': part, 'action': 'take'})
    assert r.status_code == 200, r.get_json()


def _uid(c):
    return c.get('/api/me').get_json()['uid']


def test_points_of_two_guns_go_in_one_press_and_guns_are_not_named(register_client, app, db):
    otk = register_client(department='ОТК')
    model_id, guns = _guns(app)
    (g1, n1), (g2, n2) = list(guns.items())[:2]
    pts = [{'spot_number': n1[0], 'problem_code': 'CR'}, {'spot_number': n2[0], 'problem_code': 'CR'}]
    r = otk.post('/api/defects/register', data={'model_id': str(model_id), 'points': json.dumps(pts), 'comment': ''},
                 content_type='multipart/form-data')
    assert r.status_code == 200, r.get_json()
    ids = [d['defect_id'] for d in r.get_json()['defects']]
    got = {x['gun_id'] for x in db.execute(f"SELECT gun_id FROM defects WHERE UniqueID IN ({','.join(map(str, ids))})")}
    assert len(ids) == 2 and got == {g1, g2}
    text = r.get_data(as_text=True)
    assert '"g_num"' not in text and '"gun_id"' not in text


def test_same_send_number_is_recorded_once(register_client, app, db):
    otk = register_client(department='ОТК')
    model_id, guns = _guns(app)
    pts = json.dumps([{'spot_number': next(iter(guns.values()))[0], 'problem_code': 'CR'}])
    data = {'model_id': str(model_id), 'points': pts, 'comment': 'без связи', 'req': 'abc-1', 'day': DAY}
    first, second = (otk.post('/api/defects/register', data=dict(data), content_type='multipart/form-data') for _ in range(2))
    assert first.status_code == second.status_code == 200
    assert first.get_json()['defects'] == second.get_json()['defects']
    assert db.execute("SELECT COUNT(*) FROM defect_occurrence WHERE comment='без связи'").fetchone()[0] == 1


def test_absent_parts_go_to_those_who_work(register_client):
    a, b = register_client(department='ОТК', surname='Первый'), register_client(department='ОТК', surname='Второй')
    _take(a, 1)
    _take(b, 2)
    _take(b, 3)
    r = a.post('/api/uzk/absent', json={'worker_id': _uid(b), 'on': True})
    assert r.status_code == 200, r.get_json()
    parts = next(x for x in r.get_json()['brands'] if x['brand'] == 'Chery')['parts']
    assert [p['part'] for p in parts if p['today'] and p['today']['mine']] == [1, 2, 3]
    text = a.get('/api/uzk/summary').get_json()['text']
    assert 'Не вышли: Второй' in text and 'Парт 1: Первый, не закончен' in text and 'точек' not in text


def _change(c, part, action):
    return c.post('/api/uzk/parts', json={'brand_id': _chery(c), 'part': part, 'action': action})


def _holders(c):
    parts = next(x for x in c.get('/api/uzk/parts').get_json()['brands'] if x['brand'] == 'Chery')['parts']
    return {p['part']: p['today']['who'] for p in parts if p['today']}


def _absent(c, who, on):
    r = c.post('/api/uzk/absent', json={'worker_id': _uid(who), 'on': on})
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def test_parts_come_back_when_absence_is_cancelled(register_client):
    a, b = register_client(department='ОТК', surname='Первый'), register_client(department='ОТК', surname='Второй')
    _take(a, 1)
    for n in (2, 3, 4):
        _take(b, n)
    _absent(a, b, True)
    _absent(a, b, True)                                                            # второе нажатие ничего не меняет
    assert set(_holders(a).values()) == {'Первый'}
    assert _change(a, 2, 'done').status_code == 200                                # уже проверил — остаётся у него
    _absent(a, b, False)
    assert _holders(a) == {1: 'Первый', 2: 'Первый', 3: 'Второй', 4: 'Второй'}
    _absent(a, b, True)
    _change(a, 3, 'drop')
    _change(a, 3, 'take')                                                          # взял сам, не раздача
    _take(b, 5)                                                                    # взял парт — значит вышел
    assert _holders(a) == {1: 'Первый', 2: 'Первый', 3: 'Первый', 4: 'Второй', 5: 'Второй'}


def test_part_returns_to_its_owner_through_two_absences(register_client):
    a, b, c = (register_client(department='ОТК', surname=n) for n in ('Первый', 'Второй', 'Третий'))
    for client, n in ((a, 1), (b, 2), (c, 3), (c, 4)):
        _take(client, n)
    _absent(c, a, True)                                                            # парт 1 → Второй
    assert _holders(c)[1] == 'Второй'
    _absent(c, b, True)                                                            # 1 и 2 → Третий
    _absent(c, b, False)
    assert _holders(c) == {1: 'Третий', 2: 'Второй', 3: 'Третий', 4: 'Третий'}
    _absent(c, a, False)
    assert _holders(c)[1] == 'Первый'


def _senior(db, *ids):
    """Первого старшего вписывают в «Параметры дефектов»."""
    db.execute("UPDATE defect_config SET value=? WHERE key='uzk_seniors'", (','.join(map(str, ids)),))
    db.commit()


def test_admin_names_senior_with_a_tick(register_client):
    boss = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    otk, wt = register_client(department='ОТК'), register_client(department='WeldTeam')
    url = '/api/admin/users/{}'.format
    assert otk.put(url(_uid(otk)), json={'uzk_senior': True}).status_code == 403
    assert boss.put(url(_uid(wt)), json={'uzk_senior': True}).status_code == 400
    assert boss.put(url(_uid(otk)), json={'uzk_senior': True}).status_code == 200
    assert otk.get('/api/uzk/parts').get_json()['setup']
    seen = {u['UniqueID']: u['uzk_senior'] for u in boss.get('/api/admin/users').get_json()['users']}
    assert seen[_uid(otk)] and not seen[_uid(wt)]
    assert boss.put(url(_uid(otk)), json={'uzk_senior': False}).status_code == 200
    assert not otk.get('/api/uzk/parts').get_json()['setup']


def test_rules_are_changed_by_senior_only(register_client, db):
    otk, other, wt = (register_client(department=d) for d in ('ОТК', 'ОТК', 'WeldTeam'))
    say = {'by': 'senior', 'seniors': [_uid(otk)], 'split': 'manual'}
    for c in (otk, other, wt):                                                     # старшего ещё нет
        assert c.post('/api/uzk/rules', json=say).status_code == 403
    _senior(db, _uid(otk))
    assert otk.get('/api/uzk/parts').get_json()['setup'] and not other.get('/api/uzk/parts').get_json()['setup']
    assert other.post('/api/uzk/rules', json=say).status_code == wt.post('/api/uzk/rules', json=say).status_code == 403
    assert otk.post('/api/uzk/rules', json=say).status_code == 200
    for seniors in ([], [_uid(wt)], [9999]):                                       # без старшего УЗК настройки не открыл бы никто
        assert otk.post('/api/uzk/rules', json={**say, 'seniors': seniors}).status_code == 409
    _take(other, 4)
    assert other.post('/api/uzk/absent', json={'worker_id': _uid(otk), 'on': True}).status_code == 403
    r = otk.post('/api/uzk/absent', json={'worker_id': _uid(other), 'on': True})
    part = next(x for x in r.get_json()['brands'] if x['brand'] == 'Chery')['parts'][3]
    assert r.status_code == 200 and part['today'] is None                          # вручную: парт свободен


@pytest.mark.parametrize('dept', ['WeldTeam', 'Производство', 'ИТО', 'ОТО'])
def test_parts_are_closed_for_other_departments(register_client, app, dept):
    _, nums = _a13t(app)
    _body(app, nums[:1])
    otk, c = register_client(department='ОТК'), register_client(department=dept)
    _take(otk)
    for url in ('/api/uzk/parts', '/api/uzk/summary'):
        assert otk.get(url).status_code == 200 and c.get(url).status_code == 403
    assert otk.get('/defects/3d/info.json').get_json()['parts'] and not c.get('/defects/3d/info.json').get_json()['parts']
    assert 'parts:true' in otk.get('/defects/3d').get_data(as_text=True)
    assert 'parts:false' in c.get('/defects/3d').get_data(as_text=True)


def _doc_keys(c):
    return {r['key'] for r in c.get('/api/admin/table/defect_config').get_json()['rows']}


def test_editor_does_not_open_parts_to_other_departments(register_client, db):
    ito, wt = register_client(department='ИТО'), register_client(department='WeldTeam')
    tables = {t['name'] for t in ito.get('/api/admin/tables').get_json()}
    assert not tables & {'uzk_part', 'uzk_absent'} and 'defect_config' in tables
    assert not [k for k in _doc_keys(ito) if k.startswith('uzk_')] and 'uzk_seniors' in _doc_keys(wt)
    assert 'uzk_' not in json.dumps([r for r in ito.get('/api/admin/doc/defect_config').get_json()['rows']])
    url, new = '/api/admin/table/defect_config', {'values': {'value': '1'}}
    pks = {'defect_config': 'uzk_seniors'}
    tries = [ito.put(url + '/uzk_seniors', json=new), ito.delete(url + '/uzk_seniors'),
             ito.post(url, json={'values': {'key': 'uzk_x', 'value': '1'}}),
             ito.post(url + '/batch', json={'changes': [{'op': 'update', 'pk': 'uzk_seniors', **new}]}),
             ito.post('/api/admin/doc/defect_config/batch',
                      json={'changes': [{'op': 'update', 'field': 'value', 'row_pks': pks, 'value': '1'}]})]
    assert [r.status_code for r in tries] == [403] * 5
    assert wt.put(url + '/uzk_seniors', json=new).status_code == 200
    change = db.execute('SELECT MAX(id) FROM change_log').fetchone()[0]
    assert ito.post(f'/api/admin/history/{change}/revert').status_code == 403      # и не откатить
    assert not [e for e in ito.get('/api/admin/history').get_json()['entries'] if str(e['row_pk']).startswith('uzk_')]
    assert ito.put(url + '/serial_window_days', json={'values': {'value': '9'}}).status_code == 200      # остальные параметры — как раньше
