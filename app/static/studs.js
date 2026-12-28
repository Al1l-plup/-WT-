/* Вкладка «Шпильки».
 *
 * Запись (оператор сборки): фото верхнего QR контрольной карты → текст QR читается прямо в
 * телефоне (jsQR, фото QR никуда не отправляется) → сервер разбирает VIN и модель
 * (app.studs.parse_card_qr) → схема модели открывается сама → тап по шпильке → фото
 * шпильки → запись на сервере. Шаг (VIN, выбранная шпилька) хранится в localStorage:
 * если Android выгрузит Chrome во время съёмки, оператор продолжит с того же места.
 *
 * Журнал: ИТО/УЗК разбирают записи по фото — категория, источник, комментарий.
 *
 * 3D-карта шпилек по CAD (фрейм /studs/3d?ctx=record — app/static/studmap3d.js) — на той же вкладке,
 * только шпильки с номерами, без дефектов (карта дефектов — «Аналитика» → «Шпильки»): без машины —
 * любая модель; после QR — 3D модели этой машины (&lock=1). Нажатие на шпильку в 3D приходит сюда
 * (window.__smRecordStud во фрейме) и открывает запись: вид дефекта → фото. Номер на карте — номер
 * цеха (второй экземпляр номера: в базе «6024?», на карте «6024*»). У модели без 3D (P01) — А-лист
 * (картинки схем раздела с кружками шпилек).
 *
 * Раздел собран из трёх файлов с общими переменными, порядок подключения важен:
 *   studs.js — общее состояние и вкладка «Записать»; studs-log.js — «Журнал» и разбор записи;
 *   studs-page.js — картинки схем, модели из QR, вкладки, события, запуск. QR читает qr-read.js. */
'use strict';

const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const readJson = r => r.json().catch(() => ({ status: 'error', message: `Сервер не принял запрос (код ${r.status})` }));

// Короткий запрос: ответа нет 15 с — связи нет, а не «ждите»
async function getJson(url) {
  const stop = new AbortController(), t = setTimeout(() => stop.abort(), 15000);
  try { return await fetch(url, { signal: stop.signal }).then(readJson); } finally { clearTimeout(t); }
}

// Отправка фото. Связь замерла на STALL мс — прерываем (раньше «Отправляю фото…» висело без конца); пока фото уходит, пусть
// и медленно, ждём. Ушло всё — серверу на ответ втрое больше: телефон отдаёт фото в свой буфер раньше, чем оно дошло.
const STALL = 30000;
function upload(url, fd, onPart) {
  return new Promise((ok, fail) => {
    const x = new XMLHttpRequest();
    let t;
    const wait = ms => { clearTimeout(t); t = setTimeout(() => x.abort(), ms); };
    const lost = () => { clearTimeout(t); fail(new Error('нет связи')); };
    x.open('POST', url);
    x.upload.onprogress = e => {
      const all = e.lengthComputable && e.loaded === e.total;
      wait(all ? STALL * 3 : STALL);
      if (onPart && e.lengthComputable) onPart(e.loaded / e.total);
    };
    x.onerror = x.onabort = lost;
    x.onload = () => {
      clearTimeout(t);
      let r;
      try { r = JSON.parse(x.responseText); } catch { r = { status: 'error', message: `Сервер не принял запрос (код ${x.status})` }; }
      ok({ ...r, code: x.status });
    };
    wait(STALL);
    x.send(fd);
  });
}

const COLOURS = { yellow: '#ffd400', blue: '#00b0f0', green: '#00d000', red: '#ff2020', white: '#ffffff', pink: '#ff66cc', orange: '#ff8c00' };
const COLOUR_NAMES = { yellow: 'жёлтый', blue: 'синий', green: 'зелёный', red: 'красный', white: 'белый', pink: 'розовый', orange: 'оранжевый' };
const STORE = 'studs-v1';
const STORE_TTL = 15 * 60 * 1000;          // шаг оператора помнится 15 минут
const NUMS_STORE = 'studs-map-nums';     // список шпилек под картой: '1' — раскрыт (по умолчанию свёрнут)
const ZOOMS = [1, 1.6, 2.5, 4];
const AUTO_MODEL = false;                    // модель по началу VIN — выключено (модель — по верхнему QR)

let C = null;                  // каталог с сервера
let schemeByCode = {};
let studByNo = {};
let partByKey = {};            // картинки «вид шпильки»: деталь_цвет → {has_image, img_v}
let S = blank();               // шаг оператора (переживает перезапуск страницы)
let zoom = 1;
let zoomChosen = false;        // масштаб по умолчанию выбирается один раз по ширине экрана
let carRecords = [];
let pendingPhotos = null;      // снято, но ещё не записано: уходит по «Отправить ещё раз»
let sending = false;
let flying = [];               // шпильки, чьё фото уходит прямо сейчас: их выбор уже не меняется
let saved = 0;                 // сколько раз записи машины менялись здесь — список с сервера мог устареть в пути
let carRun = 0;                // номер последнего запроса машины: поздний ответ прежнего её не подменяет
let logRows = [];
let logSnap = null;        // запомнить поля фильтра, изменённые не человеком (период, сброс)
let revRec = null;
let lastLogId = null;      // строка журнала, из которой открыли запись: подсвечена после закрытия окна

// qr — сырой текст QR карты (уходит с записью), token — модель из него (пусто: нижний QR или VIN руками),
// noScheme — модель знакома, но схемы шпилек для неё нет; cn — «Шпильки поставщика»: VIN, участок (area), вид дефекта и фото
function blank() { return { vin: '', vinKey: '', qr: '', token: '', noScheme: false, scheme: '', view: '', sels: [], cat: '', cam: 0, t: 0, recView: '3d', cn: false, area: '' }; }
function save() { S.t = Date.now(); try { localStorage.setItem(STORE, JSON.stringify(S)); } catch { /* приватный режим */ } }
function restore() {
  try {
    const s = JSON.parse(localStorage.getItem(STORE) || 'null');
    if (s && Date.now() - (s.t || 0) < STORE_TTL) return Object.assign(blank(), s);
  } catch { /* повреждено — начинаем заново */ }
  return null;
}
function forget() { S = blank(); try { localStorage.removeItem(STORE); } catch { /* ок */ } }

