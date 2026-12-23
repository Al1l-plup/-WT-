"""Шпильки: одна 3D-карта по CAD (/studs/3d) — во фрейме «Шпильки» → «Записать» (?ctx=record) и в
аналитике «Журнала» (?ctx=analytics: дефекты из журнала + сводка за период). Старая карта (схемы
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

from app import studs as st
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
    for url in ('/analytics/studs', '/studs/map', '/studs/3d?ctx=record', '/studs/3d/data/A13T/defects.json',
                '/analytics/studs/parts/A11-5100365.png'):
        assert anon_client.get(url).status_code in (302, 401), url


def test_old_map_is_gone(app, client):
    """Старая 3D-карта (бандл, Excel-реестр) убрана: её адресов и кода нет. Из её папки data/stud_map панель
    аналитики берёт только шпилек по станциям и карточку шпильки — см. test_analytics_panel_from_old_map_folder."""
    for url in ('/studs/map/app/', '/studs/map/app/defects.json', '/studs/map/app/body.json', '/api/stud-map/status'):
        assert client.get(url).status_code == 404, url
    root = os.path.dirname(app.root_path)
    for path in ('app/static/stud-map', 'app/stud_map_data.py', 'scripts/stud_map_update.py'):
        assert not os.path.exists(os.path.join(root, path)), path


# ── аналитика в «Журнале»: данные — /api/studs/analytics, разметка — в странице «Шпильки» (test_studs_one_place.py) ──

def _panel(client):
    return client.get('/api/studs/analytics').get_json()


def test_analytics_without_records_and_models(client):
    """Ни моделей 3D, ни записей — аналитика всё равно открывается: выбирать кузов не из чего, графики пустые."""
    d = _panel(client)
    assert d['models'] == [] and d['rows'] == [] and d['weeks'] == [d['today_week']]
    assert 'id="panel"' in client.get('/studs').get_data(as_text=True)


PANEL_IDS = ('pinModel', 'pinArea',
             'gaTitle1', 'gaWkLegend', 'gaWkChart', 'gaBstTable', 'gaBstEmpty',
             'gaTitle2', 'gaTypChart', 'gaTypLegend', 'gaTypTable', 'gaTypEmpty',
             'bsTitle1', 'bsWkLegend', 'bsWkChart', 'bsDayTable', 'bsDayEmpty',
             'bsTitle2', 'bsTypChart', 'bsTypLegend', 'bsTypTable', 'bsTypEmpty', 'bsTypNote', 'noLine',
             'ptsTitle', 'ptsLegend', 'ptsChart', 'ptsNote', 'ptabTitle', 'ptabTable', 'ptabEmpty',
             'studsTitle', 'studList', 'info')


def test_analytics_is_the_old_panel_under_new_3d(app, client):
    """Сверху новая 3D по CAD, под ней аналитика (GA и BS отдельно — как слайды еженедельной презентации, повторы по
    точкам, станции и точки модели), внизу как было — дефектные шпильки и карточка шпильки. Шрифты — свои (vendor/fonts)."""
    _model(app, 'A13T')
    page = client.get('/studs').get_data(as_text=True)
    page = page[page.index('<template id="anTpl"'):page.index('</template>')]
    with open(os.path.join(app.static_folder, 'stud_analytics.css'), encoding='utf-8') as f:
        css = f.read()
    assert page.index('id="smFrame"') < page.index('id="panel"')                  # 3D — сверху
    for el in PANEL_IDS:
        assert f'id="{el}"' in page, el
    for text in ('GA: тренд и участки Парето', 'GA: виды дефектов',
                 'BS: шпильки за неделю', 'BS: виды дефектов по дням',
                 'Повторы по точкам', 'По участкам и точкам', 'Дефектные шпильки на кузове', 'Шпилька',
                 'Нажмите на шпильку на схеме или в списке.'):
        assert text in page, text
    for old in ('id="catNote"', 'id="catBars"', 'id="locBars"', 'id="trend"', 'id="cbMore"', 'id="tblMore"',   # прежние блоки убраны
                'выпуск не указан', 'class="kpi"', 'id="kMore"', 'Ещё 2'):                           # и четыре плитки итогов
        assert old not in page, old
    order = [page.index(f'id="{el}"') for el in ('pinModel', 'gaWkChart', 'gaBstTable', 'gaTypChart', 'gaTypTable',
                                                   'bsWkChart', 'bsDayTable', 'bsTypChart', 'bsTypTable', 'ptsChart', 'ptabTable', 'studList', 'info')]
    assert order == sorted(order)
    assert 'html[data-theme="dark"] .smp' in css
    assert '.smp p.empty { margin: 1em 0; }' in css and '.smp button:active { opacity: 1; }' in css
    assert 'box-shadow: none; }' in css                    # у сайта .card с тенью — у прежней карты без
    # оба ряда «график — таблица» одной ширины (5/12 и 7/12), график по центру высоты таблицы, высота графиков одна
    assert '.smp .s-wk, .smp .s-typ, .smp .s-pts { grid-column: span 5; align-self: center; }' in css
    assert '.smp .s-bst, .smp .s-ttab, .smp .s-ptab { grid-column: span 7; }' in css
    assert '--bh: 210px' in css and '--ph: 210px' in css
    # «Дополнительно» — повторы по точкам и участки модели: свёрнуто по умолчанию, открывается кнопкой
    assert 'id="ptsMore"' in page and 'Дополнительно · повторы по точкам и участки модели' in page
    assert re.search(r'id="ptsSec"[^>]*hidden', page) and re.search(r'id="ptabSec"[^>]*hidden', page)
    fonts = re.findall(r'url\("(/static/vendor/fonts/[^"]+\.woff2)"\)', css)
    assert len(fonts) >= 4 and 'fonts.googleapis' not in css
    for url in set(fonts):
        assert client.get(url).status_code == 200, url
    vendor = os.path.join(app.static_folder, 'vendor', 'fonts')
    assert os.path.isfile(os.path.join(vendor, 'Manrope.OFL.txt'))
    assert os.path.isfile(os.path.join(vendor, 'IBM-Plex.LICENSE.txt'))


def test_analytics_data_in_old_format(app, client):
    """Записи журнала — в формате прежней карты: категория — её подписью, станция, неделя, кузов «…» + 6 знаков VIN,
    номер шпильки — только если она есть на карте. Папки прежней карты нет — шпилек по станциям и карточка
    (деталь, «Схема: …», фото «вида шпильки») из файлов новой 3D."""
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
    d = _panel(client)
    assert len(d['rows']) == 3
    assert [m['id'] for m in d['models']] == ['A13T']
    assert d['stationStuds'] == {'A13T': {'REAR FLOOR': 1}}
    assert d['brands'] == [{'key': 'Chery', 'label': 'Chery A13T', 'models': ['A13T']},
                           {'key': 'Changan', 'label': 'Changan CS55 Plus', 'models': ['CS55p']},
                           {'key': 'GWM', 'label': 'GWM A01 + P01', 'models': ['A01', 'P01']}]
    assert d['labels']['CS55p'] == 'CS55 Plus' and d['short']['CS55p'] == 'CS55' and d['labels']['P01'] == 'P01'
    assert d['today_week'] == d['weeks'][-1] == '{}-W{:02d}'.format(*dt.date.today().isocalendar()[:2])
    assert d['sources'] == {'FL': 'BS', 'TRIM': 'GA'} and {r['source'] for r in d['rows']} == {None}
    week = '{}-W{:02d}'.format(*dt.date.today().isocalendar()[:2])
    rows = sorted(d['rows'], key=lambda r: (r['stud_no'] is None, r['category']))
    assert [(r['model'], r['week'], r['stud_no'], r['location'], r['category'], r['studs'], r['mass'])
            for r in rows[:2]] == [('A13T', week, str(shop), 'REAR FLOOR', 'Отсутствует', 1, False),
                                   ('A13T', week, str(shop), 'REAR FLOOR', 'Погнута', 1, False)]
    assert rows[2]['stud_no'] is None and rows[2]['category'] == 'Непровар (SW)'   # шпильки нет на 3D
    assert {r['body_no'] for r in rows} == {'…' + VIN[-6:], '…' + VIN2[-6:]}
    assert rows[0]['date'] == dt.date.today().isoformat()
    part, name, scheme, photo = d['studs']['A13T'][str(shop)]
    assert (part, name, scheme) == ('P-77', '', 'Вид сверху') and photo.startswith('/api/studs/parts/P-77_red/image?v=')
    assert client.get(photo).status_code == 200


def _old_map_folder(app, shop):
    """Папка прежней карты data/stud_map/ — как на сервере сейчас: body.json (шпильки и шпилек по станциям),
    views.json (детали и листы схем), parts/<деталь>.png (фото)."""
    d = os.path.join(os.path.dirname(app.config['DB_PATH']), 'stud_map')
    os.makedirs(os.path.join(d, 'parts'), exist_ok=True)
    no = int(shop) if str(shop).isdigit() else shop
    with open(os.path.join(d, 'body.json'), 'w', encoding='utf-8') as f:
        json.dump({'body': {'A13T': [{'no': no, 'part': 'A11-5100365', 'pts': [[0, 0, 0, 0, 1, 0]]}]},
                   'stations': {'A13T': {'FRONT FLOOR': 47, 'REAR FLOOR': 36, 'WHEEL HOUSE': 12}}}, f)
    with open(os.path.join(d, 'views.json'), 'w', encoding='utf-8') as f:
        json.dump({'parts': {'A11-5100365': {'pn': 'A11-5100365', 'name': 'Болт приварной с шестигранным буртом'}},
                   'views': [{'model': 'A13T', 'name': 'Вид сверху', 'studs': [{'no': no}]},
                             {'model': 'A13T', 'name': 'вк5', 'studs': [{'no': no}]}]}, f, ensure_ascii=False)
    with open(os.path.join(d, 'parts', 'A11-5100365.png'), 'wb') as f:
        f.write(b'\x89PNG\r\n\x1a\n' + b'\x00' * 32)
    return d


def test_analytics_panel_from_old_map_folder(app, client):
    """Как сейчас в PROD: шпилек по станциям («FRONT FLOOR · 47 шп.») и карточка шпильки (деталь, название, листы
    схемы, фото) — из папки прежней карты на сервере; фото отдаёт сайт, только .png из data/stud_map/parts/."""
    shop = _shop_no(app)
    _model(app, 'A13T', [(shop, 'RF')])
    _old_map_folder(app, shop)
    d = _panel(client)
    assert d['stationStuds']['A13T'] == {'FRONT FLOOR': 47, 'REAR FLOOR': 36, 'WHEEL HOUSE': 12}
    assert d['studs']['A13T'][str(shop)] == ['A11-5100365', 'Болт приварной с шестигранным буртом', 'Вид сверху, вк5',
                                             '/analytics/studs/parts/A11-5100365.png']
    assert client.get('/analytics/studs/parts/A11-5100365.png').status_code == 200
    for bad in ('/analytics/studs/parts/body.json', '/analytics/studs/parts/..%2Fbody.json',
                '/analytics/studs/parts/nope.png'):
        assert client.get(bad).status_code == 404, bad


def test_analytics_mass_event_and_unknown_category(app, client, monkeypatch):
    """Кузов с ≥10 дефектными шпильками за день — «массовое» (как у прежней карты); вид не указан — «Не указано»."""
    from app.blueprints import stud_map as sm
    _model(app, 'A13T')
    assert _post_record(client)['status'] == 'success'
    with _db(app) as con:                               # вид снял разбирающий (ИТО) — категории нет
        con.execute('UPDATE stud_defect SET category=NULL')
    rows = _panel(client)['rows']
    assert [(r['category'], r['mass']) for r in rows] == [('Не указано', False)]
    monkeypatch.setattr(sm, 'MASS_MIN', 1)
    assert _panel(client)['rows'][0]['mass'] is True


def test_analytics_panel_script(app):
    """Панель: те же категории и цвета, что у прежней карты, фильтры, «Ещё 2», список шпилек и карточка; новые блоки —
    GA и BS как слайды презентации, повторы по точкам, станции и точки модели на 3D.
    Модель — кнопки на 3D (SM.onChange), раскраска — SM.setDefects, нажатие в 3D, в списке или в повторах — карточка."""
    with open(os.path.join(app.static_folder, 'stud_analytics.js'), encoding='utf-8') as f:
        js = f.read()
    for cat, color in (('Непровар (SW)', '#D3922A'), ('Отсутствует', '#CF4339'), ('Сломана по резьбе', '#7652C4'),
                       ('Погнута', '#0E9C82'), ('Сорвана (сварка ок)', '#3570BF'), ('Смещение', '#C2458A'),
                       ('Не указано', '#8A8F97')):
        assert f"key: '{cat}'" in js and color in js, cat
    assert "const frameSrc = m => '/studs/3d?ctx=analytics&weeks=0' + FPSQ + '#' + m;" in js
    assert 'w.SM.setDefects(out);' in js and 'w.__smPickStud = x =>' in js and 'w.SM.onChange(' in js
    assert 'if (w && w.SM && w.SM.select) w.SM.select(no);' in js
    assert "'Схема: ' + (S[2] || '—')" in js and "de('div', 'note', S[1] || '')" in js and "' · всего записей: '" in js
    assert "'stud-map.' + k + 'More'" in js                    # закрыто или открыто — запоминается (ключ «повторов» прежний)
    assert "'stud-map.kpiMore'" not in js
    assert 'catNote' not in js and 'на 3D ' + 'видно' not in js      # строка под категориями убрана (просьба 2026-12-22)
    for fn in ('function gaTrend()', 'function gaTypes()', 'function bsDays()', 'function bsTypes()', 'function noLine()',
               'function repeatPoints()', 'function modelPoints()', 'const smooth = pts =>'):
        assert fn in js, fn
    assert ('function qi() { foldView(); gaTrend(); gaTypes(); bsDays(); bsTypes(); noLine(); '
            'repeatPoints(); modelPoints(); zs(); Fs(); push(); }') in js
    # GA — код TRIM, BS — код FL: участок записи; 9 недель графиком, 3 — таблицей, дни — 2 недель
    assert "const GA = 'TRIM', BS = 'FL';" in js and 'SRC = D.sources || {}; VOL = D.volumes || {};' in js and 'r.source === k' in js
    assert 'weeksBack(9)' in js and 'weeksBack(3)' in js and 'weeksBack(2).map(w => ({ w, days: daysOf(BS, w) }))' in js
    for word in ("растёт'", "снижается'", "на уровне'", "появились'", "'0 две недели'", "'0 три недели'", "'0 в '",
                 "'Частые виды · '", "'Всего'", "'Бренд'", "'Остальные · '"):
        assert word in js, word
    # проценты — только по введённому объёму и по формулам выгрузки: без объёма — «—»
    assert 'const x = 100 * (d.tot - d.prev) / v;' in js and "de('span', 'wpct', '—')" in js      # к объёму прошлой недели
    assert 'const bodies = bodiesOf(line, d.w), rate = bodies ? pct(100 * d.tot / bodies, 1)' in js
    assert 'filter(p => p.prev + p.cur >= 2)' in js and 'const TOP_POINTS = 7;' in js   # повтор — ≥2 записей за 2 недели, топ 7
    assert 'l.pendingSel = { model, no };\n    showModel(model);' in js          # точка другой модели — сначала 3D



def test_analytics_includes_models_without_3d(app, client):
    """Записи моделей без 3D (GWM P01 — А-лист) тоже в аналитике: в столбиках «GWM A01 + P01», в «Бренды и
    станции» и в повторах (номер — как записан); на 3D их нет."""
    _model(app, 'A13T')
    p01 = _other_stud(app, scheme='P01G')
    assert _post_record(client, stud_no=p01['stud_no'], scheme='P01G')['status'] == 'success'
    rows = _panel(client)['rows']
    assert [(r['model'], r['stud_no']) for r in rows] == [('P01', str(p01['shop_no']))]


def test_analytics_rows_carry_operator_line(app, client, register_client):
    """GA или BS в аналитике — источник записи: участок оператора FL / TRIM (у старых записей — текущий
    участок оператора, как в «Журнале»)."""
    _model(app, 'A13T')
    admin = register_client(login=app.config['ADMIN_EMAIL'])
    op = register_client(department='Производство', login='trim-op@weldteam.kz')
    assert _post_record(op)['status'] == 'success'                       # участка ещё нет
    with _db(app) as con:
        uid = con.execute("SELECT UniqueID FROM worker WHERE login='trim-op@weldteam.kz'").fetchone()[0]
    assert [r['source'] for r in _panel(client)['rows']] == [None]
    assert admin.put(f'/api/admin/users/{uid}', json={'stud_line': 'TRIM'}).status_code == 200
    assert [r['source'] for r in _panel(client)['rows']] == ['TRIM']


def test_analytics_blocks_fold(app, client, tmp_path):
    """Просьба 2026-12-22: GA (оба блока) закрывается одной кнопкой, BS — своей; список дефектных шпилек с карточкой —
    отдельно от повторов. Закрытое не открывает вкладка, а чужой участок на вкладке скрыт и у открытого блока."""
    _model(app, 'A13T')
    page = client.get('/studs').get_data(as_text=True)
    buttons = dict(re.findall(r'<button class="morebtn xmore" id="\w+More" type="button" data-more="(\w+)" aria-expanded="(\w+)"', page))
    assert buttons == {'ga': 'true', 'bs': 'true', 'pts': 'false', 'studs': 'false'}
    assert {k: page.count(f'data-fold="{k}"') for k in buttons} == {'ga': 6, 'bs': 6, 'pts': 2, 'studs': 2}
    folded = re.findall(r'<section class="(s-\w+)"[^>]*data-fold="(?:pts|studs)"([^>]*)>', page)
    assert [c for c, _ in folded] == ['s-pts', 's-ptab', 's-studs', 's-info'] and all('hidden' in rest for _, rest in folded)
    with open(os.path.join(app.static_folder, 'stud_analytics.js'), encoding='utf-8') as f:
        js = f.read()
    # нажали шпильку на 3D, в списке или в повторах — карточка должна быть видна, даже если блок закрыт
    assert js.count("if (l.selected != null) openFold('studs');") == 2
    if shutil.which('node') is None:
        return
    rule = re.search(r'^  const isOff = .*$', js, re.M).group(0)
    (tmp_path / 'fold.js').write_text(rule + """
