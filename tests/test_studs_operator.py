"""Путь оператора: QR → шпилька → вид дефекта → фото → запись (просьба 2026-12-23: «ни в коем случае не должно быть косяка»).

Проверяется поведение настоящих функций studs.js в node: фото уходит с той шпилькой, тем видом дефекта и той машиной, что были
в миг съёмки, что бы ни нажали, пока оно отправляется; обрыв связи ничего не теряет и не вешает."""
import json
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest
from test_studs import _post_photos, _post_record
from test_studs_china import _post as _post_china

from app.blueprints import studs as bp

ROOT = Path(__file__).resolve().parents[1]
JS = (ROOT / 'app/static/studs.js').read_text(encoding='utf-8')
PAGE = (ROOT / 'app/templates/studs.html').read_text(encoding='utf-8')
node = pytest.mark.skipif(shutil.which('node') is None, reason='node недоступен')


def _fn(name):
    m = re.search(rf'^  (?:async )?function {name}\([^\n]*}}$|^  (?:async )?function {name}\(.*?^  }}$', JS, re.M | re.S)
    assert m, name
    return m.group(0)


# Страница без браузера: элементы-заглушки, сервер — функция answer(номер запроса, поля) → ответ; строка 'off' — обрыв
_PAGE = """
const els = {}, $ = id => els[id] ||= { classList: { add() {}, remove() {}, toggle() {} }, innerHTML: '', textContent: '',
  removeAttribute() {}, scrollIntoView() {}, addEventListener() {} };
const log = [], toasts = [], z = ms => new Promise(r => setTimeout(r, ms));
const esc = s => String(s ?? ''), save = () => {}, refreshMarks = () => {}, renderCarRecords = () => {}, renderCar = () => {},
  loadCarRecords = () => {}, showMap = () => {}, paintCnBtn = () => {}, renderAreas = () => {}, partPicUrl = () => '',
  partKey = () => '', viewsOf = () => [], mapNo = s => s, rowId = r => '' + r.id;
const toast = m => toasts.push(m), say = (el, type, html) => { el.innerHTML = html || ''; };
let asked = 0, agree = true;
const confirm = () => { asked++; return agree; };
const CAT_ORDER = ['missing', 'stick'], C = { categories: { missing: 'Отсутствует', stick: 'Непровар', bent: 'Погнута' }, photos_max: 10 };
const schemeByCode = { A13T: { title: 'Tiggo 2' } }, studByNo = {};
[1, 2, 3, 4].forEach(n => { studByNo[n] = { stud_no: n, label: '№' + n, station: '' }; });
let S = { vin: 'CAR-A', vinKey: 'CAR-A', qr: '', scheme: 'A13T', sels: [], cat: '', cn: false, area: '' };
let pendingPhotos = null, sending = false, flying = [], carRecords = [], saved = 0, carRun = 0, lag = 20;
let answer = () => ({ status: 'success', message: 'Записано' });
const shrinkPhoto = async f => { await z(lag); return f; };
class FormData { constructor() { this.f = {}; } append(k, v) { this.f[k] = v; } }
const upload = async (url, fd) => {
  log.push(['vin', 'stud_no', 'category', 'photo'].map(k => fd.f[k]).join(' '));
  const r = answer(log.length, fd.f);
  await z(lag);
  if (r === 'off') throw new Error('нет связи');
  return { record: { id: log.length, category_label: '' }, ...r };
};
const pick = n => toggleStud(n), shoot = f => { pendingPhotos = [f]; return send(); };
"""
_FUNCS = ('mayLeave', 'whyNot', 'canRetry', 'toggleStud', 'clearPicks', 'openSheet', 'catButtons', 'renderCats', 'closeSheet', 'send')