let toastTimer = 0;
function toast(msg, isErr) {
  const t = $('toast');
  t.textContent = msg;
  t.className = isErr ? 'err' : '';
  t.style.display = 'block';
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { t.style.display = 'none'; }, isErr ? 6000 : 3500);
}
function say(el, type, html) { el.innerHTML = html ? `<div class="alert alert-${type}">${html}</div>` : ''; }
const fmtTime = ts => (ts || '').replace('T', ' ').slice(0, 16);
// «Дата выявления» журнала на компьютере: «22.12.2026 14:05»
// (у прошлых недель из Excel времени может не быть — тогда одна дата)
const fmtDay = ts => { const t = fmtTime(ts); return t.length >= 10 ? `${t.slice(8, 10)}.${t.slice(5, 7)}.${t.slice(0, 4)} ${t.slice(11, 16)}`.trim() : t; };
// в строке журнала на телефоне: «05.12 14:30» — год и так понятен, место нужно станции
const fmtShort = ts => { const t = fmtTime(ts); return t.length >= 10 ? `${t.slice(8, 10)}.${t.slice(5, 7)} ${t.slice(11, 16)}`.trim() : t; };
// телефон: журнал — плотные строки, фильтры под кнопкой; то же условие, что в CSS studs.html и у «Дефектов»
const compactMQ = window.matchMedia('(max-width: 768px), (max-width: 950px) and (max-height: 500px) and (pointer: coarse)');

// ── каталог ────────────────────────────────────────────────────────────────

async function loadCatalog() {
  const r = await fetch('/api/studs/catalog');
  if (!r.ok) throw new Error(r.status);
  C = await r.json();
  schemeByCode = {};
  studByNo = {};
  partByKey = {};
  C.schemes.forEach(s => { schemeByCode[s.code] = s; });
  C.studs.forEach(s => { studByNo[s.stud_no] = s; });
  (C.parts || []).forEach(p => { partByKey[p.key] = p; });
}
const viewsOf = code => (schemeByCode[code] || { views: [] }).views;
const studsOf = viewKey => C.studs.filter(s => s.view_key === viewKey);
// то же правило, что app.studs.part_image_key: деталь_цвет
const partKey = s => (s.part && s.colour ? `${s.part}_${s.colour}` : '');
function partPicUrl(key) {
  const p = partByKey[key];
  return p && p.has_image ? `/api/studs/parts/${encodeURIComponent(key)}/image?v=${p.img_v}` : '';
}

// ── 3D-карта шпилек (фрейм /studs/3d?ctx=record) ──────────────────────────

let mapFrame = null;
let mapSrc = '';               // что открыто во фрейме: модель машины (&lock=1#A13T) или любая
// схема раздела → модель 3D-карты (C.map3d — только модели, что лежат на сервере); нет — А-лист
const mapModelOf = code => (C && C.map3d && C.map3d[code]) || '';
const has3d = () => !!(mapFrame && S.scheme && S.recView !== 'sheet' && mapModelOf(S.scheme) && canGl());
let glOk = null;
function canGl() {             // телефон без WebGL2 3D не нарисует — сразу схема-лист
  if (glOk === null) {
    try {
      const g = document.createElement('canvas').getContext('webgl2'), x = g && g.getExtension('WEBGL_lose_context');
      glOk = !!g;
      if (x) x.loseContext();
    } catch { glOk = false; }
  }
  return glOk;
}
function mapWin() { try { return mapFrame && mapFrame.contentWindow; } catch { return null; } }
const FPSQ = /[?&]fps=1\b/.test(location.search) ? '&fps=1' : '';   // /studs?fps=1 — счётчик скорости в 3D
const mapNo = label => { const s = String(label ?? ''); return s.endsWith('?') ? s.slice(0, -1) + '*' : s; };

function initMap() {
  if (!C.map3d || !Object.keys(C.map3d).length) return;
  mapFrame = document.createElement('iframe');
  mapFrame.className = 'sm-frame';
  mapFrame.title = 'Карта шпилек';
  mapFrame.allow = 'fullscreen';          // кнопка «во весь экран» в карте
  mapFrame.allowFullscreen = true;
  mapFrame.addEventListener('load', () => {
    const w = mapWin();
    if (!w) return;
    w.__smRecordStud = ({ no }) => onMapPick(no);   // без машины — подсказка «сначала QR»
    w.__smRecordGo = () => { if (S.sels.length) { openSheet(); $('sheet').scrollIntoView({ behavior: 'smooth', block: 'end' }); } };
    w.__smRecordClear = clearPicks;
    const go = w.document.getElementById('cnGo');   // «Шпильки поставщика» внизу 3D: карта закрывается — участок и фото
    if (go) go.onclick = () => { if (w.SM) w.SM.fullscreen(false); setCn(true); };
    paintCnBtn();
    // карта загрузилась / сменился участок: отметки записанных, список под картой, «во весь экран»
    if (w.SM && w.SM.onChange) w.SM.onChange(() => { if (mapReady()) $('mapNote').hidden = true; markMapDone(); if (mapFsWanted) showMap(); });
  });
  $('smBox').replaceChildren(mapFrame);
}

