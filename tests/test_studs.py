"""Вкладка «Шпильки»: каталог, VIN, запись оператора, разбор ИТО/УЗК, удаление, картинки схем, права."""
import io
import os
import re
import shutil
import sqlite3
import subprocess
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import openpyxl
import pytest

from app import stud_export
from app import studs as st

ROOT = Path(__file__).resolve().parents[1]
ADMIN_EMAIL = 'al.galimov@astana-motors.kz'
VIN = 'MXMDB21B9TK193362'                     # Chery Tiggo 4 (кузов T19) — с контрольной карты
TOP_QR = VIN + 'CRT19-BE4TD62NS-----|TC_KZ_E-KZ.0774.00047|CHERY_TIGGO_4|1798 кг|1044 кг|854 кг|'
# верхние QR с контрольных карт цеха (2026-11-12): Tiggo 2 Pro — схема A13T, CS55 Plus — CS55
T2P_QR = 'MXMDB21B1TK003922CRA13TBE4GC82NS-----BLCHW---|TC_KZ_E-KZ.0774.00037|CHERY_TIGGO2_PRO|1662 кг|977 кг|785 кг||'
CS55_QR = 'MXMASE2E1TK008261CHCS553JL7D72SC-----BL9MC---|TC KZ E-KZ.0774.00057|CHANGAN_CS55PLUS|1835 кг|991 кг|844 кг||'
JPEG = b'\xff\xd8\xff\xe0' + b'\x00' * 64      # достаточно сигнатуры: сервер смотрит содержимое
PNG = b'\x89PNG\r\n\x1a\n' + b'\x00' * 64
# внутренние номера (stud_no) по моделям; 0029 добавила A01 2093–2094 и A13T 4094–4095
BLOCKS = {'P01G': (1001, 1099), 'A01': (2001, 2094), 'CS55': (3001, 3042), 'A13T': (4001, 4095)}
SHOP_RANGES = {'P01G': (7011, 7120), 'A01': (6001, 6094), 'CS55': (8001, 8043), 'A13T': (278, 1105)}


def _db(app):
    con = sqlite3.connect(app.config['DB_PATH'])
    con.row_factory = sqlite3.Row
    return con


def _post_record(c, vin=VIN, scheme='A13T', stud_no=4021, photo=JPEG, name='p.jpg', card_qr=None, category='missing'):
    data = {'vin': vin, 'scheme_code': scheme, 'stud_no': str(stud_no)}
    if category is not None:
        data['category'] = category
    if card_qr is not None:
        data['card_qr'] = card_qr
    if photo is not None:
        data['photo'] = (io.BytesIO(photo), name)
    return c.post('/api/studs/records', data=data, content_type='multipart/form-data')


# ── каталог ──────────────────────────────────────────────────────────────────

def test_catalog_seeded_in_number_blocks(app):
    with _db(app) as con:
        schemes = {r['code'] for r in con.execute('SELECT code FROM stud_scheme')}
        assert schemes == set(BLOCKS)
        models = {r[0] for r in con.execute('SELECT model_code FROM model')}
        assert schemes <= models, 'код схемы = model.model_code'
        assert con.execute('SELECT COUNT(*) FROM stud_view').fetchone()[0] == 18
        rows = con.execute('SELECT s.stud_no, s.scheme_code, s.x, s.y, v.scheme_code AS vs '
                           'FROM stud s JOIN stud_view v ON v.view_key=s.view_key').fetchall()
    assert len(rows) == 330
    for r in rows:
        lo, hi = BLOCKS[r['scheme_code']]
        assert lo <= r['stud_no'] <= hi
        assert r['vs'] == r['scheme_code']
        assert 0 <= r['x'] <= 100 and 0 <= r['y'] <= 100
    counts = {}
    for r in rows:
        counts[r['scheme_code']] = counts.get(r['scheme_code'], 0) + 1
    assert counts == {'P01G': 99, 'A01': 94, 'CS55': 42, 'A13T': 95}


def test_shop_numbers(app):
    """0029: номер цеха у каждой шпильки, уникален, в диапазоне модели; повтор в Excel — со знаком «?»."""
    with _db(app) as con:
        rows = con.execute('SELECT stud_no, scheme_code, shop_no, view_key, part, colour FROM stud').fetchall()
        assert con.execute("SELECT COUNT(*) FROM pragma_index_list('stud') WHERE name='ux_stud_shop_no' "
                           "AND [unique]=1").fetchone()[0] == 1
    shop = {r['stud_no']: r['shop_no'] for r in rows}
    assert all(shop.values()) and len(set(shop.values())) == 330
    for r in rows:
        lo, hi = SHOP_RANGES[r['scheme_code']]
        assert lo <= int(r['shop_no'].rstrip('?')) <= hi, dict(r)
    assert sorted(v for v in shop.values() if v.endswith('?')) == ['6024?', '6055?', '7035?']
    # сверено глазами по чертежам: выноски арок Tank, пары колец Tiggo, сдвинутые кружки боков Tiggo
    assert {k: shop[k] for k in (1052, 1068, 4058, 4059, 4060, 4061, 4088, 3001)} == {
        1052: '7086', 1068: '7109', 4058: '774', 4059: '768', 4060: '775', 4061: '769', 4088: '837', 3001: '8001'}
    assert (shop[1014], shop[1049], shop[2093], shop[2032]) == ('7035', '7035?', '6024', '6024?')
    new = {r['stud_no']: (r['view_key'], r['part'], r['colour']) for r in rows if r['stud_no'] in (2093, 2094, 4094, 4095)}
    assert new == {2093: ('A01-ec-in', '09170071', 'blue'), 2094: ('A01-ec-in', '09170071', 'blue'),
                   4094: ('A13T-top', 'N90068401', 'yellow'), 4095: ('A13T-top', 'N90068401', 'yellow')}


