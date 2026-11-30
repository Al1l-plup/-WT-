"""Шпильки: одна 3D-карта по CAD (/studs/3d) — во фрейме «Шпильки» → «Записать» (?ctx=record) и в
«Аналитика» → «Шпильки» (?ctx=analytics: дефекты из журнала + сводка за период). Старая карта (схемы
data/stud_map, Excel-реестр) убрана. Станция записи — по участку шпильки на 3D-карте."""
import datetime as dt
import io
import json
import os
import re
import shutil
import sqlite3
import subprocess

import pytest

from app.blueprints import stud_map3d as sm3

VIN = 'MXMDB21B1TK003922'                     # Chery Tiggo 2 Pro (схема A13T) — с контрольной карты
VIN2, VIN3 = 'MXMDB21B1TK000002', 'MXMDB21B1TK000003'   # та же шпилька на одной машине — одна запись
JPEG = b'\xff\xd8\xff\xe0' + b'\x00' * 64      # достаточно сигнатуры: сервер смотрит содержимое
GLB = b'glTF\x02\x00\x00\x00' + b'\x00' * 40


def _db(app):
    con = sqlite3.connect(app.config['DB_PATH'])
    con.row_factory = sqlite3.Row
    return con


def _shop_no(app, stud_no=4021):
    with _db(app) as con:
        return con.execute('SELECT shop_no FROM stud WHERE stud_no=?', (stud_no,)).fetchone()['shop_no']


def _model(app, code='A13T', studs=(), asm=('FF', 'RF')):
    """Модель 3D-карты в папке данных сервера: studs — [(номер, участок)]."""
    d = os.path.join(os.path.dirname(app.config['DB_PATH']), 'studmap3d', code)
    os.makedirs(os.path.join(d, 'models'), exist_ok=True)
    stations = {}
    for no, stn in studs:
        stations.setdefault(stn, {'name': 'участок ' + stn, 'asm': [asm[0]], 'studs': []})['studs'].append(str(no))
    with open(os.path.join(d, 'studs.json'), 'w', encoding='utf-8') as f:
        json.dump({'model': code, 'title': code, 'assemblies': [{'k': k, 'n': k} for k in asm], 'stations': stations,
                   'studs': [{'no': str(no), 'station': stn, 'asm': asm[0], 'pos': [0, 0, 0], 'dir': [0, 0, 1]}
                             for no, stn in studs]}, f, ensure_ascii=False)
    with open(os.path.join(d, 'catalog.json'), 'w', encoding='utf-8') as f:
        json.dump({'assemblies': {}}, f)
    for k in asm:
        with open(os.path.join(d, 'models', k + '.glb'), 'wb') as f:
            f.write(GLB)
    return d


def _post_record(c, stud_no=4021, scheme='A13T', vin=VIN, category='missing'):
    return c.post('/api/studs/records', data={'vin': vin, 'scheme_code': scheme, 'stud_no': str(stud_no),
                                              'category': category, 'photo': (io.BytesIO(JPEG), 'p.jpg')},
                  content_type='multipart/form-data').get_json()


def _other_stud(app, not_no=4021, scheme='A13T'):
    with _db(app) as con:
        return con.execute('SELECT stud_no, shop_no FROM stud WHERE scheme_code=? AND stud_no<>? AND active=1 '
                           'ORDER BY stud_no LIMIT 1', (scheme, not_no)).fetchone()


# ── старой карты нет ─────────────────────────────────────────────────────────

def test_anonymous_gets_nothing(anon_client):
    for url in ('/analytics/studs', '/studs/map', '/studs/3d?ctx=record', '/studs/3d/data/A13T/defects.json'):
        assert anon_client.get(url).status_code in (302, 401), url


def test_old_map_address_goes_to_analytics(client):
    r = client.get('/studs/map')
    assert r.status_code == 301 and r.headers['Location'].endswith('/analytics/studs')


def test_old_map_is_gone(app, client):
    """Старая карта (бандл, схемы data/stud_map, Excel-реестр) убрана: её адресов и файлов нет."""
    for url in ('/studs/map/app/', '/studs/map/app/defects.json', '/studs/map/app/body.json', '/api/stud-map/status'):
        assert client.get(url).status_code == 404, url
    root = os.path.dirname(app.root_path)
    for path in ('app/static/stud-map', 'app/stud_map_data.py', 'scripts/stud_map_update.py'):
        assert not os.path.exists(os.path.join(root, path)), path