def _run(tmp_path, scenario, funcs=_FUNCS):
    src = tmp_path / 'op.mjs'
    src.write_text(_PAGE + '\n'.join(_fn(f) for f in funcs) + scenario, encoding='utf-8')
    r = subprocess.run(['node', str(src)], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


OUT = "process.stdout.write(JSON.stringify({ log, toasts, asked, sels: S.sels, cat: S.cat, photo: !!pendingPhotos, sending, " \
      "status: $('sendStatus').innerHTML, sheet: !$('sheet').hidden, head: $('selHead').textContent, " \
      "off: /disabled/.test($('catBtns').innerHTML), btn: $('photoBtn').disabled }));"


@node
@pytest.mark.parametrize('wait', [5, 30])          # пока телефон готовит фото и пока оно уже уходит
def test_stud_picked_while_sending_waits_for_its_own_photo(tmp_path, wait):
    """Нажали следующую шпильку, пока уходит фото прежней: с чужим фото она не пишется и выбор не пропадает."""
    r = _run(tmp_path, f"pick(1); S.cat = 'stick'; const p = shoot('ФОТО1'); await z({wait}); pick(2); await p;" + OUT)
    assert r['log'] == ['CAR-A 1 stick ФОТО1']
    assert (r['sels'], r['cat'], r['photo'], r['sheet'], r['head']) == ([2], '', False, True, 'Шпилька №2')
    assert not r['off'] and r['btn']               # вид дефекта для неё — заново, потом её фото


@node
def test_second_press_on_a_stud_being_sent_changes_nothing(tmp_path):
    r = _run(tmp_path, "pick(1); pick(2); S.cat = 'stick'; const p = shoot('Ф'); await z(5); pick(2); clearPicks(); await p;" + OUT)
    assert r['log'] == ['CAR-A 1 stick Ф', 'CAR-A 2 stick Ф'] and r['sels'] == [] and not r['sheet']


@node
def test_defect_type_cannot_change_while_sending(tmp_path):
    r = _run(tmp_path, "pick(1); S.cat = 'stick'; const p = shoot('Ф'); await z(5); const off = /disabled/.test($('catBtns').innerHTML);"
                       "S.cat = 'bent'; await p; pick(2); toasts.push(off);" + OUT)
    assert r['log'] == ['CAR-A 1 stick Ф'] and r['toasts'][-1] is True and not r['off']


@node
def test_car_cannot_change_while_photo_is_on_its_way(tmp_path):
    """Три шпильки уходят по очереди — «Новая машина» ждёт: раньше остальные уходили с VIN новой машины."""
    r = _run(tmp_path, "pick(1); pick(2); pick(3); S.cat = 'stick'; const p = shoot('Ф'); await z(30); const may = mayLeave(); await p;"
                       "toasts.push(may, mayLeave());" + OUT)
    assert r['log'] == [f'CAR-A {n} stick Ф' for n in (1, 2, 3)] and r['toasts'][-2:] == [False, True] and r['asked'] == 0
    new = JS[JS.index("$('newCarBtn').addEventListener"):JS.index("$('mapNumsBtn').addEventListener")]
    assert 'if (!mayLeave()) return;' in new and new.index('mayLeave') < new.index('forget()')
    assert 'if (!mayLeave()) return;' in _fn('setCn') and 'if (sending) return;' in _fn('pickScheme')


@node
def test_lost_link_keeps_photo_and_studs(tmp_path):
    """Обрыв после первой из трёх: записанная снята, две остались с тем же фото; остальные без связи не ждём по очереди."""
    r = _run(tmp_path, "answer = n => (n === 2 ? 'off' : { status: 'success', message: 'ок' }); pick(1); pick(2); pick(3); S.cat = 'stick';"
                       "await shoot('Ф');" + OUT)
    assert r['log'] == ['CAR-A 1 stick Ф', 'CAR-A 2 stick Ф'] and r['sels'] == [2, 3] and r['cat'] == 'stick' and r['photo']
    assert 'Записано 1 из 3' in r['status'] and 'id="retryBtn"' in r['status']
    assert not r['off'] and not r['btn']           # вид дефекта можно поправить: раньше кнопки оставались серыми


@node
def test_stud_picked_while_link_was_lost_does_not_get_the_photo(tmp_path):
    """Связь оборвалась, а следующая шпилька уже нажата: фото и повтор — только для прежней."""
    r = _run(tmp_path, "let lost = true; answer = () => (lost ? 'off' : { status: 'success', message: 'ок' }); pick(1); S.cat = 'stick';"
                       "const p = shoot('Ф'); await z(5); pick(2); await p; lost = false; await send();" + OUT)
    assert r['log'] == ['CAR-A 1 stick Ф', 'CAR-A 1 stick Ф'] and r['sels'] == [] and 'следующую шпильку' in ' '.join(r['toasts'])


@node
def test_retry_sends_the_rest_once(tmp_path):
    r = _run(tmp_path, "answer = n => (n === 2 ? 'off' : { status: 'success', message: 'ок' }); pick(1); pick(2); pick(3); S.cat = 'stick';"
                       "await shoot('Ф'); await send();" + OUT)
    assert r['log'] == ['CAR-A 1 stick Ф', 'CAR-A 2 stick Ф', 'CAR-A 2 stick Ф', 'CAR-A 3 stick Ф']
    assert r['sels'] == [] and not r['photo'] and not r['sheet']


@node
@pytest.mark.parametrize('agree', ['true', 'false'])
def test_new_car_asks_about_the_photo_not_saved(tmp_path, agree):
    r = _run(tmp_path, f"agree = {agree}; answer = () => 'off'; pick(1); S.cat = 'stick'; await shoot('Ф'); toasts.push(mayLeave());" + OUT)
    assert r['asked'] == 1 and r['toasts'][-1] is (agree == 'true')


@node
@pytest.mark.parametrize('code, text, again', [(401, '/login', True), (500, 'код 500', True), (400, 'Нет такой шпильки', False)])
def test_refusal_says_what_to_do(tmp_path, code, text, again):
    msg = {500: 'Сервер не принял запрос (код 500)', 400: 'Нет такой шпильки'}.get(code, 'Требуется вход')
    r = _run(tmp_path, f"answer = () => ({{ status: 'error', code: {code}, message: {json.dumps(msg)} }}); pick(1); S.cat = 'stick';"
                       "await shoot('Ф');" + OUT)
    assert text in r['status'] and ('id="retryBtn"' in r['status']) is again and r['photo'] and r['sels'] == [1]


@node
def test_upload_does_not_hang_forever(tmp_path):
    """Связь замерла — через STALL отправка прерывается; пока фото хоть понемногу уходит — нет."""
    code = """
let STALL = 60;
class XMLHttpRequest { constructor() { this.upload = {}; XMLHttpRequest.last = this; } open() {} send() {}
  abort() { this.onabort(); } answer(code, text) { this.status = code; this.responseText = text; this.onload(); } }
""" + _fn('upload') + """
const z = ms => new Promise(r => setTimeout(r, ms)), t = Date.now(), out = [];
await upload('/x', {}).catch(() => out.push('обрыв', Date.now() - t < 400));
const p = upload('/x', {}, v => out.push(v)), x = XMLHttpRequest.last;
for (const n of [1, 2, 3]) { await z(40); x.upload.onprogress({ lengthComputable: true, loaded: n, total: 4 }); }
x.answer(200, '{"status":"success"}'); out.push((await p).status);
const q = upload('/x', {}); XMLHttpRequest.last.answer(502, '<html>'); out.push(await q);
process.stdout.write(JSON.stringify(out));"""
    src = tmp_path / 'up.mjs'
    src.write_text(code, encoding='utf-8')
    r = subprocess.run(['node', str(src)], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == ['обрыв', True, .25, .5, .75, 'success',
                                    {'status': 'error', 'message': 'Сервер не принял запрос (код 502)', 'code': 502}]
    assert re.search(r'const STALL = 30000;', JS) and JS.count('await upload(') == 2      # обычная запись и шпилька поставщика


@node
def test_late_qr_does_not_replace_the_car(tmp_path):
    """Сняли QR, не дождались и ввели VIN руками (или сняли ещё раз): прежний ответ машину не подменяет."""
    r = _run(tmp_path, """
const forget = () => { S = { sels: [] }; }, AUTO_MODEL = false;
const getJson = async url => { const slow = url.includes('OLD'); await z(slow ? 60 : 10); return { status: 'success', vin: slow ? 'OLD' : 'NEW', vin_key: slow ? 'OLD' : 'NEW' }; };
const a = takeCar({ qr: 'OLD' }), b = takeCar({ vin: 'NEW' });
process.stdout.write(JSON.stringify([await a, await b, S.vinKey]));""", (*_FUNCS, 'takeCar'))
    assert r == [False, True, 'NEW']
    assert 'if (run !== carRun) return;' in _fn('onQrFile') and 'id="qrRetry"' in _fn('openCar')   # связи нет — QR заново не снимать


@node
def test_list_of_the_car_does_not_lose_a_fresh_record(tmp_path):
    """Список записей машины пришёл позже, чем записали новую шпильку, — берём заново, а не стираем её отметку."""
    src = tmp_path / 'rec.mjs'
    src.write_text("""
let S = { vinKey: 'A' }, saved = 0, carRecords = [], asked = 0;
const renderCarRecords = () => {}, refreshMarks = () => {}, z = ms => new Promise(r => setTimeout(r, ms)), readJson = r => r;
const fetch = async () => { const n = ++asked; await z(20); return { status: 'success', records: n === 1 ? [] : [{ id: 1 }] }; };
""" + _fn('loadCarRecords') + """
const p = loadCarRecords(); carRecords = [{ id: 1 }]; saved++; await p;
process.stdout.write(JSON.stringify([asked, carRecords.length]));""", encoding='utf-8')
    r = subprocess.run(['node', str(src)], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [2, 1]


def test_sheets_when_3d_does_not_open():
    """3D не открылось (старый телефон, обрыв связи) — шпильку выбирают на схеме-листе, запись не встаёт."""
    assert "S.recView !== 'sheet'" in re.search(r'const has3d = .*', JS).group(0) and 'canGl()' in JS
    assert 'id="map3dOff"' in JS and "S.recView = 'sheet';" in JS
    card = PAGE[PAGE.index('id="mapCard"'):PAGE.index('id="schemeCard"')]
    assert card.index('id="mapNote"') < card.index('id="smBox"')                          # над картой, а не под ней


def test_page_warns_before_closing_with_a_photo_not_saved():
    assert re.search(r"addEventListener\('beforeunload', e => \{ if \(sending \|\| pendingPhotos\) ", JS)


def test_green_message_does_not_cover_buttons():
    assert re.search(r'#toast\{[^}]*pointer-events:none', PAGE)


def test_heic_photo_says_what_to_do(client):
    r = _post_photos(client, b'\x00\x00\x00\x24ftypheic\x00\x00\x00\x00mif1heic' + b'\0' * 64)
    assert r.status_code == 400 and 'HEIC' in r.get_json()['message'] and 'Сфотографировать' in r.get_json()['message']


@pytest.mark.parametrize('post', [_post_record, _post_china])
def test_same_defect_sent_twice_at_once_is_one_record(client, register_client, monkeypatch, post):
    """Повтор после обрыва догнал первую отправку (или двое записали одну шпильку в один миг) — запись одна, а не две."""
    real = bp._save_photos
    monkeypatch.setattr(bp, '_save_photos', lambda *a: (time.sleep(.3), real(*a)))
    out, people = [], [client, register_client(department='Производство', login='op-two@weldteam.kz')]
    runs = [threading.Thread(target=lambda c=c: out.append(post(c).get_json())) for c in people]
    [t.start() for t in runs]
    [t.join() for t in runs]
    assert [r['status'] for r in out] == ['success'] * 2 and sorted(bool(r.get('duplicate')) for r in out) == [False, True]
    assert client.get('/api/studs/records?status=all').get_json()['total'] == 1


@node
def test_already_recorded_is_not_called_recorded(tmp_path):
    """Из трёх шпилек одна уже была записана — сайт так и говорит; повтор одной называет записанный вид дефекта."""
    r = _run(tmp_path, """
const old = { status: 'success', duplicate: true, message: 'Шпилька №2 на этой машине уже записана', record: { id: 9, category_label: 'Погнута' } };
answer = (n, f) => (f.stud_no === '2' ? old : { status: 'success', message: 'Записано' });
pick(1); pick(2); pick(3); S.cat = 'stick'; await shoot('Ф'); pick(2); S.cat = 'stick'; await shoot('Ф');""" + OUT)
    assert r['toasts'] == ['✓ Записано шпилек: 2 · Непровар, уже были записаны: 1', 'Шпилька №2 на этой машине уже записана · Погнута']


@node
@pytest.mark.parametrize('ms, at_least, at_most', [(20, 40, 40), (1500, 9, 16)])
def test_photo_without_qr_is_not_searched_for_minutes(tmp_path, ms, at_least, at_most):
    """QR на снимке нет: быстрый телефон проверяет всё, медленный — кадр целиком и середину, и через ~15 с просит снять ближе
    (раньше — все 40 участков, больше минуты). ms — сколько занимает один участок."""
    src = tmp_path / 'qr.mjs'
    src.write_text(f"""
let now = 0;
const performance = {{ now: () => now }}, window = {{ jsQR: () => {{ now += {ms} / 2; return null; }} }};
const ctx = {{ getImageData: () => ({{ data: [] }}) }}, document = {{ createElement: () => ({{ getContext: () => ctx }}) }};
const img = {{ width: 3000, height: 4000 }}, loadImage = async () => img, loadImg = loadImage, detectNative = async () => false;
const drawScaled = () => {{}}, frameStats = () => {{}}, softened = d => d;
""" + '\n'.join(_fn(f) for f in ('vinFromText', 'pickCard', 'scanJsQR', 'readQr')) + """
const imgW = i => i.width, imgH = i => i.height;
const r = await readQr({});
process.stdout.write(JSON.stringify([r.vin, r.info.tries, now]));""", encoding='utf-8')
    r = subprocess.run(['node', str(src)], capture_output=True, text=True, encoding='utf-8', timeout=30)
    assert r.returncode == 0, r.stderr
    vin, tries, spent = json.loads(r.stdout)
    assert vin is None and at_least <= tries <= at_most and spent <= 21000


@node
def test_photo_loading_does_not_wait_for_decode_forever(tmp_path):
    """decode() у свёрнутой страницы (телефон погас, открыли другое) не отвечает — снимок берём загруженным, а не ждём вечно."""
    src = tmp_path / 'img.mjs'
    src.write_text("""
const URL = { createObjectURL: () => 'blob:1', revokeObjectURL() {} };
const DECODE_MAX = 50;
class Image { set src(v) { setTimeout(() => (Image.bad ? this.onerror() : this.onload()), 5); } decode() { return new Promise(() => {}); } }
""" + _fn('loadImg') + """
const ok = await loadImg({}) instanceof Image; Image.bad = true;
process.stdout.write(JSON.stringify([ok, await loadImg({}).then(() => 'снимок', () => 'ошибка')]));
process.exit(0);""", encoding='utf-8')
    r = subprocess.run(['node', str(src)], capture_output=True, text=True, encoding='utf-8', timeout=10)
    assert r.returncode == 0, r.stderr
    assert json.loads(r.stdout) == [True, 'ошибка'] and 'const DECODE_MAX = 3000;' in JS
