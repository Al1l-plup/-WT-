"""«Пять худших» на 3D в «Аналитике» → «Шпильки» (выбор 2026-12-22): вместо номеров у каждой шпильки — пять выносок с
линиями к самым плохим; у остальных № и число дефектов появляются при наведении и нажатии; «№» включает все номера.
Правила (кто худший, где стоит выноска) — чистые функции app/static/studmap3d-worst.js."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_stud_map import _model

ROOT = Path(__file__).resolve().parents[1]
WORST = ROOT / 'app/static/studmap3d-worst.js'
node = pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')


def _js(tmp_path, expr):
    shutil.copy(WORST, tmp_path / 'worst.mjs')
    (tmp_path / 'check.mjs').write_text(f"import * as W from './worst.mjs';\nconsole.log(JSON.stringify({expr}));", encoding='utf-8')
    r = subprocess.run(['node', str(tmp_path / 'check.mjs')], capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _studs(**n):
    return json.dumps([{'id': k[1:], 'n': v} for k, v in n.items()])


@node
def test_five_worst_by_defects(tmp_path):
    """Больше дефектов — выше; поровну — меньший номер, поэтому при повороте кузова набор не прыгает."""
    got = _js(tmp_path, f'W.worst({_studs(s1103=7, s285=8, s278=16, s300=0, s836=10, s279=8, s280=12, s301=1)})')
    assert [(x['id'], x['n']) for x in got] == [('278', 16), ('280', 12), ('836', 10), ('279', 8), ('285', 8)]
    tie = _js(tmp_path, f'W.worst({_studs(s1103=2, s99=2, s285=2, s278=2, s286=2, s280=2)})')
    assert [x['id'] for x in tie] == ['99', '278', '280', '285', '286']


@node
def test_single_defects_are_not_the_worst(tmp_path):
    """Дефектных шпилек больше пяти — шпилька с одним дефектом не «худшая»: какие из одинаковых подписать, выбрать нечем.
    Пять и меньше — подписаны все."""
    many = _js(tmp_path, f'W.worst({_studs(s1=3, s2=1, s3=1, s4=1, s5=1, s6=1, s7=2)})')
    assert [x['id'] for x in many] == ['1', '7']
    assert _js(tmp_path, f'W.worst({_studs(s1=1, s2=1, s3=1, s4=1, s5=1, s6=1)})') == []
    few = _js(tmp_path, f'W.worst({_studs(s9=1, s2=1, s5=0)})')
    assert [x['id'] for x in few] == ['2', '9']


BOX = {'W': 1180, 'x0': 270, 'x1': 880, 'y0': 330, 'y1': 830, 'pitch': 34, 'top': 70, 'topR': 184, 'low': 850}
PHONE = {'W': 357, 'x0': 40, 'x1': 330, 'y0': 118, 'y1': 318, 'pitch': 44, 'top': 24, 'topR': 184, 'low': 345}


def _layout(tmp_path, items, box=BOX, **over):
    """{№: место выноски}: x, y — левый верхний угол, w — ширина, lx, ly — конец линии."""
    b = {**box, **over}
    items = [{'id': i, 'x': x, 'y': y, 'w': w} for i, x, y, w in items]
    got = {x['id']: x for x in _js(tmp_path, f'W.layout({json.dumps(items)}, {json.dumps(b)})')}
    assert set(got) == {i['id'] for i in items}
    for i in items:
        got[i['id']]['w'] = i['w']
    return got


def _apart(got):
    """Выноски (высота 28) не заходят друг на друга."""
    v = list(got.values())
    return all(p['x'] + p['w'] <= q['x'] or q['x'] + q['w'] <= p['x'] or abs(p['y'] - q['y']) >= 28
               for n, p in enumerate(v) for q in v[n + 1:])


@node
def test_callouts_stand_beside_the_body_without_overlap(tmp_path):
    """Компьютер: выноски — столбиками слева и справа от кузова, в порядке шпилек сверху вниз."""
    got = _layout(tmp_path, [('280', 446, 616, 92), ('285', 314, 664, 86), ('279', 545, 669, 86), ('836', 796, 492, 92), ('278', 588, 706, 92)])
    assert {k: v['side'] for k, v in got.items()} == {'280': -1, '285': -1, '279': -1, '836': 1, '278': 1}
    assert all(got[k]['x'] + got[k]['w'] == got[k]['lx'] == 270 - 14 for k in ('280', '285', '279'))    # край у кузова — к нему линия
    assert all(got[k]['x'] == got[k]['lx'] == 880 + 14 for k in ('836', '278'))
    assert got['280']['y'] < got['285']['y'] < got['279']['y'] and _apart(got)
    assert got['836']['ly'] == 492 == got['836']['y'] + 14                       # линия — в середину выноски, у высоты шпильки


@node
def test_no_more_than_three_callouts_on_a_side(tmp_path):
    """Все шпильки с одной стороны — столбики всё равно 3 и 2; справа — ниже кнопок ⛶ / № / «только дефектные»."""
    got = _layout(tmp_path, [(str(n), 800 + n, 80 + n * 3, 92) for n in range(5)])
    assert sorted(v['side'] for v in got.values()) == [-1, -1, 1, 1, 1] and _apart(got)
    assert all(v['ly'] >= (184 if v['side'] == 1 else 70) for v in got.values())
    low = _layout(tmp_path, [(str(n), 800 + n, 80 + n * 3, 92) for n in range(5)], low=250)     # низкий кадр — теснее, но на экране
    assert all(v['ly'] <= 250 for v in low.values()) and _apart(low)


@node
@pytest.mark.parametrize('width', [357, 302])
def test_phone_callouts_stand_above_and_below_the_body(tmp_path, width):
    """Телефон: кузов во всю ширину, сбоку места нет — выноски рядами над кузовом (не больше двух, рядом кнопки) и под ним."""
    pts = [('280', 111, 240, 92), ('285', 76, 258, 86), ('279', 169, 259, 86), ('836', 281, 188, 92), ('278', 169, 275, 92)]
    got = _layout(tmp_path, pts, PHONE, W=width, x1=width - 27)
    top, low = [k for k in got if got[k]['side'] == -1], [k for k in got if got[k]['side'] == 1]
    assert len(top) == 2 and len(low) == 3 and '836' in top and _apart(got)
    assert all(v['x'] >= 8 and v['x'] + v['w'] <= width - 8 for v in got.values())
    assert all(got[k]['y'] + 28 == got[k]['ly'] <= 118 and got[k]['x'] + got[k]['w'] <= width - 64 for k in top)
    assert all(got[k]['y'] == got[k]['ly'] >= 318 for k in low)
    assert all(v['lx'] == v['x'] + v['w'] / 2 for v in got.values())


@node
def test_callouts_keep_their_side_while_turning(tmp_path):
    """Пока кузов крутят, выноска остаётся на своей стороне — не перескакивает; остановились — раскладка заново."""
    items = [('a', 400, 300, 92), ('b', 700, 300, 92)]
    got = _layout(tmp_path, items, keep={'a': 1, 'b': -1})
    assert (got['a']['side'], got['b']['side']) == (1, -1)
    got = _layout(tmp_path, items)
    assert (got['a']['side'], got['b']['side']) == (-1, 1)


@node
def test_hint_does_not_cover_callouts(tmp_path):
    """Подсказка — над шпилькой; если там выноска — под шпилькой или сбоку, но в кадре и не поверх выноски."""
    def at(x, y, busy=(), size=(130, 26), frame=(1000, 600)):
        a = json.dumps([{'x': x, 'y': y}, size, frame, [{'x': bx, 'y': by, 'w': w} for bx, by, w in busy]])
        return _js(tmp_path, f'W.hintAt(...{a})')
    assert at(500, 300) == {'x': 435, 'y': 300 - 12 - 26}
    assert at(500, 300, [(450, 255, 92)])['y'] > 300                             # над шпилькой занято — ниже
    side = at(500, 300, [(450, 255, 92), (450, 318, 92)])                        # и ниже занято — сбоку
    assert side['x'] >= 500 or side['x'] + 130 <= 500
    assert at(500, 10)['y'] > 10 and at(5, 300)['x'] == 8 and at(995, 300)['x'] == 1000 - 8 - 130    # края кадра


@node
def test_hint_text(tmp_path):
    got = _js(tmp_path, "[16, 1, 3, 11, 21, 0].map(n => W.hint('278', n))")
    assert got == ['№ 278 · 16 дефектов', '№ 278 · 1 дефект', '№ 278 · 3 дефекта', '№ 278 · 11 дефектов',
                   '№ 278 · 21 дефект', '№ 278 · нет дефектов']


def test_map_shows_worst_by_default(app, client):
    """По умолчанию — выноски; «№» меняет их на все номера, выбор запоминается. Ключ новый: у кого под прежним умолчанием
    осталось «номера показаны», тоже увидят новый вид. В «Записать» всё как было — там номера нужны."""
    _model(app, 'A13T')
    html = client.get('/studs/3d?ctx=analytics&weeks=0').get_data(as_text=True)
    js = (ROOT / 'app/static/studmap3d.js').read_text(encoding='utf-8')
    assert re.search(r"import \{[^}]*\bworst\b[^}]*\} from './studmap3d-worst\.js\?v=3';", js)
    assert "const LBK='studmap-labels2';" in js
    assert "if(CTX==='analytics'){let on=false;try{on=localStorage.getItem(LBK)==='1'}catch(e){}setLabels(on)}" in js
    assert "const callouts=()=>CTX==='analytics'&&!labelsOn;" in js
    assert "hi=m=>(m===sel&&!callouts())||PICK.has(m.id)" in js                 # выбранную подписывает подсказка
    assert '.lbb[aria-pressed=true]{background:var(--stud)' in html and 'line-through' not in html
    assert client.get('/studs/3d/js/studmap3d-worst.js?v=3').status_code == 200


def test_callout_is_a_button_under_a_finger(app, client):
    """Выноска нажимается, как номер: палец, поставленный на неё, крутит кузов, короткое нажатие выбирает шпильку."""
    _model(app, 'A13T')
    html = client.get('/studs/3d?ctx=analytics&weeks=0').get_data(as_text=True)
    js = (ROOT / 'app/static/studmap3d.js').read_text(encoding='utf-8')
    assert "const LBL='.lb,.co';" in js and js.count('closest(LBL)') == 2 and 'el.matches(LBL)' in js
    assert re.search(r'\.co\{[^}]*height:28px', html) and re.search(r'\.co::after\{[^}]*inset:-8px 0', html)   # 28 + 16 = 44 px
    assert 'touch-action:none' in re.search(r'\.co\{([^}]*)\}', html).group(1)
    # подсказка — у шпильки под мышью и у выбранной; мышь с нажатой кнопкой крутит кузов
    assert "if(e.pointerType!=='mouse'||e.buttons||CTX!=='analytics')" in js
