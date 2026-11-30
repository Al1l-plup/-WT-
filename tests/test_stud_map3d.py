"""3D-карта шпилек по CAD (/studs/3d): модели из папки данных сервера (не из git), код карты и three.js
без сборки (importmap), сжатие, права."""
import gzip
import hashlib
import json
import os
import re
import shutil
import subprocess

import pytest

from app.blueprints import stud_map3d as sm3

GLB = b'glTF\x02\x00\x00\x00' + b'\x00' * 40


def _root(app):
    return os.path.join(os.path.dirname(app.config['DB_PATH']), 'studmap3d')


def _model(app, code, asm=('FF', 'RF'), glb=True, title=None):
    """Папка модели как в пакете studmap3d: studs.json, catalog.json, models/<узел>.glb."""
    d = os.path.join(_root(app), code)
    os.makedirs(os.path.join(d, 'models'), exist_ok=True)
    studs = {'model': code, 'title': title or code, 'brand': 'Chery',
             'assemblies': [{'k': k, 'n': 'узел ' + k} for k in asm],
             'stations': {'FF': {'name': 'Передний пол', 'asm': ['FF'], 'studs': ['305']}},
             'studs': [{'no': '305', 'station': 'FF', 'asm': 'FF', 'part': 'N90068401', 'pos': [800, 560, -40],
                        'dir': [0, 0, 1], 'src': 'cad'}], 'notes': {'cad': 'точно по CAD'}}
    with open(os.path.join(d, 'studs.json'), 'w', encoding='utf-8') as f:
        json.dump(studs, f, ensure_ascii=False)
    with open(os.path.join(d, 'catalog.json'), 'w', encoding='utf-8') as f:
        json.dump({'assemblies': {k: {'studs': [], 'nuts': [], 'spotwelds': [], 'other': []} for k in asm}}, f)
    if glb:
        for k in asm:
            with open(os.path.join(d, 'models', k + '.glb'), 'wb') as f:
                f.write(GLB + k.encode())
    return d


def _sha(path):
    with open(path, 'rb') as f:
        return hashlib.sha1(f.read()).hexdigest()[:10]


def _index(html):
    m = re.search(r'window\.STUDMAP_INDEX=(\{.*?\});</script>', html)
    return json.loads(m.group(1)) if m else None


# ── страница ─────────────────────────────────────────────────────────────────

def test_anonymous_gets_nothing(anon_client):
    for url in ('/studs/3d', '/studs/3d/data/A13T/studs.json', '/studs/3d/js/studmap3d.js'):
        assert anon_client.get(url).status_code in (302, 401), url


def test_page_without_models(client):
    html = client.get('/studs/3d').get_data(as_text=True)
    assert 'Модели 3D-карты не установлены' in html
    assert 'STUDMAP_INDEX' not in html and 'studmap3d.js' not in html


def test_page_lists_models_from_data_folder(app, client):
    a13 = _model(app, 'A13T', title='Chery A13T')
    cs = _model(app, 'CS55p', asm=('EC',), title='Changan CS55 Plus')
    _model(app, 'P01', glb=False)                                   # нет моделей узлов — пропускается
    os.makedirs(os.path.join(_root(app), 'tools'))                  # служебные папки пакета — не модели
    html = client.get('/studs/3d').get_data(as_text=True)
    idx = _index(html)
    assert idx['order'] == ['CS55p', 'A13T']                        # порядок кнопок — как в цехе
    m = idx['models']['A13T']
    assert m['title'] == 'Chery A13T' and [a['k'] for a in m['assemblies']] == ['FF', 'RF']
    assert m['models'] == {'FF': _sha(os.path.join(a13, 'models', 'FF.glb')), 'RF': _sha(os.path.join(a13, 'models', 'RF.glb'))}
    assert m['studs'] == _sha(os.path.join(a13, 'studs.json')) and m['catalog'] == _sha(os.path.join(a13, 'catalog.json'))
    assert m['stations'] == {'FF': ['FF']} and 'CS55p' in idx['models'] and 'P01' not in idx['models']
    assert os.path.isdir(cs)
    # код карты: three.js и карта — модули без сборки, данные — из /studs/3d/data/
    assert "window.STUDMAP_ROOT='/studs/3d/data/'" in html
    assert re.search(r'<script src="/static/studmap3d-loader\.js\?v=\d+"></script>', html)
    assert re.search(r'<script type="module" src="/studs/3d/js/studmap3d\.js\?v=\d+"></script>', html)
    assert '"three":"/studs/3d/js/vendor/three-r180/three.module.min.js"' in html
    assert 'href="/studs"' in html                                 # назад в раздел


