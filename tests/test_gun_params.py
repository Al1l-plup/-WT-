"""Параметры клещей (тип, режим, ток, усилие, времена, замеры ТО) видит только WeldTeam.

Остальным отделам сервер присылает только номер клещей, УЗК — и его нет (app/gun_view.py).
"""
import sqlite3

import pytest

from tests.test_admin_docs import wb_doc

OTHERS = ('ИТО', 'Производство', 'ОТО', 'ОТК')
KEYS = {'gun_type', 'gun_model', 'transformer', 'trans_name', 'mode', 'pressure', 'squeeze_time', 'up_slope_time', 'weld_1',
        'heat_1', 'cool_1', 'weld_2', 'heat_2', 'hold', 'turn_R', 'avg_weld', 'avg_pres_N', 'first_weld', 'first_pressure'}


@pytest.fixture()
def gun(app):
    """Клещи с режимом и точкой: {gun_id, g_num, gun_type, spot_id, spot_number, model_id, station_id, parameter_id}."""
    con = sqlite3.connect(app.config['DB_PATH'])
    con.row_factory = sqlite3.Row
    row = dict(con.execute("""SELECT g.UniqueID AS gun_id, g.g_num, s.UniqueID AS spot_id, s.spot_number, s.model_id, m.model_code
                              FROM welding_setup ws JOIN gun g ON g.UniqueID = ws.gun_id JOIN spot s ON s.UniqueID = ws.spot_id
                              JOIN model m ON m.UniqueID = s.model_id
                              WHERE ws.is_active = 1 AND m.model_code = 'A13T' LIMIT 1""").fetchone())
    row['station_id'] = con.execute('SELECT st.UniqueID FROM station st JOIN model m ON m.brand_id = st.brand_id WHERE m.UniqueID = ? LIMIT 1',
                                    (row['model_id'],)).fetchone()[0]
    row['parameter_id'], row['gun_type'] = con.execute('SELECT UniqueID FROM parameters LIMIT 1').fetchone()[0], 'ТИП-КЛЕЩЕЙ'
    con.execute('UPDATE welding_setup SET parameter_id=? WHERE gun_id=? AND spot_id=?', (row['parameter_id'], row['gun_id'], row['spot_id']))
    con.execute('UPDATE gun SET gun_type=? WHERE UniqueID=?', (row['gun_type'], row['gun_id']))
    con.execute("""INSERT INTO weld_point (source_file, model_code, spot_number, gun_mntc, gun_id, spot_id, station_id)
                   VALUES ('тест A13T', ?, ?, ?, ?, ?, ?)""", (row['model_code'], row['spot_number'], f"G.{row['g_num']}",
                                                               row['gun_id'], row['spot_id'], row['station_id']))
    con.commit()
    con.close()
    return row


def _keys(x):
    if isinstance(x, dict):
        return set(x) | {k for v in x.values() for k in _keys(v)}
    return {k for v in x for k in _keys(v)} if isinstance(x, list) else set()


def _urls(g):
    return (f"/api/explorer/gun/{g['gun_id']}", f"/api/explorer/station/{g['station_id']}", f"/api/explorer/spot/{g['spot_id']}",
            f"/api/guns/{g['station_id']}", f"/api/guns/by_number/{g['g_num']}",
            f"/api/spots/search?spot_number={g['spot_number']}&model_id={g['model_id']}")


@pytest.mark.parametrize('dept', OTHERS)
def test_no_parameters_for_other_departments(register_client, gun, dept):
    c = register_client(department=dept)
    for url in _urls(gun):
        r = c.get(url)
        assert not _keys(r.get_json()) & KEYS, (dept, url)
        assert gun['gun_type'] not in r.get_data(as_text=True), (dept, url)
    for url in (f"/api/parameters/{gun['gun_id']}", f"/api/gun/{gun['gun_id']}/history", '/maintenance',
                '/api/maintenance/analytics', '/api/maintenance/schedule', '/api/maintenance/daily', '/explorer/3d'):
        assert c.get(url).status_code == 403, (dept, url)
    assert c.post('/api/parameters/update', json={'gun_id': gun['gun_id'], 'parameter_id': gun['parameter_id']}).status_code == 403


@pytest.mark.parametrize('dept', ('ИТО', 'Производство', 'ОТО'))
def test_number_of_the_gun_stays(register_client, gun, dept):
    c = register_client(department=dept)
    station = c.get(f"/api/explorer/station/{gun['station_id']}").get_json()
    nums = [g['g_num'] for g in station['guns']]
    assert gun['g_num'] in nums and len(nums) == len(set(nums))
    assert c.get(f"/api/explorer/spot/{gun['spot_id']}").get_json()['active_link']['g_num'] == gun['g_num']
    assert c.get(f"/api/explorer/gun/{gun['gun_id']}").get_json()['gun']['g_num'] == gun['g_num']
    page = c.get('/explorer').get_data(as_text=True)
    assert 'const GUNS = true' in page and 'const PARAMS = false' in page


