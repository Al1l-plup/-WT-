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
    m = re.search(r'window\.STUDMAP_INDEX=(\{.*?\});window\.', html)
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


def test_body_refits_when_map_resizes(app):
    """Во весь экран на телефоне окно карты из широкого становится узким и высоким: кузов вписывается заново
    (иначе обрезан по бокам), пока его не сдвинули пальцем или мышью; при входе и выходе из полноэкранного
    режима — всегда."""
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert 'lastFit={box:box.clone(),dir}' in js and "controls.addEventListener('start',()=>{lastFit=null})" in js
    assert 'f=lastFit||(fsRefit&&fitBox?{box:fitBox,dir:[cd.x,cd.y,cd.z]}:null);fsRefit=false;' in js
    assert 'if(f)fit(f.box,f.dir,!anim)' in js and 'lastFit={box:box.clone(),dir};fitBox=lastFit.box;' in js
    # вход и выход из полноэкранного режима — кузов вписывается заново и после поворота рукой (с того же ракурса)
    assert 'function fsPaint(){const on=fsNow();if(on!==fsWas){fsWas=on;fsRefit=true}' in js
    assert 'function animTo(t,p,instant){lastFit=null;' in js                       # к шпильке / двойной щелчок — не вписываем
    # вписывается коробка кузова целиком (все 8 углов, с перспективой), а не шар вокруг неё: сбоку кузов длиннее шара
    assert 'd=Math.max(d,q.dot(f)+Math.max(Math.abs(q.dot(r))/tx,Math.abs(q.dot(u))/ty))' in js and 'r/Math.sin(' not in js
    # кузов уже крутили руками: при развороте во весь экран камера отъезжает — по ширине видно то же, что было
    assert 'const k=halfSpan(a0)/halfSpan(camera.aspect);' in js and 'camera.position.sub(controls.target).multiplyScalar(k)' in js


def test_phone_layout(client, app):
    """Телефон: поля от 16px, всё, на что нажимают, — от 44px (кнопки моделей, участков и сторон над картой —
    34px: по просьбе цеха на 10 px ниже, чтобы не закрывали кузов), страница не уезжает вбок."""
    _model(app, 'A13T')
    html = client.get('/studs/3d').get_data(as_text=True)
    assert 'name="viewport" content="width=device-width, initial-scale=1.0"' in html
    assert 'font-size:16px' in re.search(r'input\[type=text\][^}]*\}', html).group(0)
    assert '@media(pointer:coarse){.chip,.stn .chip{height:34px;min-width:34px}.opt{min-height:44px}' in html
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
                todo.append(os.path.join(os.path.dirname(p), spec.split('?')[0]))   # ./studmap3d-bvh.js?v=N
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
    for name, ext in (('studmap3d.js', '.mjs'), ('studmap3d-worst.js', '.mjs'), ('studmap3d-cube.js', '.mjs'), ('studmap3d-loader.js', '.js')):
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


# ── скорость на телефоне ─────────────────────────────────────────────────────

def test_map_is_light_on_phones(app, client):
    """Куски модели склеиваются по узлам (2 вызова отрисовки на узел вместо 10–40), у склеенного куска — BVH
    (лучи «закрыта ли шпилька металлом» и нажатия — только по ближним треугольникам), BVH строится после
    показа кузова, по куску за раз; чёткость не переключается на каждом повороте (холст не пересоздаётся);
    номерки двигаются через transform и только когда сдвинулись; счётчик ?fps=1."""
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert "import {buildBVH,bvhHit} from './studmap3d-bvh.js?v=" in js
    assert 'mergeGeometries(list,false)' in js and 'mesh.raycast=bvhRaycast;queueBVH(mesh)' in js
    assert 'function bvhNext()' in js and 'setTimeout(bvhNext,0)' in js
    assert "kind:'reg',occ:true" in js and 'occReady()' in js         # пока проверки нет — шпильки не просвечивают
    assert 'PR_MOVE=PR_REST' in js
    assert 'el.style.transform=`translate(${px}px,${py}px) translate(-50%,-50%)`' in js and 'el.style.left' not in js
    assert r"const FPS=/[?&]fps=1\b/.test(location.search)" in js
    assert client.get('/studs/3d/js/studmap3d-bvh.js').status_code == 200


