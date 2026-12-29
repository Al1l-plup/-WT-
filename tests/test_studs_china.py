"""«Шпильки поставщика» (решение 2026-12-22): обычные записи журнала — те же столбцы, проценты, «Аналитика», Excel и
отчёт. Отличия два: номера шпильки нет (вместо неё оператор выбирает участок), источник — всегда «Поставщик/Китай»."""
import io
import os
import sqlite3
from pathlib import Path

import openpyxl
import pytest
from test_stud_map3d import _model
from test_studs import ADMIN_EMAIL, CS55_QR, JPEG, PNG, TOP_QR, VIN, _db, _post_record

from app import studs as st

ROOT = Path(__file__).resolve().parents[1]
STUDS = (ROOT / 'app' / 'templates' / 'studs.html').read_text(encoding='utf-8')
STUDS_JS = (ROOT / 'app' / 'static' / 'studs.js').read_text(encoding='utf-8')


def _post(c, vin=VIN, photo=JPEG, station='FRONT FLOOR', category='missing', **data):
    data.update(vin=vin, station=station, category=category)
    if photo is not None:
        data['photo'] = (io.BytesIO(photo), 'p.jpg')
    return c.post('/api/studs/china', data=data, content_type='multipart/form-data')


def _records(c, query='status=all'):
    return c.get('/api/studs/records?' + query).get_json()


def _files(app):
    d = os.path.join(os.path.dirname(app.config['DB_PATH']), 'uploads', 'studs', 'china')
    return sorted(os.listdir(d)) if os.path.isdir(d) else []


def test_same_fields_as_other_records(app, client):
    r = _post(client, vin=' mxmdb21b9tk193362 ').get_json()
    rec = r['record']
    assert r['status'] == 'success' and rec['china'] is True and rec['vin_key'] == VIN
    assert (rec['scheme_code'], rec['model'], rec['category'], rec['reviewed_at']) == (None, '', 'missing', None)
    assert rec['station'] == rec['station_label'] == 'FRONT FLOOR' and 'FRONT FLOOR' in r['message']
    assert (rec['stud_no'], rec['stud_label']) == (None, '')                # номера нет — и не придумываем
    assert rec['probable_source_label'] == 'Поставщик/Китай' and rec['category_label'] == 'Отсутствует'
    assert _post_record(client).get_json()['status'] == 'success'
    own, other = sorted(_records(client)['records'], key=lambda x: not x.get('china'))
    assert own == rec and set(other) - set(own) == {'part', 'view_title', 'auto'} & set(other)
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
    ({'scheme_code': 'ZZZ'}, 'модели'), ({'card_qr': CS55_QR}, 'QR'), ({'station': ''}, 'участок'),
    ({'station': 'UB'}, 'участок'), ({'category': ''}, 'вид дефекта'), ({'category': 'zzz'}, 'вид дефекта'), ({'station': 'WHEEL HOUSE (задний)'}, 'участок'), ({'station': 'BODY SIDE'}, 'участок')])
def test_validation(app, client, kw, msg):
    r = _post(client, **kw)
    assert r.status_code == 400 and msg in r.get_json()['message']
    assert _records(client)['total'] == 0 and not _files(app)


def test_areas_are_places_of_the_shop_register(client):
    """Пять участков (решение 2026-12-22); на кнопке — подпись, в базе и журнале — «Расположение» реестра цеха."""
    areas = client.get('/api/studs/catalog').get_json()['china_areas']
    assert [a['code'] for a in areas] == ['ENGINE COMP', 'FR WHEEL HOUSE', 'FRONT FLOOR', 'REAR FLOOR',
                                          'WHEEL HOUSE'] == list(st.CHINA_AREAS)
    titles = {a['code']: a['title'] for a in areas}
    assert titles['FR WHEEL HOUSE'] == 'FR WHEEL HOUSE (перед)' and titles['WHEEL HOUSE'] == 'WHEEL HOUSE (задний)'
    for code in st.CHINA_AREAS:                              # то же фото, но другой участок — другая запись
        assert _post(client, station=code).get_json()['record']['station'] == code
    assert {x['station_label'] for x in _records(client)['records']} == set(st.CHINA_AREAS)


