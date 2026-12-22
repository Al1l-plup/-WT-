"""Журнал и аналитика шпилек — одно место (просьба 2026-12-22, вариант 2): «Аналитика» в журнале открывает графики и
3D на месте таблицы. Недели, вкладки и плитки сверху — одни на двоих; грузится аналитика при первом нажатии."""
import json
import re
import shutil
import subprocess
from collections import Counter
from pathlib import Path

import pytest
from test_studs import _post_record
from test_studs_china import _post as _post_china

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / 'app/static/studs.js').read_text(encoding='utf-8')
AN_JS = (ROOT / 'app/static/stud_analytics.js').read_text(encoding='utf-8')
PAGE = (ROOT / 'app/templates/studs.html').read_text(encoding='utf-8')
PART = (ROOT / 'app/templates/_stud_analytics.html').read_text(encoding='utf-8')
CSS = (ROOT / 'app/static/stud_analytics.css').read_text(encoding='utf-8')
node = pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')


def _fn(name, src=JS):
    m = re.search(rf'^  (?:async )?function {name}\([^\n]*}}$|^  (?:async )?function {name}\(.*?^  }}$', src, re.M | re.S)
    assert m, name
    return m.group(0)


def _line(name, src=JS):
    m = re.search(rf'^  const {re.escape(name)} = .*?;(?: +//.*)?$', src, re.M | re.S)
    assert m, name
    return m.group(0)


def _node(tmp_path, code):
    f = tmp_path / 'x.cjs'
    f.write_text(code, encoding='utf-8')
    r = subprocess.run(['node', str(f)], capture_output=True)
    assert r.returncode == 0, r.stderr.decode('utf-8')
    return json.loads(r.stdout.decode('utf-8'))


def test_old_addresses_open_the_same_place(client):
    for url in ('/analytics/studs', '/studs/map'):
        r = client.get(url)
        assert r.status_code == 302 and r.headers['Location'].endswith('/studs#an'), url
    page = client.get('/analytics').get_data(as_text=True)                       # в общей «Аналитике» шпилек нет (просьба 2026-12-23)
    assert '/studs#an' not in page and 'an-tabs' not in page and 'id="periods"' in page
    assert 'stud_map.html' not in (ROOT / 'app/blueprints/stud_map.py').read_text(encoding='utf-8')  # старую страницу никто не открывает


def test_analytics_loads_only_when_asked(client):
    page = client.get('/studs').get_data(as_text=True)
    tpl = re.search(r'<template id="anTpl" data-js="([^"]+)" data-css="([^"]+)">(.*?)</template>', page, re.S)
    assert re.fullmatch(r'/static/stud_analytics\.js\?v=\d+', tpl.group(1)) and re.fullmatch(r'/static/stud_analytics\.css\?v=\d+', tpl.group(2))
    assert 'id="pinModel"' in tpl.group(3) and 'id="smFrame"' in tpl.group(3)
    rest = page.replace(tpl.group(0), '')
    assert 'stud_analytics' not in rest and 'smFrame' not in rest
    assert client.get(tpl.group(2)).status_code == 200 and client.get('/api/studs/analytics').get_json()['rows'] == []


def test_weeks_tabs_and_tiles_are_not_doubled():
    for gone in ('id="weeks"', 'id="cats"', 'id="tabs"'):
        assert gone not in PART, gone
    for gone in ('WeekStrip.create', "se('cats')", "se('tabs')"):
        assert gone not in AN_JS, gone
    ids = re.findall(r'\bid="([^"]+)"', PAGE + PART)
    assert [k for k, v in Counter(ids).items() if v > 1] == []


def test_same_words_for_kind_and_source(client):
    """Плитки журнала фильтруют и графики: вид и источник записи в аналитике названы так же, как в журнале."""
    _post_record(client)
    _post_record(client, vin='MXMDB21B1TK000002', category='bent')
    _post_china(client)
    log = client.get('/api/studs/records?status=all').get_json()['records']
    an = client.get('/api/studs/analytics').get_json()['rows']
    assert len(an) == 3
    assert Counter((r['cat'], r['psrc']) for r in an) == Counter((r['category_label'], r['probable_source_label']) for r in log)


def test_car_without_a_scheme_is_counted_too(client):
    """Шпилька поставщика на машине, чьей схемы на сайте нет, в журнале есть — и числа аналитики те же: бренд «Другие»."""
    _post_china(client)
    assert client.get('/api/studs/records?status=all').get_json()['records'][0]['scheme_code'] is None
    d = client.get('/api/studs/analytics').get_json()
    assert [r['supplier'] for r in d['rows']] == [True]
    assert d['brands'][-1] == {'key': 'Другие', 'label': 'Другие', 'models': [d['rows'][0]['model']]} and d['rows'][0]['model']
    assert re.search(r'^\.smp .*\.b3 \{ background: var\(--b3\)', CSS, re.M) and len(re.findall(r'--b3: #', CSS)) == 2