def test_every_finger_ends_at_the_canvas(app):
    """После щипка один палец снова крутит кузов: каждый палец захватывает холст 3D (OrbitControls — только
    первый), отрыв пальца над номерком или за картой передаётся холсту, а когда пальцев на экране не осталось —
    «забытые» завершаются. Щипок не считается нажатием на шпильку."""
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert "cv.addEventListener('pointerdown',e=>{ptrs.add(e.pointerId);try{cv.setPointerCapture(e.pointerId)}" in js
    assert "for(const t of ['pointermove','pointerup','pointercancel'])" in js and 'cv.dispatchEvent(new PointerEvent(t,ptrInit(e)))' in js
    assert "for(const t of ['touchend','touchcancel'])" in js
    assert 'if(ptrs.size>1){multi=true;down=null}' in js and 'if(!down||multi)return;' in js


def test_record_page_prefetches_map_code(app, client):
    """«Шпильки»: код карты качается заранее (пока снимают QR) — те же адреса и версии, что у страницы карты."""
    page = client.get('/studs').get_data(as_text=True)
    with open(os.path.join(app.root_path, app.template_folder, 'stud_map3d.html'), encoding='utf-8') as f:
        tpl = f.read()
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        bvh_v = re.search(r"studmap3d-bvh\.js\?v=(\d+)", f.read()).group(1)
    pre = re.findall(r'<link rel="prefetch" href="([^"]+)">', page)
    js_v = re.search(r'/studs/3d/js/studmap3d\.js\?v=\d+', tpl).group(0)
    loader_v = re.search(r'/static/studmap3d-loader\.js\?v=\d+', tpl).group(0)
    imap = json.loads(re.search(r'<script type="importmap">(.*?)</script>', tpl).group(1))['imports']
    assert js_v in pre and loader_v in pre and f'/studs/3d/js/studmap3d-bvh.js?v={bvh_v}' in pre
    assert imap['three'] in pre and imap['three/addons/'] + 'loaders/GLTFLoader.js' in pre
    for url in pre:
        assert client.get(url).status_code == 200, url


