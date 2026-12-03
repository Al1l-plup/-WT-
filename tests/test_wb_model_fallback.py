"""Модель строки WB, когда «Модель (код)» пустой: берётся из «Вариант (Models)», затем из вкладки.

Сервер 2026-12-03: у 499 строк A01 «Модель (код)» оказался пустым — строка не находила ни
карточку точки, ни станцию («MB-180 — не найдена в справочнике»), а довязка при старте
закрывала её связки с клещами: дефекты по этим точкам регистрировались без G и станции."""
import sqlite3

from app.audit import drop_audit_triggers
from app.wb_source import ModelResolver, sync_wb
from tests.test_admin_docs import wb_doc
from tests.test_wb_source import _chery_stations, _gun, _wb_row


def _db(app):
    return sqlite3.connect(app.config['DB_PATH'])


def _row(db, spot):
    return db.execute("""SELECT w.spot_id, w.station_id, w.gun_id, k.model_key FROM weld_point w
                         JOIN weld_point_key k ON k.weld_point_id = w.id WHERE w.spot_number=?""",
                      (str(spot),)).fetchone()


def _active_links(db, spot_id):
    return db.execute('SELECT gun_id FROM welding_setup WHERE spot_id=? AND is_active=1', (spot_id,)).fetchall()


def test_model_key_falls_back_to_models_column_then_tab(app):
    m = ModelResolver(_db(app))
    assert m.key('A13T', 'P01', 'manual A01') == 'A13T'                  # «Модель (код)» — главный
    assert m.key(None, 'P01', 'manual A01') == 'P01G'                    # пусто → BA (P01 = P01G)
    assert m.key('', ' a01 ', 'manual A13T') == 'A01'
    assert m.key(None, 'A04', 'manual A13T') == 'A04'                    # BA не распознан — не вкладка
    assert m.key(None, None, 'Weld_Balance_Table_A01 V1.0 julion.xlsm') == 'A01'   # пусто и там → вкладка
    assert m.key('', '', 'manual cs55') == 'CS55'
    assert m.key(None, None, 'чужой файл') is None
    assert m.known('А13Т') == 'A13T'                                     # кириллица — тот же код


def test_empty_model_code_does_not_unlink_row_on_sync(client, app):
    """Как на сервере: «Модель (код)» опустел, G-номер ждёт довязки — синхронизация при
    старте раньше обнуляла карточку точки и станцию и закрывала связку с клещами."""
    (sid, _n, code), = _chery_stations(app, 1)
    gid = _gun(client, 93101)
    _wb_row(client, 93101, 93101, code)
    db = _db(app)
    spot_id = _row(db, 93101)[0]
    assert spot_id and _active_links(db, spot_id) == [(gid,)]
    drop_audit_triggers(db)
    db.execute("UPDATE weld_point SET model_code=NULL, gun_id=NULL WHERE spot_number='93101'")
    db.commit()
    sync_wb(db)
    db.commit()
    assert _row(db, 93101) == (spot_id, sid, gid, 'A13T')
    assert _active_links(db, spot_id) == [(gid,)]


def test_unlinked_rows_relink_on_sync_and_defects_get_gun_and_station(register_client, client, app):
    """Состояние сервера после поломки: G есть, карточки точки и станции нет, дефект без G и
    станции. Синхронизация (старт сайта / кнопка в «Сверке») привязывает строку и дозаполняет дефект."""
    (sid, name, code), = _chery_stations(app, 1)
    gid = _gun(client, 93102)
    _wb_row(client, 93102, 93102, code)
    db = _db(app)
    spot_id = _row(db, 93102)[0]
    drop_audit_triggers(db)
    db.execute("UPDATE weld_point SET model_code='', spot_id=NULL, station_id=NULL WHERE spot_number='93102'")
    db.execute('UPDATE welding_setup SET is_active=0 WHERE spot_id=?', (spot_id,))
    db.commit()
    otk = register_client(department='ОТК', login='wbm_otk@x.kz')
    did = otk.post('/api/defects/register', json={'model_id': 1, 'spot_number': '93102',
                                                  'problem_code': 'CR'}).get_json()['defect_id']
    db = _db(app)
    db.execute('UPDATE defects SET gun_id=NULL, snap_g_num=NULL, snap_station_id=NULL, snap_station_name=NULL '
               'WHERE UniqueID=?', (did,))
    db.commit()
    res = sync_wb(db)
    db.commit()
    assert res['relinked'] >= 1 and not res['errors'], res
    assert _row(db, 93102) == (spot_id, sid, gid, 'A13T') and _active_links(db, spot_id) == [(gid,)]
    assert db.execute('SELECT gun_id, snap_g_num, snap_station_id, snap_station_name FROM defects WHERE UniqueID=?',
                      (did,)).fetchone() == (gid, 93102, sid, name)
    assert sync_wb(db)['relinked'] == 0                                  # второй раз — нечего довязывать


def test_clearing_model_code_in_editor_keeps_row_linked(client, app):
    (sid, _n, code), = _chery_stations(app, 1)
    gid = _gun(client, 93103)
    _wb_row(client, 93103, 93103, code)
    db = _db(app)
    wp = db.execute("SELECT id FROM weld_point WHERE spot_number='93103'").fetchone()[0]
    spot_id = _row(db, 93103)[0]
    r = client.post(f'/api/admin/doc/{wb_doc(client, "A13T")}/batch', json={'changes': [
        {'op': 'update', 'field': 'model_code', 'value': '', 'row_pks': {'weld_point': wp}}]})
    assert r.get_json()['status'] == 'success', r.get_json()
    db = _db(app)
    assert _row(db, 93103) == (spot_id, sid, gid, 'A13T') and _active_links(db, spot_id) == [(gid,)]
    row = next(x for x in client.get(f'/api/admin/doc/{wb_doc(client, "A13T")}?limit=100000').get_json()['rows']
               if x['spot_number'] == '93103')
    assert row['k_model'] == 'A13T' and row['model_code'] in ('', None)  # сырое не трогаем, ключ — от вкладки