# ── «Аналитика» → «Шпильки» ──────────────────────────────────────────────────

def test_analytics_without_records_and_models(client):
    page = client.get('/analytics/studs').get_data(as_text=True)
    assert 'aria-current="page">Шпильки<' in page and '<a class="nav-link active" href="/analytics">' in page
    assert 'За этот период записей в журнале «Шпильки» нет' in page
    assert 'Модели 3D-карты шпилек не установлены' in page and '<iframe' not in page
    assert 'href="/analytics/studs"' in client.get('/analytics').get_data(as_text=True)


def test_analytics_summary_and_map(app, client):
    """Сводка — из журнала за период: недели, виды дефекта, станции, модели, частые шпильки; карта — та же
    3D (ctx=analytics) на модели, где больше всего записей."""
    shop = _shop_no(app)
    _model(app, 'A13T', [(shop, 'RF')])
    _post_record(client)
    _post_record(client, category='bent', vin=VIN2)
    other = _other_stud(app)
    _post_record(client, stud_no=other['stud_no'], vin=VIN2)
    page = client.get('/analytics/studs').get_data(as_text=True)
    assert 'src="/studs/3d?ctx=analytics&amp;weeks=12#A13T"' in page
    assert re.search(r'<b>3</b><span>записей о дефектах', page) and re.search(r'<b>2</b><span>машин', page)
    assert re.search(r'<b>3</b><span>не разобрано', page)
    for text in ('По неделям', 'Вид дефекта', 'Отсутствует', 'Погнута', 'Станция', 'REAR FLOOR', 'Модель',
                 'Чаще всего — шпильки', f'№ {shop} ·'):
        assert text in page, text
    assert '.sm-frame.sm-fs{position:fixed !important' in page           # «во весь экран» на iPhone
    assert '@media (pointer:coarse){ .an-tabs a,.sm-per a{min-height:44px' in page


def test_analytics_period(app, client):
    """Период — 4 / 12 недель / всё время; старые записи в короткий период не попадают."""
    _post_record(client)
    rec = _post_record(client, category='bent', vin=VIN2)['record']
    old = (dt.date.today() - dt.timedelta(days=200)).isoformat() + 'T10:00:00'
    with _db(app) as con:
        con.execute('UPDATE stud_defect SET created_at=? WHERE id=?', (old, rec['id']))
    four = client.get('/analytics/studs?weeks=4').get_data(as_text=True)
    assert re.search(r'<b>1</b><span>записей', four) and 'Погнута' not in four
    assert 'class="view-btn active" href="/analytics/studs?weeks=4"' in four
    every = client.get('/analytics/studs?weeks=0').get_data(as_text=True)
    assert re.search(r'<b>2</b><span>записей', every) and 'за всё время: 2' in every
    assert sm3.period_start(4, dt.date(2026, 11, 26)) == dt.date(2026, 11, 2)     # 4 недели: с понедельника
    assert sm3.period_start(0) is None


def test_defects_json_from_journal(app, client):
    """Дефекты на карте — из журнала: по номеру шпильки (номер цеха) — сколько, виды, недели, станции;
    записи, номера которых на карте нет, — по станциям. Без кеша: новая запись видна сразу."""
    shop = _shop_no(app)
    _model(app, 'A13T', [(shop, 'FF-30')])
    assert client.get('/studs/3d/data/A13T/defects.json').get_json()['studs'] == {}
    _post_record(client)
    _post_record(client, category='bent', vin=VIN2)
    _post_record(client, stud_no=_other_stud(app)['stud_no'])                # этой шпильки на карте нет
    r = client.get('/studs/3d/data/A13T/defects.json?v=1&weeks=12')
    assert r.status_code == 200 and r.headers['Cache-Control'] == 'no-cache'
    d = r.get_json()
    today = dt.date.today()
    week = '{}-W{:02d}'.format(*today.isocalendar()[:2])
    assert d['rows'] == 3 and d['source'] == 'Журнал «Шпильки»' and d['weeks'] == [week]
    s = d['studs'][str(shop)]
    assert s['total'] == 2 and s['cats'] == {'Отсутствует': 1, 'Погнута': 1} and s['weeks'] == {week: 2}
    assert s['zones'] == {'FRONT FLOOR': 2} and s['last'] == today.isoformat()
    assert sum(d['unnumbered'].values()) == 1
    assert client.get('/studs/3d/data/NOPE/defects.json').status_code == 404


