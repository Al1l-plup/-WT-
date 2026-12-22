"""Аналитика шпилек: строка «Модель · Участок» закреплена под шапкой (просьба 2026-12-22).

Кнопки стоят на самой странице, а не внутри окна 3D: из окна их под шапку не закрепить. В 3D такие же — только «во весь экран».
"""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_stud_map import _db, _model, _other_stud, _panel, _post_record, _shop_no

ROOT = Path(__file__).resolve().parent.parent
JS = (ROOT / 'app/static/stud_analytics.js').read_text(encoding='utf-8')
PAGE = ''.join((ROOT / f).read_text(encoding='utf-8') for f in ('app/static/stud_analytics.css', 'app/templates/_stud_analytics.html'))
MAP3D = (ROOT / 'app/templates/stud_map3d.html').read_text(encoding='utf-8')
STYLE = (ROOT / 'app/static/style.css').read_text(encoding='utf-8')
node = pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')


def _fn(name):
    found = re.search(rf'^  function {name}\(.*?^  }}$', JS, re.M | re.S)
    assert found, name
    return found.group(0)


def _rule(selector):
    found = re.search(rf'^\s*{re.escape(selector)}\s*{{([^}}]*)}}', PAGE, re.M)
    assert found, selector
    return found.group(1)


def test_row_stands_on_the_page_above_the_3d():
    row = re.search(r'<div class="pin">(.*?)</div>', PAGE, re.S).group(1)
    assert re.search(r'<nav id="pinModel" aria-label="Модель" data-liquid>', row)
    assert re.search(r'<nav id="pinArea" aria-label="Участок" data-liquid>', row)
    assert PAGE.index('class="pin"') < PAGE.index('id="smFrame"')
    assert '<iframe class="sm-frame" id="smFrame" hidden ' in PAGE
    assert re.search(r'^  pins\(\);\n  return ', JS, re.M)                                    # модели видны сразу, не дожидаясь 3D


def test_row_sticks_under_the_site_header():
    pin = _rule('.smp .pin')
    assert 'position: sticky' in pin
    nav = re.search(r'^\.nav \{([^}]*)\}', STYLE, re.M).group(1)
    height = re.search(r'height: (\d+px)', nav).group(1)
    assert f'top: {height}' in pin                                                          # ровно под шапкой, без щели
    assert int(re.search(r'z-index: (\d+)', pin).group(1)) < int(re.search(r'z-index: (\d+)', nav).group(1))
    smp = _rule('.smp')
    assert 'overflow: clip' in smp                                                          # с hidden строка не закрепилась бы
    assert 'scroll-padding-top' in PAGE                                                     # прокрутка к 3D не прячет его под строкой
    assert re.search(r'@media \(max-height: ?\d+px\) ?\{[^@]*\.smp \.pin ?\{ ?position: static', PAGE)   # телефон на боку: места мало


def test_3d_keeps_its_own_row_only_in_full_screen():
    assert 'html.embed.ctx-analytics:not(.fs) .top{display:none}' in MAP3D


def test_fingers_get_44px():
    coarse = re.search(r'@media \(pointer: ?coarse\) ?\{ ?\.smp \.pin(.*)', PAGE).group(1)
    assert 'height: 44px' in coarse
    assert '--lq-in: 3px' in re.search(r'nav ?\{([^}]*)\}', coarse).group(1)                 # зазор у капли — как у «Все · GA · BS»; читается с дорожки