def test_several_photos_but_resend_is_not_a_new_record(app, client):
    """Фото одной машины может быть несколько; то же фото ещё раз (ответ не дошёл, отправили снова) — та же запись."""
    first = _post(client).get_json()['record']['id']
    again = _post(client).get_json()
    assert again['duplicate'] and again['record']['id'] == first
    assert _post(client, photo=PNG).get_json()['record']['id'] != first
    assert _post(client, vin=CS55_QR[:17]).get_json().get('duplicate') is None   # другая машина — другая запись
    assert _post(client, category='bent').get_json()['record']['id'] != first    # другой вид дефекта — другая запись
    assert _records(client)['total'] == 4 and len(_files(app)) == 4
    mine = _records(client, 'vin=' + VIN.lower())
    assert mine['total'] == 3 and {r['vin_key'] for r in mine['records']} == {VIN}


def _post_many(c, *photos):
    data = {'vin': VIN, 'station': 'REAR FLOOR', 'category': 'torn', 'photo': [(io.BytesIO(p), f'{i}.jpg') for i, p in enumerate(photos)]}
    return c.post('/api/studs/china', data=data, content_type='multipart/form-data')


def test_several_gallery_photos_in_one_record(app, client, register_client):
    """Из галереи — несколько фото в одну запись («Да, сделай», 2026-12-22); повтор отправки — те же фото целиком."""
    shots = [JPEG + bytes([n]) for n in range(3)]
    rec = _post_many(client, *shots).get_json()['record']
    url = f'/api/studs/china/{rec["id"]}/photo'
    assert rec['photos'] == 3 and [client.get(url + s).data for s in ('', '/1', '/2')] == shots
    assert client.get(url + '/3').status_code == 404
    assert _post_many(client, *shots).get_json()['duplicate'] and len(_files(app)) == 3
    assert _post_many(client, *shots[:2]).get_json()['record']['photos'] == 2       # другой набор — другая запись
    for bad in ((JPEG, b'not an image'), [JPEG] * (st.PHOTOS_MAX + 1)):
        assert _post_many(client, *bad).status_code == 400
    assert len(_files(app)) == 5
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    assert admin.delete(f'/api/studs/china/{rec["id"]}').get_json()['status'] == 'success'
    assert len(_files(app)) == 2
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM stud_photo').fetchone()[0] == 1


def test_period_and_limit(client):
    for photo in (JPEG, PNG):
        _post(client, photo=photo)
    q = lambda s: _records(client, s)  # noqa: E731
    assert len(q('limit=1')['records']) == 1 and q('limit=1')['total'] == 2
    day = q('')['records'][0]['created_at'][:10]
    assert q(f'date_from={day}&date_to={day}')['total'] == 2 and q('date_to=2020-01-01')['total'] == 0
    assert q('q=' + VIN[-5:])['total'] == 2 and q('q=99999')['total'] == 0 and q('scheme=A13T')['total'] == 0
    assert client.get('/api/studs/china').status_code == 405                # отдельного списка нет — журнал один


def test_line_is_operator_line(app, register_client):
    c = register_client(department='Производство', login='op-cn@weldteam.kz')
    with _db(app) as con:
        con.execute("UPDATE worker SET stud_line='FL' WHERE login='op-cn@weldteam.kz'")
    r = _post(c)
    assert r.status_code == 200 and (r.get_json()['record']['line'], r.get_json()['record']['source_label']) == ('FL', 'BS')


def test_counted_with_all_defects(app, client):
    """«Не должно быть отдельно» (2026-12-22): журнал, «Аналитика», 3D, Excel и проценты считают их вместе со всеми."""
    from app.blueprints import stud_map
    from app.blueprints import stud_map3d as sm3
    _model(app, 'A13T')
    with _db(app) as con:
        con.execute("UPDATE worker SET stud_line='TRIM'")
    assert _post_record(client, stud_no=4021).get_json()['status'] == 'success'
    for photo in (JPEG, PNG):
        assert _post(client, photo=photo, scheme_code='A13T', category='bent').get_json()['status'] == 'success'
    seen = _records(client)
    assert seen['total'] == 3 and [bool(r.get('supplier')) for r in seen['records']].count(True) == 2
    assert {r['line'] for r in seen['records']} == {'TRIM'} and _records(client, 'status=new')['total'] == 3
    with app.test_request_context():
        assert len(sm3.journal_rows(0)) == 3
        rows = [r for r in stud_map.panel_data()['rows'] if r['location'] == 'FRONT FLOOR']
        assert [(r['location'], r['category'], r['source'], r['studs']) for r in rows] == [('FRONT FLOOR', 'Погнута', 'TRIM', 1)] * 2
    on_map = client.get('/studs/3d/data/A13T/defects.json').get_json()       # номера нет — на карте по станции
    assert on_map['rows'] == 3 and on_map['unnumbered']['FRONT FLOOR'] == 2
    book = openpyxl.load_workbook(io.BytesIO(client.get('/api/studs/export.xlsx').data))
    reg = [r for r in book['Реестр дефектов GA'].iter_rows(min_row=2, values_only=True) if r[2]]
    own = [r for r in reg if 'Поставщик/Китай' in r]
    assert len(reg) == 3 and len(own) == 2 and all('FRONT FLOOR' in r and 'Погнута / Bent' in r for r in own)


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
            con.execute("INSERT INTO stud_china (created_at, vin, vin_key, station, photo, source) "
                        "VALUES ('t','v','v','UB','p','GA')")
        mod.downgrade()
        assert not con.execute("SELECT name FROM sqlite_master WHERE name LIKE '%stud_china%'").fetchall()
        assert [tuple(r) for r in con.execute('SELECT * FROM stud_defect')] == old
        con.rollback()


