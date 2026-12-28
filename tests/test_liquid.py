"""«Жидкий» ползунок как в iPhone (просьба 2026-12-22): выбранная кнопка — капля, она перетекает к соседней, и её
можно тащить пальцем или мышью. Один файл static/liquid.js + liquid.css на журнал, аналитику и 3D: переключатель
помечен data-liquid, сами страницы о ползунке не знают — он нажимает их же кнопки."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.conftest import studs_js

ROOT = Path(__file__).resolve().parents[1]
JS = ROOT / 'app/static/liquid.js'


def _read(rel):
    return (ROOT / rel).read_text(encoding='utf-8')


def _node(tmp_path, body):
    if shutil.which('node') is None:
        pytest.skip('node недоступен')
    f = tmp_path / 'liquid.test.js'
    f.write_text("const assert = require('assert');\nglobal.window = {};\n" + JS.read_text(encoding='utf-8')
                 + "\nconst L = window.Liquid;\n" + body, encoding='utf-8')
    r = subprocess.run(['node', str(f)], capture_output=True, text=True, encoding='utf-8')
    assert r.returncode == 0, r.stderr


def test_drop_goes_to_the_nearest_button(tmp_path):
    _node(tmp_path, """
const row = [{l:0,r:100,t:0,b:30}, {l:102,r:160,t:0,b:30}, {l:162,r:300,t:0,b:30}];
assert.equal(L.near(row, 50, 15), 0);
assert.equal(L.near(row, 130, 400), 1);        // палец ушёл вниз — считаем по горизонтали
assert.equal(L.near(row, -80, 15), 0);
assert.equal(L.near(row, 900, 15), 2);
const two = [...row, {l:0,r:140,t:34,b:64}, {l:142,r:300,t:34,b:64}];   // кнопки в два ряда (телефон)
assert.equal(L.near(two, 50, 50), 3);
assert.equal(L.near(two, 250, 50), 4);
assert.equal(L.near([], 1, 1), -1);
""")


def test_drop_stretches_on_the_way_and_stops_exactly(tmp_path):
    _node(tmp_path, """
const s = L.at({l:0,r:100,t:0,b:30}), to = {l:200,r:300,t:0,b:30};
let wide = 0, far = 0, n = 0;
while (L.step(s, to, 1 / 60)) { wide = Math.max(wide, s.r - s.l); far = Math.max(far, s.r); assert(s.r > s.l); assert(++n < 60, 'дольше секунды'); }
assert(wide > 120, 'капля тянется: передний край быстрее заднего, ' + wide);
assert(far < 325, 'не улетает далеко за кнопку, ' + far);
assert.deepEqual([s.l, s.r, s.t, s.b], [200, 300, 0, 30]);
const back = L.at({l:200,r:300,t:0,b:30});                                 // влево — так же, зеркально
L.step(back, {l:0,r:100,t:0,b:30}, 1 / 60); L.step(back, {l:0,r:100,t:0,b:30}, 1 / 60);
assert(200 - back.l > 300 - back.r);
const lag = L.at({l:0,r:100,t:0,b:30}); L.step(lag, to, 5);                // вкладка спала 5 секунд — без рывка в никуда
assert(lag.r < 330 && lag.l > -30);
""")


def test_every_switch_of_the_studs_section_is_liquid(client):
    pages = {'/studs': ['class="sp-tabs"', 'id="logTabs"', 'id="viewMode"', 'id="mapStations"', 'id="viewChips"', 'id="repPer"'],
             '/analytics': ['id="periods"']}
    css = {re.search(r'liquid\.css\?v=\d+', client.get(u).get_data(as_text=True))[0] for u in pages}
    js = {re.search(r'liquid\.js\?v=\d+', client.get(u).get_data(as_text=True))[0] for u in pages}
    assert len(css) == len(js) == 1, 'на всех страницах одна версия'
    for url, marks in pages.items():
        html = _read('app/templates/' + url.strip('/') + '.html')
        for m in marks:
            i = html.index(m)
            assert 'data-liquid' in html[html.rindex('<', 0, i):html.index('>', i)], (url, m)
    an = _read('app/templates/_stud_analytics.html')                            # приходит позже страницы — ползунок ставит studs.js
    assert an.count('data-liquid') == 2 and "'#logAn [data-liquid]').forEach(Liquid.attach)" in studs_js()
    d3 = _read('app/templates/stud_map3d.html')
    assert re.search(r'id="mdl"[^>]*data-liquid', d3) and re.search(r'id="stn"[^>]*data-liquid', d3)
    assert re.search(r'id="views"[^>]*data-liquid', d3)                         # стороны участка: «Сверху / Снизу»
    assert next(iter(css)) in d3 and next(iter(js)) in d3
    assert "btns.dataset.liquid = ''" in _read('app/static/week-strip.js')      # «Все / Сегодня / … / Свои даты»


def test_styles_before_the_page_styles_and_calm_mode(client):
    html = client.get('/studs').get_data(as_text=True)
    assert html.index('liquid.css') < html.index('<style'), 'страница уточняет вид ползунка, а не наоборот'
    js = JS.read_text(encoding='utf-8')
    assert 'prefers-reduced-motion' in js                                      # без движения — просто переставить
    assert 'e.isTrusted' in js                                                 # после перетаскивания браузер ещё раз не нажмёт


def test_model_waits_for_the_drop():
    """Смена модели грузит 3D заново: сначала капля доезжает до кнопки."""
    assert 'setTimeout(()=>{location.hash=b.dataset.m},240)' in _read('app/static/studmap3d.js')


def test_own_changes_do_not_wake_the_watcher(tmp_path):
    """22.12 страница висла: без выбранной кнопки ползунок прятал каплю, наблюдатель звал его снова — и так без конца.
    Прогон на простой «странице»: наблюдатель вызывается, пока есть записи об изменениях."""
    _node(tmp_path, """
