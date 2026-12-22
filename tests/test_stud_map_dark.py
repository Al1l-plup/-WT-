"""3D-карта шпилек в тёмной теме (просьба 2026-12-22: белое поле в тёмном режиме режет глаза).

Карта живёт в своём фрейме (app/templates/stud_map3d.html) и берёт тему сайта из localStorage 'wt-theme', как theme.js;
сменили тему на странице — фрейм узнаёт по событию storage. Все цвета фона и надписей — переменные, у темы свой набор."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PAGE = (ROOT / 'app/templates/stud_map3d.html').read_text(encoding='utf-8')
CSS = re.sub(r'/\*.*?\*/', '', PAGE[PAGE.index('<style>') + 7:PAGE.index('</style>')], flags=re.S)
HEAT = re.findall(r"\[\d,'(#\w{6})'", re.search(r'const HEAT=\[(.*?)\];', (ROOT / 'app/static/studmap3d.js').read_text(
    encoding='utf-8')).group(1))[1:]                       # жёлтый, оранжевый, красный


def _vars(selector):
    return dict(re.findall(r'--([\w-]+):([^;}]+)', re.search(re.escape(selector) + r'\{([^}]*)\}', CSS).group(1)))


LIGHT = _vars(':root')
THEMES = {'light': LIGHT, 'dark': {**LIGHT, **_vars('html[data-theme="dark"]')}}


def _rgb(color, under=None):
    """'#abc', '#aabbcc' или rgba() поверх цвета under."""
    if color.startswith('#'):
        h = color[1:] if len(color) == 7 else ''.join(c * 2 for c in color[1:])
        return [int(h[i:i + 2], 16) for i in (0, 2, 4)]
    *rgb, a = (float(x) for x in re.search(r'rgba\((.*)\)', color).group(1).split(','))
    return [c * a + u * (1 - a) for c, u in zip(rgb, _rgb(under), strict=True)]


def _lum(rgb):
    r, g, b = (c / 12.92 if c <= .03928 else ((c + .055) / 1.055) ** 2.4 for c in (v / 255 for v in rgb))
    return .2126 * r + .7152 * g + .0722 * b


def _contrast(a, b):
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + .05) / (lo + .05)


def test_dark_field_is_dark_and_not_black():
    """Тёмное поле без белого и без чистого чёрного: глазам легче, а чёрная тень кузова на нём видна."""
    for name in ('stage1', 'stage2', 'bg', 'bg2', 'pop'):
        assert .004 < _lum(_rgb(THEMES['dark'][name])) < .05, name
        assert _lum(_rgb(THEMES['light'][name])) > .75, name


@pytest.mark.parametrize('theme', THEMES)
def test_everything_is_readable(theme):
    v = THEMES[theme]
    for ink, back in (('ink', 'ov'), ('mute', 'ov'), ('popink', 'pop'), ('ink', 'pop'), ('tipink', 'tip'), ('ink', 'bg'),
                      ('mute', 'bg2'), ('doneink', 'done')):
        assert _contrast(_rgb(v[ink]), _rgb(v[back], v['stage2'])) >= 4.5, (ink, back)
    if theme == 'dark':                                    # шпильки и линии к ним — на самом светлом месте поля
        for color in HEAT:
            assert _contrast(_rgb(color), _rgb(v['stage1'])) >= 3, color


def test_colours_live_in_variables():
    """Белый в самих правилах — это место, которое в тёмной теме осталось бы белым."""
    rules = re.sub(r'(:root|html\[data-theme="dark"\])\{[^}]*\}', '', CSS)
    assert not re.findall(r'background:(?:#fff\w*|#f\w{5}|white|rgba\(2[45]\d)', rules)
    assert 'radial-gradient(120% 90% at 50% 40%,var(--stage1) 0%,var(--stage2) 75%)' in rules


def test_theme_comes_from_the_site():
    head = PAGE[:PAGE.index('<style>')]
    assert "localStorage.getItem('wt-theme')" in head and "'data-theme',v||'dark'" in head      # по умолчанию — как theme.js
    assert "addEventListener('storage'" in head and "e.key==='wt-theme'" in head
    assert 'color-scheme:dark' in CSS and 'color-scheme:light' in CSS


def test_frame_is_dark_while_the_map_loads():
    css = (ROOT / 'app/static/stud_analytics.css').read_text(encoding='utf-8')
    assert f'html[data-theme="dark"] #smFrame{{background:{THEMES["dark"]["stage2"]}}}' in css


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_gold_studs_are_lighter_in_the_dark(tmp_path):
    """«Записать»: золото с сильным металлическим блеском на тёмном поле — коричневое; матовое — светлее. Шпильки, окрашенные
    по дефектам, одинаковы в обеих темах: их цвет — как в подписи."""
    js = (ROOT / 'app/static/studmap3d.js').read_text(encoding='utf-8')
    code = re.search(r'^function studFinish\(.*?\n}$', js, re.M | re.S).group(0)
    src = tmp_path / 'finish.mjs'
    src.write_text(f"{code}\nprocess.stdout.write(JSON.stringify([[0,0],[0,1],[1,0],[1,1]].map(a=>studFinish(!!a[0],!!a[1]))));",
                   encoding='utf-8')
    gold, gold_dark, heat, heat_dark = json.loads(subprocess.run(['node', str(src)], capture_output=True, check=True).stdout)
    assert gold == {'metalness': .7, 'roughness': .28} and gold_dark['metalness'] <= .2
    assert heat == heat_dark == {'metalness': .05, 'roughness': .45}
    assert "new MutationObserver(paintTheme)" in js and "attributeFilter:['data-theme']" in js      # тему сменили на ходу
