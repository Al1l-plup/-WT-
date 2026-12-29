"""Списки на телефоне: журнал «Шпилек» — строками, как «Дефекты»; ширину колонок человек тянет сам.

Запрос Алибека 2026-12-05: «список в журнале во вкладке Шпильки такого же вида, как в Дефектах,
чтобы помещалось много строк» и «пользователю настраивать на телефоне ширину колонок — на телефонах
станция полностью не показывается». Здесь — HTML/CSS/подключение скриптов и расчёт границы (Node);
сам жест проверяется в браузере.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
TPL = ROOT / 'app' / 'templates'
HELPER = ROOT / 'app' / 'static' / 'col-resize.js'
STUDS_JS = (ROOT / 'app' / 'static' / 'studs.js').read_text(encoding='utf-8')
STUDS = (TPL / 'studs.html').read_text(encoding='utf-8')
DEFECTS = (TPL / 'defects.html').read_text(encoding='utf-8')
COMPACT_QUERY = '(max-width: 768px), (max-width: 950px) and (max-height: 500px) and (pointer: coarse)'
_NODE = shutil.which('node')


@pytest.mark.skipif(_NODE is None, reason='node недоступен')
def test_split_logic():
    r = subprocess.run([_NODE, str(ROOT / 'tests' / 'js' / 'col_resize.check.js')], capture_output=True, text=True)
    assert r.returncode == 0, f'{r.stdout}\n{r.stderr}'


@pytest.mark.skipif(_NODE is None, reason='node недоступен')
def test_helper_syntax():
    r = subprocess.run([_NODE, '--check', str(HELPER)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_helper_remembers_per_phone_and_survives_without_storage():
    src = HELPER.read_text(encoding='utf-8')
    assert 'localStorage' in src and 'sessionStorage' not in src     # ширина — навсегда на этом телефоне
    assert src.count('try {') >= 3                                   # без хранилища страница не падает
    assert 'touch-action:pan-y' in src                               # вертикально палец листает список
    assert 'window.ColResize = { attach, reset, _split: split }' in src


@pytest.mark.parametrize('page,script_after', [('studs', '/static/studs.js'), ('defects', '<script>')])
def test_page_loads_helper(page, script_after):
    html = STUDS if page == 'studs' else DEFECTS
    inc = html.find('/static/col-resize.js?v=')
    assert inc != -1, f'{page}.html не подключает col-resize.js'
    assert inc < html.find(script_after), 'модуль должен загрузиться раньше скрипта страницы'


def _block(html, start):
    """CSS одного @media-блока: от заголовка до парной закрывающей скобки."""
    i = html.index(start)
    depth, j = 0, html.index('{', i)
    for k in range(j, len(html)):
        depth += {'{': 1, '}': -1}.get(html[k], 0)
        if depth == 0:
            return html[j:k]
    raise AssertionError('нет конца блока')


def test_studs_log_is_rows_not_cards_on_phone():
    """Карточки .tbl-mobile — по 9 строк на запись, на экран 2–3 записи; нужны строки по 32px."""
    assert 'tbl-mobile' not in STUDS
    block = _block(STUDS, f'@media {COMPACT_QUERY}')
    assert '.sp-log{table-layout:fixed}' in block, 'длинное значение расширит страницу'
    assert '.sp-log td{height:32px' in block
    assert '.sp .tbl-wrap{overflow:visible}' in block, 'шапка списка не закрепится'
    assert f"window.matchMedia('{COMPACT_QUERY}')" in STUDS_JS, 'CSS и скрипт должны решать одинаково'


@pytest.mark.parametrize('media,hidden', [
    (f'@media {COMPACT_QUERY}', {'line', 'week', 'photo', 'psrc', 'qty'}),
    ('@media (max-width: 640px){\n      .sp-log', {'line', 'week', 'photo', 'psrc', 'qty', 'op'}),
])
def test_studs_default_widths_fill_the_screen(media, hidden):
    """Сумма ширин видимых колонок — 100%: иначе таблица не на весь экран или вылезает вбок."""
    cols = ['rn'] + re.findall(r'data-col="(\w+)"', STUDS[STUDS.index('<table class="tbl sp-log">'):STUDS.index('</thead>')])
    block = _block(STUDS, media)
    width = r'\.sp-log th(?:\.|\[data-col=)(\w+)\]?\{width:(\d+)%\}'    # № — класс rn, остальные — data-col
    widths = dict(re.findall(width, block))
    if 'op' in hidden:   # узкий телефон переопределяет ширины поверх общих
        base = dict(re.findall(width, _block(STUDS, f'@media {COMPACT_QUERY}')))
        widths = {**base, **widths}
    for c in hidden - {'op'}:
        assert f'.sp-log [data-col={c}]' in _block(STUDS, f'@media {COMPACT_QUERY}'), f'{c} не скрыта на телефоне'
    visible = [c for c in cols if c not in hidden]
    assert set(visible) <= set(widths), f'нет ширины для {set(visible) - set(widths)}'
    assert sum(int(widths[c]) for c in visible) == 100


def test_studs_log_rows_are_keyboard_and_phone_friendly():
    fn = STUDS_JS[STUDS_JS.index('function renderLog()'):STUDS_JS.index('function updateFilterCount(')]
    assert 'aria-haspopup="dialog"' in fn and 'tabindex="0"' in fn
    assert 'data-col="station" title=' in fn, 'полное название станции — по долгому нажатию/наведению'
    assert '.sp-log td[data-col=vin]{direction:rtl' in STUDS, 'у VIN важны последние знаки'
    assert "ColResize.attach(document.querySelector('table.sp-log'), { key: 'studs-log', enabled: compactMQ })" in STUDS_JS


def test_studs_filters_fold_on_phone_and_width_can_be_reset():
    assert 'id="fToggle" aria-expanded="false" aria-controls="logFilters"' in STUDS
    assert '.sp-filters:not(.open){display:none}' in _block(STUDS, f'@media {COMPACT_QUERY}')
    assert "ColResize.reset('studs-log')" in STUDS_JS


def test_defects_columns_resizable_on_phone():
    assert "ColResize.attach(host.querySelector('table.dtable'), {key: 'defects', enabled: compactMQ})" in DEFECTS
    assert "ColResize.reset('defects')" in DEFECTS and 'id="fColReset"' in DEFECTS
    # лёжа шапка не закреплена, но позиционирована: ручки границ лежат внутри заголовков
    landscape = _block(DEFECTS, '@media (max-width: 950px) and (max-height: 500px) and (pointer: coarse){\n      .dtabs')
    assert '.dtable thead th{position:relative}' in landscape
    assert 'thead th{position:static}' not in landscape