const log = [];
class El {
  constructor(tag) { this.tag = tag; this.kids = []; this.cls = new Set(); this.at = {}; this.style = {}; this.isConnected = true;
    this.classList = { contains: c => this.cls.has(c), add: c => this.cls.add(c), remove: c => this.cls.delete(c),
      toggle: (c, on) => { if (on !== this.cls.has(c)) { if (on) this.cls.add(c); else this.cls.delete(c); log.push('class'); } } }; }
  get children() { return this.kids; }
  append(k) { this.kids.push(k); k.parentNode = this; log.push('child'); }
  setAttribute(k, v) { this.at[k] = v; }
  hasAttribute(k) { return k in this.at; }
  matches(q) { return q === 'button,a' ? this.tag === 'button' : this.at['aria-pressed'] === 'true'; }
  get hidden() { return 'hidden' in this.at; }
  set hidden(v) { if (v) { this.at.hidden = ''; log.push('hidden'); } else if ('hidden' in this.at) { delete this.at.hidden; log.push('hidden'); } }
  addEventListener() {}
  get offsetWidth() { return 50; } get offsetHeight() { return 30; } get offsetTop() { return 0; }
  get offsetLeft() { return this.parentNode ? this.parentNode.kids.indexOf(this) * 50 : 0; }
  get clientWidth() { return 300; }
}
let wake;
global.document = undefined;
global.matchMedia = () => ({ matches: false });
global.getComputedStyle = () => ({ overflowX: 'visible' });
global.requestAnimationFrame = () => 1;
global.ResizeObserver = class { observe() {} };
global.MutationObserver = class { constructor(f) { wake = f; } observe() {} takeRecords() { return log.splice(0); } };
const run = () => { let n = 0; while (log.length) { log.splice(0); wake(); assert(++n < 20, 'зациклился'); } };
for (const chosen of [false, true]) {
  const host = new El('div'), b = [new El('button'), new El('button')];
  b.forEach(x => host.append(x));
  if (chosen) b[1].at['aria-pressed'] = 'true';
  global.document = { createElement: t => new El(t) };
  L.attach(host);
  log.push('страница поменяла текст'); run();
  const drop = host.kids[2];
  assert.equal(drop.hidden, !chosen);
  assert.equal(b[1].cls.has('lq-on'), chosen);
}
""")
