"""Журнал шпилек «как в аналитике» (просьба 2026-12-22): вид дефекта — рисунок и цвет, источник — свой цвет.

Рисунки и цвета видов — одни на аналитику и журнал (app/static/defect-pics.js). Источников в журнале три: кузовной цех,
цех сборки и шпильки поставщика; цвет должен читаться в обеих темах."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from test_stud_map_dark import _contrast, _rgb

from app import studs as st

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / 'app/templates/studs.html').read_text(encoding='utf-8')
JS = (ROOT / 'app/static/studs.js').read_text(encoding='utf-8')
PICS = (ROOT / 'app/static/defect-pics.js').read_text(encoding='utf-8')
node = pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')


def _node(tmp_path, code):
    src = tmp_path / 'x.js'
    src.write_text(code, encoding='utf-8')
    return json.loads(subprocess.run(['node', str(src)], capture_output=True, check=True).stdout)


@node
def test_every_kind_has_a_colour_and_it_is_the_analytics_one(tmp_path):
    colours = _node(tmp_path, f'globalThis.window={{}};{PICS}\nprocess.stdout.write(JSON.stringify(window.DefectColors))')
    assert set(colours) == {*st.CATEGORIES, 'unknown'}
    analytics = (ROOT / 'app/static/stud_analytics.js').read_text(encoding='utf-8')
    assert {p: c for c, p in re.findall(r"color: '(#\w{6})', pic: '(\w+)'", analytics)} == colours


def test_pictures_are_loaded_before_the_journal():
    assert PAGE.index('/static/defect-pics.js?v=4') < PAGE.index('/static/studs.js?v=')


@pytest.mark.parametrize(('selector', 'card'), [('[data-theme="light"]', '#ffffff'), (':root', '#161b22')])
def test_every_source_has_its_own_readable_colour(selector, card):
    block = re.search(r'^\s*' + re.escape(selector) + r'\{(--src-[^}]*)\}', PAGE, re.M).group(1)
    colours = dict(re.findall(r'--src-(\w+):(#\w{6})', block))
    assert set(colours) == set(st.PROBABLE_SOURCES) and len(set(colours.values())) == len(colours)
    for name, colour in colours.items():
        r, g, b = _rgb(colour)
        assert _contrast(_rgb(colour), _rgb(f'rgba({r},{g},{b},.15)', card)) >= 4.5, name
    for code in st.PROBABLE_SOURCES:
        assert f'.s-{code}{{--sc:var(--src-{code})}}' in PAGE


@node
def test_tile_filters_like_in_analytics(tmp_path):
    """Из «все» — только нажатая; дальше — добавить / убрать; сняли последнюю или выбрали все — снова все."""
    code = re.search(r'^  function tileToggle\(.*?\n  }$', JS, re.M | re.S).group(0)
    out = _node(tmp_path, code + """