def test_analytics_answer_is_small(client):
    r = client.get('/api/studs/analytics', headers={'Accept-Encoding': 'gzip'})
    assert r.headers['Content-Encoding'] == 'gzip' and r.data[:2] == b'\x1f\x8b'
    assert 'Content-Encoding' not in client.get('/api/studs/analytics', headers={'Accept-Encoding': ''}).headers


# ── общий выбор ──

_ROWS = """
const row = (line, category_label, probable_source_label, qty, day, model) => ({ line, category_label, category: 'x', probable_source_label, qty, day, model });
const all = [row('TRIM', 'Погнута', 'Цех', 1, '2026-12-14', 'A13T'), row('FL', 'Погнута', 'Поставщик', 5, '2026-12-21', 'A01'),
  row('FL', 'Непровар', 'Цех', 2, '2026-12-22', 'A01'), row(null, 'Погнута', 'Цех', 1, '2026-12-22', 'A13T')];
"""


@node
def test_top_counts_what_is_shown_below(tmp_path):
    """В аналитике числа сверху — по её записям: дни, вкладка, вид, источник и кузов; фильтры и поиск самой таблицы не в счёт."""
    got = _node(tmp_path, _ROWS + """
const vals = { fFrom: '', fTo: '', fQ: 'поиск таблицы' }, $ = id => ({ value: vals[id] });
let anOn = true, LTAB = 'all', body = '', logRows = [all[0]], logHay = () => '';
let LFILT = { vin: new Set(['0001']), cat: new Set(['Погнута']) };
const AN = { rows: whole => all.filter(r => whole || !body || r.model === body) };
const LOG_COLS = [{ k: 'vin', val: r => r.vin || '' }, { k: 'cat', val: r => r.category_label }, { k: 'psrc', val: r => r.probable_source_label }];
const logCol = k => LOG_COLS.find(c => c.k === k), tabCols = () => LOG_COLS, LOG_TABS = { all: () => true, bs: r => r.line === 'FL', none: r => !r.line };
""" + '\n'.join([_line('qtyOf'), _line('qtySum'), _line('SHARED'), _line('inDates'), _line('topRows'), _line('rowsOf'), _line('tabRows'), _line('liveCols'), _fn('filtRows'), _fn('stripDays')]) + """
const out = [qtySum(rowsOf('all')), qtySum(rowsOf('bs')), qtySum(filtRows()), qtySum(filtRows('cat'))];
vals.fFrom = vals.fTo = '2026-12-22'; out.push(qtySum(rowsOf('all')), qtySum(filtRows()), stripDays());
LTAB = 'bs'; body = 'A01'; out.push(qtySum(rowsOf('all')), stripDays());
anOn = false; LTAB = 'all'; vals.fFrom = vals.fTo = vals.fQ = ''; LFILT = {}; out.push(filtRows().length);
process.stdout.write(JSON.stringify(out));""")
    assert got == [9, 7, 7, 9, 3, 1, {'2026-12-14': 1, '2026-12-21': 5, '2026-12-22': 1}, 2, {'2026-12-21': 5}, 1]


@node
def test_graphs_take_the_choice_of_the_journal(tmp_path):
    got = _node(tmp_path, """
const n = { rows: [['TRIM', 'Погнута', 'Цех'], ['FL', 'Погнута', 'Поставщик'], ['FL', 'Непровар', 'Цех'], [null, '', 'Цех']]
  .map(([source, cat, psrc], id) => ({ id, source, cat, psrc, model: 'A01', area: '', date: '2026-12-22' })) };
const l = { tab: 'all', model: '', area: '', from: '', to: '', cat: null, psrc: null };
""" + re.search(r'^  const TABS = \{.*?^  };', AN_JS, re.M | re.S).group(0) + '\n'
        + '\n'.join(re.search(rf'^  const {k} = .*$', AN_JS, re.M).group(0) for k in ('chosen', 'inArea', 'inBody', 'whole', '_', 'F')) + """
const ids = () => F().map(r => r.id), out = [ids()];
l.cat = new Set(['Погнута']); out.push(ids());
l.psrc = new Set(['Цех']); out.push(ids());
l.cat = new Set(['']); out.push(ids());
l.cat = l.psrc = null; l.tab = 'none'; out.push(ids());
process.stdout.write(JSON.stringify(out));""")
    assert got == [[0, 1, 2, 3], [0, 1], [0], [3], [3]]


