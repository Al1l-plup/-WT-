"""«Китайские шпильки» (просьба 2026-12-22): оператор даёт только VIN и фото — без номера шпильки, станции и вида
дефекта. Записи — в своей таблице и на своей вкладке «Журнала»: в проценты, «Аналитику» и Excel не входят."""
import io
import os
import sqlite3
from pathlib import Path

import openpyxl
import pytest
from test_stud_map3d import _model
from test_studs import ADMIN_EMAIL, CS55_QR, JPEG, PNG, TOP_QR, VIN, _db, _post_record

ROOT = Path(__file__).resolve().parents[1]
STUDS = (ROOT / 'app' / 'templates' / 'studs.html').read_text(encoding='utf-8')
STUDS_JS = (ROOT / 'app' / 'static' / 'studs.js').read_text(encoding='utf-8')
MAP = (ROOT / 'app' / 'templates' / 'stud_map3d.html').read_text(encoding='utf-8')
MAP_JS = (ROOT / 'app' / 'static' / 'studmap3d.js').read_text(encoding='utf-8')


def _post(c, vin=VIN, photo=JPEG, **data):
    data['vin'] = vin
    if photo is not None:
        data['photo'] = (io.BytesIO(photo), 'p.jpg')
    return c.post('/api/studs/china', data=data, content_type='multipart/form-data')


def _files(app):
    d = os.path.join(os.path.dirname(app.config['DB_PATH']), 'uploads', 'studs', 'china')
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def test_vin_and_photo_are_enough(app, client):
    r = _post(client, vin=' mxmdb21b9tk193362 ').get_json()
    rec = r['record']
    assert r['status'] == 'success' and rec['china'] is True and rec['vin_key'] == VIN
    assert (rec['scheme_code'], rec['model'], rec['category'], rec['reviewed_at']) == (None, '', None, None)
    assert 'station' not in rec and 'stud_label' not in rec                 # их не спрашивали — и не придумываем
    with _db(app) as con:
        assert con.execute('SELECT vin FROM stud_china').fetchone()[0] == 'mxmdb21b9tk193362'      # VIN — как прочитан
    assert client.get(f'/api/studs/china/{rec["id"]}/photo').data == JPEG and len(_files(app)) == 1


def test_model_from_scheme_or_from_qr(client):
    known = _post(client, vin=CS55_QR[:17], card_qr=CS55_QR, scheme_code='CS55').get_json()['record']
    assert known['model'] == 'CS55p' and 'card_qr' not in known
    other = _post(client, card_qr=TOP_QR).get_json()['record']              # схемы нет — модель, как в QR
    assert (other['scheme_code'], other['model']) == (None, 'CHERY_TIGGO_4')


@pytest.mark.parametrize('kw, msg', [
    ({'vin': 'SHORT'}, 'VIN'), ({'photo': None}, 'фото'), ({'photo': b'hello, not an image'}, 'снимок'),
    ({'scheme_code': 'ZZZ'}, 'модели'), ({'card_qr': CS55_QR}, 'QR')])
def test_validation(app, client, kw, msg):
    r = _post(client, **kw)
    assert r.status_code == 400 and msg in r.get_json()['message']
    assert client.get('/api/studs/china').get_json()['total'] == 0 and not _files(app)


def test_several_photos_but_resend_is_not_a_new_record(app, client):
    """Фото одной машины может быть несколько; то же фото ещё раз (ответ не дошёл, отправили снова) — та же запись."""
    first = _post(client).get_json()['record']['id']
    again = _post(client).get_json()
    assert again['duplicate'] and again['record']['id'] == first
    assert _post(client, photo=PNG).get_json()['record']['id'] != first
    assert _post(client, vin=CS55_QR[:17]).get_json().get('duplicate') is None   # другая машина — другая запись
    assert client.get('/api/studs/china').get_json()['total'] == 3 and len(_files(app)) == 3
    mine = client.get('/api/studs/china?vin=' + VIN.lower()).get_json()
    assert mine['total'] == 2 and {r['vin_key'] for r in mine['records']} == {VIN}


def test_period_and_limit(client):
    for photo in (JPEG, PNG):
        _post(client, photo=photo)
    q = lambda s: client.get('/api/studs/china?' + s).get_json()  # noqa: E731
    assert len(q('limit=1')['records']) == 1 and q('limit=1')['total'] == 2
    day = q('')['records'][0]['created_at'][:10]
    assert q(f'date_from={day}&date_to={day}')['total'] == 2 and q('date_to=2020-01-01')['total'] == 0
    assert q('limit=abc')['total'] == 2


def test_line_is_operator_line(app, register_client):
    c = register_client(department='Производство', login='op-cn@weldteam.kz')
    with _db(app) as con:
        con.execute("UPDATE worker SET stud_line='FL' WHERE login='op-cn@weldteam.kz'")
    r = _post(c)
    assert r.status_code == 200 and (r.get_json()['record']['line'], r.get_json()['record']['source_label']) == ('FL', 'BS')


def test_not_in_journal_analytics_and_excel(app, client):
    """Главное условие: обычные записи, проценты, аналитика и выгрузка от китайских не меняются."""
    _model(app, 'A13T')
    assert _post_record(client, stud_no=4021).get_json()['status'] == 'success'

    def seen():
        book = openpyxl.load_workbook(io.BytesIO(client.get('/api/studs/export.xlsx').data))
        cells = {ws.title: [[c.value for c in row] for row in ws.iter_rows()] for ws in book.worksheets}
        return (client.get('/api/studs/records?status=all').get_json(), client.get('/api/studs/volumes').get_json(),
                client.get('/analytics/studs').status_code, client.get('/studs/3d/data/A13T/defects.json').get_json(), cells)

    before = seen()
    for photo in (JPEG, PNG):
        assert _post(client, photo=photo, scheme_code='A13T').get_json()['status'] == 'success'
    assert seen() == before and before[0]['total'] == 1