def test_analytics_frame_mode(app, client):
    _model(app, 'A13T')
    html = client.get('/studs/3d?ctx=analytics&weeks=4').get_data(as_text=True)
    idx = json.loads(re.search(r'window\.STUDMAP_INDEX=(\{.*?\});window\.', html).group(1))
    assert idx['models']['A13T']['defects']                                 # карта запросит defects.json
    assert 'window.STUDMAP_CTX="analytics"' in html and 'window.STUDMAP_DEFQ="\\u0026weeks=4"' in html
    assert 'document.documentElement.className="embed ctx-analytics";' in html


# ── «Шпильки» → «Записать» на новой 3D ───────────────────────────────────────

def test_record_frame_mode(app, client):
    _model(app, 'A13T')
    html = client.get('/studs/3d?ctx=record&lock=1').get_data(as_text=True)
    assert 'document.documentElement.className="embed ctx-record lock";' in html and 'window.STUDMAP_CTX="record"' in html
    idx = json.loads(re.search(r'window\.STUDMAP_INDEX=(\{.*?\});window\.', html).group(1))
    assert 'defects' not in idx['models']['A13T']
    assert 'html.ctx-record .side{display:none}' in html and 'html.lock #mdl{display:none !important}' in html
    assert 'id="fsBtn"' in html                                             # «во весь экран» — в самой карте
    plain = client.get('/studs/3d?ctx=bogus').get_data(as_text=True)
    assert 'document.documentElement.className' not in plain and 'window.STUDMAP_CTX=""' in plain


def test_catalog_knows_which_models_have_3d(app, client):
    """У схемы с 3D-моделью на сервере — 3D; без неё (P01) — А-лист."""
    assert client.get('/api/studs/catalog').get_json()['map3d'] == {}
    _model(app, 'A13T')
    _model(app, 'CS55p', asm=('EC',))
    assert client.get('/api/studs/catalog').get_json()['map3d'] == {'A13T': 'A13T', 'CS55': 'CS55p'}


def test_station_from_3d_map(app, client):
    """У шпильки своей станции нет — запись получает участок шпильки на 3D-карте (FF-30 → FRONT FLOOR);
    в карточке шпильки и в «Журнале» — та же станция, и у старой записи без станции тоже."""
    shop = _shop_no(app)
    rec = _post_record(client)['record']
    assert rec['station'] is None                                           # модели на сервере нет
    _model(app, 'A13T', [(shop, 'RF-60')])
    rec = _post_record(client, vin=VIN2)['record']
    with _db(app) as con:
        assert con.execute('SELECT station FROM stud_defect WHERE id=?', (rec['id'],)).fetchone()[0] == 'REAR FLOOR'
    log = client.get('/api/studs/records?status=all').get_json()['records']
    assert [r['station'] for r in log] == ['REAR FLOOR', 'REAR FLOOR']
    stud = next(s for s in client.get('/api/studs/catalog').get_json()['studs'] if s['stud_no'] == 4021)
    assert stud['station'] == 'REAR FLOOR'


def test_station_names_and_numbers():
    assert [sm3.station_name(c) for c in ('FF-30', 'RF', 'EC-10', 'WH', 'UB-80', 'XYZ', '')] == \
        ['FRONT FLOOR', 'REAR FLOOR', 'ENGINE COMP', 'WHEEL HOUSE', 'UNDERBODY', 'XYZ', None]
    # второй экземпляр номера: в базе «6024?», на карте «6024*»
    assert (sm3.map_no('6024?'), sm3.map_no('6024'), sm3.map_no(300)) == ('6024*', '6024', '300')


