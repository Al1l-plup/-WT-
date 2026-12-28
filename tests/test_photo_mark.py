"""Редактор пометок на фото дефекта (static/photo-mark.js): страница под ним не листается, коды — штампы.

Запрос Алибека 2026-12-05: «когда рисуешь на добавлении фото, страница свайпается вверх-вниз» и
«при редакции картинки добавить кнопки дефектов, чтобы уже присетом были все коды». Здесь — код и
CSS; рисование пальцем проверяется в браузере.
"""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
PM = (ROOT / 'app' / 'static' / 'photo-mark.js').read_text(encoding='utf-8')
DEFECTS = (ROOT / 'app' / 'templates' / 'defects.html').read_text(encoding='utf-8')


@pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')
def test_photo_mark_syntax():
    r = subprocess.run([shutil.which('node'), '--check', str(ROOT / 'app' / 'static' / 'photo-mark.js')],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_page_under_editor_is_locked_while_open():
    """Палец у края фото тянул страницу под окном: у Chrome прыгала адресная строка, фото дёргалось."""
    assert 'html.pm-lock,html.pm-lock body{overflow:hidden;overscroll-behavior:none}' in DEFECTS
    show = PM[PM.index('function show('):PM.index('function hide(')]
    assert 'lock(true)' in show
    # окно закрывается кнопкой (hide) или «назад» (popstate) — оба снимают блокировку
    assert PM.count('lock(false)') == 2
    pop = PM[PM.index("window.addEventListener('popstate'"):PM.index('function makeDialog')]
    assert 'lock(false)' in pop


def test_drawing_can_start_around_photo_and_never_scrolls():
    assert '.pm-stage canvas{display:block;touch-action:none}' in DEFECTS
    stage_rule = re.search(r'\.pm-stage\{[^}]*\}', DEFECTS).group(0)
    assert 'touch-action:none' in stage_rule, 'чёрное поле вокруг фото тянуло страницу'
    assert ".pm-head,.pm-foot{touch-action:none}" in DEFECTS
    assert "stage.addEventListener('pointerdown'" in PM and "cv.addEventListener('pointerdown'" not in PM
    assert 'stage.setPointerCapture(e.pointerId)' in PM


def test_defect_codes_are_stamps_with_this_defect_first():
    assert "fetch('/api/defect_codes'" in PM
    assert '.catch(() => { codesP = null; return []; })' in PM, 'без связи редактор работает без штампов'
    codes_rule = re.search(r'\.pm-codes\{[^}]*\}', DEFECTS).group(0)
    assert 'touch-action:pan-x' in codes_rule and 'overflow-x:auto' in codes_rule
    assert re.search(r'\.pm-codes button\{[^}]*min-height:44px', DEFECTS), 'кнопка кода — от 44px'
    # какие коды первыми: форма фиксации — коды точек; карточка — код дефекта у поля
    assert 'window.photoMarkCodesFor = input =>' in DEFECTS
    # фото в карточке, фото УЗК «не согласовано», фото точки при «Закрыть» и в чек-листе
    assert DEFECTS.count('data-pm-code="${esc(d.problem_code || \'\')}"') == 4
    # отмена снимает последнее — и линию, и штамп
    undo = PM[PM.index("undo.addEventListener('click'"):]
    assert 'actions.pop()' in undo[:120]


def test_editor_script_version_bumped():
    assert '/static/photo-mark.js?v=5' in DEFECTS