def _run(tmp_path, steps):
    """Страница и 3D понарошку: 3D загружает модель по адресу (#A13T) и сообщает о себе, как studmap3d.js."""
    src = tmp_path / 'pin.cjs'
    src.write_text("""
const log = [], timers = [];
const setTimeout = f => timers.push(f), clearTimeout = i => { if (i) timers[i - 1] = null; };
const tick = () => { for (const f of timers.splice(0)) if (f) f(); };
const btn = () => ({ dataset: {}, attrs: {}, disabled: false, kids: [], append(...x) { this.kids.push(...x); }, setAttribute(k, v) { this.attrs[k] = String(v); } });
const de = (tag, cls, text) => Object.assign(btn(), { tag, cls, text });
const host = () => ({ dataset: {}, list: [], drawn: 0, replaceChildren(...x) { this.list = x; this.drawn++; }, querySelectorAll() { return this.list; } });
const pinM = host(), pinS = host();
const n = { models: [{ id: 'A13T', brand: 'Chery', title: 'Chery A13T' }, { id: 'A01', brand: 'GWM', title: 'GWM A01' }] };
const fullName = m => m, l = { model: 'A13T', area: '', selected: 5, pendingSel: null }, D = { short: {} };
let want = null, goT = 0, areas = [];
const frameSrc = m => '#' + m;
let shown = 'A13T', st = '';
const w = { location: { hash: '#A13T' }, SM: { ready: true, info: () => ({ model: shown, station: st, stations: [{ k: 'EC-10', nums: ['7'] }, { k: 'WH', nums: ['9', '10'] }] }), station: k => { log.push('участок ' + (k || 'все')); st = k; from3d(w); }, select: no => log.push('камера ' + no) } };
const win = () => w;
const still = f => f();
const frame = { hidden: false }, openUrl = v => { log.push(v); w.location.hash = v; w.SM.ready = false; }, changed = () => {};
const loaded = m => { shown = m || w.location.hash.slice(1); w.SM.ready = true; from3d(w); };
const push = () => { if (l.model && !want) log.push('дефекты ' + l.model); }, qi = () => { log.push('панель ' + l.model + (l.area ? ' ' + l.area : '')); push(); }, openFold = () => {}, zs = () => {}, Fs = () => {};
const row = h => h.list.map(b => b.dataset.v + (b.attrs['aria-pressed'] === 'true' ? '*' : '') + (b.disabled ? '-' : '')).join(' ');
""" + '\n'.join(_fn(f) for f in ('pinRow', 'pins', 'showModel', 'load3d', 'from3d', 'Mr'))
        + '\nconst out = [];\n' + steps + '\nprocess.stdout.write(JSON.stringify({ log, out }));', encoding='utf-8')
    return json.loads(subprocess.run(['node', str(src)], capture_output=True, check=True).stdout.decode('utf-8'))


@node
def test_model_changes_the_page_at_once_and_the_3d_after(tmp_path):
    got = _run(tmp_path, """
from3d(w); out.push(row(pinM), row(pinS)); log.length = 0;
showModel('A01'); out.push(row(pinM), row(pinS)); tick(); loaded(); out.push(row(pinM), row(pinS));""")
    assert got['log'] == ['панель A01', '#A01', 'дефекты A01']                               # панель не ждёт 3D и не считается дважды
    assert got['out'] == [' A13T* A01', '* EC-10 WH', ' A13T A01*', '*- EC-10- WH-', ' A13T A01*', '* EC-10 WH']


@node
def test_quick_there_and_back_does_not_reload_the_3d(tmp_path):
    got = _run(tmp_path, "from3d(w); log.length = 0; showModel('A01'); showModel('A13T'); tick(); out.push(row(pinM), row(pinS), want);")
    assert got['log'] == ['панель A01', 'панель A13T', 'дефекты A13T']
    assert got['out'] == [' A13T* A01', '* EC-10 WH', None]


@node
def test_3d_that_loaded_the_wrong_model_is_asked_again(tmp_path):
    got = _run(tmp_path, "showModel('A01'); tick(); loaded('A13T'); loaded('A01'); out.push(l.model, want);")
    assert got['log'] == ['панель A01', '#A01', '#A01', 'дефекты A01'] and got['out'] == ['A01', None]


@node
def test_choice_made_inside_the_3d_reaches_the_row(tmp_path):
    """«Во весь экран» модель и участок выбирают кнопками самого 3D — строка на странице показывает то же."""
    got = _run(tmp_path, "from3d(w); log.length = 0; st = 'WH'; from3d(w); out.push(row(pinS), pinS.drawn); st = ''; loaded('A01'); out.push(row(pinM));")
    assert got['out'] == [' EC-10 WH*', 1, ' A13T A01*']                                     # кнопки те же: фокус с них не сбивается
    assert got['log'] == ['панель A13T WH', 'дефекты A13T', 'панель A01', 'дефекты A01']                  # участок меняет и цифры


@node
def test_a_stud_outside_the_chosen_area_opens_the_whole_body(tmp_path):
    """Шпилька из «повторов» стоит на другом участке: на 3D её не видно — сначала «Весь кузов», потом камера к ней."""
    got = _run(tmp_path, "from3d(w); w.SM.station('WH'); log.length = 0; Mr(9); out.push(l.area); Mr(7); out.push(l.area, l.selected, l.pendingSel);")
    assert got['log'] == ['камера 9', 'участок все', 'панель A13T', 'дефекты A13T', 'камера 7']
    assert got['out'] == ['WH', '', 7, None]


