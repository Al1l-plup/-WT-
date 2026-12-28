"""«Лента недель» (просьба 2026-12-22): период в «Журнале» шпилек и в «Аналитике» → «Шпильки» выбирают столбиками
недель, точные дни — «Свои даты» (на компьютере календарь, на телефоне два колёсика, «с» и «по»). Общий модуль — app/static/week-strip.js и week-strip.css; числа по дням
для журнала — GET /api/studs/days, теми же правилами, что вкладки журнала."""
import datetime as dt
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_studs import ADMIN_EMAIL
from test_studs_china import _post
from test_studs_history import LAST, MONDAY, TODAY, _book, _db, _line, _send, _site

ROOT = Path(__file__).resolve().parents[1]
STUDS = (ROOT / 'app/templates/studs.html').read_text(encoding='utf-8')
STUDS_JS = (ROOT / 'app/static/studs.js').read_text(encoding='utf-8')
MAP_JS = (ROOT / 'app/static/stud_analytics.js').read_text(encoding='utf-8')
STRIP = ROOT / 'app/static/week-strip.js'
TABS = {'all': lambda r: True, 'ga': lambda r: r['line'] == 'TRIM', 'bs': lambda r: r['line'] == 'FL',
        'cn': lambda r: bool(r.get('supplier')), 'none': lambda r: not r['line']}


# ── числа по дням ───────────────────────────────────────────────────────────

def test_days_equal_the_journal_tabs(app, client, register_client):
    """Столбик = то, что журнал покажет за эту неделю на этой вкладке: сайт, шпильки поставщика, строки Excel (qty)."""
    boss = register_client(department='WeldTeam', login=ADMIN_EMAIL)
    _site(app, client, 278, LAST)
    _site(app, client, 278, LAST, vin='MXMDB21B0TK000003', line='FL')
    nobody = _site(app, client, 278, MONDAY, vin='MXMDB21B0TK000004')
    assert _post(client).get_json()['status'] == 'success'
    wed = LAST - dt.timedelta(days=1)
    _send(boss, _book(ga=[_line(vin='0650', day=wed, stud=280, qty=3), _line(vin='0651', day=wed, stud=None, source='Поставщик/Китай')],
                      bs=[_line(vin='0652', day=wed, stud=278, qty=2)]), apply='1')
    with _db(app) as con:                                   # запись без участка: ни в записи, ни у оператора
        con.execute('UPDATE stud_defect SET source=NULL, created_by=NULL WHERE id=?', (nobody,))
    r = client.get('/api/studs/days').get_json()
    assert r['status'] == 'success' and r['today'] == TODAY.isoformat()
    records = client.get('/api/studs/records?status=all').get_json()['records']
    want = {}
    for rec in records:
        day = want.setdefault(rec['created_at'][:10], dict.fromkeys(TABS, 0))
        for tab, rule in TABS.items():
            day[tab] += (rec.get('qty') or 1) if rule(rec) else 0
    assert r['days'] == want
    assert (want[wed.isoformat()]['all'], want[wed.isoformat()]['cn'], want[wed.isoformat()]['bs']) == (6, 1, 2)
    # записи поставщика (_post) — сегодняшним днём и тоже без участка: по понедельникам их день совпадает с MONDAY
    assert want[MONDAY.isoformat()]['none'] == 1 + (TODAY == MONDAY)


def test_no_records_no_days(client):
    r = client.get('/api/studs/days').get_json()
    assert r['days'] == {} and r['today'] == TODAY.isoformat()


# ── правила ленты (чистые функции модуля) ───────────────────────────────────