// Машина выбрана (QR или модель выбрана руками) — на телефоне её 3D сразу во весь экран: осмотреть,
// нажать шпильку → карта сама выйдет из «во весь экран», а страница откроет запись (onMapPick).
// Под ней страница уже прокручена к карте — после выхода оператор там же.
let mapFsWanted = false;                  // карта ещё грузится — развернуть, как загрузится
function showMap() {
  if (S.cn) {                                     // шпильки поставщика: 3D нет — на экране кнопки участков и фото
    mapFsWanted = false;
    $('cnCard').scrollIntoView({ behavior: 'smooth', block: 'nearest' });
    return;
  }
  if (!has3d() || window.innerWidth >= 700) return;
  $('mapCard').scrollIntoView({ behavior: 'smooth', block: 'start' });
  if (mapReady()) { mapFsWanted = false; mapWin().SM.fullscreen(true); }
  else mapFsWanted = true;
}

function mapReady() {
  const w = mapWin();
  return !!(w && w.SM && w.SM.ready && w.SM.info().model === mapModelOf(S.scheme));
}

// 3D не открылось за 12 с (слабая связь, старый телефон) — запись не встаёт: шпильку выбирают на схеме-листе
let mapTimer = 0;
function watchMap() {
  clearTimeout(mapTimer);
  mapTimer = setTimeout(() => {
    if ($('mapCard').hidden || mapReady()) return;
    $('mapNote').innerHTML = '3D не открывается. <button class="btn btn-sm btn-primary" type="button" id="map3dOff">Выбрать на схеме</button>';
    $('mapNote').hidden = false;
  }, 12000);
}

// Нажали шпильку в 3D (или номер в списке): номер на карте — номер цеха (label) в схеме этой машины.
// Шпилька добавляется к выбранным (нажали ещё раз — снята): одна, две, три… — записываются вместе.
function onMapPick(no) {
  const w = mapWin();
  if (!S.vinKey || !schemeByCode[S.scheme]) {     // машины ещё нет — сначала QR
    if (w && w.SM) w.SM.fullscreen(false);
    say($('qrStatus'), 'info', `Шпилька №${esc(no)}: сначала сфотографируйте <b>верхний QR</b> машины — откроется её 3D, там и запишите.`);
    $('carCard').scrollIntoView({ behavior: 'smooth', block: 'start' });
    return;
  }
  const s = C.studs.find(x => x.scheme_code === S.scheme && mapNo(x.label) === String(no));
  if (!s) { toast(`Шпильки №${no} нет в схеме ${S.scheme} на сайте — сообщите WeldTeam`, true); return; }
  if (!S.sels.includes(s.stud_no)) S.view = s.view_key;
  toggleStud(s.stud_no);
}

// Без машины — 3D любой модели (выбор модели — в карте); машина с моделью — 3D этой модели без выбора
// модели (или А-лист, если 3D этой модели нет).
// 3D — только когда машина выбрана (QR или модель руками) и у её модели есть 3D; до QR карту смотрят по кнопке
// «3D-карта шпилек» в шапке. Модель без 3D (P01) — А-лист. Фрейм грузится, только когда нужен.
function syncMap() {
  const sc = S.vinKey && schemeByCode[S.scheme];
  const three = !!sc && has3d() && !S.cn;          // «Шпильки поставщика» — без 3D: участок выбирают кнопкой
  $('mapCard').hidden = !three;
  $('mapTitle').textContent = sc ? '3D · ' + sc.title : '3D-карта шпилек';
  $('viewMode').hidden = true;
  $('mapHint').textContent = 'Нажмите на шпильку, которой нет на машине (в 3D или номер в списке ниже). Повернуть — пальцем, приблизить — двумя пальцами.';
  $('mapHint').hidden = !three;
  $('smBox').hidden = !three;
  if (!three || mapReady()) $('mapNote').hidden = true;
  if (three) {
    const src = '/studs/3d?ctx=record&lock=1' + FPSQ + '#' + mapModelOf(S.scheme);
    if (src !== mapSrc) { mapSrc = src; mapFrame.src = src; $('mapNote').hidden = true; watchMap(); }
  }
  markMapDone();
}

// Записанные по этой машине шпильки — в 3D зелёные номерки с ✓ (как ✓ на А-листе).
function markMapDone() {
  const w = mapWin();
  if (w && w.SM && w.SM.setDone) w.SM.setDone(S.vinKey ? carRecords.filter(r => r.stud_no).map(r => mapNo(r.stud_label)) : []);
  if (w && w.SM && w.SM.setPicked) w.SM.setPicked(S.vinKey ? pickedLabels() : []);
  renderNums();
}

// Под картой — участки модели (как кнопки над картой) и номера шпилек. Участок здесь и над картой — один
// и тот же: нажали тут — камера едет к нему. Нажатие на номер — как на шпильку в 3D.
// Записанные по машине — зелёные с ✓, выбранная — выделена.
function renderNums() {
  const w = mapWin(), box = $('mapNums');
  const info = w && w.SM && w.SM.ready ? w.SM.info() : null;
  if (!info || $('mapCard').hidden || $('smBox').hidden) { box.hidden = true; return; }
  box.hidden = false;
  const cur = info.stations.find(x => x.k === info.station) || null;
  $('mapStations').innerHTML = `<button type="button" data-st="" aria-pressed="${!cur}">Весь кузов<span class="cnt">${info.nums.length}</span></button>` +
    info.stations.map(x => `<button type="button" data-st="${esc(x.k)}" title="${esc(x.name)}" aria-pressed="${cur === x}">${esc(x.k)}<span class="cnt">${x.nums.length}</span></button>`).join('');
  const nums = (cur ? info.nums.filter(n => cur.nums.includes(n)) : info.nums.slice())
    .sort((a, b) => a.localeCompare(b, 'ru', { numeric: true }));
  $('mapNumTitle').textContent = '· ' + (cur ? cur.name : 'весь кузов') + ' · ' + nums.length;
  const done = new Set(S.vinKey ? carRecords.filter(r => r.stud_no).map(r => mapNo(r.stud_label)) : []);
  const picked = new Set(pickedLabels());
  $('mapNumGrid').innerHTML = nums.map(n =>
    `<button type="button" data-no="${esc(n)}" class="${done.has(n) ? 'done' : ''}" aria-pressed="${picked.has(n)}">${esc(n)}${done.has(n) ? ' ✓' : ''}</button>`).join('');
}