def test_page_stays_where_it_is():
    """Просьба 2026-12-22: сменили кузов или участок — страница не уезжает наверх."""
    for row in ('pinM', 'pinS'):
        click = re.search(rf"^  {row}\.addEventListener\('click'.*?^  \}}\);", JS, re.M | re.S).group(0)
        assert 'scroll' not in click and 'see3d' not in click
    for name in ('showModel', 'load3d', 'from3d', 'pins'):
        assert 'scroll' not in _fn(name)
    assert 'still(' in _fn('showModel') and 'still(' in _fn('from3d') and 'overflow-anchor: none' in _rule('.smp')   # одна поправка, не две
    assert 'scrollIntoView' not in _fn('pinRow') and JS.count('scrollIntoView') == 1          # к 3D едет только шпилька из «повторов»


@node
def test_area_narrows_everything_about_the_model(tmp_path):
    lines = '\n'.join(re.search(rf'^  const {n} = .*$', JS, re.M).group(0) for n in ('chosen', 'inArea', 'inBody', 'whole', '_', 'F', 'lineRows'))
    src = tmp_path / 'area.cjs'
    src.write_text("""
const TABS = { all: () => true }, l = { tab: 'all', model: 'A01', area: '', cat: null, psrc: null };
const row = (id, model, area, source) => ({ id, model, area, source, category: 'x' });
const n = { rows: [row(1, 'A01', 'FF-10', 'FL'), row(2, 'A01', '', 'FL'), row(3, 'A13T', 'FF-10', 'FL'), row(4, 'A01', 'WH', 'TRIM'), row(5, 'P01', '', 'FL')] };
""" + lines + """
const ids = rs => rs.map(r => r.id), out = [ids(_())];
l.area = 'FF-10'; out.push(ids(_()), ids(whole()), ids(F()));
l.area = ''; l.model = 'A13T'; out.push(ids(lineRows('FL')));
l.model = ''; out.push(ids(_()), ids(lineRows('FL')));
process.stdout.write(JSON.stringify(out));""", encoding='utf-8')
    got = json.loads(subprocess.run(['node', str(src)], capture_output=True, check=True).stdout.decode('utf-8'))
    assert got == [[1, 2, 4], [1], [1, 2, 4], [1], [3], [1, 2, 3, 4, 5], [1, 2, 3, 5]]         # GA и BS — по кузову; «Все» — и P01 без 3D
    assert re.search(r'^  const rows = whole => .*inBody\(r\) && inArea\(r\)', JS, re.M) and 'whole()' in _fn('push')       # числа сверху — тоже; 3D отбирает участок само
    assert _fn('showModel').count('changed()') == _fn('from3d').count('changed()') == 1                 # и журнал их пересчитывает


def test_record_knows_its_area_on_the_3d(app, client):
    """Участок — как его рисует 3D: по номеру шпильки, а без номера на карте — по участку записи. Чего на 3D нет — то без участка."""
    shop = _shop_no(app)
    _model(app, 'A13T', [(shop, 'FF-30'), ('9001', 'WH')])
    _post_record(client)
    other = _other_stud(app)['stud_no']                                                   # этого номера на 3D нет
    _post_record(client, stud_no=other, vin='MXMDB21B1TK000002')
    _post_record(client, stud_no=other, vin='MXMDB21B1TK000003')
    with _db(app) as con:
        ids = [r[0] for r in con.execute('SELECT id FROM stud_defect ORDER BY id')]
        con.execute("UPDATE stud_defect SET station='UNDERBODY' WHERE id=?", (ids[0],))       # записан другой участок
        con.execute("UPDATE stud_defect SET station='WHEEL HOUSE' WHERE id=?", (ids[1],))
        con.execute("UPDATE stud_defect SET station='FR WHEEL HOUSE' WHERE id=?", (ids[2],))
    rows = _panel(client)['rows']
    assert {(r['location'], r['area']) for r in rows} == {('UNDERBODY', 'FF-30'), ('WHEEL HOUSE', 'WH'), ('FR WHEEL HOUSE', '')}


def test_phone_row_has_both_models_and_areas():
    assert '.smp #pinModel { flex: none; }' in PAGE and '#pinArea { display: none' not in PAGE
    assert "[['', 'Весь кузов', 'Весь']" in _fn('pins') and 'D.short' in _fn('pins')           # короткие подписи: обе группы в одну строку


# ── «Все»: 3D закрыто, цифры — по всем кузовам (просьба 2026-12-22) ──