def test_studs_page_uses_new_map(app, client):
    page = client.get('/studs').get_data(as_text=True)
    assert 'id="mapViews"' not in page and 'id="mapStations"' in page and 'id="mapNumGrid"' in page
    v = int(re.search(r'/static/studs\.js\?v=(\d+)', page).group(1))
    assert v >= 27
    with open(os.path.join(app.static_folder, 'studs.js'), encoding='utf-8') as f:
        js = f.read()
    # 3D — только когда машина выбрана и у модели есть 3D; до QR — кнопка «3D-карта шпилек» в шапке
    assert "$('mapCard').hidden = !three;" in js and "'/studs/3d?ctx=record&lock=1#' + mapModelOf(S.scheme)" in js
    assert 'href="/studs/3d"' in page
    # «Шпильки» открываются на «Записать»; «Журнал» — по ссылке /studs#log
    assert "const tab = location.hash === '#log' ? 'log' : 'rec';" in js and 'TAB_STORE' not in js
    assert 'w.__smRecordStud = ({ no }) => onMapPick(no)' in js and 'C.map3d' in js
    assert '/studs/map/app' not in js and 'api/stud-map' not in js
    # «6024?» в базе = «6024*» на карте
    assert "s.endsWith('?') ? s.slice(0, -1) + '*' : s" in js


def test_map_frame_api(app):
    """Что страница просит у карты во фрейме: модель, участки, номера, отметки «записано», выбор, участок,
    «во весь экран»; нажатие на шпильку в «Записать» уходит странице."""
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert 'window.SM={ready:false,' in js
    for name in ('info:', 'onChange:', 'setDone:', 'select:', 'station:', 'fullscreen:'):
        assert name in js, name
    assert "if(REC&&m&&m.kind==='reg'&&!quiet&&typeof window.__smRecordStud==='function')" in js
    assert "FRAME.classList.toggle('sm-fs',on)" in js                     # iPhone: окно карты растягивает страница
    assert 'DONE.has(m.id)?cDone:cStud' in js and "(done?' ✓':'')" in js
    with open(os.path.join(app.static_folder, 'studmap3d-loader.js'), encoding='utf-8') as f:
        assert "B.defects+(window.STUDMAP_DEFQ||'')" in f.read()
    # шпильки за металлом скрыты и пока кузов крутят: видимость пересчитывается на ходу, а не после остановки
    assert 'function occStep(ms)' in js and 'occStep(coarse?4:6)' in js
    assert "document.documentElement.classList.toggle('fs',on)" in js      # страница знает «во весь экран»
    # щипок двумя пальцами: палец на номерке тоже крутит/приближает кузов, iPhone не забирает жест себе
    assert "lbls.addEventListener('pointerdown'" in js and "renderer.domElement.dispatchEvent(new PointerEvent('pointerdown'" in js
    assert "document.addEventListener('gesturestart',e=>e.preventDefault())" in js and 'document.elementsFromPoint(x,y)' in js


def test_phone_shows_only_models_over_the_map(app, client):
    """Телефон: во фрейме над картой — только кнопки моделей (и значок ⛶); участки, заголовок — во весь
    экран; кнопок видов «Изо / Спереди …» нет; модели и участки — в одну строку, короткими подписями."""
    _model(app, 'A13T')
    html = client.get('/studs/3d?ctx=record').get_data(as_text=True)
    phone = re.search(r'@media\(max-width:700px\)\{(.*?)\n\}', html, re.S).group(1)
    assert '.views [data-v]{display:none}' in phone
    assert 'html.embed:not(.fs) #ttl,html.embed:not(.fs) #stats,html.embed:not(.fs) #stn,html.embed:not(.fs) .views{display:none}' in phone
    assert '.stn{flex-wrap:nowrap}' in phone and 'min-width:44px' in phone
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert "matches?'Всё':'Весь кузов'" in js and "IDX.models[k].brand+' '+k" in js


def test_read_only_department_sees_analytics(app, register_client):
    _model(app, 'A13T')
    c = register_client(department='ОТО')
    assert c.get('/analytics/studs').status_code == 200
    assert c.get('/studs/3d/data/A13T/defects.json').status_code == 200


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_studs_script_has_no_syntax_errors(app):
    r = subprocess.run(['node', '--check', os.path.join(app.static_folder, 'studs.js')], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
