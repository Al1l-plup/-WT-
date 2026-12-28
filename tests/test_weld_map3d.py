"""3D-кузов с точками контактной сварки (/defects/3d, /explorer/3d): данные с сервера (не из git), место дефекта, станция и листы из WB."""
import json
import os
import sqlite3

import pytest

from app.blueprints import weld_map3d as wm


def _model(app, points, code='A13T'):
    d = os.path.join(os.path.dirname(app.config['DB_PATH']), 'weldmap3d', code)
    os.makedirs(d, exist_ok=True)
    pts = [{'no': n, 'station': st, 'pos': [i, 0, 0], 'unit': 'FF', 'b': 0, 'approx': 0, 'parts': [1]}
           for i, (n, st) in enumerate(points)]
    with open(os.path.join(d, 'points.json'), 'w', encoding='utf-8') as f:
        json.dump({'model': code, 'title': 'Chery A13T', 'points': pts}, f)
    with open(os.path.join(d, 'geo.json'), 'w') as f:
        f.write('[]')
    with open(os.path.join(d, 'geo.bin'), 'wb') as f:
        f.write(b'\x00' * 8)
    return d


def _a13t(app):
    """(model_id, [№ точек]) модели A13T из тестовой базы."""
    db = sqlite3.connect(app.config['DB_PATH'])
    try:
        mid = db.execute("SELECT UniqueID FROM model WHERE model_code='A13T'").fetchone()[0]
        nums = [str(r[0]) for r in db.execute('SELECT spot_number FROM spot WHERE model_id=? ORDER BY UniqueID LIMIT 3', (mid,))]
        return mid, nums
    finally:
        db.close()


def _register(c, model_id, spot):
    r = c.post('/api/defects/register', json={'model_id': model_id, 'spot_number': spot, 'problem_code': 'CR'})
    j = r.get_json()
    assert r.status_code == 200 and j['status'] == 'success', j
    return j['defect_id']


def _sql(app, sql, args=()):
    db = sqlite3.connect(app.config['DB_PATH'])
    try:
        db.execute(sql, args)
        db.commit()
    finally:
        db.close()


def test_anonymous_gets_nothing(anon_client):
    for url in ('/defects/3d', '/explorer/3d', '/defects/3d/defects.json', '/defects/3d/js/weldmap3d.js'):
        assert anon_client.get(url).status_code in (302, 401), url


def test_button_is_shown_only_when_the_body_is_on_the_server(client, app):
    assert '3D-кузов' not in client.get('/explorer').get_data(as_text=True)
    assert 'не установлены' in client.get('/explorer/3d').get_data(as_text=True)
    _model(app, [('10', 'EC1-10')])
    assert 'href="/explorer/3d"' in client.get('/explorer').get_data(as_text=True)
    page = client.get('/explorer/3d').get_data(as_text=True)
    assert 'id="c"' in page and '← Обзор' in page


def test_registered_defect_is_on_the_map_and_closed_one_leaves_it(register_client, app):
    mid, nums = _a13t(app)
    _model(app, [('999991', 'EC1-10'), (nums[0], 'EC1-10')])
    c = register_client(department='ОТК')
    did = _register(c, mid, nums[0])
    got = c.get('/defects/3d/defects.json').get_json()['defects']
    assert [(d['id'], d['spot'], d['model'], d['pts']) for d in got] == [(did, nums[0], 'A13T', [1])]
    _sql(app, "UPDATE defects SET status='unresolved' WHERE UniqueID=?", (did,))      # «не выявлен» — ещё не закрыт
    assert len(c.get('/defects/3d/defects.json').get_json()['defects']) == 1
    _sql(app, "UPDATE defects SET status='closed' WHERE UniqueID=?", (did,))
    assert c.get('/defects/3d/defects.json').get_json()['defects'] == []


def test_one_defect_for_its_card_even_when_closed(register_client, app):
    mid, nums = _a13t(app)
    _model(app, [(nums[0], 'EC1-10'), (nums[1], 'EC1-10')])
    c = register_client(department='ОТК')
    did = _register(c, mid, nums[1])
    _sql(app, "UPDATE defects SET status='closed' WHERE UniqueID=?", (did,))
    got = c.get(f'/defects/3d/defects.json?d={did}').get_json()['defects']
    assert [(d['id'], d['pts']) for d in got] == [(did, [1])]
    assert c.get('/defects/3d/defects.json?d=999999').status_code == 404
    assert f'defect:{did}' in c.get(f'/defects/3d?d={did}').get_data(as_text=True)


def test_recording_knows_models_with_body_and_kinds(register_client, app):
    mid, _ = _a13t(app)
    c = register_client(department='ОТК')
    assert c.get('/defects/3d/info.json').get_json()['models'] == {}
    _model(app, [('10', 'EC1-10')])
    assert c.get('/defects/3d/info.json').get_json()['models'][str(mid)] == 'A13T'
    assert 'CR' in [k['code'] for k in c.get('/defects/3d/kinds.json').get_json()['kinds']]
    page = c.get('/defects/3d?ctx=record').get_data(as_text=True)
    assert 'ctx:"record"' in page and '← Дефекты' in page