@node
def test_all_closes_the_3d_and_a_body_opens_it(tmp_path):
    got = _run(tmp_path, """
from3d(w); out.push(row(pinM)); log.length = 0;
showModel(''); tick(); out.push(row(pinM), frame.hidden, pinS.hidden, want);
showModel('A13T'); tick(); out.push(row(pinM), frame.hidden, pinS.hidden, want);
showModel(''); tick(); showModel('A01'); tick(); loaded(); out.push(row(pinM), frame.hidden);""")
    assert got['out'] == [' A13T* A01', '* A13T A01', True, True, None, ' A13T* A01', False, False, None, ' A13T A01*', False]
    assert got['log'] == ['панель ', 'панель A13T', 'дефекты A13T', 'панель ', 'панель A01', '#A01', 'дефекты A01']   # то же 3D второй раз не грузится


@node
def test_all_pressed_while_the_3d_loads_stays_all(tmp_path):
    got = _run(tmp_path, "from3d(w); showModel('A01'); tick(); showModel(''); log.length = 0; loaded(); out.push(l.model, frame.hidden, row(pinM));")
    assert got['out'] == ['', True, '* A13T A01'] and got['log'] == []


@node
def test_body_reopens_whole(tmp_path):
    """В закрытом 3D остался участок WH — кузов открывается целиком."""
    got = _run(tmp_path, "from3d(w); w.SM.station('WH'); showModel(''); log.length = 0; showModel('A13T'); tick(); out.push(l.area, st, want);")
    assert got['out'] == ['', '', None] and got['log'] == ['панель A13T', 'участок все', 'дефекты A13T']


def test_page_opens_on_all_without_the_3d(app, client):
    """Открывается на «Все»: GA и BS — по всем кузовам, как раньше; 3D грузится, только когда выбрали кузов."""
    _model(app, 'A13T')
    assert 'start' not in _panel(client)
    assert re.search(r"^  const l = \{ tab: 'all', model: '',", JS, re.M)
    assert not re.search(r'^  (frame\.src|openUrl\()', JS, re.M) and 'START_MODEL' not in (ROOT / 'app/blueprints/stud_map.py').read_text(encoding='utf-8')
    assert _fn('push').splitlines()[2].strip().startswith('if (!l.model || want ||')


@node
def test_blocks_about_one_body_are_hidden_on_all(tmp_path):
    rule = re.search(r'^  const isOff = .*$', JS, re.M).group(0)
    src = tmp_path / 'off.cjs'
    src.write_text(rule + """
const open = { pts: true, studs: true };
process.stdout.write(JSON.stringify([isOff({ fold: 'pts' }, 'all', open, ''), isOff({ fold: 'pts', body: '' }, 'all', open, ''), isOff({ body: '' }, 'all', open, ''),
  isOff({ fold: 'pts', body: '' }, 'all', open, 'A01'), isOff({ body: '' }, 'all', open, 'A01')]));""", encoding='utf-8')
    assert json.loads(subprocess.run(['node', str(src)], capture_output=True, check=True).stdout) == [False, True, True, False, False]
    assert 'isOff(e.dataset, l.tab, OPEN, l.model)' in _fn('foldView')
    for block in ('id="ptabSec"', 'id="studsSec"', 'id="infoSec"', '<div class="s-more" data-body>\n      <button class="morebtn xmore" id="studsMore"'):
        at = PAGE.index(block)
        assert 'data-body' in PAGE[PAGE.rindex('<', 0, at + 1):PAGE.index('>', at)], block
    for name in ('modelPoints', 'zs'):
        assert _fn(name).splitlines()[1].strip().startswith('if (!l.model) return;'), name


