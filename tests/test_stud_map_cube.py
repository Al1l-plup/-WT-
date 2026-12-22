"""3D: кубик видов, как в CAD, вместо кнопок «Изо / Спереди / …», модель и участок — в одной строке (просьба 2026-12-22).

Кубик поворачивается вместе с кузовом. Нажали на грань — вид с этой стороны, на ребро или угол — наискосок; потянули —
кузов крутится; домик — обычный вид. Геометрия — чистые функции app/static/studmap3d-cube.js."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
CUBE = ROOT / 'app/static/studmap3d-cube.js'
JS = (ROOT / 'app/static/studmap3d.js').read_text(encoding='utf-8')
PAGE = (ROOT / 'app/templates/stud_map3d.html').read_text(encoding='utf-8')
node = pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')


def _js(tmp_path, expr):
    shutil.copy(CUBE, tmp_path / 'cube.mjs')
    (tmp_path / 'check.mjs').write_text(f"import * as C from './cube.mjs';\nconsole.log(JSON.stringify({expr}));", encoding='utf-8')
    r = subprocess.run(['node', str(tmp_path / 'check.mjs')], capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


@node
def test_faces_have_the_names_of_the_old_views(tmp_path):
    """Стороны — те же, что были у кнопок (VIEWS карты): «Спереди» — камера со стороны −x, «Слева» — со стороны −y."""
    faces = _js(tmp_path, 'C.FACES.map(f=>[f.k,f.name,f.n])')
    assert faces == [['front', 'Спереди', [-1, 0, 0]], ['back', 'Сзади', [1, 0, 0]], ['left', 'Слева', [0, -1, 0]],
                     ['right', 'Справа', [0, 1, 0]], ['top', 'Сверху', [0, 0, 1]], ['bottom', 'Снизу', [0, 0, -1]]]
    views = dict(re.findall(r'(\w+):\[([^\]]+)\]', re.search(r'const VIEWS=\{(.*?)\};', JS).group(1)))
    for k, _, n in faces:
        assert [round(float(x)) for x in views[k].split(',')] == n


@node
def test_zones_give_26_directions(tmp_path):
    """6 граней, 12 рёбер, 8 углов; середина грани — ровно её сторона, у ребра и угла — одна сторона на всех гранях."""
    z = _js(tmp_path, 'C.FACES.map(f=>C.zones(f))')
    assert all(len(f) == 9 for f in z)
    dirs = {tuple(d) for f in z for d in f}
    assert len(dirs) == 26 and all(max(map(abs, d)) == 1 for d in dirs)
    assert [f[4] for f in z] == _js(tmp_path, 'C.FACES.map(f=>f.n)')
    # «Спереди»: справа на экране — левый борт (−y), сверху — крыша
    assert z[0][2] == [-1, -1, 1] and z[0][6] == [-1, 1, -1]


@node
def test_face_looks_at_you_unmirrored(tmp_path):
    """Камера спереди: грань «Спереди» на экране прямая — её строка идёт вправо, столбец вниз, лицо к зрителю."""
    m = _js(tmp_path, """(()=>{const view=[0,0,-1,0, -1,0,0,0, 0,1,0,0, 0,0,0,1];   // мир → камера у −x: вправо −y, вверх z, к зрителю −x
        const nums=s=>s.match(/-?[\\d.]+(?:e-?\\d+)?/g).slice(1).map(Number),A=nums(C.turn(view)),B=nums(C.place(C.FACES[0],30)),R=[];
        for(let c=0;c<4;c++)for(let r=0;r<4;r++)R.push(Math.round([0,1,2,3].reduce((a,k)=>a+A[k*4+r]*B[c*4+k],0)));return R})()""")
    assert m == [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 30, 1]


def test_cube_replaces_the_view_buttons():
    assert 'id="cube"' in PAGE and 'data-v=' not in PAGE and '>Изо</button>' not in PAGE
    assert 'id="cubeHome"' in PAGE and 'aria-label="Обычный вид"' in PAGE
    phone = re.search(r'@media\(max-width:700px\)\{(.*?)\n\}', PAGE, re.S).group(1)
    assert '.cube{display:none}' in phone                                 # на телефоне кузов крутят пальцем, кнопок и не было


def test_model_and_section_stand_in_one_row():
    wide = re.search(r'@media\(min-width:701px\)\{(.*?)\n\}', PAGE, re.S).group(1)
    assert re.search(r'\.stn,\.mdl\{[^}]*width:auto', wide) and 'content:attr(aria-label)' in wide
