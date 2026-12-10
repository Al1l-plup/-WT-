"""«Взять в работу» — только с фото шильдика сварочного пистолета.

Решение Алибека 2026-12-04/10: шильдик снимают все, кто идёт к пистолету, — так отделы видят,
что человек был на месте. Фото обязательно при «Взять в работу» (дальше — нет); УЗК не снимает
(проверяет точку на кузове). После закрытия и окна серийности файл удаляется, отметка
«шильдик подтверждён» остаётся.
"""
import io
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from app import defect_flow as df
from tests.conftest import NAMEPLATE_JPEG, claim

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


def _assignee(app, did):
    with _db(app) as con:
        return con.execute('SELECT assigned_worker_id FROM defects WHERE UniqueID=?', (did,)).fetchone()[0]


def test_claim_without_nameplate_is_refused(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_prod@x.kz')
    did = _reg(otk, 71001)
    r = prod.post(f'/api/defects/{did}/act', json={'action': 'claim'})
    assert r.status_code == 400 and r.get_json()['message'] == df.NAMEPLATE_MISSING
    # /claim без файла — то же правило
    r = prod.post(f'/api/defects/{did}/claim', data={}, content_type='multipart/form-data')
    assert r.status_code == 400 and r.get_json()['message'] == df.NAMEPLATE_MISSING
    assert _assignee(app, did) is None
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM defect_claim').fetchone()[0] == 0


def test_client_cannot_pass_somebody_elses_file_as_nameplate(register_client, app):
    """data приходит от клиента: имя файла в JSON не засчитывается за снимок."""
    otk = register_client(department='ОТК')
    a = register_client(department='Производство', login='np_a@x.kz')
    b = register_client(department='Производство', login='np_b@x.kz')
    d1, d2 = _reg(otk, 71002), _reg(otk, 71003)
    assert claim(a, d1).get_json()['status'] == 'success'
    fname = _plates(app)[0]
    r = b.post(f'/api/defects/{d2}/act', json={'action': 'claim', 'nameplate': fname, 'nameplate_photo': fname})
    assert r.status_code == 400 and _assignee(app, d2) is None


def test_claim_with_nameplate_is_recorded_and_shown(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_rec@x.kz', surname='Шильдиков', name='Ербол')
    did = _reg(otk, 71004)
    r = claim(prod, did)
    assert r.status_code == 200 and r.get_json()['message'] == 'Взято в работу'
    assert _assignee(app, did) is not None
    with _db(app) as con:
        c = con.execute('SELECT * FROM defect_claim WHERE defect_id=?', (did,)).fetchone()
        stage = con.execute('SELECT UniqueID FROM defect_stage WHERE defect_id=? AND left_at IS NULL', (did,)).fetchone()[0]
    assert c['stage_id'] == stage and c['dept'] == 'Производство' and c['released_at'] is None
    assert c['nameplate_path'] in _plates(app)                            # файл — в uploads/nameplates
    det = prod.get(f'/api/defects/{did}').get_json()
    assert det['claims'] == [{'id': c['UniqueID'], 'stage_id': stage, 'by': 'Шильдиков Е.', 'at': c['claimed_at'],
                              'released_at': None, 'photo': True, 'purged': False}]
    img = prod.get(f'/api/defects/claim/{c["UniqueID"]}/nameplate')
    assert img.status_code == 200 and img.data == NAMEPLATE_JPEG
    # фото шильдика — не фото дефекта: в общем списке фото его нет, удалить его нельзя
    assert det['photos'] == []


def test_refused_claim_leaves_no_file(register_client, app):
    """Взять не удалось (уже взяли, чужой этап) — снимок не остаётся на диске."""
    otk = register_client(department='ОТК')
    a = register_client(department='Производство', login='np_first@x.kz')
    b = register_client(department='Производство', login='np_second@x.kz')
    ito = register_client(department='ИТО', login='np_ito@x.kz')
    did = _reg(otk, 71005)
    assert claim(a, did).status_code == 200
    r = claim(b, did)
    assert r.status_code == 400 and 'Уже в работе' in r.get_json()['message']
    assert claim(ito, did).status_code == 403                             # не этап ИТО
    assert len(_plates(app)) == 1


def test_only_images_accepted(register_client):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_img@x.kz')
    did = _reg(otk, 71006)
    r = prod.post(f'/api/defects/{did}/claim', data={'photo': (io.BytesIO(b'%PDF'), 'plate.pdf')},
                  content_type='multipart/form-data')
    assert r.status_code == 400 and 'изображения' in r.get_json()['message']


def test_otk_claims_without_nameplate(register_client, app):
    """УЗК проверяет точку на кузове, к пистолету не ходит: взять на согласование можно без фото."""
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_close@x.kz')
    did = _reg(otk, 71007)
    claim(prod, did)
    assert prod.post(f'/api/defects/{did}/act', json={'action': 'close', 'countermeasure': 'заменили колпачок',
                                                      'vin': 'XW8Z0001'}).status_code == 200
    assert otk.get(f'/api/defects/{did}').get_json()['nameplate_required'] is False
    assert otk.post(f'/api/defects/{did}/act', json={'action': 'claim'}).get_json()['status'] == 'success'
    assert prod.get(f'/api/defects/{did}').get_json()['nameplate_required'] is True


def test_flag_off_allows_claim_without_photo(register_client, app):
    """Флаг в «Редакторе» → «Параметры дефектов»: require_nameplate_photo = 0."""
    with _db(app) as con:
        assert con.execute("SELECT value FROM defect_config WHERE key='require_nameplate_photo'").fetchone()[0] == '1'
        con.execute("UPDATE defect_config SET value='0' WHERE key='require_nameplate_photo'")
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_off@x.kz')
    did = _reg(otk, 71008)
    assert prod.post(f'/api/defects/{did}/act', json={'action': 'claim'}).get_json()['status'] == 'success'
    with _db(app) as con:
        assert con.execute('SELECT nameplate_path FROM defect_claim WHERE defect_id=?', (did,)).fetchone()[0] is None


def test_claim_ends_on_release_and_on_pass(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_end@x.kz')
    did = _reg(otk, 71009)
    claim(prod, did)
    prod.post(f'/api/defects/{did}/act', json={'action': 'release'})
    claim(prod, did)                                                      # снова взял — новый снимок
    prod.post(f'/api/defects/{did}/act', json={'action': 'pass', 'note': 'параметры в норме'})
    with _db(app) as con:
        rows = con.execute('SELECT released_at, nameplate_path FROM defect_claim WHERE defect_id=? ORDER BY UniqueID',
                           (did,)).fetchall()
    assert len(rows) == 2 and all(r['released_at'] for r in rows) and all(r['nameplate_path'] for r in rows)


def _close_fully(otk, prod, did):
    claim(prod, did)
    prod.post(f'/api/defects/{did}/act', json={'action': 'close', 'countermeasure': 'м', 'vin': 'XW8Z0001'})
    otk.post(f'/api/defects/{did}/act', json={'action': 'claim'})        # УЗК берёт без шильдика
    assert otk.post(f'/api/defects/{did}/act', json={'action': 'otk_approve'}).get_json()['status'] == 'success'


def test_nameplate_file_removed_after_serial_window_mark_stays(register_client, app):
    otk = register_client(department='ОТК')
    prod = register_client(department='Производство', login='np_purge@x.kz')
    old, fresh, open_ = _reg(otk, 71010), _reg(otk, 71011), _reg(otk, 71012)
    _close_fully(otk, prod, old)
    _close_fully(otk, prod, fresh)
    with _db(app) as con:
        win = df.serial_window_days(con)
        long_ago = (datetime.now() - timedelta(days=win + 1)).isoformat(timespec='seconds')
        con.execute('UPDATE defect_stage SET left_at=? WHERE defect_id=? AND left_at IS NOT NULL', (long_ago, old))
        paths = dict(con.execute('SELECT defect_id, nameplate_path FROM defect_claim '
                                 'WHERE nameplate_path IS NOT NULL').fetchall())   # УЗК — без снимка
    assert len(_plates(app)) == 2
    # уборка идёт при следующем «Взять в работу»
    assert claim(prod, open_).status_code == 200
    plates = _plates(app)
    assert paths[old] not in plates and paths[fresh] in plates and len(plates) == 2
    with _db(app) as con:
        c = con.execute("""SELECT UniqueID, nameplate_path, nameplate_purged_at FROM defect_claim
                           WHERE defect_id=? AND dept='Производство'""", (old,)).fetchone()
    assert c['nameplate_path'] is None and c['nameplate_purged_at']
    det = otk.get(f'/api/defects/{old}').get_json()
    assert det['claims'][0]['photo'] is False and det['claims'][0]['purged'] is True    # Производство: отметка
    assert det['claims'][1]['photo'] is False and det['claims'][1]['purged'] is False   # УЗК: снимка не было
    assert otk.get(f'/api/defects/claim/{c["UniqueID"]}/nameplate').status_code == 404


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
    did = _reg(otk, 71013)
    claim(prod, did)
    assert len(_plates(app)) == 1
    assert admin.delete(f'/api/defects/{did}').get_json()['status'] == 'success'
    assert _plates(app) == []
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM defect_claim WHERE defect_id=?', (did,)).fetchone()[0] == 0


def test_weldteam_must_claim_admin_acts_without(register_client, app):
    """Решение Алибека 2026-12-10: «Взять в работу» — все, и WeldTeam; полный доступ без взятия — у админа.
    WeldTeam по-прежнему берёт дефект на любом этапе (аварийный клапан)."""
    otk = register_client(department='ОТК')
    wt = register_client(department='WeldTeam', login='np_wt_must@x.kz')
    boss = register_client(department='Производство', login='np_admin@x.kz')
    with _db(app) as con:
        con.execute("UPDATE worker SET role='admin' WHERE login='np_admin@x.kz'")
    did = _reg(otk, 71020)                                                # на этапе Производства
    r = wt.post(f'/api/defects/{did}/act', json={'action': 'pass', 'note': 'x'})
    assert r.status_code == 400 and 'возьмите' in r.get_json()['message']
    assert wt.post(f'/api/defects/{did}/act', json={'action': 'claim'}).get_json()['message'] == df.NAMEPLATE_MISSING
    assert claim(wt, did).status_code == 200                              # чужой этап — можно, но со снимком
    assert wt.post(f'/api/defects/{did}/act', json={'action': 'pass', 'note': 'параметры в норме'}).status_code == 200
    did2 = _reg(otk, 71021)
    assert boss.post(f'/api/defects/{did2}/act', json={'action': 'pass', 'note': 'админ'}).status_code == 200
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM defect_claim WHERE defect_id=?', (did2,)).fetchone()[0] == 0


def test_card_shows_gun_type_next_to_g(register_client, app):
    """Алибек 2026-12-10: в карточке рядом с G-номером — тип клещей, как в «Обзоре» (на день дефекта)."""
    with _db(app) as con:
        g_num, gtype = con.execute("SELECT g_num, gun_type FROM gun WHERE COALESCE(gun_type, '') NOT IN ('', 'Ручной ввод') "
                                   'ORDER BY g_num LIMIT 1').fetchone()
    otk = register_client(department='ОТК')
    did = _reg(otk, g_num)
    d = otk.get(f'/api/defects/{did}').get_json()['defect']
    assert d['g_num'] == g_num and d['gun_type'] == gtype
    html = (ROOT / 'app' / 'templates' / 'defects.html').read_text(encoding='utf-8')
    assert "const gunLabel = d => d.g_num ? 'G.' + d.g_num + (d.gun_type ? ' · ' + d.gun_type : '') : '';" in html
    assert "['Пистолет', gunLabel(d)]" in html                            # телефон: строка «Пистолет»
    assert "' · пистолет ' + esc(gunLabel(d))" in html                      # компьютер: строка «Поступил…»


def test_page_claims_with_camera_and_no_markup_editor():
    html = (ROOT / 'app' / 'templates' / 'defects.html').read_text(encoding='utf-8')
    pm = (ROOT / 'app' / 'static' / 'photo-mark.js').read_text(encoding='utf-8')
    assert 'data-pm-mark="off" onchange="claimWithNameplate(' in html
    # без взятия действует только админ; кнопку «Взять» видят все, кто может действовать, кроме админа
    assert 'const canWork = canAct && (!!ME.is_admin || mineClaim);' in html
    assert '} else if (canAct && !admin && activeForClaim){' in html
    assert "fetch(`/api/defects/${id}/claim`, {method: 'POST', body: fd})" in html
    assert 'res.nameplate_required' in html and '/api/defects/claim/${c.id}/nameplate' in html
    assert "if (input.dataset.pmMark === 'off') return;" in pm             # шильдик — без редактора пометок
    assert '/static/photo-mark.js?v=5' in html