const f = (cur, v, all) => { const s = tileToggle(cur && new Set(cur), v, all); return s && [...s].sort(); };
process.stdout.write(JSON.stringify([f(null,'a',['a','b','c']), f(['a'],'b',['a','b','c']), f(['a','b'],'a',['a','b','c']),
  f(['a'],'a',['a','b','c']), f(['a','b'],'c',['a','b','c']), f(null,'a',['a']), f(['x','a'],'a',['a','b'])]));""")
    assert out == [['a'], ['a', 'b'], ['b'], None, None, None, None]


def test_tiles_are_the_column_filter_and_replace_the_list_in_words():
    assert 'id="logTiles"' in PAGE and PAGE.index('id="logTiles"') < PAGE.index('id="logSum"')
    tiles = re.search(r'^  function renderTiles\(.*?\n  }$', JS, re.M | re.S).group(0)
    assert 'LFILT[' in tiles and 'filtRows(k)' in tiles                 # тот же фильтр, что ▾; числа — без своего фильтра
    total = re.search(r'^  function renderLogSum\(.*?\n  }$', JS, re.M | re.S).group(0)
    assert 'категория не указана' not in total                          # виды с числами — плитками, а не строкой


def test_tiles_stand_beside_the_weeks_on_a_wide_screen():
    """Справа от ленты недель было пустое место (просьба 2026-12-22): плитки там, а кнопки фильтров — строкой ниже."""
    wide = PAGE[PAGE.index('@media (min-width:1100px){'):]
    wide = wide[:wide.index('\n    }\n')]
    assert '.sp-top .sp-filters{display:contents}' in wide and re.search(r'\.sp-top #logWeeks\{[^}]*flex:0 1 476px;[^}]*order:1;align-self:start\}', wide)
    assert re.search(r'\.sp-top #logTiles:not\(\[hidden\]\)\{[^}]*order:2;[^}]*align-self:stretch', wide)   # ровно с неделями сверху и снизу
    # большие, как в аналитике: рисунок сверху, число и название под ним; недели узкие (просьба того же дня)
    assert re.search(r'\.sp-top \.sp-tile\{[^}]*flex-direction:column', wide) and re.search(r'\.sp-top #logWeeks \.ws-w\{[^}]*max-width:46px', wide)
    row = PAGE[PAGE.index('@media (min-width:1440px){'):]
    assert re.search(r'\.sp-top #logTiles:not\(\[hidden\]\)\{flex-direction:row', row[:row.index('\n    }\n')])   # виды и источники — в один ряд
    top = PAGE[PAGE.index('class="sp-top"'):PAGE.index('class="sp-sum"')]
    assert 'id="logFilters"' in top and 'id="logTiles"' in top


def test_every_source_has_a_picture():
    pics = (ROOT / 'app/static/defect-pics.js').read_text(encoding='utf-8')
    block = re.search(r'window\.SourcePics = \{(.*?)\n  \};', pics, re.S).group(1)
    assert set(re.findall(r'^    (\w+):', block, re.M)) == {'body', 'assembly', 'supplier', 'paint', 'other'}


def test_phone_keeps_search_row_low():
    """На телефоне карточка журнала — столбец: «flex: 0 1 360px» у поиска там стало бы высотой 360 px."""
    phone = PAGE[PAGE.index('@media (max-width: 768px), (max-width: 950px)'):]
    assert '.sp-top,.sp-sum{display:contents}' in phone and '.sp-sum .dfm,.sp-sum .zone-note{flex:none}' in phone


def test_automatic_source_still_differs_from_the_chosen_one():
    assert "Поставлен сайтом по категории дефекта" in JS
    assert re.search(r'\.sp-src\.auto\{[^}]*dashed', PAGE)


def test_model_buttons_keep_their_grid():
    """«Записать»: кнопки моделей стоят сеткой; стиль карточки записи их не трогает (на телефоне названия вылезали из кнопок)."""
    html = (Path(__file__).parents[1] / 'app/templates/studs.html').read_text(encoding='utf-8')
    rules = re.findall(r'^\s*\.sp-pick\{([^}]*)\}', html, re.M)
    assert len(rules) == 1 and 'display:grid' in rules[0]
    assert 'class="sp-pick" id="schemeBtns"' in html and html.count('class="sp-pick"') == 1


def test_no_empty_strip_above_the_3d_when_recording_on_a_phone():
    """«Записать» на телефоне: модель и участок над 3D скрыты — пустой полоски вместо них нет."""
    d3 = (Path(__file__).parents[1] / 'app/templates/stud_map3d.html').read_text(encoding='utf-8')
    assert 'html.embed.ctx-record:not(.fs) .top{display:none}' in d3


def test_no_tile_for_defects_without_a_kind():
    """Просьба 2026-12-22: плитки «Не указана» нет ни в журнале, ни в аналитике; записи остаются в списке и в числе «Все»."""
    order = re.search(r'const TILE_ORDER = \{(.*?)\n  \};', JS, re.S).group(1)
    assert 'cat: () => CAT_ORDER.map(k => C.categories[k]),' in order
    assert "'Не указана'" not in JS and 'не указана' in JS                 # в строке записи подпись осталась
    # нажаты все плитки — снова всё, и записи без вида: выбор снимается (test_tile_filters_like_in_analytics)


@node
def test_other_columns_are_calm(tmp_path):
    """Вариант «Спокойно» (выбран 2026-12-22): новых цветов нет — жирным главное, приглушённым остальное."""
    lines = [re.search(rf'^  const {n} = .*$', JS, re.M).group(0) for n in ('quiet', 'cell', 'vinHtml', 'lineHtml', 'qtyHtml', 'whenHtml')]
    now = 'const esc = s => String(s).replace(/</g, "&lt;"); const fmtDay = s => s;\n'
    out = _node(tmp_path, now + '\n'.join(lines) + """