def test_index_follows_files(app, client):
    """Положили новую версию модели — хеш в странице меняется (телефоны скачают только её)."""
    d = _model(app, 'A13T')
    before = _index(client.get('/studs/3d').get_data(as_text=True))['models']['A13T']['models']['FF']
    with open(os.path.join(d, 'models', 'FF.glb'), 'wb') as f:
        f.write(GLB + b'new version')
    after = _index(client.get('/studs/3d').get_data(as_text=True))['models']['A13T']['models']['FF']
    assert before != after == _sha(os.path.join(d, 'models', 'FF.glb'))


def test_phone_layout(client, app):
    """Телефон: поля от 16px, всё, на что нажимают, — от 44px, страница не уезжает вбок."""
    _model(app, 'A13T')
    html = client.get('/studs/3d').get_data(as_text=True)
    assert 'name="viewport" content="width=device-width, initial-scale=1.0"' in html
    assert 'font-size:16px' in re.search(r'input\[type=text\][^}]*\}', html).group(0)
    assert '@media(pointer:coarse){.chip,.stn .chip{height:44px;min-width:44px}.opt{min-height:44px}' in html
    assert 'min-height:44px' in re.search(r'\.back\{[^}]*\}', html).group(0)


def test_studs_page_links_3d_map(client):
    html = client.get('/studs').get_data(as_text=True)
    assert 'href="/studs/3d"' in html and '3D-карта шпилек' in html


def test_read_only_department_sees_map(app, register_client):
    """ОТО в «Шпильках» только читает — 3D-карту и её данные видит."""
    _model(app, 'A13T')
    c = register_client(department='ОТО')
    assert c.get('/studs/3d').status_code == 200
    assert c.get('/studs/3d/data/A13T/studs.json').status_code == 200
    assert c.get('/studs/3d/js/studmap3d.js').status_code == 200


# ── данные моделей ───────────────────────────────────────────────────────────

def test_data_files(app, client):
    d = _model(app, 'A13T')
    r = client.get('/studs/3d/data/A13T/models/FF.glb?v=abc')
    assert r.status_code == 200 and r.data == GLB + b'FF' and r.mimetype == 'model/gltf-binary'
    assert 'max-age=31536000' in r.headers['Cache-Control']            # в ссылке хеш — можно кешировать
    r = client.get('/studs/3d/data/A13T/studs.json')
    assert r.status_code == 200 and r.get_json()['studs'][0]['no'] == '305' and r.headers['Cache-Control'] == 'no-cache'
    z = client.get('/studs/3d/data/A13T/studs.json?v=1', headers={'Accept-Encoding': 'gzip, deflate'})
    assert z.headers['Content-Encoding'] == 'gzip' and 'max-age=31536000' in z.headers['Cache-Control']
    with open(os.path.join(d, 'studs.json'), 'rb') as f:
        assert gzip.decompress(z.data) == f.read()


@pytest.mark.parametrize('path', ['A13T/index.html', 'A13T/tools/reindex.py', 'A13T/models/FF.txt', 'A13T/models/../studs.json',
                                  'A13T/..%2F..%2Fwelding_shop.db', '..%2Fwelding_shop.db', 'A13T/models/sub/FF.glb',
                                  'A%2E13T/studs.json', 'NOPE/studs.json', 'A13T/models/NO.glb'])
def test_data_only_model_files(app, client, path):
    d = _model(app, 'A13T')
    for extra in ('index.html', 'tools/reindex.py', 'models/FF.txt'):
        os.makedirs(os.path.dirname(os.path.join(d, extra)), exist_ok=True)
        with open(os.path.join(d, extra), 'w') as f:
            f.write('x')
    assert client.get('/studs/3d/data/' + path).status_code == 404


# ── код карты и three.js ─────────────────────────────────────────────────────

def test_js_files_compressed(app, client):
    plain = client.get('/studs/3d/js/vendor/three-r180/three.core.min.js', headers={'Accept-Encoding': 'identity'})
    assert plain.status_code == 200 and 'javascript' in plain.headers['Content-Type'] and plain.headers.get('Content-Encoding') is None
    z = client.get('/studs/3d/js/vendor/three-r180/three.core.min.js', headers={'Accept-Encoding': 'gzip'})
    assert z.headers['Content-Encoding'] == 'gzip' and gzip.decompress(z.data) == plain.data
    assert len(z.data) < len(plain.data) / 3
    assert client.get('/studs/3d/js/studmap3d.js').status_code == 200


@pytest.mark.parametrize('path', ['studs.js', 'vendor/three-r180/three.LICENSE.txt', 'vendor/three-r180/../../studs.js',
                                  'vendor/jsQR.js', 'vendor/three-r180/nope.js', '..%2Fconfig.py'])
def test_js_only_map_code(client, path):
    assert client.get('/studs/3d/js/' + path).status_code == 404


