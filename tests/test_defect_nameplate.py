"""Фото шильдика сварочного пистолета — при «Передать дальше» / «В ОТО».

Решение Алибека 2026-12-15: «Взять в работу» — без фото (раньше, с 2026-12-10, шильдик просили
при взятии — неважно, устранили дефект или нет). Фото просим, когда отдел сохраняет свой этап:
не устранили и передают дальше (или в ОТО) — шильдик: человек был у пистолета; закрыли — фото
точки (tests/test_defect_close_photo.py). УЗК не снимает, админ действует без фото. Снимок,
сделанный при взятии по старому правилу, засчитывается. После закрытия и окна серийности файл
удаляется, отметка «шильдик подтверждён» остаётся.
"""
import io
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app import defect_flow as df
from tests.conftest import NAMEPLATE_JPEG, act, claim

# Действия этапа здесь — по-старому, текстом (флаг require_cause_checklist = 0): модуль проверяет
# маршрут, права, фото и учёт; чек-лист причин 4M — tests/test_defect_checklist.py.
pytestmark = pytest.mark.usefixtures('no_checklist')

ROOT = Path(__file__).resolve().parents[1]


def _reg(otk, g_num, code='CR'):
    return otk.post('/api/defects/register_manual', json={'g_num': g_num, 'problem_code': code}).get_json()['defect_id']


def _db(app):
    con = sqlite3.connect(app.config['DB_PATH'])
    con.row_factory = sqlite3.Row
    return con


def _plates(app):
    d = Path(app.config['DB_PATH']).parent / 'uploads' / 'nameplates'
    return sorted(p.name for p in d.iterdir()) if d.exists() else []


def _state(app, did):
    with _db(app) as con:
        return tuple(con.execute('SELECT current_stage_dept, assigned_worker_id FROM defects WHERE UniqueID=?',
                                 (did,)).fetchone())


def _plate_act(c, did, action, photo=NAMEPLATE_JPEG, name='nameplate.jpg', **data):
    form = {'action': action, **data}
    if photo is not None:
        form['photo'] = (io.BytesIO(photo), name)
    return c.post(f'/api/defects/{did}/plate-act', data=form, content_type='multipart/form-data')