// Список под картой (листы, станции, номера) — свёрнут под кнопкой «Список шпилек»; раскрыт или нет — запоминается
function setNumsOpen(open, remember) {
  $('mapNumsBody').hidden = !open;
  $('mapNumsBtn').setAttribute('aria-expanded', String(open));
  if (remember) { try { localStorage.setItem(NUMS_STORE, open ? '1' : '0'); } catch { /* ок */ } }
}

// ── запись: машина ─────────────────────────────────────────────────────────

// Машина: { qr } — весь текст QR карты (VIN и модель разбирает сервер) или { vin } — VIN руками.
// Ответ — true: машина на экране; false: пока ждали, спросили другую (сняли ещё раз, ввели VIN) — этот ответ не нужен.
async function takeCar({ qr, vin }) {
  const q = qr != null ? 'qr=' + encodeURIComponent(qr) : 'vin=' + encodeURIComponent(vin), run = ++carRun;
  const res = await getJson('/api/studs/vin?' + q).catch(() => null);
  if (run !== carRun) return false;
  if (!res) throw new Error('нет связи');
  if (res.status !== 'success') throw Object.assign(new Error(res.message || 'VIN не принят'), { res });
  forget();
  pendingPhotos = null;             // не ушедшее фото прежней машины к новой не относится
  say($('cnStatus'), '', '');
  S.vin = res.vin || vin;          // сырой VIN: как в QR / как введён
  S.vinKey = res.vin_key;
  S.qr = qr || '';
  S.token = res.model_token || '';
  S.noScheme = !!res.no_scheme;
  // Модель — по верхнему QR (модель знакома → scheme_source 'qr'). По началу VIN — только
  // подсказка сервера, автоопределение по ней выключено (AUTO_MODEL).
  const auto = res.scheme_source === 'qr' || (AUTO_MODEL && res.scheme_source === 'vin');
  S.scheme = auto && schemeByCode[res.scheme_code] ? res.scheme_code : '';
  S.view = S.scheme ? (viewsOf(S.scheme)[0] || {}).view_key || '' : '';
  save();
  carRecords = [];
  renderCar();
  loadCarRecords();
  return true;
}

// Машину — на экран. Нет связи — «Повторить» с тем же QR: снимать его заново не нужно.
let carAsk = null;
async function openCar(ask) {
  const st = $('qrStatus');
  carAsk = ask;
  say(st, 'info', 'Открываю машину…');
  try {
    if (!await takeCar(ask)) return;
    say(st, '', '');
    $('vinForm').hidden = true;
    $('vinInput').value = '';
    const sc = schemeByCode[S.scheme];
    toast('VIN ' + S.vinKey + (sc ? ' · ' + sc.title : ''));
    showMap();
  } catch (e) {
    const again = !e.res || canRetry(e.res);
    say(st, again ? 'danger' : 'warn', (e.res ? whyNot(e.res) : 'Нет связи с сервером.') +
      (again ? ' <button class="btn btn-sm btn-primary" type="button" id="qrRetry">Повторить</button>' : ''));
  }
}

async function onQrFile(file) {
  const st = $('qrStatus'), run = ++carRun;     // сняли ещё раз или ввели VIN — этот снимок уже не нужен
  say(st, 'info', 'Читаю QR…');
  try {
    const r = await QrRead.read(file, i => { if (run === carRun) say(st, 'info', `Читаю QR… ${i}`); });
    if (run !== carRun) return;
    if (!r.vin) {
      const i = r.info || {};
      say(st, 'warn', 'QR не прочитан. Снимите ближе — чтобы <b>верхний QR</b> занимал почти весь кадр, без бликов. Или введите VIN вручную.' +
        (r.text ? `<br><span class="text-sm">Прочитан другой код: ${esc(r.text.slice(0, 60))}</span>` : '') +
        // для разбора, почему не читается: размер снимка, сколько участков проверено, чем, что «увидел» телефон
        `<br><span class="text-sm text-muted">снимок ${esc(i.size)} · проверено участков: ${i.tries} · ${esc(i.how)}` +
        (i.light != null ? ` · яркость ${i.light} · контраст ${i.contrast}` : '') + '</span>' +
        (i.preview ? `<br><img src="${i.preview}" alt="Что увидел телефон" style="max-width:160px;max-height:200px;margin-top:6px;border-radius:6px;border:1px solid var(--border)">` : ''));
      return;
    }
    await openCar({ qr: r.text });
  } catch {
    if (run === carRun) say(st, 'danger', 'Не удалось прочитать фото — попробуйте ещё раз');
  }
}

function renderCar() {
  const has = !!S.vinKey;
  $('cnHead').hidden = !S.cn;
  $('cnCard').hidden = !(S.cn && has);
  renderAreas();
  $('carEmpty').hidden = has;
  $('carSet').hidden = !has;
  if (!has) {
    $('schemeCard').hidden = true;
    $('carRecordsCard').hidden = true;
    closeSheet();
    syncMap();
    return;
  }
  $('vinText').textContent = S.vinKey;   // на экране — стандартный вид; на сервер уходит как введено
  const sc = schemeByCode[S.scheme];
  $('schemeText').innerHTML = sc ? `${esc(sc.title)} <small>· ${esc(sc.code)}</small>` : S.cn ? esc(S.token) : '';
  $('schemePick').hidden = !!sc || (S.cn && S.noScheme);
  $('changeModelBtn').hidden = !sc;
  if (!sc) $('schemePickNote').innerHTML = pickNote();
  $('schemeBtns').innerHTML = C.schemes.map(s =>
    `<button class="btn btn-ghost" type="button" data-scheme="${esc(s.code)}">${esc(s.title)}<br><small class="text-muted">${esc(s.code)}</small></button>`).join('');
  // А-лист (картинки схем раздела) — по выбору или если 3D этой модели нет
  const sheet = !!sc && !has3d() && !S.cn;
  $('schemeCard').hidden = !sheet;
  if (sheet) { renderViews(); renderMap(true); }
  renderCarRecords();
  if (S.sels.length && sc) openSheet(); else closeSheet();
  syncMap();
}

