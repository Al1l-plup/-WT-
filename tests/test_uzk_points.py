"""УЗК: точки разных клещей одним нажатием, запись без номера клещей, «Проверено» по точкам, контроль после ремонта,
повтор отправки без связи, «Не вышел» и итог смены."""
import json
import sqlite3
from datetime import date, datetime, timedelta

import pytest

from tests.test_defects_multi_point import _guns
from tests.test_weld_map3d import _a13t, _register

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


def test_only_owner_of_part_marks_its_points(register_client, app):
    _, nums = _a13t(app)
    _body(app, nums[:2])
    a, b, prod = register_client(department='ОТК'), register_client(department='ОТК'), register_client(department='Производство')
    say = {'m': 'A13T', 'p': 0, 'on': True}
    assert prod.post('/defects/3d/check.json', json=say).status_code == 403
    assert a.post('/defects/3d/check.json', json=say).status_code == 409           # парт не взят
    _take(a)
    s = a.post('/defects/3d/check.json', json=say).get_json()
    assert s['status'] == 'success' and s['mine'] == [2] and s['done'] == {'0': [2]}
    assert b.get('/defects/3d/check.json?m=A13T').get_json()['done'] == {'0': [2]}  # видят все
    assert a.post('/defects/3d/check.json', json={**say, 'on': False}).get_json()['done'] == {}
    late = {**say, 'day': DAY, 'uid': _uid(b)}                                      # из телефона ушла чужая отметка
    assert a.post('/defects/3d/check.json', json=late).status_code == 400


def test_repaired_point_waits_for_check(register_client, app, db):
    mid, nums = _a13t(app)
    _body(app, nums[:1])
    otk = register_client(department='ОТК')
    did = _register(otk, mid, nums[0])
    url = '/defects/3d/recheck.json?m=A13T'
    assert otk.get(url).get_json()['points'] == {}
    at = (datetime.now() - timedelta(hours=1)).strftime('%Y-%m-%d %H:%M:%S')
    db.execute("UPDATE defects SET status='closed' WHERE UniqueID=?", (did,))
    db.execute("INSERT INTO defect_stage (defect_id, dept, entered_at, left_at, outcome) VALUES (?, 'ОТК', ?, ?, 'otk_approved')", (did, at, at))
    db.commit()
    assert [d['id'] for d in otk.get(url).get_json()['points']['0']] == [did]
    assert 'После ремонта ещё не проверены' in otk.get('/api/uzk/summary').get_json()['text']
    _take(otk)
    otk.post('/defects/3d/check.json', json={'m': 'A13T', 'p': 0, 'on': True})
    assert otk.get(url).get_json()['points'] == {}
    # старый ремонт не выделяется
    old = (datetime.now() - timedelta(days=20)).strftime('%Y-%m-%d %H:%M:%S')
    db.execute('DELETE FROM uzk_point')
    db.execute("UPDATE defect_stage SET left_at=? WHERE outcome='otk_approved'", (old,))
    db.commit()
    assert otk.get(url).get_json()['points'] == {}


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
    assert 'Не вышли: Второй' in text and 'Парт 1: Первый' in text


def test_rules_are_changed_by_weldteam_only(register_client):
    otk, other, wt = (register_client(department=d) for d in ('ОТК', 'ОТК', 'WeldTeam'))
    say = {'by': 'senior', 'seniors': [_uid(otk)], 'split': 'manual', 'days': 14}
    assert otk.post('/api/uzk/rules', json=say).status_code == 403
    assert wt.post('/api/uzk/rules', json=say).status_code == 200
    _take(other, 4)
    assert other.post('/api/uzk/absent', json={'worker_id': _uid(otk), 'on': True}).status_code == 403
    r = otk.post('/api/uzk/absent', json={'worker_id': _uid(other), 'on': True})
    part = next(x for x in r.get_json()['brands'] if x['brand'] == 'Chery')['parts'][3]
    assert r.status_code == 200 and part['today'] is None                          # вручную: парт свободен