const open = { ga: false, bs: true, pts: false, studs: true };
process.stdout.write(JSON.stringify([isOff({ line: 'ga', fold: 'ga' }, 'all', open), isOff({ line: 'ga' }, 'all', open), isOff({ line: 'ga' }, 'bs', open),
  isOff({ line: 'bs', fold: 'bs' }, 'all', open), isOff({ line: 'bs', fold: 'bs' }, 'ga', open), isOff({ line: 'bs', fold: 'bs' }, 'cn', open),
  isOff({ fold: 'pts' }, 'ga', open), isOff({ fold: 'studs' }, 'ga', open)]));""", encoding='utf-8')
    out = subprocess.run(['node', str(tmp_path / 'fold.js')], capture_output=True, text=True, check=True).stdout
    assert json.loads(out) == [True, False, True, False, True, False, True, False]


def test_analytics_tabs_like_in_the_journal(app, client, tmp_path):
    """Вкладки журнала «Все / GA / BS / Шпильки поставщика / Без GA / BS» отбирают и 3D, и все графики.
    Правила — те же, что у строк таблицы (LOG_TABS в studs.js), блоки другого участка на ней не показаны."""
    page = client.get('/studs').get_data(as_text=True)
    with open(os.path.join(app.static_folder, 'stud_analytics.js'), encoding='utf-8') as f:
        js = f.read()
    tabs = re.findall(r'data-tab="(\w+)"', page[page.index('id="logTabs"'):page.index('id="anBtn"')])
    assert tabs == ['all', 'ga', 'bs', 'cn', 'none'] == re.findall(r'^    (\w+): ', re.search(r'const TABS = \{.*?\};', js, re.S).group(0), re.M)
    assert page.count('data-line="ga"') == 7 and page.count('data-line="bs"') == 7        # по 6 блоков и кнопка, что их закрывает
    if shutil.which('node') is None:
        return
    rules = re.search(r'const TABS = \{.*?\};', js, re.S).group(0)
    (tmp_path / 'tabs.js').write_text(rules + """
      const rows = [{source: 'TRIM'}, {source: 'FL'}, {source: 'TRIM', supplier: true}, {source: null}];
      console.log(JSON.stringify(Object.keys(TABS).map(k => rows.map((r, i) => TABS[k](r) ? i : -1).filter(i => i >= 0))));""", encoding='utf-8')
    r = subprocess.run(['node', str(tmp_path / 'tabs.js')], capture_output=True, text=True, encoding='utf-8')
    assert json.loads(r.stdout) == [[0, 1, 2, 3], [0, 2], [1], [2], [3]], r.stderr
    assert 'p => inBody(p) && TABS[l.tab](p)' in js and 'const F = () => _().filter(chosen);' in js


def test_analytics_rows_know_supplier_studs(app, client, register_client):
    """Шпилька поставщика (без номера) помечена и в аналитике — по ней отбирает вкладка."""
    _model(app, 'A13T')
    op = register_client(department='Производство', login='cn-op@weldteam.kz')
    assert _post_record(op)['status'] == 'success'
    with _db(app) as con:
        con.execute("INSERT INTO stud_china (created_at, created_by, vin, vin_key, scheme_code, station, source, photo) "
                    "SELECT created_at, created_by, vin, vin_key, scheme_code, 'REAR FLOOR', 'TRIM', 'x.jpg' FROM stud_defect LIMIT 1")
    rows = _panel(client)['rows']
    assert sorted(r['supplier'] for r in rows) == [False, True]


def test_analytics_gets_production_volumes(app, client):
    """Проценты в GA и BS — по окну «Объём производства»: введённое число видно в данных страницы, убранное — нет."""
    _model(app, 'A13T')
    week = '{}-W{:02d}'.format(*dt.date.today().isocalendar()[:2])
    data = _panel(client)
    assert data['volumes'] == {'TRIM': {}, 'FL': {}} and data['today'] == dt.date.today().isoformat()

    def save(bodies):
        return client.put('/api/studs/volumes', json={'items': [{'line': 'FL', 'week': week, 'bodies': bodies}]})
    assert save(538).status_code == 200
    assert _panel(client)['volumes'] == {'TRIM': {}, 'FL': {week: 538}}
    assert save('').status_code == 200
    assert _panel(client)['volumes'] == {'TRIM': {}, 'FL': {}}


def test_analytics_weeks_are_continuous():
    """Недели подряд от первой записи до текущей (в том числе пустые) — окна «9, 3 и 2 недели»; не больше двух лет."""
    from app.blueprints import stud_map as sm
    today = dt.date(2026, 12, 1)                                     # вторник, 2026-W49
    assert sm._weeks([dt.date(2026, 11, 12)], today) == ['2026-W46', '2026-W47', '2026-W48', '2026-W49']
    assert sm._weeks([], today) == ['2026-W49']
    assert len(sm._weeks([dt.date(2020, 1, 1)], today)) == sm.MAX_WEEKS + 1


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_every_defect_kind_has_its_own_picture(app, client, tmp_path):
    """«Категория дефекта»: рисунок у каждого вида (просьба 2026-12-22), цвет — тот же, что у линий на графиках (--c)."""
    assert '<script src="/static/defect-pics.js?v=' in client.get('/studs').get_data(as_text=True)
    static = app.static_folder
    src = tmp_path / 'pics.cjs'
    src.write_text(f"globalThis.window = globalThis; require({json.dumps(os.path.join(static, 'defect-pics.js'))});"
                   "process.stdout.write(JSON.stringify(DefectPics));", encoding='utf-8')
    pics = json.loads(subprocess.run(['node', str(src)], capture_output=True, check=True).stdout.decode('utf-8'))
    assert set(pics) == {*st.CATEGORIES, 'unknown', 'all'} and len(set(pics.values())) == len(pics)
    for code, svg in pics.items():
        assert svg.startswith('<svg') and svg.endswith('</svg>') and 'aria-hidden="true"' in svg, code
        assert code == 'all' or 'var(--c)' in svg, code
    with open(os.path.join(static, 'stud_analytics.js'), encoding='utf-8') as f:
        js = f.read()
    used = re.findall(r"\{ key: '[^']+', short: '[^']+', color: '#\w{6}', pic: '(\w+)' \}", js)
    assert sorted(used) == sorted({*st.CATEGORIES, 'unknown'})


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
    assert 'html.ctx-analytics .side{display:none}' in html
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
    assert "$('mapCard').hidden = !three;" in js
    assert "'/studs/3d?ctx=record&lock=1' + FPSQ + '#' + mapModelOf(S.scheme)" in js
    assert 'href="/studs/3d"' in page
    # «Шпильки» открываются на «Записать»; «Журнал» — по ссылке /studs#log
    assert "showTab({ '#log': 'log', '#an': 'an' }[location.hash] || 'rec');" in js and 'TAB_STORE' not in js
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
    for name in ('info:', 'onChange:', 'setDone:', 'setPicked:', 'select:', 'station:', 'fullscreen:'):
        assert name in js, name
    assert "if(REC&&m&&m.kind==='reg'){if(!quiet&&typeof window.__smRecordStud==='function')" in js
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
    экран; кубика видов нет; модели и участки — в одну строку, короткими подписями."""
    _model(app, 'A13T')
    html = client.get('/studs/3d?ctx=record').get_data(as_text=True)
    phone = re.search(r'@media\(max-width:700px\)\{(.*?)\n\}', html, re.S).group(1)
    assert '.cube{display:none}' in phone
    assert 'html.embed:not(.fs) #stn,html.embed:not(.fs) .views{display:none}' in phone
    assert '.stn{flex-wrap:nowrap}' in phone and 'min-width:34px' in phone
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert "matches?'Всё':'Весь кузов'" in js and "IDX.models[k].brand+' '+k" in js