def test_shop_numbers_not_overwritten_on_rerun(app):
    """Повторный прогон данных 0029 не затирает номер, поправленный позже (правки цеха важнее)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location('m0029', ROOT / 'migrations/versions/0029_stud_shop_numbers.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    with _db(app) as con:
        con.execute("UPDATE stud SET shop_no='7034' WHERE stud_no=1049")
        mod.apply_shop_numbers(con.execute, mod.load_data())
        assert con.execute('SELECT shop_no FROM stud WHERE stud_no=1049').fetchone()[0] == '7034'
        assert con.execute('SELECT COUNT(*) FROM stud').fetchone()[0] == 330


def _migration(name):
    import importlib.util
    spec = importlib.util.spec_from_file_location(name, ROOT / f'migrations/versions/{name}.py')
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_cs55_stations_from_register(app):
    """0035: у всех 42 шпилек CS55 своя станция по нумерации цеха (Time Analysis: EC-10 1, FF-30 11, RF-60 18)."""
    with _db(app) as con:
        rows = con.execute("SELECT shop_no, station FROM stud WHERE scheme_code='CS55'").fetchall()
    st_of = {r['shop_no']: r['station'] for r in rows}
    assert len(st_of) == 42 and all(st_of.values())
    counts = {}
    for v in st_of.values():
        counts[v] = counts.get(v, 0) + 1
    assert counts == {'ENGINE COMP': 1, 'FRONT FLOOR': 11, 'REAR FLOOR': 18, 'WHEEL HOUSE': 12}
    # на стыке переднего и заднего пола — по номеру, а не по зоне 3D; арки — обе стороны
    assert (st_of['8001'], st_of['8012'], st_of['8013'], st_of['8018'], st_of['8019'], st_of['8030']) == (
        'ENGINE COMP', 'FRONT FLOOR', 'REAR FLOOR', 'REAR FLOOR', 'REAR FLOOR', 'REAR FLOOR')
    assert st_of['8031'] == st_of['8043'] == 'WHEEL HOUSE' and '8037' not in st_of


def test_cs55_stations_signed_in_change_log(app):
    """На сервере аудит уже включён: правки 0035 видны в Журнале правок с подписью миграции."""
    mod = _migration('0035_stud_cs55_stations')
    with _db(app) as con:
        con.execute("UPDATE stud SET station=NULL WHERE scheme_code='CS55'")         # как до 0035
        mod.signed(con.execute, '0035', lambda: mod.apply_stations(con.execute, mod.load_data()))
        rows = con.execute("SELECT author, batch_id FROM change_log WHERE author='миграция 0035'").fetchall()
        assert con.execute("SELECT COUNT(*) FROM stud WHERE scheme_code='CS55' AND station IS NULL").fetchone()[0] == 0
    assert len(rows) == 42 and {r['batch_id'] for r in rows} == {'migration-0035'}


def test_cs55_station_set_by_hand_not_overwritten(app):
    """Повтор данных 0035 не затирает станцию, поправленную руками."""
    mod = _migration('0035_stud_cs55_stations')
    with _db(app) as con:
        con.execute("UPDATE stud SET station='BODY SIDE' WHERE scheme_code='CS55' AND shop_no='8031'")
        mod.apply_stations(con.execute, mod.load_data())
        assert con.execute("SELECT station FROM stud WHERE scheme_code='CS55' AND shop_no='8031'").fetchone()[0] == 'BODY SIDE'


def test_stick_category_is_called_neprovar(app):
    """Вид дефекта «stick» на кнопке — «Непровар» (в реестре цеха «Склейка / Stick Weld» — это непровар) и стоит
    сразу после «Отсутствует»: так и в кнопках «Записать», и в списках «Журнала»."""
    assert st.CATEGORIES['stick'] == 'Непровар'
    assert list(st.CATEGORIES) == ['missing', 'stick', 'broken', 'torn', 'bent', 'shifted']
    with open(os.path.join(app.static_folder, 'studs.js'), encoding='utf-8') as f:
        assert "const CAT_ORDER = ['missing', 'stick', 'broken', 'torn', 'bent', 'shifted'];" in f.read()


def test_catalog_api(client):
    d = client.get('/api/studs/catalog').get_json()
    assert [s['code'] for s in d['schemes']] == ['P01G', 'A01', 'CS55', 'A13T']
    assert len(d['studs']) == 330
    by_no = {s['stud_no']: s for s in d['studs']}
    assert by_no[1052]['label'] == '7086' and by_no[1049]['label'] == '7035?'
    assert all(not v['has_image'] for s in d['schemes'] for v in s['views'])
    assert d['categories']['missing'] == 'Отсутствует'
    assert d['can_review'] is True            # тест-клиент — WeldTeam


# ── VIN ──────────────────────────────────────────────────────────────────────

def test_vin_helpers():
    assert st.vin_from_qr(VIN) == VIN                       # нижний QR — ровно VIN
    assert st.vin_from_qr(TOP_QR) == VIN                    # верхний — VIN + комплектация
    assert st.vin_from_qr('hello') is None
    assert st.vin_key(' mxmdb21b9tk-193362 ') == VIN        # рабочий ключ; сырое не меняем
    assert st.is_valid_vin(VIN)
    assert not st.is_valid_vin('MXMDB21B9TK19336')          # 16 знаков
    assert not st.is_valid_vin('MXMDB21B9TK19336O')         # O в VIN не бывает
    assert st.vin_prefix(VIN) == 'MXMDB21B'


def test_vin_lookup_learns_scheme_from_first_record(client):
    assert client.get('/api/studs/vin?vin=123').status_code == 400
    r = client.get('/api/studs/vin?vin=' + VIN.lower()).get_json()
    assert r['vin_key'] == VIN and r['scheme_code'] is None
    assert _post_record(client).get_json()['status'] == 'success'
    other = 'MXMDB21B9TK000001'                             # та же модель, другая машина
    assert client.get('/api/studs/vin?vin=' + other).get_json()['scheme_code'] == 'A13T'


# ── модель по верхнему QR карты ──────────────────────────────────────────────

def test_parse_card_qr():
    assert st.parse_card_qr(TOP_QR) == {'vin': VIN, 'model_token': 'CHERY_TIGGO_4'}   # верхний: VIN + модель
    # реальный текст с телефона (2026-11-12): «ТС» кириллицей и «||» в конце — модель всё равно 3-е поле
    real = VIN + 'CRT19-BE4TD62NS-----|ТС_KZ_E-KZ.0774.00047|CHERY_TIGGO_4|1798 кг|1044 кг|854 кг||'
    assert st.parse_card_qr(real) == {'vin': VIN, 'model_token': 'CHERY_TIGGO_4'}
    assert st.parse_card_qr(VIN) == {'vin': VIN, 'model_token': None}                 # нижний: только VIN
    assert st.parse_card_qr('hello|x|tank 300') == {'vin': None, 'model_token': 'TANK_300'}   # без VIN сервер откажет
    assert st.parse_card_qr('hello|x|y')['model_token'] is None                       # 1 знак — не модель
    assert st.parse_card_qr(VIN + 'X|TC|haval jolion |1 кг|')['model_token'] == 'HAVAL_JOLION'
    assert st.parse_card_qr(VIN + 'X|TC|<script>|')['model_token'] is None             # мусор моделью не считаем


def test_vin_lookup_by_top_qr_opens_scheme(client):
    look = lambda qr: client.get('/api/studs/vin', query_string={'qr': qr}).get_json()  # noqa: E731
    r = look(T2P_QR)
    assert (r['vin'], r['model_token']) == ('MXMDB21B1TK003922', 'CHERY_TIGGO2_PRO')
    assert (r['scheme_code'], r['scheme_source'], r['no_scheme']) == ('A13T', 'qr', False)   # сразу, без выбора
    assert (look(CS55_QR)['scheme_code'], look(CS55_QR)['scheme_source']) == ('CS55', 'qr')
    r = look(VIN)                                                                     # нижний QR — только VIN
    assert r['model_token'] is None and r['scheme_source'] is None
    assert client.get('/api/studs/vin', query_string={'qr': 'https://example.kz'}).status_code == 400


def test_scheme_by_model_name():
    schemes = [('P01G', 'Tank 300'), ('A01', 'Haval Jolion'), ('CS55', 'Changan CS55 Plus'), ('A13T', 'Chery Tiggo 2 Pro')]
    f = lambda t: st.scheme_by_model_name(t, schemes)  # noqa: E731
    assert f('HAVAL_JOLION') == 'A01' and f('TANK_300') == 'P01G' and f('GWM_TANK_300') == 'P01G'   # марка спереди — ок
    assert f('CHANGAN_CS55PLUS') == 'CS55' and f('CHERY_TIGGO2_PRO') == 'A13T'
    assert f('NEW_MODEL_X') is None and f('HAVAL_JOLION_PRO') is None and f('') is None and f(None) is None
    assert st.scheme_by_model_name('GWM_TANK_300', schemes + [('X1', 'GWM Tank 300')]) is None   # две схемы — выбирают руками


def test_vin_lookup_opens_scheme_by_model_name_without_choice(client):
    """HAVAL_JOLION в списке моделей нет, но это название схемы на сайте — схема открывается сразу."""
    qr = 'LGWEF6A57MH000003' + 'GW-A01-TEST|TC_KZ_E-KZ.0000.00002|HAVAL_JOLION|1500 кг|'
    r = client.get('/api/studs/vin', query_string={'qr': qr}).get_json()
    assert (r['model_token'], r['scheme_code'], r['scheme_source'], r['no_scheme']) == ('HAVAL_JOLION', 'A01', 'qr', False)
    qr = 'LGWEF6A57MH000004' + 'GW-P01-TEST|TC_KZ_E-KZ.0000.00003|GWM TANK 300|2500 кг|'
    assert client.get('/api/studs/vin', query_string={'qr': qr}).get_json()['scheme_code'] == 'P01G'


def test_studs_page_installs_as_home_screen_app(app, client):
    """«На экран Домой»: «Шпильки» открываются как приложение — без панелей браузера (на iPhone иначе нельзя)."""
    import json
    html = client.get('/studs').get_data(as_text=True)
    assert '<link rel="manifest" href="/static/studs-app.json">' in html
    assert '<meta name="apple-mobile-web-app-capable" content="yes">' in html and 'href="/static/icons/studs-180.png"' in html
    r = client.get('/static/studs-app.json')
    assert r.status_code == 200
    m = json.loads(r.get_data(as_text=True))
    assert (m['start_url'], m['scope'], m['display']) == ('/studs', '/', 'standalone')
    for icon in m['icons']:
        assert os.path.isfile(os.path.join(app.static_folder, icon['src'].removeprefix('/static/')))
    assert os.path.isfile(os.path.join(app.static_folder, 'icons', 'studs-180.png'))


def test_one_photo_records_each_picked_stud(app, client):
    """Несколько шпилек за раз: страница шлёт по записи на шпильку с тем же фото и видом — каждая записана."""
    vin = 'LGWEF6A57MH000005'
    ids = [_post_record(client, vin=vin, scheme='A01', stud_no=no).get_json()['record']['id'] for no in (2001, 2002)]
    assert len(set(ids)) == 2
    recs = client.get('/api/studs/records', query_string={'vin': vin}).get_json()['records']
    assert sorted(r['stud_no'] for r in recs) == [2001, 2002]


def test_tiggo4_has_no_scheme_and_is_not_learned(client):
    """Tiggo 4 (T19) — модель известна, схемы шпилек нет. Подсказки по началу VIN нет (у Tiggo 4 и
    Tiggo 2 Pro оно одинаковое), а ручной выбор оператора не привязывает Tiggo 4 к чужой схеме."""
    assert _post_record(client, vin='MXMDB21B1TK003922', card_qr=T2P_QR).get_json()['status'] == 'success'
    r = client.get('/api/studs/vin', query_string={'qr': TOP_QR}).get_json()
    assert (r['model_token'], r['scheme_code'], r['scheme_source'], r['no_scheme']) == ('CHERY_TIGGO_4', None, None, True)
    assert _post_record(client, card_qr=TOP_QR).get_json()['status'] == 'success'     # оператор выбрал A13T вручную
    tokens = {t['token']: t['scheme_code'] for t in client.get('/api/studs/catalog').get_json()['model_tokens']}
    assert tokens['CHERY_TIGGO_4'] is None                                          # не «научился»


def test_a13t_scheme_is_tiggo2_pro(client):
    schemes = {s['code']: s['title'] for s in client.get('/api/studs/catalog').get_json()['schemes']}
    assert schemes['A13T'] == 'Chery Tiggo 2 Pro'                                   # код комплектации CRA13T…


def test_unknown_model_from_qr_learned_from_first_record(app, client):
    """Незнакомую модель из QR оператор выбирает один раз — первая запись её запоминает,
    следующая машина этой модели открывает схему сама. Сырой текст QR — в записи."""
    vin = 'LGWEF6A57MH000001'
    qr = vin + 'XX01-TEST|TC_KZ_E-KZ.0000.00001|NEW_MODEL_X|1500 кг|'                # выдуманная модель
    r = client.get('/api/studs/vin', query_string={'qr': qr}).get_json()
    assert r['model_token'] == 'NEW_MODEL_X' and r['scheme_code'] is None and not r['no_scheme']
    res = _post_record(client, vin=vin, scheme='A01', stud_no=2001, card_qr=qr).get_json()
    assert res['status'] == 'success'
    other = 'LGWEF6A57MH000002' + qr[17:]                                            # другая машина той же модели
    r = client.get('/api/studs/vin', query_string={'qr': other}).get_json()
    assert r['scheme_code'] == 'A01' and r['scheme_source'] == 'qr'
    with _db(app) as con:
        assert con.execute('SELECT card_qr FROM stud_defect WHERE id=?', (res['record']['id'],)).fetchone()[0] == qr


def test_card_qr_must_match_vin(client):
    r = _post_record(client, card_qr='LVVDB21B9TC193362|x|CHERY_TIGGO_4|')            # QR другой машины
    assert r.status_code == 400 and 'не совпадает' in r.get_json()['message']
    assert _post_record(client, card_qr=TOP_QR).get_json()['status'] == 'success'


def test_model_tokens_admin(client, register_client):
    tokens = {t['token']: t['scheme_code'] for t in client.get('/api/studs/catalog').get_json()['model_tokens']}
    assert tokens == {'CHERY_TIGGO2_PRO': 'A13T', 'CHANGAN_CS55PLUS': 'CS55',      # задано миграцией 0031
                      'CHERY_TIGGO_4': None}                                        # известна, схемы нет
    prod = register_client(department='Производство', login='tok_prod@x.kz')
    assert prod.get('/api/studs/catalog').get_json()['model_tokens'] == []           # список — только WeldTeam
    assert prod.delete('/api/studs/model-tokens/CHERY_TIGGO2_PRO').status_code == 403
    assert client.delete('/api/studs/model-tokens/CHERY_TIGGO2_PRO').get_json()['status'] == 'success'
    assert client.delete('/api/studs/model-tokens/CHERY_TIGGO2_PRO').status_code == 404
    r = client.get('/api/studs/vin', query_string={'qr': T2P_QR}).get_json()
    assert (r['model_token'], r['scheme_code'], r['scheme_source']) == ('CHERY_TIGGO2_PRO', 'A13T', 'qr')  # по названию схемы


# ── запись оператора ─────────────────────────────────────────────────────────

def test_create_record_keeps_raw_vin_and_saves_photo(app, client):
    raw = 'mxmdb21b9tk193362'
    res = _post_record(client, vin=raw).get_json()
    assert res['status'] == 'success'
    rec = res['record']
    assert rec['vin'] == raw and rec['vin_key'] == VIN       # сырое как ввели + рабочий ключ
    assert rec['stud_no'] == 4021 and rec['scheme_code'] == 'A13T' and rec['has_photo']
    assert rec['stud_label'] == '300' and res['message'] == 'Записано: шпилька 300'   # людям — номер цеха
    with _db(app) as con:
        photo = con.execute('SELECT photo FROM stud_defect WHERE id=?', (rec['id'],)).fetchone()['photo']
    path = Path(app.config['DB_PATH']).parent / 'uploads' / 'studs' / 'photos' / photo
    assert path.is_file() and path.read_bytes() == JPEG
    assert client.get(f"/api/studs/records/{rec['id']}/photo").status_code == 200


@pytest.mark.parametrize('kw, msg', [
    ({'photo': None}, 'фото'),
    ({'photo': b'not an image at all'}, 'снимок'),
    ({'vin': 'ABC'}, 'VIN'),
    ({'stud_no': 1001}, 'не с этой схемы'),        # шпилька Tank на схеме Tiggo
    ({'stud_no': 9999}, 'Нет такой шпильки'),
])
def test_create_record_validation(client, kw, msg):
    r = _post_record(client, **kw)
    assert r.status_code == 400
    assert msg in r.get_json()['message']


def test_duplicate_within_window_is_not_a_new_record(app, client):
    first = _post_record(client).get_json()
    again = _post_record(client).get_json()
    assert again['duplicate'] is True and again['record']['id'] == first['record']['id']
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM stud_defect').fetchone()[0] == 1
        con.execute("UPDATE stud_defect SET created_at='2020-01-01T08:00:00'")
    assert _post_record(client).get_json().get('duplicate') is None   # окно прошло — новая запись


def test_png_photo_accepted(client):
    assert _post_record(client, photo=PNG, name='x.png').get_json()['status'] == 'success'


# ── журнал и разбор ──────────────────────────────────────────────────────────

def test_records_filters(client):
    _post_record(client, stud_no=4021)
    _post_record(client, stud_no=4030)
    _post_record(client, vin='LVVDB21B9TC193362', stud_no=4030)
    q = lambda s: client.get('/api/studs/records?' + s).get_json()['records']  # noqa: E731
    assert len(q('status=all')) == 3
    assert {r['stud_no'] for r in q('q=300')} == {4021}              # поиск по номеру цеха
    assert q('q=4021') == []                                        # внутренний номер людям не виден
    assert len(q('vin=' + VIN)) == 2
    assert len(q('q=LVVDB')) == 1
    assert len(q('scheme=A01')) == 0
    _post_record(client, scheme='P01G', stud_no=1014)                # 7035
    _post_record(client, scheme='P01G', stud_no=1049)                # 7035? — повтор в Excel цеха
    assert {r['stud_label'] for r in q('q=7035')} == {'7035', '7035?'}
    assert {r['stud_label'] for r in q('q=7035%3F')} == {'7035', '7035?'}


def test_records_carry_register_columns(client):
    """Столбцы реестра цеха (Excel) — в каждой записи журнала и теми же словами, что в выгрузке."""
    rec = _post_record(client, category='broken').get_json()['record']
    day = datetime.fromisoformat(rec['created_at']).date()
    assert rec['week'] == stud_export.week_key(day) and rec['model'] == 'A13T'
    assert rec['probable_source'] is None and rec['probable_source_label'] == 'Цех сборки'   # не выбран — обычный для вида
    other = _post_record(client, stud_no=4030, category='stick').get_json()['record']
    assert other['probable_source_label'] == 'Кузовной цех'
    jolion = _post_record(client, vin='LGWEF7A53TH100001', scheme='P01G', stud_no=1014).get_json()['record']
    assert jolion['model'] == 'P01'                                  # код модели — как в реестре
    row = stud_export._row({'created_at': rec['created_at'], 'stud': rec['stud_label'], 'station': 'UNDERBODY', 'vin_key': rec['vin_key'],
                            'model': rec['model'], 'category': 'broken', 'operator': '', 'photo': None}, False)
    assert (row['week'], row['source'], row['station']) == (rec['week'], rec['probable_source_label'], 'UB')


def test_probable_source_is_chosen_at_review(client, register_client):
    """Источник выбирают при разборе (просьба 2026-12-22): список — как в реестре; «не выбран» — снова обычный для
    вида; страница, открытая до обновления сайта, поля не шлёт — выбранное не стирается."""
    rid = _post_record(client, category='broken').get_json()['record']['id']
    save = lambda who, **kw: who.patch(f'/api/studs/records/{rid}', json=kw)  # noqa: E731
    uzk, prod = register_client(department='ОТК'), register_client(department='Производство')
    assert save(prod, category='broken', probable_source='supplier').status_code == 403
    assert save(uzk, category='broken', probable_source='zzz').status_code == 400
    rec = save(uzk, category='broken', probable_source='supplier').get_json()['record']
    assert (rec['probable_source'], rec['probable_source_label']) == ('supplier', 'Поставщик/Китай') and rec['reviewed_at']
    rec = save(uzk, category='torn', comment='скол').get_json()['record']
    assert rec['probable_source'] == 'supplier'
    book = openpyxl.load_workbook(io.BytesIO(client.get('/api/studs/export.xlsx').data), data_only=True)
    assert book['Без участка'].cell(2, 11).value == 'Поставщик/Китай'       # выгрузка — тот же источник
    rec = save(uzk, category='torn', probable_source='').get_json()['record']
    assert rec['probable_source'] is None and rec['probable_source_label'] == 'Цех сборки'


def test_probable_source_window_and_catalog(client):
    cat = client.get('/api/studs/catalog').get_json()
    assert cat['probable_sources'] == st.PROBABLE_SOURCES
    for line in ('FL', ''):                                          # подсказка окна — то же правило, что в выгрузке
        assert cat['auto_sources'][line] == {c: stud_export.probable_source(c, line) for c in ('', *st.CATEGORIES)}
    page = client.get('/studs').get_data(as_text=True)
    assert '<label class="lbl" for="revPsrc">Предполагаемый источник</label><select id="revPsrc">' in page
    js = (ROOT / 'app' / 'static' / 'studs.js').read_text(encoding='utf-8')
    assert "SRC_ORDER = [" + ', '.join(f"'{k}'" for k in st.PROBABLE_SOURCES) + ']' in js     # порядок — как в реестре
    assert "CAT_ORDER = [" + ', '.join(f"'{k}'" for k in st.CATEGORIES) + ']' in js
    assert "$('revCat').addEventListener('change', showAutoSource);" in js and "probable_source: $('revPsrc').value" in js


def test_probable_source_migration_keeps_records(app, client):
    """0040 только добавляет колонку: повтор безвреден, записи и выбранный источник не меняются."""
    rid = _post_record(client).get_json()['record']['id']
    client.patch(f'/api/studs/records/{rid}', json={'category': 'missing', 'probable_source': 'paint'})
    mod = _migration('0040_stud_probable_source')
    ran = []
    with _db(app) as con:
        before = [tuple(r) for r in con.execute('SELECT * FROM stud_defect')]
        mod.op = SimpleNamespace(get_bind=lambda: SimpleNamespace(exec_driver_sql=con.execute), execute=ran.append)
        mod.upgrade()
        mod.downgrade()
        assert ran == [] and [tuple(r) for r in con.execute('SELECT * FROM stud_defect')] == before


def test_photo_opens_large_and_zooms(client):
    """Фото дефекта (просьба 2026-12-22) открывается крупно из окна записи и из таблицы: пальцами, колесом, двойным нажатием; закрыть — ✕ и Esc.
    Скрипт — до studs.js: «назад» закрывает сначала фото, карточка под ним остаётся."""
    page = client.get('/studs').get_data(as_text=True)
    assert page.index('/static/photo-zoom.js?v=') < page.index('/static/studs.js?v=')
    assert 'id="revPhotoBtn" aria-label="Открыть фото крупно"' in page
    assert re.search(r'\.pz\{[^}]*touch-action:none', page)                    # страница под фото не увеличивается
    assert re.search(r'\.pz-x\{[^}]*width:48px;height:48px', page)                   # кнопка — под палец
    js = (ROOT / 'app' / 'static' / 'studs.js').read_text(encoding='utf-8')
    assert "e.target.matches('.sp-thumb:only-child')) { PhotoZoom.open(" in js and "$('revPhotoBtn').addEventListener('click', () => PhotoZoom.open(" in js
    zoom = client.get('/static/photo-zoom.js').get_data(as_text=True)
    for part in ("addEventListener('wheel'", 'passive: false', "addEventListener('cancel'", 'e.stopImmediatePropagation()', 's > 1 ? 1 / s : TAP_ZOOM', 'Закрыть фото'):
        assert part in zoom, part


def test_record_card_is_short_and_close_is_always_seen(client):
    """Карточка записи (просьба 2026-12-22): ✕ не уезжает при прокрутке, на компьютере фото слева, данные справа, кнопки
    «Удалить» и «Сохранить» — всегда внизу окна."""
    page = client.get('/studs').get_data(as_text=True)
    head = re.search(r'#revDlg \.dh,#volDlg \.dh,#expDlg \.dh,#regDlg \.dh,#repDlg \.dh\{([^}]*)\}', page).group(1)
    assert 'position:sticky;top:0' in head and 'background:var(--card)' in head            # под шапкой ничего не просвечивает
    foot = re.search(r'#revDlg \.df\{([^}]*)\}', page).group(1)
    assert 'position:sticky;bottom:0' in foot and 'background:var(--card)' in foot
    card = page[page.index('<dialog id="revDlg"'):page.index('<dialog id="volDlg"')]
    photo, text, buttons = card.index('class="rev-ph"'), card.index('class="rev-tx"'), card.index('class="df" id="revFoot"')
    assert photo < card.index('id="revPhotoBtn"') < card.index('id="revPhotos"') < text
    assert text < card.index('id="revInfo"') < card.index('id="revForm"') < card.index('id="revStatus"') < buttons
    assert buttons < card.index('id="revDelete"') < card.index('id="revSave"')
    assert re.search(r'@media\(min-width:760px\)\{[^@]*#revDlg\.with-photo \.db\{display:grid', page)
    js = (ROOT / 'app' / 'static' / 'studs.js').read_text(encoding='utf-8')
    assert "dlg.classList.toggle('with-photo', !!rec.has_photo);" in js                       # без фото — одна колонка
    assert "$('revFoot').hidden = $('revSave').hidden && $('revDelete').hidden;" in js        # нечего нажать — нет и полосы
    assert '`Шпилька ${rec.stud_label} · ${model}`' in js


def _post_photos(c, *photos, **over):
    data = {'vin': VIN, 'scheme_code': 'A13T', 'stud_no': '4021', 'category': 'missing', **over,
            'photo': [(io.BytesIO(p), f'{i}.jpg') for i, p in enumerate(photos)]}
    return c.post('/api/studs/records', data=data, content_type='multipart/form-data')


def test_several_gallery_photos_in_one_record(app, client, register_client):
    """Из галереи можно отметить несколько фото (просьба 2026-12-22): все в одной записи, первое — как раньше
    (таблица, Excel), остальные открываются в окне записи; удаляются вместе с записью."""
    shots = [JPEG + bytes([n]) for n in range(3)]
    rec = _post_photos(client, *shots).get_json()['record']
    assert rec['photos'] == 3 and rec['has_photo'] and 'more_photos' not in rec
    url = f"/api/studs/records/{rec['id']}/photo"
    assert [client.get(url + s).data for s in ('', '/1', '/2')] == shots
    assert client.get(url + '/3').status_code == 404
    assert _post_record(client, stud_no=4030).get_json()['record']['photos'] == 1
    folder = Path(app.config['DB_PATH']).parent / 'uploads' / 'studs' / 'photos'
    assert len(list(folder.iterdir())) == 4
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    assert admin.delete(f"/api/studs/records/{rec['id']}").get_json()['status'] == 'success'
    assert len(list(folder.iterdir())) == 1
    with _db(app) as con:
        assert con.execute('SELECT COUNT(*) FROM stud_photo').fetchone()[0] == 0


def test_bad_or_too_many_photos_leave_nothing(app, client):
    """Одно из фото не снимок или их больше предела — не записано ничего, файлов не осталось."""
    r = _post_photos(client, JPEG, b'not an image at all')
    assert r.status_code == 400 and 'снимок' in r.get_json()['message']
    r = _post_photos(client, *[JPEG] * (st.PHOTOS_MAX + 1))
    assert r.status_code == 400 and f'не больше {st.PHOTOS_MAX}' in r.get_json()['message']
    assert client.get('/api/studs/records').get_json()['records'] == []
    folder = Path(app.config['DB_PATH']).parent / 'uploads' / 'studs' / 'photos'
    assert not folder.is_dir() or not list(folder.iterdir())


def test_stud_photo_migration_is_idempotent(app, client):
    """0042: новая пустая таблица — повтор безвреден, откат убирает её с триггерами, записи и первое фото на месте."""
    rec = _post_photos(client, JPEG, PNG).get_json()['record']
    from alembic.migration import MigrationContext
    from alembic.operations import Operations
    from sqlalchemy import create_engine, text
    mod = _migration('0042_stud_photos')
    assert (mod.revision, mod.down_revision) == ('0042', '0041')
    with create_engine('sqlite:///' + app.config['DB_PATH']).connect() as con, Operations.context(MigrationContext.configure(con)):
        mod.upgrade()
        assert con.execute(text('SELECT COUNT(*) FROM stud_photo')).scalar() == 1
        mod.downgrade()
        assert not con.execute(text("SELECT name FROM sqlite_master WHERE name LIKE '%stud_photo%'")).fetchall()
        assert con.execute(text('SELECT photo FROM stud_defect WHERE id=:i'), {'i': rec['id']}).scalar()
        con.rollback()


def test_gallery_is_a_button_under_the_camera(client):
    """«Выбрать из галереи» — кнопка под камерой, одна и для одного, и для нескольких фото; до вида дефекта выключена."""
    page = client.get('/studs').get_data(as_text=True)
    sheet = page[page.index('id="sheet"'):page.index('id="fileQrCam"')]
    assert sheet.index('id="photoBtn"') < sheet.index('id="photoGalleryBtn" disabled>🖼️ Выбрать из галереи</button>')
    js = (ROOT / 'app' / 'static' / 'studs.js').read_text(encoding='utf-8')
    assert 'id="filePhotoGal" accept="image/*" multiple hidden>' in page and "photos.forEach(f => fd.append('photo', f));" in js
    assert client.get('/api/studs/catalog').get_json()['photos_max'] == st.PHOTOS_MAX


def test_records_say_how_many_there_are(client):
    """Загружены не все записи — журнал говорит, сколько их всего; фильтр периода действует и на это число."""
    for no in (4021, 4030, 4032):
        assert _post_record(client, stud_no=no).get_json()['status'] == 'success'
    q = lambda s: client.get('/api/studs/records?' + s).get_json()  # noqa: E731
    r = q('status=all&limit=2')
    assert len(r['records']) == 2 and r['total'] == 3
    assert q('status=all')['total'] == 3 and q('q=300&limit=1')['total'] == 1
    assert q('date_to=2020-01-01&limit=1') == {'status': 'success', 'records': [], 'total': 0}


def test_defect_type_required_and_chosen_before_photo(client):
    """Вид дефекта оператор выбирает до фото: без него (или с чужим кодом) запись не принимается;
    с ним — сразу в записи и в «Журнале», но «не разобрано», пока ИТО/УЗК не проверили по фото."""
    for bad in (None, '', 'zzz'):
        r = _post_record(client, category=bad)
        assert r.status_code == 400 and 'вид дефекта' in r.get_json()['message']
    rec = _post_record(client, category='bent').get_json()['record']
    assert rec['category'] == 'bent' and rec['category_label'] == 'Погнута' and rec['reviewed_at'] is None
    new = client.get('/api/studs/records?status=new').get_json()['records']
    assert [x['id'] for x in new] == [rec['id']]                    # в очереди разбора — с видом дефекта


def test_review_by_uzk_and_forbidden_for_production(client, register_client):
    rid = _post_record(client).get_json()['record']['id']
    prod = register_client(department='Производство')
    r = prod.patch(f'/api/studs/records/{rid}', json={'category': 'missing'})
    assert r.status_code == 403
    uzk = register_client(department='ОТК')
    assert uzk.patch(f'/api/studs/records/{rid}', json={'category': 'zzz'}).status_code == 400
    res = uzk.patch(f'/api/studs/records/{rid}', json={'category': 'missing', 'comment': 'нет'}).get_json()
    assert res['status'] == 'success'
    rec = res['record']
    assert rec['category'] == 'missing' and rec['category_label'] == 'Отсутствует'
    assert rec['reviewed_at'] and rec['reviewer']
    assert client.get('/api/studs/records?status=new').get_json()['records'] == []
    cleared = uzk.patch(f'/api/studs/records/{rid}', json={}).get_json()['record']
    assert cleared['category'] is None and cleared['reviewed_at'] is None



# ── источник: участок оператора (BS / GA, в базе — FL / TRIM) ───────────────

def _uid(app, login):
    with _db(app) as con:
        return con.execute('SELECT UniqueID FROM worker WHERE login=?', (login,)).fetchone()[0]


def test_source_is_operator_line(app, register_client):
    """Источник записи — участок оператора: BS или GA (в базе — FL и TRIM), ставит админ на «Пользователях». Новая запись
    запоминает участок на момент записи; запись, сделанная до участка, показывает текущий участок оператора;
    разбор источник не меняет."""
    admin = register_client(login=app.config['ADMIN_EMAIL'])
    op = register_client(department='Производство', login='fl-operator@weldteam.kz')
    uid = _uid(app, 'fl-operator@weldteam.kz')
    old = _post_record(op).get_json()['record']                     # участка ещё нет
    assert old['source_label'] == ''
    assert admin.put(f'/api/admin/users/{uid}', json={'stud_line': 'FL'}).status_code == 200
    users = {u['UniqueID']: u for u in admin.get('/api/admin/users').get_json()['users']}
    assert users[uid]['stud_line'] == 'FL'
    assert admin.get('/api/admin/users').get_json()['stud_lines'] == {'FL': 'BS', 'TRIM': 'GA'}
    new = _post_record(op, vin='MXMDB21B9TK193363').get_json()['record']
    assert new['source_label'] == 'BS'
    with _db(app) as con:
        assert con.execute('SELECT source FROM stud_defect WHERE id=?', (new['id'],)).fetchone()[0] == 'FL'
        assert con.execute('SELECT source FROM stud_defect WHERE id=?', (old['id'],)).fetchone()[0] is None
    recs = {r['id']: r for r in op.get('/api/studs/records').get_json()['records']}
    assert recs[old['id']]['source_label'] == 'BS'                  # старая — по текущему участку оператора
    assert admin.put(f'/api/admin/users/{uid}', json={'stud_line': 'TRIM'}).status_code == 200
    recs = {r['id']: r for r in op.get('/api/studs/records').get_json()['records']}
    assert recs[new['id']]['source_label'] == 'BS' and recs[old['id']]['source_label'] == 'GA'
    uzk = register_client(department='ОТК')
    rev = uzk.patch(f'/api/studs/records/{new["id"]}', json={'category': 'bent', 'source': 'body'}).get_json()
    assert rev['status'] == 'success' and rev['record']['source_label'] == 'BS'      # разбор источник не трогает
    assert admin.put(f'/api/admin/users/{uid}', json={'stud_line': None}).status_code == 200
    assert {r['id']: r for r in op.get('/api/studs/records').get_json()['records']}[old['id']]['source_label'] == ''


def test_stud_line_admin_only_and_validated(app, register_client):
    """Участок шпилек ставит только админ (как роль на участке), значения — BS или GA."""
    admin = register_client(login=app.config['ADMIN_EMAIL'])
    op = register_client(department='Производство', login='op-line@weldteam.kz')
    uid = _uid(app, 'op-line@weldteam.kz')
    assert op.put(f'/api/admin/users/{uid}', json={'stud_line': 'FL'}).status_code == 403
    r = admin.put(f'/api/admin/users/{uid}', json={'stud_line': 'PAINT'})
    assert r.status_code == 400 and 'BS или GA' in r.get_json()['message']
    with _db(app) as con:
        assert con.execute('SELECT stud_line FROM worker WHERE UniqueID=?', (uid,)).fetchone()[0] is None


def test_old_review_sources_are_not_shown(app, client):
    """Прежний «источник» разбора (Кузовной цех, Поставщик …) в базе не трогаем, но не показываем: источник —
    участок оператора."""
    rid = _post_record(client).get_json()['record']['id']
    with _db(app) as con:
        con.execute("UPDATE stud_defect SET source='body' WHERE id=?", (rid,))
    rec = {r['id']: r for r in client.get('/api/studs/records').get_json()['records']}[rid]
    assert rec['source_label'] == ''


def test_journal_review_form_has_no_source_choice(app, client):
    page = client.get('/studs').get_data(as_text=True)
    assert 'id="revSrc"' not in page and '<th data-col="line">GA / BS</th>' in page
    with open(os.path.join(app.static_folder, 'studs.js'), encoding='utf-8') as f:
        js = f.read()
    assert "['GA / BS', rec.source_label ||" in js and "source: $('revSrc')" not in js


# ── удаление ─────────────────────────────────────────────────────────────────

def test_only_admin_deletes_records(app, client, register_client):
    """Операторам удалять записи нельзя, даже свою и сразу (задача 2026-12-22); другим отделам без личного доступа — тоже
    (доступ — tests/test_studs_rights.py)."""
    prod = register_client(department='Производство')
    rid = _post_record(prod).get_json()['record']['id']
    with _db(app) as con:
        photo = con.execute('SELECT photo FROM stud_defect WHERE id=?', (rid,)).fetchone()['photo']
    path = Path(app.config['DB_PATH']).parent / 'uploads' / 'studs' / 'photos' / photo
    for who in (prod, register_client(department='Производство'), register_client(department='ОТК'), client):
        r = who.delete(f'/api/studs/records/{rid}')
        assert r.status_code == 403 and 'доступ даёт администратор' in r.get_json()['message']
        assert who.delete('/api/studs/records/999999').status_code == 403
    assert path.is_file()
    admin = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    assert admin.delete(f'/api/studs/records/{rid}').get_json()['status'] == 'success'
    assert not path.exists() and admin.delete(f'/api/studs/records/{rid}').status_code == 404


def test_delete_button_is_for_admin_only(app):
    with open(os.path.join(app.static_folder, 'studs.js'), encoding='utf-8') as f:
        js = f.read()
    assert 'const canDelete = () => !!(C && C.can_delete);' in js and 'own_delete' not in js
    assert "$('revDelete').hidden = !canDelete();" in js and '${canDelete() ? `<button' in js


# ── картинки схем ────────────────────────────────────────────────────────────

def test_view_images_upload(app, client, register_client):
    prod = register_client(department='Производство')
    up = lambda c, files: c.post('/api/studs/views/images', content_type='multipart/form-data',  # noqa: E731
                                 data={'images': [(io.BytesIO(b), n) for n, b in files]})
    assert up(prod, [('A13T-top.jpg', JPEG)]).status_code == 403
    res = up(client, [('A13T-top.jpg', JPEG), ('nope.jpg', JPEG), ('A01-top.jpg', b'text')]).get_json()
    assert res['saved'] == ['A13T-top']
    assert {s['name'] for s in res['skipped']} == {'nope.jpg', 'A01-top.jpg'}
    assert client.get('/api/studs/views/A13T-top/image').status_code == 200
    assert client.get('/api/studs/views/A01-top/image').status_code == 404
    views = {v['view_key']: v for s in client.get('/api/studs/catalog').get_json()['schemes'] for v in s['views']}
    assert views['A13T-top']['has_image'] and not views['A01-top']['has_image']
    res = up(client, [('A13T-top.png', PNG)]).get_json()                 # замена другим форматом
    assert res['saved'] == ['A13T-top']
    d = Path(app.config['DB_PATH']).parent / 'uploads' / 'studs' / 'views'
    assert sorted(os.listdir(d)) == ['A13T-top.png']


def test_part_image_key():
    assert st.part_image_key('09170071', 'blue') == '09170071_blue'
    assert st.part_image_key(' A11-5100365 ', 'red') == 'A11-5100365_red'
    assert st.part_image_key('', 'red') is None and st.part_image_key('09170071', None) is None


def test_part_images_for_legend(app, client, register_client):
    """Вид шпильки для легенды: деталь_цвет, загружается той же кнопкой, что и схемы."""
    parts = {p['key']: p for p in client.get('/api/studs/catalog').get_json()['parts']}
    assert len(parts) == 12                                   # все пары деталь+цвет каталога
    assert {'09170071_blue', '09170071_green', 'A11-5100365_red', 'A11-5100365_pink'} <= set(parts)
    assert not any(p['has_image'] for p in parts.values())
    up = lambda c, files: c.post('/api/studs/views/images', content_type='multipart/form-data',  # noqa: E731
                                 data={'images': [(io.BytesIO(b), n) for n, b in files]})
    prod = register_client(department='Производство')
    assert up(prod, [('09170071_blue.png', PNG)]).status_code == 403
    res = up(client, [('09170071_blue.png', PNG), ('A13T-top.jpg', JPEG), ('09170071_black.png', PNG)]).get_json()
    assert sorted(res['saved']) == ['09170071_blue', 'A13T-top']           # схема и шпилька — одним махом
    assert [s['name'] for s in res['skipped']] == ['09170071_black.png']   # нет такого цвета у детали
    assert client.get('/api/studs/parts/09170071_blue/image').status_code == 200
    assert client.get('/api/studs/parts/09170071_green/image').status_code == 404
    assert client.get('/api/studs/parts/..%2F..%2Fwelding_shop/image').status_code == 404
    parts = {p['key']: p for p in client.get('/api/studs/catalog').get_json()['parts']}
    assert parts['09170071_blue']['has_image'] and parts['09170071_blue']['img_v'] > 0
    root = Path(app.config['DB_PATH']).parent / 'uploads' / 'studs'
    assert os.listdir(root / 'parts') == ['09170071_blue.png']
    assert os.listdir(root / 'views') == ['A13T-top.jpg']


# ── права и страница ─────────────────────────────────────────────────────────

def test_rbac_oto_reads_only(register_client):
    oto = register_client(department='ОТО')
    assert oto.get('/studs').status_code == 200
    assert oto.get('/api/studs/catalog').status_code == 200
    assert _post_record(oto).status_code == 403
    assert '/studs' in oto.get('/api/me').get_json()['pages']


def test_production_can_record(register_client):
    prod = register_client(department='Производство')
    assert _post_record(prod).get_json()['status'] == 'success'
    assert prod.get('/api/studs/catalog').get_json()['can_review'] is False


def test_page_and_static():
    html = (ROOT / 'app/templates/studs.html').read_text(encoding='utf-8')
    assert html.index('/static/vendor/jsQR.js') < html.index('/static/studs.js')
    assert 'capture="environment"' in html                    # камера сразу, без выбора
    assert (ROOT / 'app/static/vendor/jsQR.LICENSE.txt').is_file()
    theme = (ROOT / 'app/static/theme.js').read_text(encoding='utf-8')
    assert "a[href=\"/studs\"]" in theme                      # вкладка в шапке всех страниц
    gi = (ROOT / '.gitignore').read_text(encoding='utf-8')
    assert 'data/uploads/' in gi                               # чертежи и фото не попадают в git


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_studs_js_syntax_and_vin_parsing():
    path = ROOT / 'app/static/studs.js'
    r = subprocess.run([shutil.which('node'), '--check', str(path)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    src = path.read_text(encoding='utf-8')
    assert "/^[A-HJ-NPR-Z0-9]{17}/" in src                    # то же правило, что app.studs.vin_from_qr
    assert 'const AUTO_MODEL = false' in src                  # модель пока выбирает оператор (решение 2026-11-10)
    # масштаб 1 = схема целиком в рамке; масштаб телефона выбирается, когда рамка уже видна
    assert 'Math.round(base * z)' in src and 'ResizeObserver' in src and 'chooseDefaultZoom()' in src
    # ключ картинки шпильки — то же правило, что app.studs.part_image_key
    assert "`${s.part}_${s.colour}`" in src and 'renderLegend(v)' in src
    # машина — по ВСЕМУ тексту верхнего QR (VIN и модель разбирает сервер), сырой QR уходит с записью
    assert 'openCar({ qr: r.text })' in src and 'takeCar(ask)' in src and "fd.append('card_qr', S.qr)" in src
    # из двух QR на снимке берём верхний (в нём «|» — комплектация, ОТТС, модель); нет его — нижний (только VIN)
    assert "found.find(t => vinFromText(t) && t.includes('|'))" in src and 'function pickCard(found)' in src
