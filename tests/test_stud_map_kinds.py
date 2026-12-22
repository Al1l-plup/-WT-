"""3D в «Аналитике»: кнопка «цвета видов дефекта» и блеск кузова (просьбы 2026-12-22).

Обычно цвет шпильки — сколько на ней дефектов (жёлтый, оранжевый, красный). Кнопка красит шпильки по виду, которого на
ней больше, — теми же цветами, что плитки «Категория дефекта» под картой. Блеск — только у кузова: цвет шпилек должен
остаться как в подписи."""
import json
import re
from pathlib import Path

from test_stud_map_worst import _js, node

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / 'app/static/studmap3d.js').read_text(encoding='utf-8')
PAGE = (ROOT / 'app/templates/stud_map3d.html').read_text(encoding='utf-8')
ANALYTICS = (ROOT / 'app/static/stud_analytics.js').read_text(encoding='utf-8')
KINDS = json.dumps([['Непровар', '#D3922A'], ['Отсутствует', '#CF4339'], ['Погнута', '#0E9C82']], ensure_ascii=False)


@node
def test_stud_takes_the_kind_it_has_most(tmp_path):
    got = _js(tmp_path, f"""[{{'Отсутствует':5,'Непровар':2}},{{'Погнута':1}},{{'Отсутствует':3,'Непровар':3}},{{}},undefined,
        {{'Другое':4}}].map(c=>W.topKind(c,{KINDS}))""")
    assert got == [['Отсутствует', '#CF4339', 5], ['Погнута', '#0E9C82', 1], ['Непровар', '#D3922A', 3], None, None, None]


@node
def test_hint_names_the_kind(tmp_path):
    assert _js(tmp_path, "[W.hint('278',16,['Непровар','',9]),W.hint('278',16),W.hint('5',0,null)]") == [
        '№ 278 · 16 дефектов · чаще непровар', '№ 278 · 16 дефектов', '№ 5 · нет дефектов']
    assert _js(tmp_path, "W.hint('305',2,['Погнута','',2])") == '№ 305 · 2 дефекта · погнута'      # все одного вида


@node
def test_number_on_the_badge_is_readable(tmp_path):
    """Чёрная или белая цифра на цветном кружке — та, что контрастнее."""
    inks = _js(tmp_path, "['#f0b400','#ff7a1a','#d9301c','#7652C4','#3570BF'].map(W.inkOn)")
    assert inks == ['#1a1206', '#1a1206', '#fff', '#fff', '#fff']


def test_kind_button_is_in_analytics_only_and_remembers():
    assert 'id="kdBtn"' in PAGE and 'html.ctx-analytics .kdb{display:grid}' in PAGE and '.kdb{display:none;' in PAGE
    assert "'studmap-kinds'" in JS and 'Красить шпильки по виду дефекта' in PAGE
    assert re.search(r'kinds: Ui\.map\(\w+ => \[\w+\.short, \w+\.color\]\)', ANALYTICS)        # цвета плиток — в 3D


def test_only_the_body_shines():
    assert re.search(r"const SHINE=CTX!=='record'", JS)                # «Записать» — рабочие телефоны, там картинка прежняя
    assert 'scene.environment' not in JS and 'studMat.envMap' not in JS
    assert "matchMedia('(prefers-reduced-motion:reduce)')" in JS