// почему модель не определилась сама — и что сделать в следующий раз
function pickNote() {
  if (S.cn) return 'Модель не определилась — выберите её для журнала. Нет в списке — записывайте без модели:';
  if (S.noScheme) {
    return `Для модели <b>${esc(S.token)}</b> схемы шпилек на сайте нет. Сообщите WeldTeam. Если схема другой модели точно подходит — выберите её:`;
  }
  if (S.qr && S.token) {
    return `Модель <b>${esc(S.token)}</b> из QR ещё не знакома — выберите её один раз, дальше схема откроется сама:`;
  }
  if (S.qr) {
    return 'Это <b>нижний</b> QR — в нём только VIN. В следующий раз снимайте <b>верхний</b> QR (справа, «Multifilling + OTTC») — модель определится сама. Сейчас выберите модель:';
  }
  return 'Выберите модель машины:';
}

function pickScheme(code) {
  if (sending) return;
  if (!schemeByCode[code]) return;
  S.scheme = code;
  S.view = (viewsOf(code)[0] || {}).view_key || '';
  S.sels = [];
  save();
  renderCar();
  showMap();
}

// ── запись: схема ──────────────────────────────────────────────────────────

function renderViews() {
  $('viewChips').innerHTML = viewsOf(S.scheme).map(v =>
    `<button type="button" data-view="${esc(v.view_key)}" aria-pressed="${v.view_key === S.view}">${esc(v.title)}<span class="cnt">${studsOf(v.view_key).length}</span></button>`).join('');
}

function doneSet() { return new Set(carRecords.map(r => r.stud_no).filter(Boolean)); }

function renderMap(center) {
  const v = viewsOf(S.scheme).find(x => x.view_key === S.view);
  const map = $('map');
  if (!v) { map.innerHTML = ''; $('legend').innerHTML = ''; return; }
  const pic = v.has_image
    ? `<img src="/api/studs/views/${encodeURIComponent(v.view_key)}/image?v=${v.img_v}" alt="${esc(v.title)}" width="${v.width}" height="${v.height}" draggable="false">`
    : `<div class="noimg" style="aspect-ratio:${v.width}/${v.height}">Картинка этого вида ещё не загружена на сервер (Журнал → «Дополнительно» → «Картинки схем»). Кружки шпилек стоят на своих местах.</div>`;
  const done = doneSet();
  const marks = studsOf(v.view_key).map(s =>
    `<button type="button" class="mk${S.sels.includes(s.stud_no) ? ' sel' : ''}${done.has(s.stud_no) ? ' done' : ''}" data-no="${s.stud_no}"
       style="left:${s.x}%;top:${s.y}%;--c:${COLOURS[s.colour] || '#ffd400'}" aria-label="Шпилька ${esc(s.label)}"><i></i><span>${esc(s.label)}</span></button>`).join('');
  map.innerHTML = pic + marks;
  renderLegend(v);
  chooseDefaultZoom();
  applyZoom(zoom, false);
  if (center) centerMap();
}

// Телефон: схема во всю ширину — кружки налезают друг на друга; сразу крупнее, листать пальцем.
// Выбирается один раз, когда рамка уже видна (при открытии страницы вкладка ещё скрыта — ширина 0).
function chooseDefaultZoom() {
  if (zoomChosen) return false;
  const w = $('mapWrap').offsetWidth;
  if (!w) return false;
  zoom = w < 600 ? 2.5 : 1;
  zoomChosen = true;
  return true;
}

// Легенда под схемой, как в Excel цеха: кружок цвета + примерный вид шпильки + деталь + сколько на виде.
function renderLegend(v) {
  const groups = new Map();
  studsOf(v.view_key).forEach(s => {
    const key = partKey(s) || `?_${s.colour || ''}`;
    const g = groups.get(key) || { key, part: s.part, colour: s.colour, n: 0 };
    g.n++;
    groups.set(key, g);
  });
  $('legend').innerHTML = [...groups.values()].sort((a, b) => b.n - a.n).map(g => {
    const pic = partPicUrl(g.key);
    const colour = COLOUR_NAMES[g.colour] || g.colour || '';
    return `<div class="lg">
      <span class="lg-dot" style="--c:${COLOURS[g.colour] || '#ffd400'}" title="${esc(colour)}"><i></i></span>
      ${pic ? `<img class="lg-pic" src="${pic}" alt="Вид шпильки ${esc(g.part)}" loading="lazy">` : ''}
      <span><b>${esc(g.part || 'деталь не указана')}</b><small>${esc(colour)} · ${g.n} шт.</small></span>
    </div>`;
  }).join('');
}

// Отметки (выбрана / уже записана) — без перерисовки картинки: прокрутка и масштаб остаются.
function refreshMarks() {
  const done = doneSet();
  document.querySelectorAll('#map .mk').forEach(b => {
    const no = +b.dataset.no;
    b.classList.toggle('done', done.has(no));
    b.classList.toggle('sel', S.sels.includes(no));
  });
  markMapDone();
}

function centerMap() {
  const w = $('mapWrap');
  w.scrollLeft = (w.scrollWidth - w.clientWidth) / 2;
  w.scrollTop = (w.scrollHeight - w.clientHeight) / 2;
}

