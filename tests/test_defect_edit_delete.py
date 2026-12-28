"""Правка/удаление записей и фото с правами по этапу (п.2 бэклога) + привязка фото к этапу.

Правки записей этапа: СВОЙ отдел, пока дефект на МОЁМ этапе; после передачи — заморожено.
Удаление фото: владение по ЗАГРУЗИВШЕМУ (dp.uploaded_by), пока его шаг не пройден; после
передачи — заморожено; чужое фото удалять нельзя. Админ (реальный) — всё и везде.
"""
import io

import pytest

from tests.conftest import act, claim

# Действия этапа здесь — по-старому, текстом (флаг require_cause_checklist = 0): модуль проверяет
# маршрут, права, фото и учёт; чек-лист причин 4M — tests/test_defect_checklist.py.
pytestmark = pytest.mark.usefixtures('no_checklist')


def _png():
    return (io.BytesIO(b'\x89PNG\r\n\x1a\nx'), 'p.png')


def _reg(otk, g, code='CR'):
    return otk.post('/api/defects/register_manual', json={'g_num': g, 'problem_code': code}).get_json()


def _upload(c, did):
    return c.post(f'/api/defects/{did}/photo', data={'photo': _png()}, content_type='multipart/form-data')


def test_photo_tagged_with_uploaders_stage(register_client):
    """Фото помечается этапом ЗАГРУЗИВШЕГО: Производство на своём этапе → этап Производства.
    (Фото регистрации — у выявления УЗК: tests/test_defect_photo_owner_stage.py.)"""
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='pt_prod@x.kz')
    did = _reg(otk, 90001)['defect_id']
    _upload(prod, did)
    det = otk.get(f'/api/defects/{did}').get_json()
    ph = det['photos'][0]
    assert ph['stage_dept'] == 'Производство'
    assert ph['stage_id'] == [s for s in det['stages'] if not s['left_at']][0]['stage_id']


def test_photo_delete_own_on_stage(register_client):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='pd_prod@x.kz')
    ito = register_client(department='ИТО', login='pd_ito@x.kz')
    did = _reg(otk, 90010)['defect_id']            # на Производстве
    _upload(prod, did)                             # фото Производства на своём этапе
    pid = otk.get(f'/api/defects/{did}').get_json()['photos'][0]['UniqueID']
    assert ito.delete(f'/api/defects/{did}/photo/{pid}').status_code == 403   # чужой отдел — нельзя
    assert prod.delete(f'/api/defects/{did}/photo/{pid}').get_json()['status'] == 'success'  # своё на своём этапе
    assert len(otk.get(f'/api/defects/{did}').get_json()['photos']) == 0


def test_photo_frozen_after_handoff_only_admin(register_client):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='fz_prod@x.kz')
    wt = register_client(department='WeldTeam', login='fz_wt@x.kz')
    admin = register_client(department='WeldTeam', login='al.galimov@astana-motors.kz')
    did = _reg(otk, 90020)['defect_id']
    _upload(prod, did)
    pid = otk.get(f'/api/defects/{did}').get_json()['photos'][0]['UniqueID']
    claim(prod, did)                # взять в работу (строгий режим)
    act(prod, did, 'pass', note='ок')   # → WeldTeam; фото Производства заморожено
    assert prod.delete(f'/api/defects/{did}/photo/{pid}').status_code == 403       # после передачи — нельзя
    assert wt.delete(f'/api/defects/{did}/photo/{pid}').status_code == 403         # WeldTeam как ОТДЕЛ — тоже нельзя (не своё фото)
    assert admin.delete(f'/api/defects/{did}/photo/{pid}').get_json()['status'] == 'success'  # только реальный админ


