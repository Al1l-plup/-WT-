"""Аналитика шпилек: спокойные таблицы (просьба 2026-12-22, выбран вариант с рисунка).

Яркая — только текущая неделя, прошлые приглушены; красная — одна клетка, самый плохой день BS; цветом — только то, что меняется.
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_stud_map_dark import _contrast, _rgb

ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / 'app/static/stud_analytics.js').read_text(encoding='utf-8')
PAGE = ''.join((ROOT / f).read_text(encoding='utf-8') for f in ('app/static/stud_analytics.css', 'app/templates/_stud_analytics.html'))
node = pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')


def _fn(name):
    """Функция или стрелка верхнего уровня панели — целиком, как в файле."""
    found = re.search(rf'^  function {name}\(.*?^  }}$', JS, re.M | re.S) or re.search(rf'^  const {name} = .*?;$', JS, re.M)
    assert found, name
    return found.group(0)


def _node(tmp_path, names, body):
    src = tmp_path / 'calm.cjs'
    src.write_text("""
const de = (tag, cls, text) => ({ tag, cls: cls || '', text: text === undefined ? '' : text, kids: [], style: { setProperty() {} }, appendChild(x) { this.kids.push(x); },
  append(...x) { this.kids.push(...x); }, set innerHTML(v) { this.html = v; }, set textContent(v) { this.text = v; } });