@node
def test_ga_and_bs_of_one_body(tmp_path):
    """Кузов выбран — в столбиках и подписях только он, своим цветом; процентов нет: объём введён на весь цех."""
    lines = '\n'.join(re.search(rf'^  const {n} = .*$', JS, re.M).group(0) for n in ('LBL', 'bodiesOf'))
    src = tmp_path / 'brands.cjs'
    src.write_text("""
const D = { labels: { CS55p: 'CS55 Plus' } }, VOL = { FL: { '2026-W51': 585 } }, l = { model: '' };
const BRANDS = [{ key: 'Chery', label: 'Chery A13T', models: ['A13T'] }, { key: 'Changan', label: 'Changan CS55 Plus', models: ['CS55p'] }, { key: 'GWM', label: 'GWM A01 + P01', models: ['A01', 'P01'] }];
""" + lines + '\n' + _fn('brandsNow') + """
const out = [brandsNow().map(b => b.i + b.label), bodiesOf('FL', '2026-W51')];
for (const m of ['A01', 'CS55p']) { l.model = m; out.push(brandsNow().map(b => b.i + b.label + ':' + b.models), bodiesOf('FL', '2026-W51')); }
process.stdout.write(JSON.stringify(out));""", encoding='utf-8')
    got = json.loads(subprocess.run(['node', str(src)], capture_output=True, check=True).stdout.decode('utf-8'))
    assert got == [['0Chery A13T', '1Changan CS55 Plus', '2GWM A01 + P01'], 585, ['2GWM A01:A01'], 0, ['1Changan CS55 Plus:CS55p'], 0]
    part = (ROOT / 'app/templates/_stud_analytics.html').read_text(encoding='utf-8')
    assert 'WkNote' not in JS + part and 'Не введён объём' not in JS and 'Проценты — только' not in JS   # подписи под неделями убраны (просьба 2026-12-23)
    assert 'brandsNow()' in _fn('weekBars') and 'if (!l.model) {' in _fn('bsTypes')             # таблица «Бренд» из одной строки не нужна


def _still(tmp_path, blocks, change, frame=(-600, 480, True), line=105):
    """blocks — {имя: верх блока на экране}; change — что стало с ними; возвращает, на сколько прокрутили страницу."""
    src = tmp_path / 'still.cjs'
    src.write_text("""
const innerHeight = 865, moved = [], scrollBy = o => moved.push(o.top, o.behavior);
const box = (cls, top) => ({ className: cls, hidden: false, t: top, getBoundingClientRect() { return { top: this.t }; } });
const kids = Object.entries(BLOCKS).map(([k, t]) => box(k, t)), by = Object.fromEntries(kids.map(k => [k.className, k]));
const panel = { children: kids, getBoundingClientRect: () => ({ top: kids[0].t }) }, se = () => panel;
const pinM = { parentElement: { getBoundingClientRect: () => ({ bottom: LINE }) } };
const frame = { hidden: FRAME[2], offsetHeight: FRAME[1], t: FRAME[0], getBoundingClientRect() { return { top: this.t }; } };
""".replace('BLOCKS', json.dumps(blocks)).replace('LINE', str(line)).replace('FRAME', json.dumps(frame))
        + re.search(r'^  const CHARTS = .*$', JS, re.M).group(0) + '\n' + _fn('still') + '\nstill(() => {' + change + '});\nprocess.stdout.write(JSON.stringify(moved));', encoding='utf-8')
    return json.loads(subprocess.run(['node', str(src)], capture_output=True, check=True).stdout)


@node
def test_what_is_on_the_screen_stays_there(tmp_path):
    """3D открылось выше, таблица GA стала короче — блок BS, на который смотрят, остаётся, где был."""
    deep = {'s-hdr': -1500, 's-ttl ga': -900, 's-ttl bs': 160, 's-wk': 200, 's-bst': 210}
    assert _still(tmp_path, deep, "for (const k of kids) k.t += 480 - 90; frame.hidden = false;") == [390, 'instant']
    # выше блок закончился вне экрана, ниже ничего близко — держимся за тот, внутри которого стоим
    assert _still(tmp_path, {'s-hdr': -1500, 's-bst': -200, 's-ttl bs': 700}, "by['s-bst'].t += 480; by['s-ttl bs'].t += 100; frame.hidden = false;") == [480, 'instant']
    # этот блок на «Все» скрыт — держимся за предыдущий
    assert _still(tmp_path, {'s-hdr': -1500, 's-pts x': -300, 's-more': -350, 's-studs': 50}, "by['s-studs'].hidden = true; by['s-more'].t -= 480; frame.hidden = true;", (-2000, 480, False)) == [-480, 'instant']


@node
def test_near_the_top_the_3d_opens_in_sight(tmp_path):
    top = {'s-hdr': 165, 'tabs': 230}
    assert _still(tmp_path, top, "for (const k of kids) k.t += 480; frame.hidden = false; frame.t = 165;", line=165) == []                # начало страницы: просто открылось
    near = {'s-hdr': 5, 'tabs': 70, 's-week': 130}
    assert _still(tmp_path, near, "for (const k of kids) k.t += 480; frame.hidden = false; frame.t = 5;") == [-100, 'instant']            # чуть ниже — 3D сразу под строкой
    seen = {'s-hdr': 345, 'tabs': 410}
    assert _still(tmp_path, seen, "for (const k of kids) k.t -= 480; frame.hidden = true;", (-135, 480, False)) == [-240, 'instant']       # закрыли — панель с начала