// Ширина схемы при масштабе 1: вся картинка видна целиком — и по ширине, и по высоте рамки
// (на компьютере высокие виды иначе уходят под полосу прокрутки).
// Считается от рамки без полос прокрутки (box-sizing: border-box), чтобы не зависеть от того,
// показана ли сейчас полоса. 0 — рамка скрыта, размер ещё неизвестен.
function fitWidth() {
  const w = $('mapWrap');
  const cs = getComputedStyle(w);
  const full = w.offsetWidth - parseFloat(cs.borderLeftWidth) - parseFloat(cs.borderRightWidth);
  if (full <= 0) return 0;
  const v = viewsOf(S.scheme).find(x => x.view_key === S.view);
  const maxH = parseFloat(cs.maxHeight) - parseFloat(cs.borderTopWidth) - parseFloat(cs.borderBottomWidth);
  if (!v || !v.width || !v.height || !(maxH > 0)) return full;
  return Math.max(1, Math.min(full, Math.floor((maxH - 1) * v.width / v.height)));
}

function applyZoom(z, keepCenter = true) {
  const w = $('mapWrap');
  const map = $('map');
  const cx = keepCenter && w.scrollWidth ? (w.scrollLeft + w.clientWidth / 2) / w.scrollWidth : 0.5;
  const cy = keepCenter && w.scrollHeight ? (w.scrollTop + w.clientHeight / 2) / w.scrollHeight : 0.5;
  zoom = z;
  const base = fitWidth();
  map.style.width = base ? Math.round(base * z) + 'px' : (z * 100) + '%';
  map.classList.toggle('labels', $('labelsChk').checked || z >= 2.5);
  if (keepCenter) {
    w.scrollLeft = cx * w.scrollWidth - w.clientWidth / 2;
    w.scrollTop = cy * w.scrollHeight - w.clientHeight / 2;
  }
  $('zoomOut').disabled = z <= ZOOMS[0];
  $('zoomIn').disabled = z >= ZOOMS[ZOOMS.length - 1];
}

// выбранные шпильки — номерами на 3D-карте
const pickedLabels = () => S.sels.filter(n => studByNo[n]).map(n => mapNo(studByNo[n].label));

// Шпилька в выбор / из выбора. Вид дефекта и фото — одни на все выбранные (запись по каждой);
// выбор опустел — вид дефекта выбирают заново.
function toggleStud(no) {
  if (flying.includes(no)) return;                       // её фото уже уходит
  if (!sending && pendingPhotos && !mayLeave()) return;  // снятое и не записанное фото — от прежнего выбора
  const i = S.sels.indexOf(no);
  if (i >= 0) S.sels.splice(i, 1); else S.sels.push(no);
  save();
  refreshMarks();
  if (sending) return;                                   // следующая шпилька: окно откроется, когда уйдёт фото прежней
  if (!S.sels.length) S.cat = '';
  S.cam = 0;
  save();
  say($('sendStatus'), '', '');
  pendingPhotos = null;
  if (S.sels.length) openSheet(); else closeSheet();
}

// Можно ли уйти от этой машины / этого выбора: фото в пути — нет, снято и не записано — спросить
function mayLeave() {
  if (sending) { toast('Фото ещё отправляется — подождите', true); return false; }
  return !pendingPhotos || confirm('Фото ещё не записано. Убрать его?');
}

function clearPicks() {
  if (!mayLeave()) return;
  S.sels = []; S.cat = ''; S.cam = 0; save();
  pendingPhotos = null;
  refreshMarks();
  closeSheet();
}

function openSheet(note) {
  const list = (sending ? flying : S.sels).map(n => studByNo[n]).filter(Boolean);
  if (!list.length) { closeSheet(); return; }
  const s = list.length === 1 ? list[0] : null;
  if (s) {
    const v = viewsOf(S.scheme).find(x => x.view_key === s.view_key);
    $('selHead').textContent = 'Шпилька ' + s.label;
    $('selMeta').textContent = [s.part, v && v.title, s.station ? 'участок ' + s.station : '',
      String(s.label).endsWith('?') ? 'номер уточняется в цехе' : ''].filter(Boolean).join(' · ');
  } else {
    const st = [...new Set(list.map(x => x.station).filter(Boolean))];
    $('selHead').textContent = `Шпильки (${list.length}): ` + list.map(x => x.label).join(', ');
    $('selMeta').textContent = st.length ? (st.length > 1 ? 'участки ' : 'участок ') + st.join(', ') : '';
  }
  $('photoBtn').textContent = s ? '📷 Сфотографировать шпильку' : '📷 Сфотографировать шпильки';
  const pic = s ? partPicUrl(partKey(s)) : '';
  $('selPic').hidden = !pic;
  if (pic) $('selPic').src = pic; else $('selPic').removeAttribute('src');
  renderCats();
  $('sheet').hidden = false;
  paintCnBtn();
  if (note) say($('sendStatus'), 'warn', note);
}

// Вид дефекта — кнопками до фото: без него фото не сделать; выбрал → фото → запись сразу уходит.
// Порядок — «Отсутствует», сразу за ней «Непровар», дальше остальные; подписи — из справочника сервера (C.categories).
const CAT_ORDER = ['missing', 'stick', 'broken', 'torn', 'bent', 'shifted'];
const SRC_ORDER = ['body', 'supplier', 'paint', 'other', 'assembly'];   // предполагаемый источник — как в списке реестра цеха
function catButtons() {
  const cats = (C && C.categories) || {};
  const codes = [...CAT_ORDER.filter(k => cats[k]), ...Object.keys(cats).filter(k => !CAT_ORDER.includes(k))];
  if (S.cat && !cats[S.cat]) S.cat = '';
  return codes.map(k => `<button type="button" data-cat="${esc(k)}" aria-pressed="${S.cat === k}"${sending ? ' disabled' : ''}>${esc(cats[k])}</button>`).join('');
}

function renderCats() {
  $('catBtns').innerHTML = catButtons();
  $('catBtns').classList.remove('need');
  $('catHead').textContent = S.cat ? 'Вид дефекта' : 'Вид дефекта — выберите, потом фото';
  $('photoBtn').disabled = !S.cat || sending;
  $('photoGalleryBtn').disabled = !S.cat || sending;
}

