"""3D-кузов с точками контактной сварки (/defects/3d, /explorer/3d): данные с сервера (не из git), место дефекта, станция и листы из WB."""
import gzip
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


def _wb(client, app, spot, station='CH-RF2-20', g=11, kind='PSW', **more):
    """Строка Weld Balance через Редактор, как её вставляет ИТО; g=None — «Клещи (G)» пустая."""
    from tests.test_admin_docs import wb_doc
    r = client.post(f"/api/admin/doc/{wb_doc(client, 'A13T')}/batch", json={'changes': [{'op': 'insert', 'values': {
        'spot_number': str(spot), 'model_code': 'A13T', 'wb_station': station, 'gun_mntc': f'G.{g}' if g else '', 'welding_type': kind, **more}}]})
    assert r.get_json()['status'] == 'success', r.get_json()


@pytest.mark.parametrize('dept, sees', [('ОТК', False), ('Производство', False), ('ИТО', False), ('ОТО', False), ('WeldTeam', True)])
def test_gun_is_for_everybody_and_parameters_only_for_weldteam(register_client, client, app, dept, sees):
    _model(app, [('93310', 'EC1-10')])
    _wb(client, app, 93310, gun_type='ТИП-КЛЕЩЕЙ')
    _sql(app, """INSERT INTO welding_setup (gun_id, spot_id, parameter_id, start_date, is_active)
                 SELECT w.gun_id, w.spot_id, (SELECT MIN(UniqueID) FROM parameters), '2026-01-01', 1 FROM weld_point w WHERE w.spot_number='93310'
                 AND NOT EXISTS (SELECT 1 FROM welding_setup x WHERE x.spot_id = w.spot_id)""")
    _sql(app, """UPDATE welding_setup SET parameter_id=(SELECT MIN(UniqueID) FROM parameters)
                 WHERE spot_id=(SELECT spot_id FROM weld_point WHERE spot_number='93310')""")
    c = register_client(department=dept)
    card = c.get('/defects/3d/point.json?m=A13T&p=0').get_json()
    assert [(g['g'], g['type']) for g in card['wb']['guns']] == [(11, 'ТИП-КЛЕЩЕЙ')]
    assert ('weld' in card) is sees
    if sees:
        assert card['weld'] and 'heat_1' in card['weld'][0]
    gun = c.get('/defects/3d/gun.json?m=A13T&g=11').get_json()
    assert gun['pts'] == [0] and gun['type'] == 'ТИП-КЛЕЩЕЙ'
    for url in ('/defects/3d/wb.json?m=A13T', '/defects/3d/gun.json?m=A13T&g=11') + (() if sees else ('/defects/3d/point.json?m=A13T&p=0',)):
        assert not {'heat_1', 'pressure', 'mode', 'weld_1'} & set(c.get(url).get_data(as_text=True).replace('"', ' ').split()), (dept, url)
    assert c.get('/explorer/3d').status_code == 200 and 'href="/explorer/3d"' in c.get('/explorer').get_data(as_text=True)


def test_points_without_station_or_gun_are_marked(client, app):
    """Красные на карте — только точки без станции или пистолета в WB; остальные строки «Сверки» точку не красят."""
    _model(app, [('93320', 'EC1-10'), ('93321', 'EC1-10'), ('93322', 'EC1-10'), ('93323', 'EC1-10'), ('93324', 'EC1-10'),
                 ('93325', 'EC1-10'), ('999991', 'EC1-10')])
    _wb(client, app, 93320)
    _wb(client, app, 93321, station='')
    _wb(client, app, 93322, g=None)
    _wb(client, app, 93323, station='', g=None)
    _wb(client, app, 93324, g=None, kind='SSW')                      # не контактные клещи G: «Сверка» пистолета не требует
    _wb(client, app, 93325, station='NOPE-999', g=987654)            # станции нет в справочнике, G нет в Перечне — но в WB они есть
    got = client.get('/defects/3d/wb.json?m=A13T').get_json()['points']
    assert [p and p['gap'] for p in got] == ['', 'station', 'gun', 'both', '', '', None]
    assert got[5]['guns'] == [{'g': 987654, 'type': '', 'known': False}] and got[5]['station'] == 'NOPE-999'
    kinds = {(i['kind'], i['spot_number']) for i in client.get('/api/wb-issues').get_json()['issues']}
    assert {('wb_no_station', '93321'), ('wb_spot_no_gun', '93322')} <= kinds and ('wb_spot_no_gun', '93324') not in kinds


