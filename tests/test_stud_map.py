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

def _panel(page):
    return json.loads(re.search(r'<script type="application/json" id="smData">(.*?)</script>', page, re.S).group(1))


def test_analytics_without_records_and_models(client):
    """Ни моделей 3D, ни записей — страница открывается, без фрейма и панели, с подсказкой, где лежат модели."""
    page = client.get('/analytics/studs').get_data(as_text=True)
    assert 'aria-current="page">Шпильки<' in page and '<a class="nav-link active" href="/analytics">' in page
    assert 'Моделей 3D-карты шпилек на сервере нет' in page and '<iframe' not in page and 'id="panel"' not in page
    assert 'Записи журнала «Шпильки»: 0' in page
    assert 'href="/analytics/studs"' in client.get('/analytics').get_data(as_text=True)


PANEL_IDS = ('weeks', 'cats', 'sumTitle', 'kMore', 'kProd', 'kTotal', 'kBodiesT', 'kMapT', 'catUnit', 'cbMore',
             'catBase', 'catBars', 'locUnit', 'locBars', 'trendUnit', 'tblMore', 'trend', 'trendLegend',
             'trendTable', 'studsTitle', 'studList', 'info')


def test_analytics_is_the_old_panel_under_new_3d(app, client):
    """Как сейчас в DEV/PROD: панель «Карта дефектов шпилек» прежней карты (неделя, категория, итоги с «Ещё 2»,
    виды дефектов с ⋯ базой процента, станции, по неделям с таблицей, дефектные шпильки, карточка шпильки);
    сверху — новая 3D по CAD. Шрифты панели — свои (vendor/fonts), без внешних адресов."""
    _model(app, 'A13T')
    page = client.get('/analytics/studs').get_data(as_text=True)
    assert page.index('id="smFrame"') < page.index('id="panel"')                  # 3D — сверху
    for el in PANEL_IDS:
        assert f'id="{el}"' in page, el
    for text in ('Карта дефектов шпилек', 'Неделя', 'Категория дефекта', 'Ещё 2', 'выпуск не указан',
                 'дефектных шпилек', 'кузовов с дефектом', 'Виды дефектов', 'Процент от шпилек: весь кузов или станция',
                 'Станции', 'По неделям', 'Таблица', 'Дефектные шпильки на кузове', 'Шпилька',
                 'Нажмите на шпильку на схеме или в списке.'):
        assert text in page, text
    assert re.search(r'<script src="/static/stud_analytics\.js\?v=\d+"></script>', page)
    assert '<html lang="ru">' in page and 'html[data-theme="dark"] .smp' in page
    fonts = re.findall(r'url\("(/static/vendor/fonts/[^"]+\.woff2)"\)', page)
    assert len(fonts) >= 4 and 'fonts.googleapis' not in page
    for url in set(fonts):
        assert client.get(url).status_code == 200, url
    vendor = os.path.join(app.static_folder, 'vendor', 'fonts')
    assert os.path.isfile(os.path.join(vendor, 'Manrope.OFL.txt'))
    assert os.path.isfile(os.path.join(vendor, 'IBM-Plex.LICENSE.txt'))


def test_analytics_data_in_old_format(app, client):
    """Записи журнала — в формате прежней карты: категория — её подписью, станция, неделя, кузов «…» + 6 знаков VIN,
    номер шпильки — только если она есть на 3D; шпилек по станциям — для «· N шп.»; карточке — деталь, вид, фото."""
    shop = _shop_no(app)
    d3 = _model(app, 'A13T', [(shop, 'RF')])
    with open(os.path.join(d3, 'studs.json'), encoding='utf-8') as f:
        studs = json.load(f)
    studs['studs'][0].update(part='P-77', view='вид сверху')
    with open(os.path.join(d3, 'studs.json'), 'w', encoding='utf-8') as f:
        json.dump(studs, f, ensure_ascii=False)
    with _db(app) as con:
        con.execute("UPDATE stud SET part='P-77', colour='red' WHERE stud_no=4021")
    parts = os.path.join(os.path.dirname(app.config['DB_PATH']), 'uploads', 'studs', 'parts')
    os.makedirs(parts, exist_ok=True)
    with open(os.path.join(parts, 'P-77_red.png'), 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + b'\x00' * 32)
    _post_record(client)
    _post_record(client, category='bent', vin=VIN2)
    other = _other_stud(app)
    _post_record(client, stud_no=other['stud_no'], vin=VIN2, category='stick')
    page = client.get('/analytics/studs').get_data(as_text=True)
    assert 'Записи журнала «Шпильки»: 3' in page
    d = _panel(page)
    assert d['start'] == 'A13T' and [m['id'] for m in d['models']] == ['A13T']
    assert d['stationStuds'] == {'A13T': {'REAR FLOOR': 1}}
    week = '{}-W{:02d}'.format(*dt.date.today().isocalendar()[:2])
    rows = sorted(d['rows'], key=lambda r: (r['stud_no'] is None, r['category']))
    assert [(r['model'], r['week'], r['stud_no'], r['location'], r['category'], r['studs'], r['mass'])
            for r in rows[:2]] == [('A13T', week, str(shop), 'REAR FLOOR', 'Отсутствует', 1, False),
                                   ('A13T', week, str(shop), 'REAR FLOOR', 'Погнута', 1, False)]
    assert rows[2]['stud_no'] is None and rows[2]['category'] == 'Непровар (SW)'   # шпильки нет на 3D
    assert {r['body_no'] for r in rows} == {'…' + VIN[-6:], '…' + VIN2[-6:]}
    assert rows[0]['date'] == dt.date.today().isoformat()
    part, view, photo = d['studs']['A13T'][str(shop)]
    assert (part, view) == ('P-77', 'вид сверху') and photo.startswith('/api/studs/parts/P-77_red/image?v=')
    assert client.get(photo).status_code == 200