function closeSheet() { $('sheet').hidden = true; paintCnBtn(); }

// Кнопка «Шпильки поставщика» — только у выбранной машины: внизу её 3D; 3D нет (А-лист, модель не определилась) — на
// странице. Пока выбраны обычные шпильки, её нет: переход снял бы выбор.
function paintCnBtn() {
  const w = mapWin(), go = w && w.document && w.document.getElementById('cnGo');
  const can = !!S.vinKey && !S.cn && !S.sels.length, three = !!schemeByCode[S.scheme] && has3d();
  if (go) go.hidden = !(can && three);
  $('cnBtn').hidden = !can || three;
}

// ── запись: фото и отправка ────────────────────────────────────────────────

function startPhoto(inputId) {
  if (S.cn && !S.area) { $('areaBtns').classList.add('need'); return; }
  if (!S.cat) { $(S.cn ? 'cnCatBtns' : 'catBtns').classList.add('need'); return; }
  S.cam = 1;                       // если Chrome выгрузят во время съёмки — увидим после перезапуска
  save();
  const inp = $(inputId);
  inp.value = '';
  inp.click();
}

// Одно фото с камеры или несколько из галереи: все уходят в одну запись
async function onPhotoFiles(files) {
  S.cam = 0;
  save();
  if (files.length > C.photos_max) {
    say($(S.cn ? 'cnStatus' : 'sendStatus'), 'danger', `Можно не больше ${C.photos_max} фото за раз, выбрано ${files.length} — выберите ещё раз.`);
    return;
  }
  pendingPhotos = files;
  await (S.cn ? sendCn() : send());
}

// «Шпильки поставщика»: обычная запись, но у шпильки нет номера цеха — вместо шпильки оператор выбирает участок,
// дальше вид дефекта и фото, как всегда. Режим — до «Новой машины» или «обычная запись» (назад к 3D); машина остаётся та же.
function setCn(on) {
  if (!mayLeave()) return;
  Object.assign(S, { cn: on, area: '', sels: [], cat: '', cam: 0 });
  pendingPhotos = null;
  save();
  say($('cnStatus'), '', '');
  renderCar();
  loadCarRecords();
  showMap();
}

// Участок и вид дефекта — кнопками до фото; после отправки выбор снимается: следующая шпилька может быть на другом
// участке.
function renderAreas() {
  const areas = C.china_areas;
  if (!areas.some(a => a.code === S.area)) S.area = '';
  $('areaBtns').innerHTML = areas.map(a =>
    `<button type="button" data-area="${esc(a.code)}" aria-pressed="${S.area === a.code}"${sending ? ' disabled' : ''}>${esc(a.title)}</button>`).join('');
  $('cnCatBtns').innerHTML = catButtons();
  ['areaBtns', 'cnCatBtns'].forEach(id => $(id).classList.remove('need'));
  $('areaHead').textContent = S.area ? 'Участок' : 'Участок — выберите';
  $('cnCatHead').textContent = S.cat ? 'Вид дефекта' : 'Вид дефекта — выберите, потом фото';
  ['cnPhotoBtn', 'cnGalleryBtn'].forEach(id => { $(id).disabled = !S.area || !S.cat || sending; });
}

// Отказ сервера, после которого то же фото стоит отправить ещё раз: вышло время входа, сбой сервера
function canRetry(r) { return r.code === 401 || r.code >= 500; }
function whyNot(r) {
  return r.code === 401 ? 'Вход на сайт закончился. <a href="/login" target="_blank" rel="noopener">Войдите</a>, вернитесь сюда и повторите.' : esc(r.message || 'не записано');
}

async function sendCn() {
  if (sending || !pendingPhotos || !S.vinKey || !S.area || !S.cat) return;
  sending = true;
  renderAreas();
  const shots = pendingPhotos.length;
  say($('cnStatus'), 'info', 'Отправляю фото…' + (shots > 1 ? ` (фото: ${shots})` : ''));
  const fail = (html, again) => say($('cnStatus'), 'danger', html +
    (again ? ' <button class="btn btn-sm btn-primary" type="button" id="cnRetry">Отправить ещё раз</button>' : ''));
  try {
    const fd = new FormData();
    fd.append('vin', S.vin);
    fd.append('station', S.area);
    fd.append('category', S.cat);
    if (S.scheme) fd.append('scheme_code', S.scheme);
    if (S.qr) fd.append('card_qr', S.qr);
    for (const f of pendingPhotos) fd.append('photo', await QrRead.shrinkPhoto(f));   // по одному: у телефона мало памяти
    const res = await upload('/api/studs/china', fd);
    if (res.status !== 'success') { fail(whyNot(res), canRetry(res)); return; }
    pendingPhotos = null;
    saved++;
    toast((res.duplicate ? '' : '✓ ') + res.message + (res.duplicate ? '' : ' · ' + res.record.category_label) + (shots > 1 && !res.duplicate ? ` · фото: ${shots}` : ''));
    say($('cnStatus'), '', '');
    S.area = S.cat = '';
    save();
    if (!carRecords.some(r => rowId(r) === rowId(res.record))) carRecords.unshift(res.record);
    renderCarRecords();
  } catch {
    fail('Нет связи с сервером — фото не записано.', true);
  } finally {
    sending = false;
    renderAreas();
  }
}