@node
def test_records_without_ga_bs_have_no_empty_blocks(tmp_path):
    rule = re.search(r'^  const isOff = .*$', AN_JS, re.M).group(0)
    got = _node(tmp_path, rule + "\nprocess.stdout.write(JSON.stringify(['all', 'ga', 'bs', 'cn', 'none'].map(t => ['ga', 'bs'].map(line => isOff({ line }, t, {}, '')))));")
    assert got == [[False, False], [False, True], [True, False], [False, False], [True, True]]


# ── переход ──

_PLACE = """
const log = [], toasts = [], z = () => new Promise(r => setTimeout(r, 1));
const cls = {}, attrs = {}, els = {}, $ = id => els[id] ||= { hidden: true, value: '', textContent: '', classList: { toggle: (c, on) => { cls[c] = on; } },
  setAttribute(k, v) { attrs[id + ' ' + k] = String(v); }, removeAttribute() {}, append() {}, dataset: { js: 'an.js', css: 'an.css' }, content: { cloneNode: () => ({}) } };
const document = { documentElement: { classList: { toggle() {} } }, querySelector: () => ({ classList: { toggle() {} } }), querySelectorAll: () => [] };
const history = { state: null, replaceState(s, t, h) { location.hash = h; } }, location = { hash: '' };
const LOG_SPAN = 13, toast = m => toasts.push(m), Liquid = { attach() {} };
let logStrip = null, anOn = false, AN = null, anRun = 0, anStart = null, logOld = true, logAsk = 0, logRows = [], LTAB = 'all', LFILT = {}, net = true;
const addFile = async f => { log.push(f); await z(); if (!net) throw new Error(); };
const getJson = async u => { log.push('данные'); await z(); if (!net) throw new Error(); return { rows: [] }; };
const StudAnalytics = (d, f) => ({ load() {}, set(x) { log.push('графики ' + (x.from || 'всё')); }, rows: () => [], sleep() { asleep = true; log.push('3D закрыто'); }, wake() { if (asleep) log.push('3D открыто'); asleep = false; } });
const renderTop = () => {}, renderStrip = () => {}, loadDays = () => {}, logQuery = () => '', readJson = x => x;
const fetch = async () => { log.push('таблица ' + ($('fFrom').value || 'всё')); await z(); return { status: 'success', records: [1], total: 1 }; };
let logTotal = 0, logShown = 0, logSnap = null, asleep = false;
const LOG_PAGE = 300, renderTable = () => log.push('строки');
"""
_FUNCS = ('startAn', 'showAn', 'loadAn', 'renderLog', 'loadLog', 'setDates', 'showTab')


def _place(tmp_path, steps):
    return _node(tmp_path, _PLACE + '\n'.join(_fn(f) for f in _FUNCS) + '\n(async () => { const out = [];\n' + steps
                 + '\nprocess.stdout.write(JSON.stringify({ log, out, toasts })); })();')


@node
def test_first_press_loads_and_the_next_ones_do_not_wait(tmp_path):
    got = _place(tmp_path, """
await showTab('log'); out.push(location.hash, anOn); log.length = 0;
await showTab('an'); out.push(location.hash, anOn, $('logAn').hidden, cls.an, [...log]); log.length = 0;
await showTab('log'); out.push(location.hash, anOn, $('logAn').hidden, cls.an); log.length = 0;
const p = showTab('an'); out.push(anOn, [...log]); await p; out.push([...log]);""")
    assert got['out'][:2] == ['#log', False]
    assert got['out'][2:7] == ['#an', True, False, True, ['данные', 'an.js', 'an.css', 'графики всё']]
    assert got['out'][7:11] == ['#log', False, True, False]
    assert got['out'][11:13] == [True, ['графики всё', 'данные']]                                   # сразу — что было, следом — свежее
    assert got['out'][13] == ['графики всё', 'данные', 'графики всё'] and got['toasts'] == []


@node
def test_no_link_keeps_the_table(tmp_path):
    got = _place(tmp_path, """
await showTab('log'); net = false; await showTab('an'); out.push(anOn, location.hash, $('logAn').hidden, AN);
net = true; await showTab('an'); out.push(anOn, location.hash);""")
    assert got['out'] == [False, '#log', True, None, True, '#an']
    assert got['toasts'] == ['Не удалось открыть аналитику — проверьте связь']