def test_3d_has_no_title_or_counter_small_chips_and_wh(app, client):
    """Над картой — только кнопки моделей и участков: без «Шпильки · <модель>» и «N шпилек»; кнопки
    моделей, участков и сторон на 10 px ниже (34 px на телефоне); участок колёсных арок подписан WH."""
    _model(app, 'A13T')
    for ctx in ('', '?ctx=record', '?ctx=analytics&weeks=0'):
        html = client.get('/studs/3d' + ctx).get_data(as_text=True)
        assert '<h1 id="ttl" class="vh">' in html and 'id="stats"' not in html   # название — только для диктора
        assert '.chip{height:30px;' in html and '@media(pointer:coarse){.chip,.stn .chip{height:34px;min-width:34px}' in html
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    with open(os.path.join(app.static_folder, 'studs.js'), encoding='utf-8') as f:
        page = f.read()
    assert "$('#stats')" not in js and 'Арки' not in js and 'Арки' not in page


def test_analytics_labels_button(app, client):
    """«Аналитика»: короткая кнопка «№» — номера у всех шпилек показать / скрыть (по умолчанию скрыты), выбор запоминается."""
    _model(app, 'A13T')
    html = client.get('/studs/3d?ctx=analytics&weeks=0').get_data(as_text=True)
    assert 'id="lbBtn"' in html and '>№</button>' in html
    assert '.lbb{display:none;' in html and 'html.ctx-analytics .lbb{display:block}' in html   # только в «Аналитике»
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert "if((!on&&!hi(m))||!visible(m)||(m.occ&&!hi(m)))" in js        # номера скрыты — выбранные видны