def _js(expr):
    code = f'global.window = {{}}; require({json.dumps(str(STRIP))}); const W = window.WeekStrip; console.log(JSON.stringify({expr}))'
    r = subprocess.run(['node', '-e', code], capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


node = pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
W51, W49 = ('2026-12-14', '2026-12-20'), ('2026-11-30', '2026-12-06')


@node
def test_weeks_are_iso_and_continuous():
    """Недели подряд от первой записи до текущей, в том числе пустые; номер — ISO, как в реестре и в выгрузке."""
    got = _js("W.weeks('2026-12-16', '2027-01-05')")
    assert [(w['key'], w['from'], w['to']) for w in got] == [
        ('2026-W51', '2026-12-14', '2026-12-20'), ('2026-W52', '2026-12-21', '2026-12-27'),
        ('2026-W53', '2026-12-28', '2027-01-03'), ('2027-W01', '2027-01-04', '2027-01-10')]
    day = dt.date(2024, 1, 1)
    days = [day + dt.timedelta(days=n * 5) for n in range(320)]
    keys = _js(f'{json.dumps([d.isoformat() for d in days])}.map(d => W.weekOf(d).key)')
    assert keys == ['{}-W{:02d}'.format(*d.isocalendar()[:2]) for d in days]
    assert [w['key'] for w in _js("W.weeks('', '2026-12-22')")] == ['2026-W52']      # записей нет — текущая неделя
    many = _js("W.weeks('2006-12-16', '2026-12-22')")                                 # опечатка в годе — не тысяча столбиков
    assert len(many) == 105 and many[-1]['key'] == '2026-W52'


@node
def test_click_one_week_then_another():
    """Первое нажатие — неделя, второе по другой — период между ними, следующее — снова одна неделя;
    повторное по единственной выбранной — весь журнал."""
    def click(sel, day):
        return tuple(_js(f'W.next({json.dumps(sel[0])}, {json.dumps(sel[1])}, W.weekOf({json.dumps(day)}))'))
    assert click(('', ''), '2026-12-16') == W51
    assert click(W51, '2026-12-01') == (W49[0], W51[1]) == click(W49, '2026-12-20')
    assert click((W49[0], W51[1]), '2026-12-16') == W51
    assert click(W51, '2026-12-14') == ('', '')
    assert click(('2026-12-16', '2026-12-22'), '2026-12-01') == W49                   # были свои дни — просто неделя


@node
def test_label_and_count():
    assert _js(f'W.label({W51[0]!r}, {W51[1]!r})') == 'W51' and _js(f'W.label({W49[0]!r}, {W51[1]!r})') == 'W49–W51'
    assert _js("W.label('2026-12-16', '2026-12-16')") == '16.12' and _js("W.label('2026-12-16', '2026-12-18')") == '16.12–18.12'
    assert _js("W.label('', '')") == '' and _js("W.label('2026-12-28', '2027-01-10')") == "W53'26–W01'27"
    days = '{"2026-12-13": 5, "2026-12-14": 2, "2026-12-20": 3, "2026-12-21": 7}'
    assert _js(f'W.count({days}, {W51[0]!r}, {W51[1]!r})') == 5 and _js(f"W.count({days}, '', '')") == 17
    assert [_js(f"W.plural({n}, 'дефект', 'дефекта', 'дефектов')") for n in (1, 3, 11, 22, 86)] == [
        'дефект', 'дефекта', 'дефектов', 'дефекта', 'дефектов']


@node
def test_wheel_has_every_day_from_the_first_record_to_today():
    got = _js("W.dayList('2026-02-27', '2026-03-02')")
    assert got == ['2026-02-27', '2026-02-28', '2026-03-01', '2026-03-02']
    assert _js("W.dayList('', '2026-12-22')") == ['2026-12-22']                       # записей нет — сегодня
    many = _js("W.dayList('2006-12-16', '2026-12-22')")                               # опечатка в годе — не семь тысяч строк
    assert many[-1] == '2026-12-22' and len(many) <= 105 * 7


@node
def test_wheels_open_on_the_chosen_period():
    """Ничего не выбрано — эта неделя по сегодня: с первой записи до сегодня крутить пришлось бы два месяца."""
    def start(a, b):
        return _js(f"W.wheelStart({a!r}, {b!r}, W.dayList('2026-10-19', '2026-12-22'))")
    assert start('2026-12-14', '2026-12-18') == ['2026-12-14', '2026-12-18']
    assert start('', '') == ['2026-12-21', '2026-12-22']
    assert start('2026-12-21', '2026-12-27') == ['2026-12-21', '2026-12-22']          # неделя ещё идёт — по сегодня
    assert start('2026-10-01', '2026-10-20') == ['2026-10-19', '2026-10-20']          # раньше первой записи дней нет


@node
def test_one_wheel_pushes_the_other():
    """«с» позже «по» не бывает: второе колёсико едет следом."""
    assert _js("W.push('2026-12-18', '2026-12-14', 0)") == ['2026-12-18', '2026-12-18']
    assert _js("W.push('2026-12-18', '2026-12-14', 1)") == ['2026-12-14', '2026-12-14']
    assert _js("W.push('2026-12-14', '2026-12-18', 0)") == ['2026-12-14', '2026-12-18']


@node
def test_day_name_on_the_wheel():
    assert _js("W.dayName('2026-12-18', '2026-12-22')") == 'пт, 18 дек' and _js("W.dayName('2026-11-01', '2026-12-22')") == 'вс, 1 ноя'
    assert _js("W.dayName('2025-05-09', '2026-12-22')") == 'пт, 9 мая 2025'           # другой год — с годом


@node
def test_month_starts_on_monday_and_never_changes_height():
    dec = _js("W.monthDays('2026-12')")
    assert dec[:3] == ['', '2026-12-01', '2026-12-02'] and [d for d in dec if d][-1] == '2026-12-31'      # 1 декабря 2026 — вторник
    for month, blanks, days in (('2026-02', 6, 28), ('2028-02', 1, 29), ('2026-06', 0, 30), ('2026-08', 5, 31)):
        got = _js(f"W.monthDays({month!r})")
        assert len(got) == 42 and [d for d in got if d] == got[blanks:blanks + days] and got[blanks] == month + '-01'
    assert _js("[W.addMonth('2026-12', 1), W.addMonth('2026-01', -1), W.addMonth('2026-12', -2)]") == ['2027-01', '2025-12', '2026-10']


@node
def test_calendar_first_day_then_last():
    """Первое нажатие — день, второе — период до него (в любую сторону), третье — снова один день."""
    assert _js("W.tap('', '', '2026-12-21')") == ['2026-12-21', '']
    assert _js("W.tap('2026-12-21', '', '2026-12-23')") == ['2026-12-21', '2026-12-23']
    assert _js("W.tap('2026-12-21', '', '2026-12-18')") == ['2026-12-18', '2026-12-21']
    assert _js("W.tap('2026-12-21', '', '2026-12-21')") == ['2026-12-21', '2026-12-21']
    assert _js("W.tap('2026-12-14', '2026-12-18', '2026-12-22')") == ['2026-12-22', '']


@node
def test_strip_script_has_no_syntax_errors():
    r = subprocess.run(['node', '--check', str(STRIP)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


# ── на страницах ────────────────────────────────────────────────────────────

def test_strip_replaces_date_fields_in_the_journal():
    filters = STUDS[STUDS.index('id="logFilters"'):STUDS.index('id="logSum"')]
    assert 'id="logWeeks"' in filters and 'type="date"' not in filters and 'С даты' not in filters
    # выбранный период по-прежнему в fFrom / fTo: по ним — запрос, итог, «Сбросить» и память между разделами
    assert re.findall(r'<input type="hidden" id="(\w+)">', filters) == ['fFrom', 'fTo']
    assert "const LOG_FILTERS = ['fQ', 'fFrom', 'fTo'];" in STUDS_JS
    assert '«С даты' not in STUDS_JS and "fetch('/api/studs/days')" in STUDS_JS
    strip, js = STUDS.find('/static/week-strip.js?v='), STUDS.find('/static/studs.js?v=')
    assert -1 < strip < js and '/static/week-strip.css?v=' in STUDS


@node
@pytest.mark.parametrize('answer, total, asked', [('success', 2, 1), ('error', 3, 0)])
def test_deleted_record_leaves_the_strip_and_the_total(tmp_path, answer, total, asked):
    """Запись удалили из окна: строка пропала — числа на ленте берутся заново, «загружено N из M» не врёт."""
    code = re.search(r'^  async function deleteRecord\(.*?^  }$', STUDS_JS, re.M | re.S).group(0)
    src = tmp_path / 'del.mjs'
    src.write_text(f"""
let logRows = [{{ id: 1 }}, {{ id: 2 }}, {{ id: 3 }}], carRecords = [], saved = 0, logTotal = 3, days = 0;
const confirm = () => true, toast = () => {{}}, rowId = r => '' + r.id, recUrl = rowId, readJson = r => r;
const fetch = async () => ({{ status: '{answer}' }}), loadDays = () => {{ days++; }};
{code}
await deleteRecord(logRows[1]);
process.stdout.write(JSON.stringify([logRows.length, logTotal, days]));""", encoding='utf-8')
    r = subprocess.run(['node', str(src)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [total, total, asked]


def test_strip_in_studs_analytics():
    assert STUDS.count('id="logWeeks"') == 1 and 'l.week' not in MAP_JS                    # лента одна — у журнала, графики берут её дни
    # период — по дням записи; окна графиков (9, 3 и 2 недели) кончаются неделей последнего выбранного дня
    assert 'const g = p => (!l.from || p.date >= l.from) && (!l.to || p.date <= l.to);' in MAP_JS
    assert 'const end = l.to ? WeekStrip.weekOf(l.to).key : ALLW[ALLW.length - 1];' in MAP_JS


def test_touch_targets_and_themes():
    css = (ROOT / 'app/static/week-strip.css').read_text(encoding='utf-8')
    assert re.search(r'\.ws-w\{[^}]*min-width:44px', css) and re.search(r'\.ws-wheel li\{[^}]*height:44px', css)
    # цвета — переменные страницы: у «Аналитики» они свои (.smp), тёмная и светлая тема — без отдельных правил
    assert not re.search(r'#[0-9a-fA-F]{3,6}\b', css)


def test_bars_are_big_and_the_caption_stands_by_the_buttons():
    """Просьба 2026-12-22: столбики крупнее, подпись — не отдельной строкой внизу, а рядом со «Свои даты»."""
    js = (ROOT / 'app/static/week-strip.js').read_text(encoding='utf-8')
    css = (ROOT / 'app/static/week-strip.css').read_text(encoding='utf-8')
    page = (ROOT / 'app/templates/studs.html').read_text(encoding='utf-8')
    assert 'Нажмите на неделю. ' in js and '. Нажмите на неделю`' not in js              # подсказка — при наведении, не строкой
    assert "cap.replaceChildren(el('b', '', name), el('span', '', text));" in js         # две короткие строки: период и число
    assert 'calc(var(--ws-h) *' in js and '--ws-h:60px' in css                           # высоту столбика задаёт страница
    assert re.search(r'\.sp-top #logWeeks\{[^}]*--ws-h:78px', page)
    assert re.search(r'\.sp-top #logWeeks \.ws-foot\{[^}]*flex-wrap:nowrap', page)


def test_today_week_month_stay_pressed():
    """«Сегодня», «Неделя», «Месяц» остаются выбранными: раньше после них выделялись «Свои даты»."""
    js = (ROOT / 'app/static/week-strip.js').read_text(encoding='utf-8')
    page = (ROOT / 'app/static/studs.js').read_text(encoding='utf-8')
    assert "own.setAttribute('aria-pressed', String(days && !named));" in js
    assert 'const named = presets.find(b => { const r = opts.preset(b.dataset.p); return r[0] === S.from && r[1] === S.to; });' in js
    assert 'WeekStrip.create($(\'logWeeks\'), { onChange: setDates, preset: periodOf })' in page


def test_own_dates_are_two_wheels_on_the_phone():
    """Просьба 2026-12-22 («6 прикольно, давай поставь»): «Свои даты» на телефоне — колёсики, как будильник в айфоне."""
    js = STRIP.read_text(encoding='utf-8')
    css = (ROOT / 'app/static/week-strip.css').read_text(encoding='utf-8')
    assert "wheel('С', 'Первый день')" in js and "wheel('По', 'Последний день')" in js
    assert 'scroll-snap-type:y mandatory' in css and 'overscroll-behavior:contain' in css      # страница под пальцем не едет
    # открыть — ещё не выбрать: период меняется, только когда колёсико крутили или нажали «Готово»
    assert 'if (!cal.hidden && turned) apply();' in js
    # утащенное колёсико возвращается на свой день, если крутят обратно; разгон мышью — не дальше двух недель
    assert 'const p = k ? push(list[base], list[i], 1) : push(list[i], list[base], 0)' in js and 'base = -1;' in js
    assert 'Math.max(-14, Math.min(14,' in js
    assert "cal.scrollIntoView({ block: 'nearest'" in js                                     # «Готово» не остаётся за краем экрана
    for key in ('ArrowUp', 'ArrowDown', 'PageUp', 'PageDown', 'Home', 'End'):
        assert key in js, key
    assert '@media (prefers-reduced-motion:reduce)' in css and "matchMedia('(prefers-reduced-motion:reduce)')" in js
    assert '/static/week-strip.js?v=6' in STUDS and '/static/week-strip.css?v=5' in STUDS


def test_own_dates_are_a_calendar_on_the_computer():
    """Просьба 2026-12-23: мышью крутить колёсики неудобно — на компьютере календарь, решает мышь, а не ширина окна."""
    js = STRIP.read_text(encoding='utf-8')
    css = (ROOT / 'app/static/week-strip.css').read_text(encoding='utf-8')
    assert "matchMedia('(hover:hover) and (pointer:fine)')" in js and 'grid = !!(mouse && mouse.matches);' in js
    assert 'pair.hidden = grid;' in js and 'month.hidden = !grid;' in js
    assert re.search(r'\.ws-days button\{[^}]*min-height:40px', css) and '.ws-wheels[hidden],.ws-month[hidden]{display:none}' in css
    for name in ('Предыдущий месяц', 'Следующий месяц'):
        assert name in js, name
