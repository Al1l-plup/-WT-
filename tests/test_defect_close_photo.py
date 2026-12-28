"""«Закрыть» — с фото точки после контрмеры.

Решение Алибека 2026-12-15: фото просим, когда отдел сохраняет свой этап. Устранили и закрывают —
фото точки, на которой был дефект, после контрмеры (обычное фото дефекта на этапе отдела).
Не устранили и передают дальше — шильдик (tests/test_defect_nameplate.py). Фото с прошлого
захода отдела и фото УЗК не засчитываются; УЗК и админ — без фото.
"""
import io
import sqlite3

import pytest

from app import defect_flow as df
from tests.conftest import SPOT_JPEG, act, claim, spot_photo

# Действия этапа здесь — по-старому, текстом (флаг require_cause_checklist = 0): модуль проверяет
# маршрут, права, фото и учёт; чек-лист причин 4M — tests/test_defect_checklist.py.
pytestmark = pytest.mark.usefixtures('no_checklist')


def _reg(otk, g_num, photo=False):
    if photo:
        return otk.post('/api/defects/register_manual', data={'g_num': str(g_num), 'problem_code': 'CR',
                                                              'photo': (io.BytesIO(SPOT_JPEG), 'reg.jpg')},
                        content_type='multipart/form-data').get_json()['defect_id']
    return otk.post('/api/defects/register_manual', json={'g_num': g_num, 'problem_code': 'CR'}).get_json()['defect_id']


def _close(c, did):
    return c.post(f'/api/defects/{did}/act', json={'action': 'close', 'countermeasure': 'заменили колпачок',
                                                   'vin': 'XW8Z0001'})


def _status(app, did):
    con = sqlite3.connect(app.config['DB_PATH'])
    try:
        return con.execute('SELECT status, current_stage_dept FROM defects WHERE UniqueID=?', (did,)).fetchone()
    finally:
        con.close()


def test_close_without_spot_photo_is_refused(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='cp_prod@x.kz')
    did = _reg(otk, 72001, photo=True)                     # фото выявления УЗК — не фото после контрмеры
    claim(prod, did)
    det = prod.get(f'/api/defects/{did}').get_json()
    assert det['close_photo_required'] is True and det['stage_has_photo'] is False
    r = _close(prod, did)
    assert r.status_code == 400 and r.get_json()['message'] == df.CLOSE_PHOTO_MISSING
    assert spot_photo(otk, did).status_code == 200         # УЗК досылает снимок — к выявлению, не к этапу
    assert _close(prod, did).status_code == 400
    assert _status(app, did) == ('in_review', 'Производство')


def test_close_with_spot_photo_on_own_stage(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='cp_ok@x.kz')
    did = _reg(otk, 72002)
    claim(prod, did)
    assert spot_photo(prod, did).get_json()['status'] == 'success'
    assert prod.get(f'/api/defects/{did}').get_json()['stage_has_photo'] is True
    r = _close(prod, did)
    assert r.status_code == 200 and _status(app, did) == ('pending_otk', 'ОТК')
    ph = otk.get(f'/api/defects/{did}').get_json()['photos']
    assert len(ph) == 1 and ph[0]['stage_dept'] == 'Производство'      # фото точки — на этапе закрывшего


def test_photo_from_previous_visit_does_not_count(register_client, app):
    """Дефект вернули тому же отделу — новый этап, новое фото после новой контрмеры."""
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='cp_back@x.kz')
    wt = register_client(department='WeldTeam', login='cp_back_wt@x.kz')
    did = _reg(otk, 72003)
    claim(prod, did)
    spot_photo(prod, did)
    assert act(prod, did, 'pass', note='не наше').get_json()['status'] == 'success'
    claim(wt, did)
    assert act(wt, did, 'bounce', to_dept='Производство', reason='причина у оператора').get_json()['status'] == 'success'
    claim(prod, did)
    assert prod.get(f'/api/defects/{did}').get_json()['stage_has_photo'] is False
    assert _close(prod, did).get_json()['message'] == df.CLOSE_PHOTO_MISSING
    assert act(prod, did, 'close', countermeasure='обучили оператора', vin='XW8Z0001').status_code == 200


def test_admin_and_otk_without_photo(register_client, app):
    otk = register_client(department='ОТК')
    boss = register_client(department='Производство', login='cp_admin@x.kz')
    con = sqlite3.connect(app.config['DB_PATH'])
    con.execute("UPDATE worker SET role='admin' WHERE login='cp_admin@x.kz'")
    con.commit()
    con.close()
    did = _reg(otk, 72004)
    assert boss.get(f'/api/defects/{did}').get_json()['close_photo_required'] is False
    assert _close(boss, did).status_code == 200                           # админ — аварийный клапан
    assert otk.get(f'/api/defects/{did}').get_json()['close_photo_required'] is False
    # УЗК закрытие не делает — согласует без фото
    assert otk.post(f'/api/defects/{did}/act', json={'action': 'claim'}).status_code == 200
    assert otk.post(f'/api/defects/{did}/act', json={'action': 'otk_approve'}).get_json()['status'] == 'success'
    assert _status(app, did)[0] == 'closed'


def test_flag_off_allows_close_without_photo(register_client, app):
    """Флаг в «Редакторе» → «Параметры дефектов»: require_close_photo = 0 (строку даёт миграция 0038)."""
    con = sqlite3.connect(app.config['DB_PATH'])
    assert con.execute("SELECT value FROM defect_config WHERE key='require_close_photo'").fetchone()[0] == '1'
    con.execute("UPDATE defect_config SET value='0' WHERE key='require_close_photo'")
    con.commit()
    con.close()
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='cp_off@x.kz')
    did = _reg(otk, 72006)
    claim(prod, did)
    assert prod.get(f'/api/defects/{did}').get_json()['close_photo_required'] is False
    assert _close(prod, did).status_code == 200