def test_analytics_only_defects_button(app, client):
    """«Аналитика»: кнопка под «№» убирает с 3D шпильки без дефектов (вместе с номерами) и возвращает их; выбор
    запоминается, фильтры недели и категории учитываются. В «Записать» кнопки нет — там нужны все шпильки."""
    _model(app, 'A13T')
    html = client.get('/studs/3d?ctx=analytics&weeks=0').get_data(as_text=True)
    assert 'id="odBtn"' in html and 'title="Показать только дефектные шпильки"' in html
    assert '.odb{display:none;top:116px;' in html and 'html.ctx-analytics .odb{display:grid}' in html
    assert 'html.only-def .legend .h0{display:none}' in html                      # «нет» в подписи цветов тоже не нужно
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert "&&!(onlyDef&&m.kind==='reg'&&!m.n&&m!==sel);" in js                    # m.n — дефектов в выбранном фильтре
    assert "const ODK='studmap-defects-only';" in js
    # так по умолчанию, пока человек сам не вернул все шпильки
    assert "if(CTX==='analytics'){onlyDef=true;try{onlyDef=localStorage.getItem(ODK)!=='0'}catch(e){}}" in js
    assert "'Показать все шпильки':'Показать только дефектные шпильки'" in js
    assert 'if(onlyDef){occPending=true;moveT=0}' in js                           # сменили неделю — видимость заново