def test_claim_needs_no_photo(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_claim@x.kz')
    did = _reg(otk, 71001)
    r = prod.post(f'/api/defects/{did}/act', json={'action': 'claim'})
    assert r.status_code == 200 and r.get_json()['message'] == 'Взято в работу'
    with _db(app) as con:
        c = con.execute('SELECT dept, nameplate_path, released_at FROM defect_claim WHERE defect_id=?', (did,)).fetchone()
    assert tuple(c) == ('Производство', None, None) and _plates(app) == []
    det = prod.get(f'/api/defects/{did}').get_json()
    assert det['plate_needed'] is True                                    # просить шильдик — при передаче


def test_pass_and_oto_without_nameplate_are_refused(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_refuse@x.kz')
    did = _reg(otk, 71002)
    claim(prod, did)
    for action, data in (('pass', {'note': 'параметры в норме'}), ('delegate_oto', {'reason': 'несоосность'})):
        r = prod.post(f'/api/defects/{did}/act', json={'action': action, **data})
        assert r.status_code == 400 and r.get_json()['message'] == df.NAMEPLATE_MISSING
        r = _plate_act(prod, did, action, photo=None, **data)              # форма без файла — то же правило
        assert r.status_code == 400 and r.get_json()['message'] == df.NAMEPLATE_MISSING
    assert _state(app, did)[0] == 'Производство' and _state(app, did)[1] is not None   # всё ещё у взявшего
    assert _plates(app) == []


def test_client_cannot_pass_somebody_elses_file_as_nameplate(register_client, app):
    """data приходит от клиента: имя файла в JSON не засчитывается за снимок."""
    otk = register_client(department='ОТК')
    a = register_client(department='Производство', login='np_a@x.kz')
    b = register_client(department='Производство', login='np_b@x.kz')
    d1, d2 = _reg(otk, 71003), _reg(otk, 71004)
    claim(a, d1)
    assert act(a, d1, 'pass', note='не наше').get_json()['status'] == 'success'
    fname = _plates(app)[0]
    claim(b, d2)
    r = b.post(f'/api/defects/{d2}/act', json={'action': 'pass', 'note': 'x', 'nameplate': fname, 'photo': fname})
    assert r.status_code == 400 and _state(app, d2)[0] == 'Производство'


def test_pass_with_nameplate_is_recorded_and_shown(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_rec@x.kz', surname='Шильдиков', name='Ербол')
    did = _reg(otk, 71005)
    claim(prod, did)
    with _db(app) as con:
        stage = con.execute('SELECT UniqueID FROM defect_stage WHERE defect_id=? AND left_at IS NULL', (did,)).fetchone()[0]
    r = _plate_act(prod, did, 'pass', note='параметры в норме')
    assert r.status_code == 200 and 'WeldTeam' in r.get_json()['message'] and _state(app, did) == ('WeldTeam', None)
    with _db(app) as con:
        c = con.execute('SELECT * FROM defect_claim WHERE defect_id=?', (did,)).fetchone()
    assert c['stage_id'] == stage and c['dept'] == 'Производство' and c['released_at']
    assert c['nameplate_path'] in _plates(app)                            # файл — в uploads/nameplates
    det = prod.get(f'/api/defects/{did}').get_json()
    assert det['claims'] == [{'id': c['UniqueID'], 'stage_id': stage, 'by': 'Шильдиков Е.', 'at': c['claimed_at'],
                              'released_at': c['released_at'], 'photo': True, 'purged': False}]
    assert otk.get(f'/api/defects/claim/{c["UniqueID"]}/nameplate').status_code == 403
    assert otk.get(f'/api/defects/{did}').get_json()['claims'][0]['photo'] is False   # УЗК клещи не показываем
    img = prod.get(f'/api/defects/claim/{c["UniqueID"]}/nameplate')
    assert img.status_code == 200 and img.data == NAMEPLATE_JPEG
    # фото шильдика — не фото дефекта: в общем списке фото его нет, удалить его нельзя
    assert det['photos'] == []


def test_delegate_oto_with_nameplate(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_oto@x.kz')
    did = _reg(otk, 71006)
    claim(prod, did)
    assert _plate_act(prod, did, 'delegate_oto', reason='несоосность клещей').get_json()['status'] == 'success'
    assert _state(app, did)[0] == 'ОТО'
    with _db(app) as con:
        assert con.execute('SELECT nameplate_path FROM defect_claim WHERE defect_id=?', (did,)).fetchone()[0] in _plates(app)


def test_refused_action_leaves_no_file(register_client, app):
    """Действие не прошло (нет комментария, в работе у другого, чужой этап) — снимок не остаётся на диске."""
    otk = register_client(department='ОТК')
    a = register_client(department='Производство', login='np_first@x.kz')
    b = register_client(department='Производство', login='np_second@x.kz')
    ito = register_client(department='ИТО', login='np_ito@x.kz')
    did = _reg(otk, 71007)
    claim(a, did)
    assert _plate_act(a, did, 'pass').status_code == 400                  # без комментария
    assert _plate_act(b, did, 'pass', note='x').status_code == 403         # в работе у другого
    assert _plate_act(ito, did, 'pass', note='x').status_code == 403       # не этап ИТО
    assert _plate_act(a, did, 'close', note='x').status_code == 400        # этой форме — только передача
    assert _plates(app) == []


def test_only_images_accepted(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_img@x.kz')
    did = _reg(otk, 71008)
    claim(prod, did)
    r = _plate_act(prod, did, 'pass', photo=b'%PDF', name='plate.pdf', note='x')
    assert r.status_code == 400 and 'изображения' in r.get_json()['message'] and _plates(app) == []


def test_nameplate_taken_at_claim_counts(register_client, app):
    """Старая страница (до 2026-12-15) ещё открыта: взяли со снимком — при передаче второй раз не просим."""
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_old@x.kz')
    did = _reg(otk, 71009)
    r = prod.post(f'/api/defects/{did}/claim', data={'photo': (io.BytesIO(NAMEPLATE_JPEG), 'nameplate.jpg')},
                  content_type='multipart/form-data')
    assert r.status_code == 200 and len(_plates(app)) == 1
    assert prod.get(f'/api/defects/{did}').get_json()['plate_needed'] is False
    assert prod.post(f'/api/defects/{did}/act', json={'action': 'pass', 'note': 'ок'}).status_code == 200
    with _db(app) as con:
        rows = con.execute('SELECT nameplate_path FROM defect_claim WHERE defect_id=?', (did,)).fetchall()
    assert [r[0] for r in rows] == _plates(app)                           # одна запись, один файл


def test_otk_never_asked_for_nameplate(register_client, app):
    """УЗК проверяет точку на кузове, к пистолету не ходит: «не согласовано» и передача — без шильдика."""
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_close@x.kz')
    did = _reg(otk, 71010)
    claim(prod, did)
    assert act(prod, did, 'close', countermeasure='заменили колпачок', vin='XW8Z0001').status_code == 200
    det = otk.get(f'/api/defects/{did}').get_json()
    assert det['plate_needed'] is False and det['close_photo_required'] is False
    assert otk.post(f'/api/defects/{did}/act', json={'action': 'claim'}).get_json()['status'] == 'success'
    assert otk.post(f'/api/defects/{did}/act', json={'action': 'otk_approve'}).get_json()['status'] == 'success'


def test_flag_off_allows_pass_without_photo(register_client, app):
    """Флаг в «Редакторе» → «Параметры дефектов»: require_nameplate_photo = 0."""
    with _db(app) as con:
        assert con.execute("SELECT value FROM defect_config WHERE key='require_nameplate_photo'").fetchone()[0] == '1'
        con.execute("UPDATE defect_config SET value='0' WHERE key='require_nameplate_photo'")
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_off@x.kz')
    did = _reg(otk, 71011)
    claim(prod, did)
    assert prod.get(f'/api/defects/{did}').get_json()['plate_needed'] is False
    assert prod.post(f'/api/defects/{did}/act', json={'action': 'pass', 'note': 'ок'}).get_json()['status'] == 'success'
    with _db(app) as con:
        assert con.execute('SELECT nameplate_path FROM defect_claim WHERE defect_id=?', (did,)).fetchone()[0] is None


def test_claim_ends_on_release_and_on_pass(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_end@x.kz')
    did = _reg(otk, 71012)
    claim(prod, did)
    prod.post(f'/api/defects/{did}/act', json={'action': 'release'})
    claim(prod, did)                                                      # снова взял
    act(prod, did, 'pass', note='параметры в норме')                     # снимок — к этому взятию
    with _db(app) as con:
        rows = con.execute('SELECT released_at, nameplate_path FROM defect_claim WHERE defect_id=? ORDER BY UniqueID',
                           (did,)).fetchall()
    assert len(rows) == 2 and all(r['released_at'] for r in rows)
    assert rows[0]['nameplate_path'] is None and rows[1]['nameplate_path'] in _plates(app)


def _pass_and_close(otk, prod, wt, did):
    """Производство не устранило — передало дальше (шильдик); WeldTeam закрыл (фото точки); УЗК согласовал."""
    claim(prod, did)
    assert act(prod, did, 'pass', note='не наше').get_json()['status'] == 'success'
    claim(wt, did)
    assert act(wt, did, 'close', countermeasure='м', vin='XW8Z0001').get_json()['status'] == 'success'
    otk.post(f'/api/defects/{did}/act', json={'action': 'claim'})        # УЗК берёт без шильдика
    assert otk.post(f'/api/defects/{did}/act', json={'action': 'otk_approve'}).get_json()['status'] == 'success'


def test_nameplate_file_removed_after_serial_window_mark_stays(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_purge@x.kz')
    wt = register_client(department='WeldTeam', login='np_purge_wt@x.kz')
    old, fresh, open_ = _reg(otk, 71013), _reg(otk, 71014), _reg(otk, 71015)
    _pass_and_close(otk, prod, wt, old)
    _pass_and_close(otk, prod, wt, fresh)
    with _db(app) as con:
        win = df.serial_window_days(con)
        long_ago = (datetime.now() - timedelta(days=win + 1)).isoformat(timespec='seconds')
        con.execute('UPDATE defect_stage SET left_at=? WHERE defect_id=? AND left_at IS NOT NULL', (long_ago, old))
        paths = dict(con.execute('SELECT defect_id, nameplate_path FROM defect_claim '
                                 'WHERE nameplate_path IS NOT NULL').fetchall())   # WeldTeam и УЗК — без снимка
    assert len(_plates(app)) == 2
    # уборка идёт при следующем снимке шильдика
    claim(prod, open_)
    assert act(prod, open_, 'pass', note='не наше').status_code == 200
    plates = _plates(app)
    assert paths[old] not in plates and paths[fresh] in plates and len(plates) == 2
    with _db(app) as con:
        c = con.execute("""SELECT UniqueID, nameplate_path, nameplate_purged_at FROM defect_claim
                           WHERE defect_id=? AND dept='Производство'""", (old,)).fetchone()
    assert c['nameplate_path'] is None and c['nameplate_purged_at']
    det = prod.get(f'/api/defects/{old}').get_json()
    assert det['claims'][0]['photo'] is False and det['claims'][0]['purged'] is True    # Производство: отметка
    assert det['claims'][1]['photo'] is False and det['claims'][1]['purged'] is False   # WeldTeam закрыл: снимка не было
    assert prod.get(f'/api/defects/claim/{c["UniqueID"]}/nameplate').status_code == 404


def test_purge_keeps_reopened_and_unfinished(app):
    """Только закрытые: переоткрытый повтором или ещё открытый дефект шильдик хранит."""
    with _db(app) as con:
        did = con.execute("INSERT INTO defects (problem_code, root_cause, solution, status, df_date) "
                          "VALUES ('CR', '', '', 'in_review', '2026-01-01')").lastrowid
        con.execute("INSERT INTO defect_stage (defect_id, dept, entered_at, left_at) VALUES (?, 'Производство', "
                    "'2026-01-01T08:00:00', '2026-01-02T08:00:00')", (did,))
        con.execute("INSERT INTO defect_claim (defect_id, claimed_at, nameplate_path) VALUES (?, '2026-01-01T09:00:00', 'x.jpg')",
                    (did,))
        assert df.nameplates_to_purge(con, now=datetime(2026, 6, 1)) == []
        con.execute("UPDATE defects SET status='closed' WHERE UniqueID=?", (did,))
        assert [p for _c, p in df.nameplates_to_purge(con, now=datetime(2026, 6, 1))] == ['x.jpg']
        assert df.nameplates_to_purge(con, now=datetime(2026, 1, 3)) == []   # окно серийности ещё не прошло


def test_delete_defect_removes_claims_and_files(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_del@x.kz')
    admin = register_client(department='WeldTeam', login='np_wt@x.kz')
    did = _reg(otk, 71016)
    claim(prod, did)
    act(prod, did, 'pass', note='не наше')
    assert len(_plates(app)) == 1
    assert admin.delete(f'/api/defects/{did}').get_json()['status'] == 'success'
    assert _plates(app) == []
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM defect_claim WHERE defect_id=?', (did,)).fetchone()[0] == 0


def test_weldteam_must_claim_admin_acts_without(register_client, app):
    """Решение Алибека 2026-12-10: «Взять в работу» — все, и WeldTeam; полный доступ без взятия — у админа.
    WeldTeam по-прежнему берёт дефект на любом этапе (аварийный клапан) и передаёт — со снимком;
    админ — без взятия и без фото."""
    otk = register_client(department='ОТК')
    wt = register_client(department='WeldTeam', login='np_wt_must@x.kz')
    boss = register_client(department='Производство', login='np_admin@x.kz')
    with _db(app) as con:
        con.execute("UPDATE worker SET role='admin' WHERE login='np_admin@x.kz'")
    did = _reg(otk, 71020)                                                # на этапе Производства
    r = wt.post(f'/api/defects/{did}/act', json={'action': 'pass', 'note': 'x'})
    assert r.status_code == 400 and 'возьмите' in r.get_json()['message']
    assert claim(wt, did).status_code == 200                              # чужой этап — можно
    r = wt.post(f'/api/defects/{did}/act', json={'action': 'pass', 'note': 'параметры в норме'})
    assert r.status_code == 400 and r.get_json()['message'] == df.NAMEPLATE_MISSING
    assert act(wt, did, 'pass', note='параметры в норме').status_code == 200
    did2, did3 = _reg(otk, 71021), _reg(otk, 71022)
    assert boss.get(f'/api/defects/{did2}').get_json()['plate_needed'] is False
    assert boss.post(f'/api/defects/{did2}/act', json={'action': 'pass', 'note': 'админ'}).status_code == 200
    assert boss.post(f'/api/defects/{did3}/act', json={'action': 'close', 'countermeasure': 'админ',
                                                       'vin': 'XW8Z0001'}).status_code == 200
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM defect_claim WHERE defect_id IN (?,?)', (did2, did3)).fetchone()[0] == 0
    # админ прислал снимок сам — не теряется: запись с этапом, файл на месте
    did4 = _reg(otk, 71023)
    assert _plate_act(boss, did4, 'pass', note='админ').status_code == 200
    with _db(app) as con:
        c = con.execute('SELECT stage_id, nameplate_path, released_at FROM defect_claim WHERE defect_id=?', (did4,)).fetchone()
    assert c['stage_id'] and c['nameplate_path'] in _plates(app) and c['released_at']


def test_card_shows_gun_type_next_to_g(register_client, app):
    """Алибек 2026-12-10: в карточке рядом с G-номером — тип клещей, как в «Обзоре» (на день дефекта)."""
    with _db(app) as con:
        g_num, gtype = con.execute("SELECT g_num, gun_type FROM gun WHERE COALESCE(gun_type, '') NOT IN ('', 'Ручной ввод') "
                                   'ORDER BY g_num LIMIT 1').fetchone()
    otk = register_client(department='ОТК')
    did = _reg(otk, g_num)
    assert 'g_num' not in otk.get(f'/api/defects/{did}').get_json()['defect']       # УЗК клещи не показываем
    d = register_client(department='ИТО').get(f'/api/defects/{did}').get_json()['defect']
    assert d['g_num'] == g_num and 'gun_type' not in d                              # тип видит только WeldTeam
    d = register_client(department='WeldTeam').get(f'/api/defects/{did}').get_json()['defect']
    assert d['g_num'] == g_num and d['gun_type'] == gtype
    html = (ROOT / 'app' / 'templates' / 'defects.html').read_text(encoding='utf-8')
    assert "const gunLabel = d => d.g_num ? 'G.' + d.g_num + (d.gun_type ? ' · ' + d.gun_type : '') : '';" in html
    assert "['Пистолет', gunLabel(d)]" in html                            # телефон: строка «Пистолет»
    assert "' · пистолет ' + esc(gunLabel(d))" in html                      # компьютер: строка «Поступил…»


def test_page_asks_photos_when_stage_is_saved():
    html = (ROOT / 'app' / 'templates' / 'defects.html').read_text(encoding='utf-8')
    pm = (ROOT / 'app' / 'static' / 'photo-mark.js').read_text(encoding='utf-8')
    # «Взять в работу» — простая кнопка, без камеры
    assert 'claimWithNameplate' not in html
    assert "onclick=\"act(${d.UniqueID},'claim',{})\">🙋 Взять в работу</button>" in html
    # без взятия действует только админ; кнопку «Взять» видят все, кто может действовать, кроме админа
    assert 'const canWork = canAct && (!!ME.is_admin || mineClaim);' in html
    assert '} else if (canAct && !admin && activeForClaim){' in html
    # «Передать дальше» / «В ОТО» — со снимком шильдика одним запросом, без редактора пометок
    assert "fetch(`/api/defects/${id}/plate-act`, {method: 'POST', body: fd})" in html
    assert 'res.plate_needed' in html and '/api/defects/claim/${c.id}/nameplate' in html
    assert 'data-pm-mark="off" id="${id}"' in html
    assert "if (input.dataset.pmMark === 'off') return;" in pm             # шильдик — без редактора пометок
    # «Закрыть» — сначала фото точки на этап, потом закрытие
    assert 'onclick="closeWithPhoto(${d.UniqueID})"' in html and 'res.close_photo_required' in html
    body = html[html.index('window.closeWithPhoto = async function'):]
    assert body.index('await uploadPhotos(id, files)') < body.index("{action: 'close'}")
    assert '/static/photo-mark.js?v=5' in html
