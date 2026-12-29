"""«Шпильки → Журнал» устроен как доска «Дефекты», столбцы — реестр цеха (просьба 2026-12-22).

Вкладки с числом записей, лента недель (test_studs_weeks.py), «Сегодня / Неделя / Месяц», «Сбросить все фильтры», поиск по
столбцам; клик по заголовку — сортировка (▲ / ▼ / сброс), ▾ — фильтр значений колонки (поиск + галочки +
«Применить», общий static/col-filter.js; доску «Дефекты» не трогали — у неё пока свой такой же).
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
    assert '/static/studs.js?v=67' in STUDS, 'studs.js поменялся — подними ?v'


def test_every_log_column_can_be_sorted_and_filtered():
    head = STUDS[STUDS.index('<table class="tbl sp-log">'):STUDS.index('</thead>')]
    cols = re.findall(r'data-col="(\w+)"', head)
    keys = re.findall(r"\{ k: '(\w+)', val:", STUDS_JS)
    assert keys == cols, 'у каждой колонки журнала — значение для сортировки и фильтра'
    # время сортируется до минуты, а галочки — по дню (иначе в фильтре по значению на запись)
    assert "{ k: 'when', val: r => (r.created_at || '').slice(0, 10), sort: r => r.created_at || '' }" in STUDS_JS


def test_columns_are_the_shop_register():
    """Столбцы и порядок — видимые столбцы реестра цеха (Excel); GA / BS в реестре — разные листы."""
    head = STUDS[STUDS.index('<table class="tbl sp-log">'):STUDS.index('</thead>')].replace('&shy;', '')
    assert re.findall(r'<th[^>]*>([^<]+)</th>', head) == [
        '№', 'GA / BS', 'VIN код', 'Модель', 'Дата выявления', 'Неделя', 'Категория дефекта', 'Изображение',
        'Предполагаемый источник', 'Расположение', 'Кол-во', 'Исполнитель', '№ шпильки']


def test_row_number_follows_the_current_order():
    """№ — место строки на экране: после сортировки и фильтра нумерация снова 1, 2, 3…; сама колонка не сортируется."""
    fn = STUDS_JS[STUDS_JS.index('function renderLog()'):STUDS_JS.index('function updateFilterCount(')]
    assert '.map((r, i) => `<tr data-id' in fn and '<td class="rn">${i + 1}</td>' in fn
    assert '<th class="rn" title="Номер строки в текущем списке">№</th>' in STUDS
    head = STUDS_JS[STUDS_JS.index('function renderLogHead()'):STUDS_JS.index('function cycleLogSort')]
    assert "filter(th => th.dataset.col)" in head and """tr.innerHTML = '<th class="rn"></th>' +""" in head
    # ячейка «пусто / ошибка» — на всю ширину: все колонки и №
    assert 'const LOG_SPAN = LOG_COLS.length + 1;' in STUDS_JS
    assert set(re.findall(r'colspan="([^"]+)"', STUDS_JS)) == {'${LOG_SPAN}'}
    cells = re.findall(r'<td data-col="(\w+)"', fn)
    assert cells == re.findall(r"\{ k: '(\w+)', val:", STUDS_JS), 'ячейки строки — в порядке заголовков'
    assert f'<td colspan="{len(cells) + 1}">Загрузка…</td>' in STUDS


def test_board_like_defects():
    """Как в «Дефектах»: вкладки с числом записей, период, обновление, сброс всего, поиск по столбцам."""
    log = STUDS[STUDS.index('id="logCard"'):STUDS.index('id="imgCard"')]
    tabs = re.findall(r'class="dtab" data-tab="(\w+)"', log)
    assert tabs == ['all', 'ga', 'bs', 'cn', 'none'] and log.count('<span class="cnt">0</span>') == len(tabs)
    assert re.findall(r"^    (\w+): (?:r|\(\)) =>", STUDS_JS[STUDS_JS.index('const LOG_TABS'):STUDS_JS.index('const LOG_COLS')], re.M) == tabs
    assert re.findall(r'data-p="(\w+)"', log) == ['today', 'week', 'month']
    assert 'placeholder="🔎 поиск по столбцам"' in log and 'id="logRefresh"' in log and 'id="fClearAll"' in log
    # «Не разобранные» убраны: ни вкладки, ни числа на «Журнале», ни точки в строке
    assert "let LTAB = 'all';" in STUDS_JS and 'азобр' not in log and 'newCount' not in STUDS + STUDS_JS and 'sp-new' not in STUDS + STUDS_JS
    # «Без GA / BS» — только пока такие записи есть
    assert "if (b.dataset.tab === 'none') b.hidden = !n;" in STUDS_JS
    clear = STUDS_JS[STUDS_JS.index('function clearLogView()'):STUDS_JS.index('const isoLocal')]
    assert "$('fFrom').value = $('fTo').value = $('fQ').value = '';" in clear and 'LTAB' not in clear


def test_header_click_sorts_only_on_computer():
    # на телефоне заголовок тянут за ширину колонки (col-resize.js) — там клик не сортирует
    assert "if (th && !e.target.closest('.cr-h') && !compactMQ.matches) cycleLogSort(th.dataset.col);" in STUDS_JS
    assert 'if (LSORT.dir === 1) LSORT.dir = -1; else LSORT = { col: null, dir: 1 };' in STUDS_JS   # ▲ → ▼ → сброс


def test_filter_row_is_for_computer_and_touch_targets():
    compact = STUDS[STUDS.index('@media (max-width: 768px), (max-width: 950px) and (max-height: 500px)'):]
    assert '.sp-log tr.lfr{display:none}' in compact
    assert 'клик по заголовку — сортировка (' not in STUDS      # совет над таблицей убран (просьба 2026-12-22)
    assert '.sp-chips button,.lfbtn{min-height:44px}' in STUDS          # сенсорный экран шириной с компьютер
    assert '.cf-pop.mob .cf-search{font-size:16px;min-height:44px}' in STUDS
    # на телефоне сортировка и фильтр столбца — в окне «Фильтры»: заголовки там заняты шириной колонок
    assert 'class="ff sp-co"><label class="flbl" for="fSort">' in STUDS and 'id="fColBtns"' in STUDS
    assert '.sp-co{display:block}' in compact and '.sp-ftoggle,.sp-colw,.sp-co{display:none}' in STUDS
    assert '.sp-filters .fin,.sp-filters select{width:100%;min-height:44px;font-size:16px}' in compact


def test_filters_survive_navigation_and_count_on_phone():
    assert "PageState.save('studs-log-view', { tab: LTAB, sort: LSORT, filt });" in STUDS_JS
    assert "PageState.load('studs-log-view')" in STUDS_JS and 'restoreLogView();' in STUDS_JS
    # даты, которые поставила кнопка периода или сброс, а не человек, — тоже запоминаются
    assert STUDS_JS.count('if (logSnap) logSnap();') == 2
    # «Фильтры · N» на телефоне считает и фильтры шапки — иначе строки «пропадают» без причины
    assert 'const n = cols + dated + (!anOn && own.some(c => c.k === LSORT.col) ? 1 : 0);' in STUDS_JS


def test_limit_is_explicit_and_explained():
    """Телефон рисует по 300 строк, дальше — «Показать ещё»; загружены не все записи — журнал говорит об этом."""
    api = (ROOT / 'app' / 'blueprints' / 'studs.py').read_text(encoding='utf-8')
    assert 'const LOG_PAGE = 300;' in STUDS_JS and 'rows.slice(0, logShown)' in STUDS_JS
    assert 'const LOG_LOAD = 5000;' in STUDS_JS and 'RECORDS_MAX = 5000' in api
    assert 'const total = logTotal, got = logRows.length;' in STUDS_JS and 'if (total > got)' in STUDS_JS and 'id="logMore"' in STUDS


def test_empty_values_sort_last_both_directions():
    # пустые — в конце при любом направлении (как на доске «Дефекты»)
    assert "if (a === '' || b === '') return a === b ? 0 : (a === '' ? 1 : -1);" in COLF
    assert "return (dir === -1 ? -1 : 1) * r;" in COLF


def test_service_cards_are_folded_under_one_button():
    """«Картинки схем и шпилек» и «Модели из QR» нужны редко — под «Дополнительно» внизу журнала, по умолчанию
    свёрнуто (просьба 2026-12-22). Видят кнопку только WeldTeam и админ: внутри то, что правят они."""
    tag = '<details class="sp-extra" id="logExtra" hidden>'          # без open — свёрнуто
    box = STUDS[STUDS.index(tag):]
    box = box[:box.index('</details>')]
    assert '<summary>Дополнительно</summary>' in box
    assert 'id="imgCard"' in box and 'id="tokenCard"' in box and 'id="logBody"' not in box
    assert "$('logExtra').hidden = !(C.can_manage || C.can_tools);" in STUDS_JS
    # подсказка на схеме без картинки ведёт туда, где загрузка теперь лежит
    assert 'Журнал → «Дополнительно» → «Картинки схем»' in STUDS_JS