// Машина, шпильки, вид дефекта и фото — какими были в миг съёмки: что бы ни нажали, пока фото уходит, запись не изменится.
// Нажатая тем временем следующая шпилька ждёт своего фото.
async function send() {
  if (sending || !pendingPhotos || !S.sels.length) return;
  if (!S.cat) { $('catBtns').classList.add('need'); say($('sendStatus'), 'warn', 'Выберите вид дефекта — фото уйдёт сразу'); return; }
  const { vin, scheme, qr, cat } = S, files = pendingPhotos, batch = S.sels.slice();
  flying = batch;
  sending = true;
  renderCats();
  const total = batch.length, shots = files.length, left = [], errs = [];
  const many = [shots > 1 && `фото: ${shots}`, total > 1 && `шпилек: ${total}`].filter(Boolean).join(', ');
  let pct = -1, stop = '', done = 0, was = 0, last = null;   // stop — почему прервались: остальные не ждём по очереди; was — из них уже были записаны
  const progress = part => {
    const n = Math.floor((done + part) / total * 10) * 10;
    if (n === pct) return;
    pct = n;
    say($('sendStatus'), 'info', 'Отправляю фото…' + (many ? ` (${many})` : '') + (n ? ` ${n}%` : ''));
  };
  progress(0);
  try {
    const photos = [];
    for (const f of files) photos.push(await QrRead.shrinkPhoto(f));   // по одному: у телефона мало памяти
    for (const no of batch) {                 // запись по каждой шпильке — с теми же фото и видом дефекта
      if (stop) { left.push(no); continue; }
      const fd = new FormData();
      fd.append('vin', vin);
      fd.append('scheme_code', scheme);
      fd.append('stud_no', String(no));
      fd.append('category', cat);
      if (qr) fd.append('card_qr', qr);       // сырой текст QR: сервер сверит VIN и запомнит новую модель
      photos.forEach(f => fd.append('photo', f));
      const res = await upload('/api/studs/records', fd, progress).catch(() => null);
      if (!res || res.status !== 'success') {
        left.push(no);
        if (!res) stop = 'Нет связи с сервером.';
        else if (canRetry(res)) stop = whyNot(res);
        else errs.push(esc((studByNo[no] || {}).label || no) + ': ' + whyNot(res));
        continue;
      }
      done++; saved++; last = res;
      if (res.duplicate) was++;
      if (res.record && !carRecords.some(r => rowId(r) === rowId(res.record))) carRecords.unshift(res.record);
    }
  } finally {
    sending = false;
    flying = [];
  }
  if (done) {
    const now = done - was, shot = shots > 1 ? ` · фото: ${shots}` : '';
    if (!now) toast(done === 1 ? last.message + ' · ' + last.record.category_label : `Эти шпильки (${done}) на этой машине уже записаны`);
    else toast((total === 1 ? `✓ ${last.message}` : `✓ Записано шпилек: ${now}`) + ' · ' + C.categories[cat] + shot + (was ? `, уже были записаны: ${was}` : ''));
  }
  const next = S.sels.filter(n => !batch.includes(n));
  S.sels = left.length ? left : next;
  if (left.length) {
    S.cat = cat;
    if (next.length) toast('Сначала отправьте это фото, потом выберите следующую шпильку', true);
  } else { S.cat = ''; pendingPhotos = null; }
  say($('sendStatus'), '', '');
  if (S.sels.length) openSheet(); else closeSheet();
  if (left.length) {
    say($('sendStatus'), 'danger', (done ? `Записано ${done} из ${total}. ` : 'Не записано. ') + [...errs, stop].filter(Boolean).join('<br>') +
      (stop ? ' <button class="btn btn-sm btn-primary" type="button" id="retryBtn">Отправить ещё раз</button>' : ''));
  }
  save();
  refreshMarks();
  renderCarRecords();
}

async function loadCarRecords() {
  const key = S.vinKey, was = saved;
  if (!key) return;
  try {
    const r = await fetch('/api/studs/records?limit=100&vin=' + encodeURIComponent(key)).then(readJson);
    if (r.status !== 'success' || key !== S.vinKey) return;
    if (was !== saved) return loadCarRecords();   // пока список шёл, записали ещё одну — берём заново
    carRecords = r.records;
    renderCarRecords();
    refreshMarks();
  } catch { /* оффлайн — список подтянется позже */ }
}

const canDelete = () => !!(C && C.can_delete);   // администратор и те, кому он дал доступ на «Пользователях»

function renderCarRecords() {
  const card = $('carRecordsCard'), rows = carRecords;
  card.hidden = !S.vinKey || !rows.length;
  $('carRecords').innerHTML = rows.map(r =>
    `<li><span><b>${esc(r.china ? 'Шпилька поставщика, ' + r.station_label : r.stud_label)}</b> ·${esc(fmtTime(r.created_at))} · ${esc(r.operator || '')}</span>
       ${canDelete() ? `<button class="btn btn-ghost btn-sm" type="button" data-del="${rowId(r)}">Удалить</button>` : ''}</li>`).join('');
}

// запись журнала или «Шпилька поставщика» (china) — свои адреса, номера записей у них могут совпасть
// excel — прошлые недели, загруженные из реестра цеха: без разбора
const recUrl = r => `/api/studs/${r.china ? 'china' : r.excel ? 'history' : 'records'}/${r.id}`;
const rowId = r => (r.china ? 'c' : r.excel ? 'x' : '') + r.id;
const photoUrl = (r, n) => recUrl(r) + '/photo' + (n ? '/' + n : '');   // n — 0: первое фото, 1: второе…
const photoAlt = r => r.supplier ? 'Фото шпильки поставщика' : `Фото шпильки ${r.stud_label || 'без номера'}`;

async function deleteRecord(rec, after) {
  if (!confirm(rec.excel ? 'Убрать эту запись с сайта? В файле Excel она останется.' : 'Удалить эту запись вместе с фото?')) return false;
  const r = await fetch(recUrl(rec), { method: 'DELETE' }).then(readJson).catch(() => ({ status: 'error', message: 'Нет связи с сервером' }));
  if (r.status !== 'success') { toast(r.message || 'Не удалено', true); return false; }
  const left = rows => rows.filter(x => rowId(x) !== rowId(rec));
  carRecords = left(carRecords);
  saved++;
  const n = logRows.length;
  logRows = left(logRows);
  logTotal -= n - logRows.length;
  loadDays();                                      // числа на ленте недель — уже без неё
  toast('Запись удалена');
  if (after) after();
  return true;
}