const y = new Date().getFullYear();
process.stdout.write(JSON.stringify([vinHtml('MXMEE4A55TK900797'), vinHtml('0797'), vinHtml(''), lineHtml('BS'), lineHtml(''),
  qtyHtml(1), qtyHtml(3), whenHtml(`22.12.${y} 15:13`), whenHtml(`22.12.${y}`), whenHtml('05.11.2020 08:00'), cell('UB'), cell(''), cell('<i>')]));""")
    q = '<span class="q">%s</span>'
    assert out == [q % 'MXMEE4A55TK90' + '<b>0797</b>', '<b>0797</b>', q % '—', '<span class="sp-ln">BS</span>', q % '—',
                   q % 1, '<b>×3</b>', '22.12 ' + q % '15:13', '22.12', '05.11.2020 ' + q % '08:00', 'UB', q % '—', '&lt;i>']


def test_quiet_text_is_still_readable():
    """Приглушённый текст строки читается (4.5 : 1) в обеих темах — и на полосатой строке телефона, и на нажатой."""
    css = (ROOT / 'app/static/style.css').read_text(encoding='utf-8')
    share = int(re.search(r'\.sp-log\{--q:color-mix\(in srgb,var\(--muted\) (\d+)%,var\(--text\)\)\}', PAGE).group(1)) / 100
    assert '.sp-log .q,.sp-log td[data-col=week]{color:var(--q)}' in PAGE and '.sp-log td.rn{width:36px;color:var(--q);' in PAGE
    assert '.sp-log td[data-col=when]{color:var(--q);font-size:12px}' in PAGE
    themes = zip(*(re.findall(rf'^\s*--{n}:\s*(#[0-9a-fA-F]{{6}})', css, re.M) for n in ('muted', 'text', 'card', 'accent')), strict=True)

    def mix(a, b, part):
        return [x * part + y * (1 - part) for x, y in zip(a, b, strict=True)]
    for colors in themes:                                                     # тёмная и светлая
        muted, text, card, accent = map(_rgb, colors)
        for back in (card, mix(text, card, .04), mix(accent, card, .22)):
            assert _contrast(mix(muted, text, share), back) >= 4.5, colors


def test_row_styles_do_not_reuse_other_names():
    """Имя стиля строки журнала — только её: «sp-vin» — крупный VIN в «Записать», в строке он растягивал её вдвое."""
    row = re.search(r'body\.innerHTML = rows\.slice.*?join\(\'\'\);', JS, re.S).group(0)
    assert 'class="sp-vn"' in row and 'sp-vin' not in row
    for name in ('sp-vn', 'sp-ln'):
        assert len(re.findall(rf'^\s*\.{name}\{{', PAGE, re.M)) == 1, name


@node
def test_areas_are_named_as_in_the_journal(tmp_path):
    """Просьба 2026-12-22: участок — по-английски, как в «Журнале» и Excel (FRONT FLOOR, UB), и это «участок», не «станция»."""
    an = (ROOT / 'app/static/stud_analytics.js').read_text(encoding='utf-8')
    code = re.search(r'^  const stn = .*$', an, re.M).group(0)
    out = _node(tmp_path, code + "\nprocess.stdout.write(JSON.stringify(['FRONT FLOOR', 'FR WHEEL HOUSE', 'UNDERBODY', 'Не указано'].map(stn)));")
    assert out == ['FRONT FLOOR', 'FR WHEEL HOUSE', 'UB', 'участок не указан']
    for name in ('app/static/stud_analytics.js', 'app/static/studs.js', 'app/static/studmap3d.js', 'app/templates/_stud_analytics.html',
                 'app/templates/studs.html', 'app/templates/stud_map3d.html'):
        text = (ROOT / name).read_text(encoding='utf-8')
        shown = re.sub(r'/\*.*?\*/|<!--.*?-->|(?m:(?:^|\s)//.*$)', '', text, flags=re.S)        # комментарии человек не видит
        assert not re.search('станци', shown, re.I), (name, re.search('.{30}станци.{20}', shown, re.I))


def test_phone_shows_the_whole_date_and_time():
    """Телефон 375 px: «22.12 15:13» не обрезано до «22.12 1…»; ширины столбцов вместе — ровно 100 %."""
    css = PAGE[PAGE.index('@media (max-width: 640px){'):]
    css = css[:css.index('\n    }')]
    wide = {k: float(v) for k, v in re.findall(r'\.sp-log th(?:\.|\[data-col=)(\w+)\]?\{width:([\d.]+)%\}', css)}
    assert set(wide) == {'rn', 'when', 'vin', 'model', 'stud', 'station', 'cat'} and sum(wide.values()) == 100
    # текст «22.12 15:13» — 66 px при 11px, «CS55+» — 41 px; таблица на 375 px — 349 px, поля ячейки — 6 px
    assert '.sp-log td[data-col=when]{font-size:11px}' in css
    assert 349 * wide['when'] / 100 - 6 >= 66 and 349 * wide['model'] / 100 - 6 >= 42


def test_fold_buttons_read_from_the_left_on_a_phone():
    page = (ROOT / 'app/static/stud_analytics.css').read_text(encoding='utf-8')
    assert re.search(r'\.smp \.xmore \{[^}]*text-align: left', page) and '.smp .morebtn svg { flex: none;' in page


def _link():
    return re.search(r'<a class="sp-an"[^>]*>.*?</a>', PAGE, re.S)


def test_one_button_leads_from_the_journal_to_stud_analytics():
    """Просьба 2026-12-22: над источником — «Аналитика» → графики по шпилькам на месте таблицы, а не «Дефекты сварки»."""
    a = _link().group(0)
    assert 'href="#an"' in a and '<span>Аналитика</span>' in a and PAGE.count('class="sp-an"') == 1
    row = PAGE[PAGE.index('<div class="sp-tabrow">'):PAGE.index('<div class="sp-top">')]
    assert 'id="logTabs"' in row and a in row          # в строке вкладок: справа — над плитками источника
    assert a not in re.search(r'<div class="dtabs".*?</div>', PAGE, re.S).group(0)      # не вкладка: ползунок её не считает


def test_everyone_who_sees_the_journal_may_open_it():
    from app import permissions as p
    for dept in p.DEPARTMENT_PERMS:
        assert p.can_access(dept, False, 'studs.page', 'GET') == p.can_access(dept, False, 'stud_map.page', 'GET') is True


def test_the_button_is_pleasant_to_press():
    css = PAGE[:PAGE.index('</style>')]
    assert re.search(r'\.sp-an\{[^}]*min-height:44px', css)                              # под палец
    assert re.search(r'\.sp-an:active\{[^}]*transform:scale\(\.9\d\)', css)              # отвечает на нажатие
    hover = css[css.index('/* «Аналитика»: мышь'):]
    assert hover[:hover.index('.sp-an:hover')].count('@media(hover:hover) and (pointer:fine)') == 1   # на телефоне «залипания» нет
    calm = re.search(r'@media\(prefers-reduced-motion:reduce\)\{([^@]*?\.sp-an[^@]*?)\}\n', css).group(1)
    assert 'transform:none' in calm and 'transition: all' not in css