def test_photo_delete_owned_by_uploader_not_receiver(register_client):
    """#7: фото, снятое ОТК при регистрации, — у выявления УЗК (не на этапе получателя);
    удалять его может АВТОР (ОТК), а не получатель."""
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='u7_prod@x.kz')
    data = {'g_num': '90050', 'problem_code': 'CR', 'photo': _png()}
    did = otk.post('/api/defects/register_manual', data=data,
                   content_type='multipart/form-data').get_json()['defect_id']
    ph = otk.get(f'/api/defects/{did}').get_json()['photos'][0]
    assert ph['stage_dept'] == 'ОТК' and ph['occurrence_id']                        # шаг УЗК, не получателя
    pid = ph['UniqueID']
    assert prod.delete(f'/api/defects/{did}/photo/{pid}').status_code == 403          # получатель не автор — нельзя
    assert otk.delete(f'/api/defects/{did}/photo/{pid}').get_json()['status'] == 'success'  # автор удаляет своё
    assert len(otk.get(f'/api/defects/{did}').get_json()['photos']) == 0


def test_detail_can_delete_flag_matches_server_rule(register_client):
    """Флаг can_delete в карточке считает сервер тем же правилом, что и DELETE —
    интерфейс показывает ✕ ровно тем, кому сервер разрешит удалить."""
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='cd_prod@x.kz')
    data = {'g_num': '90060', 'problem_code': 'CR', 'photo': _png()}
    did = otk.post('/api/defects/register_manual', data=data,
                   content_type='multipart/form-data').get_json()['defect_id']
    assert otk.get(f'/api/defects/{did}').get_json()['photos'][0]['can_delete'] is True    # автор
    assert prod.get(f'/api/defects/{did}').get_json()['photos'][0]['can_delete'] is False  # получатель


def test_stage_comment_edit_permissions(register_client):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='se_prod@x.kz')
    ito = register_client(department='ИТО', login='se_ito@x.kz')
    wt = register_client(department='WeldTeam', login='se_wt@x.kz')
    did = _reg(otk, 90030)['defect_id']
    det = otk.get(f'/api/defects/{did}').get_json()
    sid = [s for s in det['stages'] if not s['left_at']][0]['stage_id']   # открытый этап Производства
    # чужой отдел не правит
    assert ito.patch(f'/api/defects/{did}/stage/{sid}', json={'note': 'x'}).status_code == 403
    # свой открытый этап — можно
    assert prod.patch(f'/api/defects/{did}/stage/{sid}',
                      json={'note': 'замечание цеха', 'cause': 'оператор'}).get_json()['status'] == 'success'
    st = [s for s in otk.get(f'/api/defects/{did}').get_json()['stages'] if s['stage_id'] == sid][0]
    assert st['note'] == 'замечание цеха' and st['cause'] == 'оператор'
    # после передачи этап заморожен: свой отдел уже не правит; WeldTeam-как-отдел (текущий этап) — ТОЖЕ не правит чужой; только реальный админ
    claim(prod, did)                      # взять в работу (строгий режим)
    act(prod, did, 'pass', note='передаём')   # → WeldTeam
    assert prod.patch(f'/api/defects/{did}/stage/{sid}', json={'note': 'поздно'}).status_code == 403
    assert wt.patch(f'/api/defects/{did}/stage/{sid}', json={'note': 'не моё'}).status_code == 403   # Производство-этап для WeldTeam — чужой
    admin = register_client(department='WeldTeam', login='al.galimov@astana-motors.kz')
    assert admin.patch(f'/api/defects/{did}/stage/{sid}', json={'note': 'админ поправил'}).get_json()['status'] == 'success'


def test_delete_defect_cleans_photos(client, app):
    """DELETE дефекта чистит и фото (строки + файлы), а не оставляет orphan."""
    import os
    import sqlite3
    did = client.post('/api/defects/register_manual', json={'g_num': 90040, 'problem_code': 'CR'}).get_json()['defect_id']
    _upload(client, did)
    db = sqlite3.connect(app.config['DB_PATH'])
    fname = db.execute('SELECT path FROM defect_photo WHERE defect_id=?', (did,)).fetchone()[0]
    updir = os.path.join(os.path.dirname(app.config['DB_PATH']), 'uploads', 'defects')
    assert os.path.isfile(os.path.join(updir, fname))
    assert client.delete(f'/api/defects/{did}').get_json()['status'] == 'success'
    db2 = sqlite3.connect(app.config['DB_PATH'])
    assert db2.execute('SELECT COUNT(*) FROM defect_photo WHERE defect_id=?', (did,)).fetchone()[0] == 0
    assert not os.path.isfile(os.path.join(updir, fname))   # файл удалён