def test_record_picks_several_studs(app, client):
    """«Записать»: шпильки на 3D выбираются по одной, по две, по три… (нажали ещё раз — снята); внизу карты
    «Записать (N)»; одно фото и один вид дефекта — запись по каждой выбранной."""
    _model(app, 'A13T')
    html = client.get('/studs/3d?ctx=record').get_data(as_text=True)
    assert 'id="pick"' in html and 'id="pickGo"' in html and 'html.fs .pick:not([hidden]){display:flex}' in html
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    # нажатая шпилька уходит странице, карта остаётся во весь экран; выбор страница возвращает через setPicked
    assert "if(REC&&m&&m.kind==='reg'){if(!quiet&&typeof window.__smRecordStud==='function')window.__smRecordStud({no:m.id});return}" in js
    assert 'setPicked:nums=>{PICK=new Set(' in js and "window.__smRecordGo()" in js and 'fullscreen(false);window.__smRecordStud' not in js
    with open(os.path.join(app.static_folder, 'studs.js'), encoding='utf-8') as f:
        page = f.read()
    assert 'function toggleStud(no)' in page and 'w.__smRecordGo = ' in page and 'w.__smRecordClear = clearPicks' in page
    assert 'batch = S.sels.slice();' in page and 'for (const no of batch)' in page and "fd.append('stud_no', String(no))" in page
    assert 'S.sel ' not in page.replace('S.sel ?', '')                                # одна шпилька — только при чтении старого


def test_read_only_department_sees_analytics(app, register_client):
    _model(app, 'A13T')
    c = register_client(department='ОТО')
    assert c.get('/api/studs/analytics').status_code == 200 and c.get('/analytics/studs').headers['Location'].endswith('/studs#an')
    assert c.get('/studs/3d/data/A13T/defects.json').status_code == 200


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_studs_script_has_no_syntax_errors(app):
    r = subprocess.run(['node', '--check', os.path.join(app.static_folder, 'studs.js')], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
