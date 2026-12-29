"""Параметры сварки (режим, ток, давление, времена) закрыты от других отделов только на 3D-кузове (tests/test_weld_map3d.py).

На остальных страницах («Обзор», «Дефекты», «Редактор», «Журнал», «ТО») данные о клещах видят все отделы.
"""
import sqlite3

import pytest

OTHERS = ('ИТО', 'Производство', 'ОТО', 'ОТК')


@pytest.fixture()
def gun(app):
    """Клещи с режимом и точкой."""
    con = sqlite3.connect(app.config['DB_PATH'])
    con.row_factory = sqlite3.Row
    row = dict(con.execute("""SELECT g.UniqueID AS gun_id, g.g_num, s.UniqueID AS spot_id, s.spot_number, s.model_id
                              FROM welding_setup ws JOIN gun g ON g.UniqueID = ws.gun_id JOIN spot s ON s.UniqueID = ws.spot_id
                              WHERE ws.is_active = 1 LIMIT 1""").fetchone())
    row['parameter_id'], row['gun_type'] = con.execute('SELECT UniqueID FROM parameters LIMIT 1').fetchone()[0], 'ТИП-КЛЕЩЕЙ'
    con.execute('UPDATE welding_setup SET parameter_id=? WHERE gun_id=? AND spot_id=?', (row['parameter_id'], row['gun_id'], row['spot_id']))
    con.execute('UPDATE gun SET gun_type=? WHERE UniqueID=?', (row['gun_type'], row['gun_id']))
    con.commit()
    con.close()
    return row


@pytest.mark.parametrize('dept', OTHERS)
def test_pages_are_open_as_before(register_client, client, gun, dept):
    c = register_client(department=dept)
    for url in (f"/api/explorer/gun/{gun['gun_id']}", f"/api/explorer/spot/{gun['spot_id']}", f"/api/guns/by_number/{gun['g_num']}",
                f"/api/parameters/{gun['gun_id']}", f"/api/gun/{gun['gun_id']}/history", '/api/admin/docs',
                '/api/admin/doc/parameters', '/api/admin/doc/maintenance'):
        mine, full = c.get(url), client.get(url)
        assert mine.status_code == full.status_code == 200 and mine.get_json() == full.get_json(), (dept, url)
    assert c.get(f"/api/explorer/gun/{gun['gun_id']}").get_json()['gun']['gun_type'] == gun['gun_type']
    assert c.get('/maintenance').status_code == 200


@pytest.mark.parametrize('dept', OTHERS)
def test_defect_has_gun_and_type(register_client, gun, dept):
    otk = register_client(department='ОТК')
    r = otk.post('/api/defects/register', json={'model_id': gun['model_id'], 'spot_number': gun['spot_number'], 'problem_code': 'CR'})
    did, c = r.get_json()['defect_id'], register_client(department=dept)
    card = c.get(f'/api/defects/{did}').get_json()['defect']
    row = next(d for d in c.get('/api/defects/all').get_json()['open'] if d['UniqueID'] == did)
    assert card['g_num'] and 'gun_type' in card and row['g_num'] and 'gun_model' in row