def test_analytics_mass_event_and_unknown_category(app, client, monkeypatch):
    """Кузов с ≥10 дефектными шпильками за день — «массовое» (как у прежней карты); вид не указан — «Не указано»."""
    from app.blueprints import stud_map as sm
    _model(app, 'A13T')
    assert _post_record(client)['status'] == 'success'
    with _db(app) as con:                               # вид снял разбирающий (ИТО) — категории нет
        con.execute('UPDATE stud_defect SET category=NULL')
    rows = _panel(client.get('/analytics/studs').get_data(as_text=True))['rows']
    assert [(r['category'], r['mass']) for r in rows] == [('Не указано', False)]
    monkeypatch.setattr(sm, 'MASS_MIN', 1)
    assert _panel(client.get('/analytics/studs').get_data(as_text=True))['rows'][0]['mass'] is True


def test_analytics_panel_script(app):
    """Перенос панели прежней карты: те же категории и цвета, фильтры, «Ещё 2», ⋯ база процента, график по неделям
    с легендой, подсказкой и таблицей (помнит открытие), список шпилек и карточка. Модель панели — кнопки на 3D
    (SM.onChange), раскраска — SM.setDefects, нажатие в 3D — карточка, шпилька из списка — камера к ней."""
    with open(os.path.join(app.static_folder, 'stud_analytics.js'), encoding='utf-8') as f:
        js = f.read()
    for cat, color in (('Непровар (SW)', '#D3922A'), ('Отсутствует', '#CF4339'), ('Сломана по резьбе', '#7652C4'),
                       ('Погнута', '#0E9C82'), ('Сорвана (сварка ок)', '#3570BF'), ('Смещение', '#C2458A'),
                       ('Не указано', '#8A8F97')):
        assert f"key: '{cat}'" in js and color in js, cat
    assert "frame.src = '/studs/3d?ctx=analytics&weeks=0' + FPSQ + '#' + l.model;" in js
    assert 'w.SM.setDefects(out);' in js and 'w.__smPickStud = x =>' in js and 'w.SM.onChange(' in js
    assert 'if (w && w.SM && w.SM.select) w.SM.select(no);' in js
    assert "'Схема: '" in js and "'photo'" in js and "' · всего записей: '" in js
    assert "'stud-map.trendTable'" in js and 'new ResizeObserver(' in js


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_analytics_script_has_no_syntax_errors(app):
    r = subprocess.run(['node', '--check', os.path.join(app.static_folder, 'stud_analytics.js')],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_analytics_frame_has_only_3d(app, client):
    """3D в «Аналитике» — только модели, станции, виды и шкала: без подсказки, списка, поиска, цвета кузова,
    заголовка и своей карточки (карточка — в панели под 3D)."""
    _model(app, 'A13T')
    html = client.get('/studs/3d?ctx=analytics&weeks=0').get_data(as_text=True)
    assert 'document.documentElement.className="embed ctx-analytics";' in html
    assert 'html.ctx-analytics .side,html.ctx-analytics #ttl,html.ctx-analytics #stats{display:none}' in html
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert 'setDefects:def=>{DEF=def||' in js
    assert "if(CTX==='analytics'&&!quiet&&typeof window.__smPickStud==='function')" in js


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
    assert "$('mapCard').hidden = !three;" in js and "'/studs/3d?ctx=record&lock=1' + FPSQ + '#' + mapModelOf(S.scheme)" in js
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
    assert 'function occStep(ms)' in js and 'occStep(coarse?3:4)' in js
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