def test_weldteam_sees_everything(client, gun):
    seen = set().union(*(_keys(client.get(u).get_json()) for u in _urls(gun)))
    assert {'gun_type', 'mode', 'pressure', 'heat_1', 'turn_R', 'transformer'} <= seen
    assert client.get(f"/api/parameters/{gun['gun_id']}").get_json()['parameters']
    assert client.get('/maintenance').status_code == 200
    assert 'const PARAMS = true' in client.get('/explorer').get_data(as_text=True)


@pytest.mark.parametrize('dept', OTHERS)
def test_editor_and_journal_hide_parameters(register_client, client, gun, dept):
    client.put(f"/api/admin/table/gun/{gun['gun_id']}", json={'values': {'gun_type': 'СЕКРЕТНЫЙ-ТИП'}})
    client.put(f"/api/admin/table/parameters/{gun['parameter_id']}", json={'values': {'heat_1': 7654}})
    c = register_client(department=dept)
    docs = {d['id'] for d in c.get('/api/admin/docs').get_json()}
    assert not docs & {'parameters', 'maintenance'}
    tables = {t['name'] for t in c.get('/api/admin/tables').get_json()}
    assert not tables & {'parameters', 'maintenance', 'welding_setup', 'maintenance_schedule', 'maintenance_daily_task'}
    for url in ('/api/admin/doc/parameters', '/api/admin/doc/maintenance', '/api/admin/table/parameters', '/api/admin/table/maintenance'):
        assert c.get(url).status_code == 404, url
    journal = c.get('/api/admin/history?limit=1000').get_data(as_text=True)
    assert 'СЕКРЕТНЫЙ-ТИП' not in journal and '7654' not in journal
    assert 'maintenance' not in str(c.get('/api/admin/data-map').get_json()['tabs'])


def test_ito_edits_weld_balance_but_gun_type_is_empty(register_client, client, app, gun):
    """Колонка «Тип клещей» остаётся на месте пустой: лист Excel вставляют по порядку колонок."""
    doc = wb_doc(client, 'A13T')
    con = sqlite3.connect(app.config['DB_PATH'])
    con.execute("UPDATE weld_point SET gun_type='ТИП-WB'")
    con.commit()
    ito = register_client(department='ИТО')
    full, cut = (c.get(f'/api/admin/doc/{doc}?limit=5').get_json() for c in (client, ito))
    assert [c['field'] for c in full['columns']] == [c['field'] for c in cut['columns']]
    assert {r['gun_type'] for r in full['rows']} == {'ТИП-WB'} and {r['gun_type'] for r in cut['rows']} == {''}
    assert ito.get(f'/api/admin/doc/{doc}?q=ТИП-WB').get_json()['total'] == 0           # и поиском не найти
    pk = cut['rows'][0]['__pk_weld_point']
    r = ito.post(f'/api/admin/doc/{doc}/batch', json={'changes': [
        {'op': 'update', 'field': 'coating', 'value': 'ПРОБА', 'row_pks': {'weld_point': pk}}]})
    assert r.status_code == 200
    assert tuple(con.execute('SELECT coating, gun_type FROM weld_point WHERE id=?', (pk,)).fetchone()) == ('ПРОБА', 'ТИП-WB')
    con.close()


def test_register_hides_type_of_guns_only(register_client, client):
    client.post('/api/admin/doc/equipment/batch', json={'changes': [
        {'op': 'insert', 'values': {'item_code': 'G.94555', 'name': 'Клещи', 'item_type': 'ТИП-А'}},
        {'op': 'insert', 'values': {'item_code': 'X-94555', 'name': 'Насос', 'item_type': 'ТИП-Б'}}]})
    rows = register_client(department='ИТО').get('/api/admin/doc/equipment?limit=100000&q=94555').get_json()['rows']
    assert {r['item_code']: r['item_type'] for r in rows} == {'G.94555': '', 'X-94555': 'ТИП-Б'}


def test_defects_have_number_without_type(register_client, client, app, gun):
    otk = register_client(department='ОТК')
    r = otk.post('/api/defects/register', json={'model_id': gun['model_id'], 'spot_number': gun['spot_number'], 'problem_code': 'CR'})
    did = r.get_json()['defect_id']
    for dept, number in (('ИТО', True), ('Производство', True), ('ОТО', True), ('ОТК', False)):
        c = register_client(department=dept)
        card = c.get(f'/api/defects/{did}').get_json()['defect']
        row = next(d for d in c.get('/api/defects/all').get_json()['open'] if d['UniqueID'] == did)
        assert 'gun_type' not in card and 'gun_model' not in row
        assert ('g_num' in card) is ('g_num' in row) is number, dept
    assert 'gun_type' in client.get(f'/api/defects/{did}').get_json()['defect']