def test_button_in_3d_then_area_category_photo(app, client):
    _model(app, 'A13T')
    # кнопка — внизу 3D («Записать»), до QR её нет; на странице — только когда 3D у машины нет
    go = '<button class="btn cngo" id="cnGo" type="button" hidden>Шпильки поставщика</button>'
    assert go in client.get('/studs/3d?ctx=record&lock=1').get_data(as_text=True)
    assert 'id="cnGo"' not in client.get('/studs/3d?ctx=analytics').get_data(as_text=True)
    assert 'id="cnGo"' not in client.get('/studs/3d').get_data(as_text=True)
    assert 'id="cnBtn" hidden>Шпильки поставщика</button>' in STUDS and STUDS.index('id="schemeCard"') < STUDS.index('id="cnBtn"')
    paint = STUDS_JS[STUDS_JS.index('function paintCnBtn()'):STUDS_JS.index('function startPhoto(')]
    assert 'const can = !!S.vinKey && !S.cn && !S.sels.length' in paint
    assert 'go.hidden = !(can && three);' in paint and "$('cnBtn').hidden = !can || three;" in paint
    card = STUDS[STUDS.index('id="cnCard"'):STUDS.index('id="carRecordsCard"')]
    assert card.index('id="cnPhotoBtn"') < card.index('id="cnGalleryBtn">🖼️ Выбрать из галереи</button>')      # как у обычной записи
    assert card.index('id="areaBtns"') < card.index('id="cnCatBtns"') < card.index('id="cnPhotoBtn"')   # вид дефекта — как у всех
    assert 'const three = !!sc && has3d() && !S.cn;' in STUDS_JS
    assert 'empty' not in client.get('/studs/3d?ctx=record&lock=1&empty=1').get_data(as_text=True)[:400]
    # без участка и вида дефекта фото не сделать; после отправки и при смене режима выбор снимается
    assert "forEach(id => { $(id).disabled = !S.area || !S.cat || sending; });" in STUDS_JS
    send = STUDS_JS[STUDS_JS.index('async function sendCn()'):STUDS_JS.index('async function send()')]
    assert '!S.area || !S.cat) return;' in send and "fd.append('station', S.area);" in send
    assert "fd.append('category', S.cat);" in send and "S.area = S.cat = '';" in send
    assert "Object.assign(S, { cn: on, area: ''," in STUDS_JS


def test_photo_never_goes_to_another_car():
    """Не ушедшее фото (нет связи) при новой машине забывается: иначе оно записалось бы с чужим VIN."""
    take = STUDS_JS[STUDS_JS.index('async function takeCar('):STUDS_JS.index('async function onQrFile')]
    new = STUDS_JS[STUDS_JS.index("$('newCarBtn').addEventListener"):STUDS_JS.index("$('mapNumsBtn').addEventListener")]
    assert 'pendingPhotos = null;' in take and 'pendingPhotos = null;' in new


def test_tab_is_a_filter_of_the_same_journal():
    """Вкладка остаётся рядом с GA и BS, но записи те же, что в «Все»: один список, один запрос."""
    assert 'data-tab="cn"' in STUDS and 'cn: r => !!r.supplier,' in STUDS_JS
    assert 'const rowsOf = tab => topRows().filter(LOG_TABS[tab]);' in STUDS_JS
    # нет только номера шпильки — ни столбца, ни его фильтра; источник виден, как у всех
    assert "const CN_NO = ['stud'];" in STUDS_JS and '.sp-log.cn [data-col=stud]{display:none}' in STUDS
    assert '.sp-log.cn [data-col=psrc]' not in STUDS and 'не входят' not in STUDS_JS