def test_points_data_is_compressed_for_phones(client, app):
    _model(app, [('999991', 'EC1-10')])
    r = client.get('/defects/3d/wb.json?m=A13T', headers={'Accept-Encoding': 'gzip'})
    assert r.headers['Content-Encoding'] == 'gzip' and json.loads(gzip.decompress(r.data)) == {'points': [None]}
    assert client.get('/defects/3d/wb.json?m=CS55').status_code == 404


def test_accepted_in_reconciliation_is_not_marked(client, app):
    _model(app, [('93330', 'EC1-10')])
    _wb(client, app, 93330, g=None)
    client.get('/api/wb-issues')
    gap = lambda: client.get('/defects/3d/point.json?m=A13T&p=0').get_json()['wb']['gap']      # noqa: E731
    assert gap() == 'gun'
    _sql(app, "UPDATE wb_issue SET status='accepted' WHERE kind='wb_spot_no_gun' AND spot_number='93330'")
    assert gap() == ''


def test_station_and_gun_follow_weld_balance_and_the_place_stays(client, app):
    _model(app, [('93340', 'EC1-10')])
    _wb(client, app, 93340, station='CH-RF2-20', g=11)
    p = client.get('/defects/3d/wb.json?m=A13T').get_json()['points'][0]
    assert p['station'] == 'RF2-20' and p['guns'][0]['g'] == 11
    _wb_edit(client, app, 93340, wb_station='CH-RF2-30', gun_mntc='G.12', important='B')
    p = client.get('/defects/3d/wb.json?m=A13T').get_json()['points'][0]
    assert p['station'] == 'RF2-30' and p['guns'][0]['g'] == 12 and p['b'] is True
    assert client.get('/defects/3d/data/A13T/points.json').get_json(force=True)['points'][0]['station'] == 'EC1-10'      # файл карты не меняется


def _wb_edit(client, app, spot, **values):
    from tests.test_admin_docs import wb_doc
    pk = sqlite3.connect(app.config['DB_PATH']).execute('SELECT id FROM weld_point WHERE spot_number=?', (str(spot),)).fetchone()[0]
    r = client.post(f"/api/admin/doc/{wb_doc(client, 'A13T')}/batch", json={'changes': [
        {'op': 'update', 'field': f, 'value': v, 'row_pks': {'weld_point': pk}} for f, v in values.items()]})
    assert r.get_json()['status'] == 'success', r.get_json()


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


def test_gun_points_and_frequent_defects(register_client, client, app):
    mid, nums = _a13t(app)
    _model(app, [(nums[0], 'EC1-10'), ('93350', 'EC1-10'), ('999991', 'EC1-10')])
    _wb(client, app, nums[0], g=777)
    _wb(client, app, 93350, g=777)
    c = register_client(department='ОТК')
    _register(c, mid, nums[0])
    freq = c.get('/defects/3d/freq.json?m=A13T&days=30').get_json()
    assert freq == {'pts': {'0': 1}, 'total': 1, 'off': 0}
    gun = c.get('/defects/3d/gun.json?m=A13T&g=777').get_json()
    assert gun['pts'] == [0, 1] and gun['bad'] == [0]
    assert c.get('/defects/3d/gun.json?m=A13T&g=999999').status_code == 404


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