def test_review_and_rights(client, register_client):
    rid = _post(client).get_json()['record']['id']
    op, uzk = register_client(department='Производство'), register_client(department='ОТК')
    assert op.patch(f'/api/studs/china/{rid}', json={'category': 'bent'}).status_code == 403
    assert uzk.patch(f'/api/studs/china/{rid}', json={'category': 'zzz'}).status_code == 400
    rec = uzk.patch(f'/api/studs/china/{rid}', json={'category': 'bent', 'comment': ' криво '}).get_json()['record']
    assert (rec['category_label'], rec['comment']) == ('Погнута', 'криво') and rec['reviewed_at'] and rec['reviewer']
    rec = uzk.patch(f'/api/studs/china/{rid}', json={'category': '', 'comment': ''}).get_json()['record']
    assert rec['category'] is None and rec['reviewed_at'] is None           # разбор сняли — снова «не разобрано»
    assert uzk.patch('/api/studs/china/999', json={'category': 'bent'}).status_code == 404
    assert _post(register_client(department='ОТО')).status_code == 403   # только смотрит


def test_only_admin_deletes_with_photo(app, client, register_client):
    rid = _post(client).get_json()['record']['id']
    assert register_client(department='ОТК').delete(f'/api/studs/china/{rid}').status_code == 403
    assert _files(app)
    admin = register_client(login=ADMIN_EMAIL)
    assert admin.delete(f'/api/studs/china/{rid}').get_json()['status'] == 'success'
    assert not _files(app) and admin.delete(f'/api/studs/china/{rid}').status_code == 404
    assert client.get(f'/api/studs/china/{rid}/photo').status_code == 404


def test_migration_adds_only_its_table(app, client):
    """0041: повтор безвреден, откат убирает свою таблицу вместе с триггерами журнала изменений."""
    import importlib.util
    from types import SimpleNamespace
    _post_record(client)
    _post(client)
    spec = importlib.util.spec_from_file_location('m0041', ROOT / 'migrations' / 'versions' / '0041_stud_china.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert (mod.revision, mod.down_revision) == ('0041', '0040')
    with _db(app) as con:
        mod.op = SimpleNamespace(execute=con.execute)
        old = [tuple(r) for r in con.execute('SELECT * FROM stud_defect')]
        mod.upgrade()
        assert con.execute('SELECT COUNT(*) FROM stud_china').fetchone()[0] == 1
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO stud_china (created_at, vin, vin_key, photo, source) VALUES ('t','v','v','p','GA')")
        mod.downgrade()
        assert not con.execute("SELECT name FROM sqlite_master WHERE name LIKE '%stud_china%'").fetchall()
        assert [tuple(r) for r in con.execute('SELECT * FROM stud_defect')] == old
        con.rollback()


def test_button_and_empty_map(app, client):
    _model(app, 'A13T')
    assert '<button class="btn btn-ghost btn-full sp-cnbtn" type="button" id="cnBtn">Китайские шпильки</button>' in STUDS
    card = STUDS[STUDS.index('id="cnCard"'):STUDS.index('id="carRecordsCard"')]
    assert 'id="cnPhotoBtn"' in card and 'data-cat' not in card             # вид дефекта у оператора не спрашиваем
    assert STUDS.index('id="mapCard"') < STUDS.index('id="cnCard"')         # фото — под 3D
    assert "(S.cn ? '&empty=1' : '')" in STUDS_JS
    page = client.get('/studs/3d?ctx=record&lock=1&empty=1').get_data(as_text=True)
    assert '"embed ctx-record lock empty"' in page and 'window.STUDMAP_EMPTY=true' in page
    for url in ('/studs/3d?ctx=record&lock=1', '/studs/3d?empty=1', '/studs/3d?ctx=analytics&empty=1'):
        assert 'window.STUDMAP_EMPTY=false' in client.get(url).get_data(as_text=True), url
    assert 'const layers={reg:!EMPTY,' in MAP_JS and 'mesh.visible=!(hw&&EMPTY)' in MAP_JS
    assert 'html.empty .top,html.empty .legend,html.empty .views [data-side]{display:none}' in MAP


def test_photo_never_goes_to_another_car():
    """Не ушедшее фото (нет связи) при новой машине забывается: иначе оно записалось бы с чужим VIN."""
    take = STUDS_JS[STUDS_JS.index('async function takeCar('):STUDS_JS.index('async function onQrFile')]
    new = STUDS_JS[STUDS_JS.index("$('newCarBtn').addEventListener"):STUDS_JS.index("$('mapNumsBtn').addEventListener")]
    assert 'pendingPhoto = null;' in take and 'pendingPhoto = null;' in new


def test_own_journal_tab():
    assert 'data-tab="cn"' in STUDS and 'cn: () => false,' in STUDS_JS      # в «Все», GA, BS, «Не разобранные» их нет
    assert "const rowsOf = tab => tab === 'cn' ? cnRows : logRows.filter(LOG_TABS[tab]);" in STUDS_JS
    # столбцов, которых у записи нет, на вкладке нет — ни в таблице, ни в фильтрах
    hidden = ['psrc', 'station', 'qty', 'stud']
    assert 'const CN_NO = [' + ', '.join(f"'{k}'" for k in hidden) + ']' in STUDS_JS
    assert ','.join(f'.sp-log.cn [data-col={k}]' for k in hidden) + '{display:none}' in STUDS