const bt = String, wf = w => w, stn = x => x, LBL = x => x, sum = rs => rs.reduce((a, r) => a + r.studs, 0);
const window = { DefectPics: { stick: '<svg stick>', missing: '<svg missing>' } };
const Ui = [{ key: 'Непровар (SW)', short: 'Непровар', color: '#D3922A', pic: 'stick' }, { key: 'Отсутствует', short: 'Отсутствует', color: '#CF4339', pic: 'missing' }];
const show = td => [td.cls, ...td.kids.filter(k => k.tag).map(k => k.cls + ':' + k.text)].join(' ');
""" + '\n'.join(_fn(n) for n in names) + '\nprocess.stdout.write(JSON.stringify(' + body + '));', encoding='utf-8')
    return json.loads(subprocess.run(['node', str(src)], capture_output=True, check=True).stdout.decode('utf-8'))


@node
def test_only_the_current_week_stands_out(tmp_path):
    assert _node(tmp_path, ['cell'], "[cell(17, false), cell(5, true), cell(0, true), cell(26, false, true), cell(null, true, false, 'dd')].map(show)") == [
        'hv hb:17', 'hv hb now:5', 'hv hz:—', 'hv hb hot:26', 'hv dd']


@node
def test_one_worst_day_is_red(tmp_path):
    """Самый плохой день — самое большое число по дням; одна-две шпильки за день — ещё не «плохой день»."""
    assert _node(tmp_path, ['worst'], '[worst([1, 26, null, 9, 0]), worst([2, 1, 2]), worst([null, 0]), worst([3, 1])]') == [26, 0, 0, 3]
    got = _node(tmp_path, ['cell', 'dayCells'], """dayCells([1, 26, 9, null], [{ days: ['14', '18'] }, { days: ['21', '22'] }], 26).map(show)""")
    assert got == ['hv dd d0 hb:1', 'hv dd hb hot:26', 'hv dd d0 hb now:9', 'hv dd']
    # красная клетка — только в таблицах по дням и только в главных строках: не в брендах, не во «Всего», не в неделях
    assert JS.count('worst(') == 3 and 'function worst(v)' in JS
    assert "put(byKind, '', worst(byKind.flatMap(x => x.d)));" in JS and "put(byBrand, '');" in JS


@node
def test_colour_only_where_something_changes(tmp_path):
    got = _node(tmp_path, ['trend'], "[trend(0, 0, 'W52', 3), trend(0, 0, 'W52', 0), trend(3, 0, 'W52', 1), trend(0, 1, 'W52', 3), trend(1, 4, 'W52', 1), trend(17, 5, 'W52', 15), trend(2, 2, 'W52', 2)]")
    assert got == [['0 две недели', 'tl'], ['0 три недели', 'tl'], ['0 в W52', 'td'], ['↑\u00a0появились', 'tn'], ['↑\u00a0растёт', 'tu'],
                   ['↓\u00a0снижается', 'td'], ['→\u00a0на уровне', 'tl']]


@node
def test_area_name_first_brand_quiet(tmp_path):
    body = """[areaLabel({ model: 'A13T', place: 'FRONT FLOOR' }, [15, 17, 5]), areaLabel({ model: 'A13T', place: 'ENGINE COMP' }, [3, 0, 0]),
      areaLabel({ model: 'P01', place: 'FRONT FLOOR' }, [0, 0, 0]), areaLabel({ label: 'Остальные · 12' }, [1, 0, 2])].map(show)"""
    assert _node(tmp_path, ['areaLabel'], body) == ['tl0 on ar-m:A13T ar-p:FRONT FLOOR', 'tl0 ar-m:A13T ar-p:ENGINE COMP',
                                                    'tl0 none ar-m:P01 ar-p:FRONT FLOOR', 'tl0 on ar-p:Остальные · 12']


@node
def test_common_kinds_with_the_picture(tmp_path):
    """«Частые виды» GA и BS (просьба 2026-12-23) — с рисунком вида, как в журнале; второй вид — тише, без рисунка; на телефоне — без рисунка."""
    rows = "[{ category: 'Непровар (SW)', studs: 10 }, { category: 'Отсутствует', studs: 1 }]"
    got = _node(tmp_path, ['topCats', 'catsInto'], f"[catsInto(de('td'), {rows}, true), catsInto(de('td'), {rows}), catsInto(de('td'), [], true)].map(td => [td.text, ...td.kids.filter(k => k.tag).map(k => [k.cls, k.html || k.text, k.kids.map(x => x.tag + ' ' + x.text).join()])])")
    first, second = ['fc', 'Непровар ', 'b 10'], ['fc fc2', 'Отсутствует ', 'b 1']
    assert got == [['', ['pic', '<svg stick>', ''], first, second], ['', first, second], ['', ['hz', '—', '']]]
    assert '.smp .ht.days td.tm:has(.pic) { position: relative; padding-left: 52px; } .smp .ht.days td.tm .pic { position: absolute; left: 12px; top: 50%; margin: -12px 0 0; }' in PAGE      # второй вид на новой строке — под первым, а не под рисунком
    assert "catsInto(de('td', 'tm'), cur, true)" in JS and "catsInto(de('td', 'tm'), now, true)" in JS


def test_heat_map_is_gone():
    assert 'heat(' not in JS and '--heat' not in PAGE and not re.search(r'\.hb\.h[1-4]', PAGE)
    assert '.smp #gaBstTable .hb { min-width: 32px; padding: 4px 2px; }' in PAGE       # 375 px: «↓ снижается» целиком
    assert "'Частые виды · ' + wf(wc)" in JS and 'Частые виды, шт.' not in JS


def test_calm_colours_are_readable():
    """Приглушённые числа, плашка недели и красная клетка читаются в обеих темах (4.5 : 1)."""
    names = ('ink', 'muted', 'hot', 'dn', 'new', 'up')
    values = {n: re.findall(rf'--{n}: (#[0-9a-fA-F]{{6}})', PAGE) for n in names}
    assert {n: len(v) for n, v in values.items()} == dict.fromkeys(names, 2)                      # светлая и тёмная
    assert '--panel: var(--card);' in PAGE and '--panel: #' not in PAGE                                                     # лежит в карточке журнала — на её фоне
    style = (ROOT / 'app/static/style.css').read_text(encoding='utf-8')
    values['panel'] = re.findall(r'^\s*--card: ?(#[0-9a-fA-F]{6})', style, re.M)[::-1]              # в style.css тёмная — первой
    assert '.smp .hb.now { background: color-mix(in srgb, var(--ink) 9%, transparent); color: var(--ink);' in PAGE
    assert '.smp .hb.hot { background: var(--hot); color: #fff;' in PAGE
    for i in (0, 1):
        v = {n: _rgb(values[n][i]) for n in values}
        pill = [a * .09 + b * .91 for a, b in zip(v['ink'], v['panel'], strict=True)]
        assert _contrast(v['ink'], pill) >= 7 and _contrast(_rgb('#ffffff'), v['hot']) >= 4.5
        for n in ('muted', 'dn', 'new', 'up'):
            assert _contrast(v[n], v['panel']) >= 4.5, (n, i)