@node
def test_week_chosen_in_one_is_chosen_in_the_other(tmp_path):
    got = _place(tmp_path, """
await showTab('an'); log.length = 0;
setDates('2026-12-14', '2026-12-20'); out.push([...log]); log.length = 0;
await showTab('log'); out.push([...log]);""")
    assert got['out'] == [['графики 2026-12-14'], ['таблица 2026-12-14', 'строки']]                    # таблицу спрашиваем, когда к ней вернулись


@node
def test_back_to_the_table_before_analytics_came(tmp_path):
    """Нажали «Аналитика» и сразу «Записать»: ответ, пришедший позже, ничего не переключает."""
    got = _place(tmp_path, "await showTab('log'); const p = showTab('an'); showTab('rec'); await p; out.push(anOn, location.hash, $('tabRec').hidden, $('logAn').hidden);")
    assert got['out'] == [False, '#rec', False, True]


@node
def test_record_screen_frees_the_3d_of_analytics(tmp_path):
    """Память телефона нужна камере: ушли на «Записать» — 3D аналитики выгружено; вернулись — снова тот же кузов."""
    got = _place(tmp_path, "await showTab('an'); log.length = 0; await showTab('rec'); out.push([...log], location.hash); log.length = 0; await showTab('an'); out.push(log.includes('3D открыто'));")
    assert got['out'] == [['3D закрыто'], '#rec', True]


def test_reload_during_shooting_returns_to_record():
    """Телефон перезапустил страницу во время съёмки: адрес — «#rec», а не журнал, где оператор был до того."""
    init = JS[JS.index("«Шпильки» всегда открываются на «Записать»"):]
    assert "showTab({ '#log': 'log', '#an': 'an' }[location.hash] || 'rec')" in init
    assert 'history.replaceState(history.state' in _fn('showTab')
    assert "$('tabLogBtn').addEventListener('click', () => showTab(anOn ? 'an' : 'log'))" in JS


@node
def test_sleeping_3d_wakes_with_the_same_area(tmp_path):
    got = _node(tmp_path, """
const log = [], timers = []; const setTimeout = f => timers.push(f), clearTimeout = () => {};
const l = { model: 'A01', area: 'FF-10' }; let want = null, goT = 0, at = { model: 'A01', station: 'FF-10' };
const w = { get SM() { return at && { ready: true, info: () => at, station: k => log.push('участок ' + k) }; }, location: { hash: '#A01' } }, win = () => w;
const from3d = () => log.push('на месте'), openUrl = u => { log.push(u); at = null; }, frameSrc = m => '#' + m;
""" + '\n'.join(_fn(k, AN_JS) for k in ('load3d', 'sleep', 'wake')) + """
sleep(); log.push(want); wake(); l.model = ''; want = null; sleep(); wake();
process.stdout.write(JSON.stringify(log));""")
    assert got == ['about:blank', 'A01', '#A01-FF-10']


def test_back_button_of_the_browser_is_not_eaten_by_the_3d():
    """Кузов меняет адрес окна 3D без записи в историю: «Назад» ведёт от графиков к таблице, а не к прошлому кузову."""
    assert 'location.replace(' in _fn('openUrl', AN_JS) and 'frame.src = frameSrc' not in AN_JS


def test_button_says_where_it_leads():
    a = re.search(r'<a class="sp-an" id="anBtn" href="#an">.*?</a>', PAGE, re.S).group(0)
    assert '<span>Аналитика</span>' in a and '<span class="t">Таблица</span>' in a
    assert re.search(r"\$\('anBtn'\)\.href = on \? '#log' : '#an'", _fn('showAn'))


def test_table_things_leave_with_the_table():
    rule = re.search(r'^\s*#logCard\.an \.tbl-wrap([^{]*)\{display:none\}', PAGE, re.M).group(1)
    for part in ('#logCard.an #logMore', '#logCard.an .sp-sum', '#logCard.an ~ #logExtra'):
        assert part in rule, part
    phone = PAGE[PAGE.index('.sp-filters:not(.open){display:none}'):]
    assert '#logCard.an .sp-filters{display:block}' in phone and '#logCard.an .sp-filters > :not(#logWeeks){display:none}' in phone   # недели на телефоне — сразу


def test_styles_stay_inside_the_analytics():
    """Файл аналитики живёт на странице, где записывают дефекты: чужого не трогает."""
    css = re.sub(r'/\*.*?\*/', '', CSS, flags=re.S)
    css = re.sub(r'@font-face \{[^}]*\}', '', css)
    bad = [s.strip() for rule in re.findall(r'([^{}]+)\{', css) if not rule.strip().startswith('@')
           for s in re.split(r',(?![^(]*\))', rule) if not re.search(r'\.smp\b|#smFrame|html\.an-on', s)]
    assert bad == []
