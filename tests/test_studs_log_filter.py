"""«Шпильки → Журнал» на компьютере: сортировка и фильтр в шапке таблицы, как на доске «Дефекты».

Просьба Алибека 2026-12-15: на телефоне фильтры есть, на компьютере в таблице — нет. Клик по
заголовку — сортировка (▲ / ▼ / сброс), ▾ — фильтр значений колонки (поиск + галочки + «Применить»).
Код окошка — общий static/col-filter.js (доску «Дефекты» не трогали — у неё пока свой такой же).
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STUDS = (ROOT / 'app' / 'templates' / 'studs.html').read_text(encoding='utf-8')
STUDS_JS = (ROOT / 'app' / 'static' / 'studs.js').read_text(encoding='utf-8')
COLF = (ROOT / 'app' / 'static' / 'col-filter.js').read_text(encoding='utf-8')


def test_module_api_and_include_order():
    assert 'window.ColFilter = { open, close, compare }' in COLF
    col, js = STUDS.find('/static/col-filter.js?v='), STUDS.find('/static/studs.js?v=')
    assert -1 < col < js, 'col-filter.js подключается до studs.js'
    assert '/static/studs.js?v=34' in STUDS, 'studs.js поменялся — подними ?v'


def test_every_log_column_can_be_sorted_and_filtered():
    head = STUDS[STUDS.index('<table class="tbl sp-log">'):STUDS.index('</thead>')]
    cols = re.findall(r'data-col="(\w+)"', head)
    keys = re.findall(r"\{ k: '(\w+)', val:", STUDS_JS)
    assert keys == cols, 'у каждой колонки журнала — значение для сортировки и фильтра'
    # время сортируется до минуты, а галочки — по дню (иначе в фильтре по значению на запись)
    assert "{ k: 'when', val: r => (r.created_at || '').slice(0, 10), sort: r => r.created_at || '' }" in STUDS_JS


def test_header_click_sorts_only_on_computer():
    # на телефоне заголовок тянут за ширину колонки (col-resize.js) — там клик не сортирует
    assert "if (th && !e.target.closest('.cr-h') && !compactMQ.matches) cycleLogSort(th.dataset.col);" in STUDS_JS
    assert 'if (LSORT.dir === 1) LSORT.dir = -1; else LSORT = { col: null, dir: 1 };' in STUDS_JS   # ▲ → ▼ → сброс


def test_filter_row_is_for_computer_and_touch_targets():
    compact = STUDS[STUDS.index('@media (max-width: 768px), (max-width: 950px) and (max-height: 500px)'):]
    assert '.sp-log tr.lfr,.sp-fhint{display:none}' in compact
    assert '.sp-chips button,.lfbtn{min-height:44px}' in STUDS          # сенсорный экран шириной с компьютер
    assert '.cf-pop.mob .cf-search{font-size:16px;min-height:44px}' in STUDS
    # «Сбросить фильтры таблицы» — и в окне фильтров телефона (класс ff), и строкой на компьютере
    assert '<button class="btn btn-ghost btn-sm ff" type="button" id="fColClear" hidden>' in STUDS
    assert '.sp-filters [hidden]{display:none !important}' in STUDS   # .btn иначе перебил бы hidden


def test_filters_survive_navigation_and_count_on_phone():
    assert "PageState.save('studs-log-table', { sort: LSORT, filt });" in STUDS_JS
    assert "PageState.load('studs-log-table')" in STUDS_JS and 'restoreLogView();' in STUDS_JS
    # «Фильтры · N» на телефоне считает и фильтры шапки — иначе строки «пропадают» без причины
    assert ".filter(id => $(id).value && !(id === 'fStatus' && $(id).value === 'all')).length + cols;" in STUDS_JS


def test_limit_is_explicit_and_explained():
    assert 'const LOG_LIMIT = 300;' in STUDS_JS and "p.set('limit', String(LOG_LIMIT));" in STUDS_JS
    assert 'more.hidden = logRows.length < LOG_LIMIT;' in STUDS_JS and 'id="logMore"' in STUDS


def test_empty_values_sort_last_both_directions():
    # пустые — в конце при любом направлении (как на доске «Дефекты»)
    assert "if (a === '' || b === '') return a === b ? 0 : (a === '' ? 1 : -1);" in COLF
    assert "return (dir === -1 ? -1 : 1) * r;" in COLF