def test_fps_meter_passes_through(app, client):
    with open(os.path.join(app.static_folder, 'studs.js'), encoding='utf-8') as f:
        assert "'/studs/3d?ctx=record&lock=1' + FPSQ + '#'" in f.read()
    _model(app, 'A13T')
    assert client.get('/studs?fps=1').status_code == 200
    with open(os.path.join(app.static_folder, 'stud_analytics.js'), encoding='utf-8') as f:
        assert r"const FPSQ = /[?&]fps=1\b/.test(location.search) ? '&fps=1' : '';" in f.read()


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_bvh_matches_brute_force(app, tmp_path):
    """BVH даёт те же попадания луча, что полный перебор треугольников (случайный «лист металла», 400 лучей)."""
    shutil.copy(os.path.join(app.static_folder, 'studmap3d-bvh.js'), tmp_path / 'bvh.mjs')
    (tmp_path / 'check.mjs').write_text("""
import {buildBVH, bvhHit} from './bvh.mjs';
let seed = 7; const rnd = () => (seed = (seed * 1103515245 + 12345) % 2147483648) / 2147483648;
const n = 20000, P = new Float32Array(n * 9);
for (let t = 0; t < n; t++) { const cx = rnd()*4000-500, cy = rnd()*2000-1000, cz = rnd()*1500;
  for (let v = 0; v < 3; v++) { P[t*9+v*3] = cx+rnd()*80-40; P[t*9+v*3+1] = cy+rnd()*80-40; P[t*9+v*3+2] = cz+rnd()*80-40; } }
function brute(ox, oy, oz, dx, dy, dz) { let best = 1e9, bt = -1;
  for (let t = 0; t < n; t++) { const o = t*9;
    const e1x=P[o+3]-P[o], e1y=P[o+4]-P[o+1], e1z=P[o+5]-P[o+2], e2x=P[o+6]-P[o], e2y=P[o+7]-P[o+1], e2z=P[o+8]-P[o+2];
    const px=dy*e2z-dz*e2y, py=dz*e2x-dx*e2z, pz=dx*e2y-dy*e2x, det=e1x*px+e1y*py+e1z*pz;
    if (det > -1e-12 && det < 1e-12) continue;
    const inv=1/det, sx=ox-P[o], sy=oy-P[o+1], sz=oz-P[o+2], u=(sx*px+sy*py+sz*pz)*inv; if (u < 0 || u > 1) continue;
    const qx=sy*e1z-sz*e1y, qy=sz*e1x-sx*e1z, qz=sx*e1y-sy*e1x, v=(dx*qx+dy*qy+dz*qz)*inv; if (v < 0 || u+v > 1) continue;
    const tt=(e2x*qx+e2y*qy+e2z*qz)*inv; if (tt > 0 && tt < best) { best = tt; bt = t; } }
  return bt < 0 ? null : {t: best, tri: bt}; }
const B = buildBVH(P); let bad = 0, hits = 0;
for (let i = 0; i < 400; i++) { const ox = -4000, oy = rnd()*3000-1500, oz = rnd()*2500-500;
  let dx = 1, dy = rnd()*.6-.3, dz = rnd()*.6-.3; const l = Math.hypot(dx, dy, dz); dx/=l; dy/=l; dz/=l;
  const a = bvhHit(B, ox, oy, oz, dx, dy, dz, 0, 1e9), b = brute(ox, oy, oz, dx, dy, dz);
  if (b) hits++; if (!((a === null && b === null) || (a && b && Math.abs(a.t - b.t) < 1e-3))) bad++; }
const far = bvhHit(B, -4000, 0, 700, 1, 0, 0, 0, 10);    // tmax: nothing within 10 mm
console.log(JSON.stringify({bad, hits, far}));
""", encoding='utf-8')
    r = subprocess.run(['node', str(tmp_path / 'check.mjs')], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    res = json.loads(r.stdout)
    assert res['bad'] == 0 and res['hits'] > 10 and res['far'] is None


def test_side_column_only_search_and_colour(app, client):
    """Сбоку у карты — только «Поиск» и «Цвет кузова»: без подсказки, справки и блока «Для инженера»;
    карточка шпильки появляется, только когда шпилька выбрана."""
    _model(app, 'A13T')
    html = client.get('/studs/3d').get_data(as_text=True)
    assert 'class="about"' not in html and '#eng{display:none}' in html and '.card[hidden]{display:none}' in html
    assert 'id="sf"' in html and 'data-body="silver"' in html and 'data-body="asphalt"' in html
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert "if(!sel){c.hidden=true;c.innerHTML='';return}c.hidden=false;" in js and 'Нажмите на шпильку: увидите' not in js


def test_total_studs_on_map(app, client):
    """Сколько шпилек у модели — на самой карте (просьба 2026-12-22): всего, а на участке — сколько из них.
    Число считается из studs.json модели, в коде его нет; меняется вместе с участком и моделью."""
    _model(app, 'A13T')
    html = client.get('/studs/3d').get_data(as_text=True)
    assert html.index('class="legend"') < html.index('id="ro"') < html.index('id="total"')   # справа внизу, под координатами точки
    assert '.total[hidden],html.ctx-record .total{display:none}' in html    # в «Записать» числа нет
    with open(os.path.join(app.static_folder, 'studmap3d.js'), encoding='utf-8') as f:
        js = f.read()
    assert 'all=STUDS.studs.length,n=STUDS.studs.filter(s=>s.station===station).length' in js
    assert 'station?`${station}: ${n} из ${all}`:`Всего шпилек: ${all}`' in js
    assert 'renderStn();renderTotal();' in js[js.index('function applyStation'):js.index('function renderLayers')]