@pytest.mark.parametrize('dept, sees', [('ОТК', False), ('Производство', False), ('ИТО', False), ('ОТО', False), ('WeldTeam', True)])
def test_guns_and_mode_are_only_for_weldteam(register_client, app, dept, sees):
    _, nums = _a13t(app)
    _model(app, [(nums[0], 'EC1-10')])
    c = register_client(department=dept)
    assert ('weld' in c.get('/defects/3d/point.json?m=A13T&p=0').get_json()) is sees
    assert (c.get('/explorer/3d').status_code == 200) is sees
    assert (c.get('/defects/3d/gun.json?m=A13T&g=999999').status_code == 404) is sees
    assert ('href="/explorer/3d"' in c.get('/explorer').get_data(as_text=True)) is sees
    assert c.get('/defects/3d').status_code == 200


def test_defect_without_place_is_not_lost(register_client, app):
    """Точки нет на 3D или у модели нет 3D — дефект всё равно в ответе, с пустым местом."""
    mid, nums = _a13t(app)
    _model(app, [('999991', 'EC1-10')])
    c = register_client(department='ОТК')
    _register(c, mid, nums[0])
    other = sqlite3.connect(app.config['DB_PATH']).execute("SELECT UniqueID FROM model WHERE model_code='CS55'").fetchone()[0]
    _register(c, other, '777')
    got = {d['model']: d['pts'] for d in c.get('/defects/3d/defects.json').get_json()['defects']}
    assert got == {'A13T': [], None: []}


@pytest.mark.parametrize('station, expected', [('RF2-20', [0]), ('CH-RF2-30', [1]), (None, [0, 1]), ('MB-10', [0, 1])])
def test_same_number_on_two_stations(app, station, expected):
    _model(app, [('721', 'RF2-20'), ('721', 'RF2-30')])
    with app.app_context():
        assert wm.find_points(wm.models()['A13T'], '0721', station) == expected


def test_only_map_files_are_served(client, app):
    d = _model(app, [('10', 'EC1-10')])
    with open(os.path.join(d, 'secret.txt'), 'w') as f:
        f.write('x')
    assert client.get('/defects/3d/data/A13T/points.json').status_code == 200
    for bad in ('A13T/secret.txt', '../welding_shop.db', 'A13T/..%2f..%2ftest.db', 'CS55/points.json'):
        assert client.get('/defects/3d/data/' + bad).status_code == 404, bad


def test_unreadable_model_does_not_break_the_page(client, app):
    d = _model(app, [('10', 'EC1-10')])
    with open(os.path.join(d, 'points.json'), 'w') as f:
        f.write('{')
    assert client.get('/defects/3d').status_code == 200


def test_gun_points_and_frequent_defects(register_client, app):
    mid, nums = _a13t(app)
    _model(app, [(nums[0], 'EC1-10'), ('999991', 'EC1-10')])
    c = register_client(department='ОТК')
    _register(c, mid, nums[0])
    freq = c.get('/defects/3d/freq.json?m=A13T&days=30').get_json()
    assert freq == {'pts': {'0': 1}, 'total': 1, 'off': 0}
    wt = register_client(department='WeldTeam')
    for w in wt.get('/defects/3d/point.json?m=A13T&p=0').get_json()['weld']:
        gun = wt.get(f"/defects/3d/gun.json?m=A13T&g={w['gun']}").get_json()
        assert gun['pts'] == gun['bad'] == [0]
    assert wt.get('/defects/3d/gun.json?m=A13T&g=999999').status_code == 404


def test_point_card_takes_station_and_sheets_from_weld_balance(client, app):
    """В points.json — место точки; станцию и толщину карточка берёт из базы, пока точки там нет — wb пустой."""
    from tests.test_wb_source import _wb_row
    _model(app, [('93301', 'FF2-10')])
    url = '/defects/3d/point.json?m=A13T&p=0'
    assert client.get(url).get_json()['wb'] is None
    _wb_row(client, 11, 93301, 'CH-RF2-30')
    for layer, mm in ((1, '0.7'), (2, '1.2')):
        _sql(app, "INSERT INTO weld_point_part (weld_point_id, layer_no, thickness) SELECT id, ?, ? FROM weld_point WHERE spot_number='93301'", (layer, mm))
    wb = client.get(url).get_json()['wb']
    assert wb['t'] == [0.7, 1.2] and wb['station'].endswith('RF2-30')
    _wb_row(client, 11, 93301, 'CH-FF2-20')                               # номер на двух станциях — не угадываем
    assert client.get(url).get_json()['wb']['station'] is None


def test_stud_with_the_same_number_is_not_the_point(client, app):
    from tests.test_wb_source import _wb_row
    _model(app, [('93302', 'FF2-10')])
    _wb_row(client, 11, 93302, 'CH-RF2-40')
    _sql(app, "UPDATE weld_point SET welding_type='SW' WHERE spot_number='93302'")
    assert client.get('/defects/3d/point.json?m=A13T&p=0').get_json()['wb'] is None