def test_every_module_resolves(app):
    """Всё, что подключает страница и что импортируют модули (importmap + относительные пути), лежит в проекте."""
    static = app.static_folder
    with open(os.path.join(app.root_path, app.template_folder, 'stud_map3d.html'), encoding='utf-8') as f:
        html = f.read()
    imap = json.loads(re.search(r'<script type="importmap">(.*?)</script>', html).group(1))['imports']
    pref = '/studs/3d/js/'

    def local(url):
        assert url.startswith(pref), url
        return os.path.join(static, url[len(pref):])

    todo = [local(imap['three']), os.path.join(static, 'studmap3d.js')]
    seen = set()
    while todo:
        p = os.path.normpath(todo.pop())
        if p in seen:
            continue
        seen.add(p)
        assert os.path.isfile(p), p
        with open(p, encoding='utf-8') as f:
            src = f.read()
        for spec in re.findall(r'(?:^|;|\n)\s*import\s*(?:[\w*{}\s,$]+from\s*)?["\']([^"\']+)["\']', src) + \
                re.findall(r'\bfrom\s*["\'](\.{1,2}/[^"\']+)["\']', src):
            if spec == 'three':
                todo.append(local(imap['three']))
            elif spec.startswith('three/addons/'):
                todo.append(local(imap['three/addons/']) + spec[len('three/addons/'):])
            elif spec.startswith('.'):
                todo.append(os.path.join(os.path.dirname(p), spec))
            else:
                pytest.fail(f'{p}: импорт {spec!r} не из importmap')
    names = {os.path.relpath(p, static).replace(os.sep, '/') for p in seen}
    assert {'vendor/three-r180/three.core.min.js', 'vendor/three-r180/addons/loaders/GLTFLoader.js',
            'vendor/three-r180/addons/utils/BufferGeometryUtils.js', 'vendor/three-r180/addons/libs/meshopt_decoder.module.js',
            'vendor/three-r180/addons/controls/OrbitControls.js'} <= names


def test_three_version_and_license(app):
    """three.js (MIT) — только вместе с текстом лицензии; версия совпадает с именем папки (кеш на год)."""
    root = os.path.join(app.static_folder, 'vendor', 'three-r180')
    with open(os.path.join(root, 'three.core.min.js'), encoding='utf-8') as f:
        assert re.search(r'="180",', f.read()), 'three.js другой версии — новая папка three-rNNN и importmap'
    with open(os.path.join(root, 'three.LICENSE.txt'), encoding='utf-8') as f:
        lic = f.read()
    assert 'The MIT License' in lic and 'three.js authors' in lic
    with open(os.path.join(root, 'addons', 'libs', 'meshopt_decoder.module.js'), encoding='utf-8') as f:
        assert 'MIT License' in f.read(300)
    with open(os.path.join(app.static_folder, 'vendor', 'README.md'), encoding='utf-8') as f:
        assert 'three-r180' in f.read()


def test_loader_reads_index(app):
    """Загрузчик: ссылка #модель-участок, только узлы участка, скрытые узлы (off) не качаются; кеш — IndexedDB."""
    with open(os.path.join(app.static_folder, 'studmap3d-loader.js'), encoding='utf-8') as f:
        js = f.read()
    assert "base=(window.STUDMAP_ROOT||'')+M+'/'" in js and "indexedDB.open('studmap3d',1)" in js
    assert 'B.stations[st]' in js and 'a.off' in js


def test_station_views_from_data(app):
    """Виды участка (кнопки «Сверху (32)» / «Снизу (17)», арки по одной) берутся из studs.json — их заранее
    считает инструмент пакета так, чтобы камера показала каждую шпильку участка; без них — расчёт в карте."""
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert 'Array.isArray(info.sides)' in js and "const VNAME={top:'сверху',bottom:'снизу'" in js
    assert 'function dirSplit(R)' in js                          # запасной расчёт для старых данных


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_scripts_have_no_syntax_errors(app, tmp_path):
    for name, ext in (('studmap3d.js', '.mjs'), ('studmap3d-loader.js', '.js')):
        p = tmp_path / ('check' + ext)
        shutil.copy(os.path.join(app.static_folder, name), p)
        r = subprocess.run(['node', '--check', str(p)], capture_output=True, text=True)
        assert r.returncode == 0, name + ': ' + r.stderr


def test_build_index_reports_broken_model(tmp_path):
    d = tmp_path / 'A01'
    d.mkdir()
    (d / 'studs.json').write_text('{oops', encoding='utf-8')
    idx = sm3.build_index(str(tmp_path))
    assert idx['order'] == [] and 'studs.json не читается' in idx['skipped']['A01']
    assert sm3.build_index(str(tmp_path / 'nope')) == {'order': [], 'models': {}, 'skipped': {}}
