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
 */
(function () {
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
  const VIN_AT_START = /^[A-HJ-NPR-Z0-9]{17}/; // нижний QR = VIN; верхний начинается с VIN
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

  // ── чтение QR в телефоне ───────────────────────────────────────────────────

  async function loadImage(file) {
    if (window.createImageBitmap) {
      try { return await createImageBitmap(file, { imageOrientation: 'from-image' }); } catch { /* старый браузер — через <img> */ }
    }
    return loadImg(file);
  }

  // <img> поворачивает снимок по EXIF во всех браузерах одинаково (naturalWidth — уже повёрнутый)
  const DECODE_MAX = 3000;        // decode() свёрнутой страницы может не ответить вовсе — рисуем и так
  async function loadImg(file) {
    const url = URL.createObjectURL(file);
    try {
      const img = new Image();
      const loaded = new Promise((ok, bad) => { img.onload = ok; img.onerror = () => bad(new Error('не снимок')); });
      img.src = url;
      await loaded;
      await Promise.race([img.decode().catch(() => {}), new Promise(r => setTimeout(r, DECODE_MAX))]);
      return img;
    } finally { setTimeout(() => URL.revokeObjectURL(url), 2000); }
  }
  const imgW = img => img.naturalWidth || img.width;
  const imgH = img => img.naturalHeight || img.height;

  function vinFromText(text) {
    const m = VIN_AT_START.exec(String(text || '').trim().toUpperCase());
    return m ? m[0] : null;
  }

  // Нужен ВЕРХНИЙ QR (VIN + модель, поля через «|»): нижний (только VIN) берём, лишь если
  // верхнего на снимке не нашлось. found — все прочитанные коды; → {vin, text, card} или null.
  function pickCard(found) {
    const top = found.find(t => vinFromText(t) && t.includes('|'));
    if (top) return { vin: vinFromText(top), text: top, card: true };
    const vinOnly = found.find(t => vinFromText(t));
    return vinOnly ? { vin: vinFromText(vinOnly), text: vinOnly, card: false } : null;
  }

  // Встроенный распознаватель браузера (BarcodeDetector: Chrome на Android) — надёжнее jsQR на
  // бликах, наклоне и снимке с экрана. Нет его (iPhone, компьютер) — false.
  async function detectNative(img, found) {
    if (!('BarcodeDetector' in window)) return false;
    try {
      const formats = await window.BarcodeDetector.getSupportedFormats();
      if (!formats.includes('qr_code')) return false;
      const codes = await new window.BarcodeDetector({ formats: ['qr_code'] }).detect(img);
      codes.forEach(c => { if (c.rawValue) found.push(c.rawValue); });
      return true;
    } catch { return false; }
  }

  // Уменьшение снимка: smooth — ступенями по 2 раза со сглаживанием (одним шагом 12 Мп → 1200 px
  // Safari берёт отдельные пиксели, мелкий шум и муар экрана сливаются в мусор); без smooth — одним
  // шагом, как браузер умеет (на чётком снимке так QR находится быстрее).
  function drawScaled(ctx, img, sx, sy, sw, sh, tw, th, smooth) {
    ctx.imageSmoothingEnabled = true;
    ctx.imageSmoothingQuality = smooth ? 'high' : 'low';
    let src = img;
    while (smooth && sw / tw > 2 && sh / th > 2) {
      const c = document.createElement('canvas');
      c.width = Math.max(1, Math.round(sw / 2));
      c.height = Math.max(1, Math.round(sh / 2));
      const x = c.getContext('2d');
      x.imageSmoothingEnabled = true;
      x.imageSmoothingQuality = 'high';
      x.drawImage(src, sx, sy, sw, sh, 0, 0, c.width, c.height);
      src = c; sx = 0; sy = 0; sw = c.width; sh = c.height;
    }
    ctx.drawImage(src, sx, sy, sw, sh, 0, 0, tw, th);
  }

  // Лёгкое размытие кадра (3×3, в сером): jsQR сбивается на «зерне» — шуме камеры 12 Мп и муаре
  // экрана; после размытия на 1 пиксель тот же кадр читается. Своё, без ctx.filter (его нет в старом Safari).
  function softened(d) {
    const w = d.width, h = d.height, s = d.data, n = w * h;
    const g = new Float32Array(n), t = new Float32Array(n), out = new Uint8ClampedArray(n * 4);
    for (let i = 0, p = 0; p < n; i += 4, p++) g[p] = 0.299 * s[i] + 0.587 * s[i + 1] + 0.114 * s[i + 2];
    for (let y = 0; y < h; y++) {
      const r = y * w;
      for (let x = 0; x < w; x++) t[r + x] = (g[r + (x ? x - 1 : 0)] + g[r + x] + g[r + (x < w - 1 ? x + 1 : x)]) / 3;
    }
    for (let y = 0; y < h; y++) {
      const up = (y ? y - 1 : 0) * w, r = y * w, dn = (y < h - 1 ? y + 1 : y) * w;
      for (let x = 0; x < w; x++) {
        const v = (t[up + x] + t[r + x] + t[dn + x]) / 3, i = (r + x) * 4;
        out[i] = out[i + 1] = out[i + 2] = v;
        out[i + 3] = 255;
      }
    }
    return out;
  }

  // Для подсказки, если не прочитано: что «увидел» телефон — миниатюра кадра, яркость и контраст.
  function frameStats(cv, d, info) {
    let n = 0, sum = 0, sq = 0;
    for (let i = 0; i < d.data.length; i += 64) {
      const v = 0.3 * d.data[i] + 0.59 * d.data[i + 1] + 0.11 * d.data[i + 2];
      n++; sum += v; sq += v * v;
    }
    const mean = sum / n;
    info.light = Math.round(mean);
    info.contrast = Math.round(Math.sqrt(Math.max(0, sq / n - mean * mean)));
    try {
      const t = document.createElement('canvas'), k = 240 / Math.max(cv.width, cv.height);
      t.width = Math.round(cv.width * k); t.height = Math.round(cv.height * k);
      t.getContext('2d').drawImage(cv, 0, 0, t.width, t.height);
      info.preview = t.toDataURL('image/jpeg', 0.7);
    } catch { /* без миниатюры */ }
  }

  // jsQR: кадр целиком в нескольких масштабах, затем середина и части (на снимке всей карты два QR и
  // много мелочи — по частям код находится надёжнее). Между попытками отдаём поток (прогресс).
  async function scanJsQR(img, found, info, onStep, invert) {
    const W = imgW(img), H = imgH(img);
    // [x, y, ширина, высота участка, до скольких px уменьшить, со сглаживанием]
    const plan = [[0, 0, W, H, 1200, false], [0, 0, W, H, 1200, true], [0, 0, W, H, 800, true],
      [0, 0, W, H, 2000, false], [0, 0, W, H, 1600, true]];
    for (const [f, smooth] of [[0.75, true], [0.55, false]]) {           // середина кадра — туда обычно целятся
      plan.push([(1 - f) / 2 * W, (1 - f) / 2 * H, f * W, f * H, 1400, smooth]);
    }
    const SOFTEN_FIRST = plan.length;   // кадр целиком и середина — ещё и с лёгким размытием
    for (const [f, steps] of [[0.6, [0, 0.4]], [0.4, [0, 0.3, 0.6]]]) {
      for (const fy of steps) for (const fx of steps) plan.push([fx * W, fy * H, f * W, f * H, 1400, false]);
    }
    const cv = document.createElement('canvas');
    const ctx = cv.getContext('2d', { willReadFrequently: true });
    for (let i = 0; i < plan.length; i++) {
      // дольше 15 с не ищем (кадр целиком и середина — в любом случае): быстрее снять ещё раз, ближе
      if (i >= (invert ? 2 : SOFTEN_FIRST) && performance.now() > info.until) return;
      info.tries++;
      if (onStep) onStep(info.tries);
      await new Promise(r => setTimeout(r, 0));
      const [sx, sy, sw, sh, max, smooth] = plan[i];
      const k = Math.min(1, max / Math.max(sw, sh));
      cv.width = Math.max(1, Math.round(sw * k));
      cv.height = Math.max(1, Math.round(sh * k));
      drawScaled(ctx, img, sx, sy, sw, sh, cv.width, cv.height, smooth);
      const d = ctx.getImageData(0, 0, cv.width, cv.height);
      if (i === 0 && !info.preview) frameStats(cv, d, info);
      const opts = { inversionAttempts: invert ? 'attemptBoth' : 'dontInvert' };
      let r = window.jsQR(d.data, cv.width, cv.height, opts);
      if (!(r && r.data) && i < SOFTEN_FIRST) r = window.jsQR(softened(d), cv.width, cv.height, opts);
      if (r && r.data) {
        found.push(r.data);
        const c = pickCard(found);
        if (c && c.card) return;               // верхний QR найден — дальше не ищем
      }
    }
  }

  // Чтение QR контрольной карты: встроенный распознаватель → jsQR по снимку → ещё раз jsQR по
  // снимку, загруженному через <img>, со светлым кодом на тёмном тоже (Safari на iPhone поворачивает
  // снимок по EXIF не везде одинаково). info (размер снимка, попытки, способ) — для подсказки,
  // если не прочитано. → {vin, text, card, info}
  async function readQr(file, onStep) {
    const found = [], info = { size: '', tries: 0, how: 'jsQR', until: performance.now() + 15000 };
    const done = () => { const c = pickCard(found); return c && c.card; };
    let img = await loadImage(file);
    try {
      info.size = imgW(img) + '×' + imgH(img);
      if (await detectNative(img, found)) info.how = 'BarcodeDetector + jsQR';
      if (!done()) await scanJsQR(img, found, info, onStep, false);
    } finally { if (img.close) img.close(); }
    if (!done()) {
      try {
        img = await loadImg(file);
        await scanJsQR(img, found, info, onStep, true);
      } catch { /* <img> не открыл снимок — остаётся то, что нашлось */ }
    }
    const c = pickCard(found);
    return c ? { ...c, info } : { vin: null, text: found[found.length - 1] || null, info };
  }

  // Фото шпильки: до 2000 px по длинной стороне (для разбора хватает, диск сервера бережём).
  async function shrinkPhoto(file) {
    try {
      const img = await loadImage(file);
      const k = Math.min(1, 2000 / Math.max(img.width, img.height));
      if (k === 1 && file.size < 1.5e6 && /jpe?g/i.test(file.type)) { if (img.close) img.close(); return file; }
      const cv = document.createElement('canvas');
      cv.width = Math.round(img.width * k);
      cv.height = Math.round(img.height * k);
      cv.getContext('2d').drawImage(img, 0, 0, cv.width, cv.height);
      if (img.close) img.close();
      const blob = await new Promise(res => cv.toBlob(res, 'image/jpeg', 0.85));
      return blob ? new File([blob], 'stud.jpg', { type: 'image/jpeg' }) : file;
    } catch { return file; }
  }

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
      const r = await readQr(file, i => { if (run === carRun) say(st, 'info', `Читаю QR… ${i}`); });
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
      for (const f of pendingPhotos) fd.append('photo', await shrinkPhoto(f));   // по одному: у телефона мало памяти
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
      for (const f of files) photos.push(await shrinkPhoto(f));   // по одному: у телефона мало памяти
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

  // ── журнал ─────────────────────────────────────────────────────────────────

  // Устроен как доска «Дефекты»: записи за период загружены целиком, вкладки, поиск, ▾-фильтры и сортировка
  // работают по ним сразу, без запроса к серверу. Столбцы — реестр цеха (Excel), порядок тот же.
  const LOG_LOAD = 5000;   // последних записей за запрос (RECORDS_MAX в blueprints/studs.py)
  const LOG_PAGE = 300;    // строк на экране сразу, дальше — «Показать ещё»: телефон не рисует тысячи строк
  const LOG_TABS = {
    all: () => true,
    ga: r => r.line === 'TRIM',
    bs: r => r.line === 'FL',
    cn: r => !!r.supplier,            // без номера шпильки, источник «Поставщик/Китай»; они же — в «Все», GA и BS
    none: r => !r.line,
  };
  // val — значение для галочек, сортировки и поиска; sort — свой ключ сортировки (время — до минуты, фильтр — по дню)
  const LOG_COLS = [
    { k: 'line', val: r => r.source_label || '' },
    { k: 'vin', val: r => r.vin || '' },
    { k: 'model', val: r => r.model || '' },
    { k: 'when', val: r => (r.created_at || '').slice(0, 10), sort: r => r.created_at || '' },
    { k: 'week', val: r => r.week || '' },
    { k: 'cat', val: r => r.category ? (r.category_label || r.category) : '' },
    { k: 'photo', val: r => r.has_photo ? 'есть' : 'нет' },
    { k: 'psrc', val: r => r.probable_source_label || '' },
    { k: 'station', val: r => r.station_label || '' },
    { k: 'qty', val: r => String(qtyOf(r)), num: true },
    { k: 'op', val: r => r.operator || '' },
    { k: 'stud', val: r => r.stud_label || '', num: true },
  ];
  // запись сайта — одна шпилька; в строке реестра Excel их может быть несколько
  const qtyOf = r => r.qty || 1;
  const qtySum = rows => rows.reduce((n, r) => n + qtyOf(r), 0);
  const LOG_SPAN = LOG_COLS.length + 1;                // и колонка «№»
  const logCol = k => LOG_COLS.find(c => c.k === k);
  const colName = k => document.querySelector(`table.sp-log thead tr:first-child th[data-col="${k}"]`).dataset.name;
  let LTAB = 'all';
  let LSORT = { col: null, dir: 1 };   // dir: 1 — по возрастанию, -1 — по убыванию
  let LFILT = {};                      // колонка → Set выбранных значений (нет ключа — выбраны все)
  let logTotal = 0;                    // подходит записей на сервере: больше загруженных — журнал об этом говорит
  let logShown = LOG_PAGE;

  // Аналитика стоит на месте таблицы (showAn), а верх — недели, вкладки, плитки — у них один. Числа сверху — о том, что под
  // ними: у аналитики свои записи (AN: выбран кузов — только его), а из фильтров столбцов общие те, что плитками.
  let AN = null, anOn = false;
  const SHARED = ['cat', 'psrc'];
  const inDates = r => (!$('fFrom').value || r.day >= $('fFrom').value) && (!$('fTo').value || r.day <= $('fTo').value);
  const topRows = () => anOn ? AN.rows().filter(inDates) : logRows;
  const rowsOf = tab => topRows().filter(LOG_TABS[tab]);
  const tabRows = () => rowsOf(LTAB);
  // у шпильки поставщика нет только номера — этого столбца на её вкладке нет (studs.html: .sp-log.cn), его фильтр и
  // сортировка на ней не действуют
  const CN_NO = ['stud'];
  const tabCols = () => LTAB === 'cn' ? LOG_COLS.filter(c => !CN_NO.includes(c.k)) : LOG_COLS;
  const liveCols = () => anOn ? SHARED.map(logCol) : tabCols();

  // поиск — по всему, что видно в строке и в её подсказках: дата и так («22.12.2026»), и как в базе
  function logHay(r) {
    const d = r.created_at || '';
    return tabCols().map(c => c.k === 'photo' || c.k === 'qty' ? '' : c.val(r))
      .concat(fmtTime(d), `${d.slice(8, 10)}.${d.slice(5, 7)}.${d.slice(0, 4)}`, r.scheme_title || '', r.view_title || '', r.comment || '')
      .join('\n').toLowerCase();
  }

  // записи вкладки под фильтрами и поиском; skip — столбец, чей фильтр не считать (числа на его плитках)
  function filtRows(skip) {
    const cols = liveCols(), rows = tabRows().filter(r => cols.every(c => c.k === skip || !LFILT[c.k] || LFILT[c.k].has(String(c.val(r)))));
    const q = anOn ? '' : $('fQ').value.trim().toLowerCase();
    return q ? rows.filter(r => logHay(r).includes(q)) : rows;
  }

  function viewRows() {
    let rows = filtRows();
    const c = window.ColFilter && LSORT.col && tabCols().find(x => x.k === LSORT.col);
    if (c) {
      const key = c.sort || c.val;
      rows = rows.slice().sort((a, b) => ColFilter.compare(key(a), key(b), c.num, LSORT.dir));
    }
    return rows;
  }

  function logColValues(k) {
    const c = logCol(k);
    return [...new Set(tabRows().map(r => String(c.val(r))))].sort((a, b) => ColFilter.compare(a, b, c.num, 1));
  }

  // строка ▾ под заголовками — один раз; стрелка сортировки и подсветка ▾ — при каждом выводе
  function renderLogHead() {
    const head = document.querySelector('table.sp-log thead');
    const cols = [...head.rows[0].cells].filter(th => th.dataset.col);   // первая колонка — «№», не сортируется
    if (!head.querySelector('tr.lfr')) {
      cols.forEach(th => { th.dataset.name = th.textContent.replace(/\u00ad/g, '').trim(); });   // без мягких переносов
      const tr = document.createElement('tr');
      tr.className = 'lfr';
      tr.innerHTML = '<th class="rn"></th>' + cols.map(th =>
        `<th data-col="${th.dataset.col}"><button type="button" class="lfbtn" data-col="${th.dataset.col}" ` +
        `title="Фильтр: поиск + галочки" aria-label="Фильтр колонки «${esc(th.dataset.name)}»">▾</button></th>`).join('');
      head.appendChild(tr);
      cols.forEach(th => { th.title = 'Клик — сортировка (▲ возр / ▼ убыв / ещё раз — сброс)'; });
    }
    cols.forEach(th => {
      let arr = th.querySelector('.sarr');
      const on = LSORT.col === th.dataset.col;
      if (on && !arr) { arr = document.createElement('span'); arr.className = 'sarr'; th.insertBefore(arr, th.querySelector('.cr-h')); }
      if (arr) { if (on) arr.textContent = LSORT.dir === 1 ? ' ▲' : ' ▼'; else arr.remove(); }
      th.setAttribute('aria-sort', on ? (LSORT.dir === 1 ? 'ascending' : 'descending') : 'none');
    });
    head.querySelectorAll('.lfbtn').forEach(b => b.classList.toggle('on', !!LFILT[b.dataset.col]));
  }

  function cycleLogSort(k) {
    if (LSORT.col === k) { if (LSORT.dir === 1) LSORT.dir = -1; else LSORT = { col: null, dir: 1 }; }   // ▲ → ▼ → сброс
    else LSORT = { col: k, dir: 1 };
    logViewChanged();
  }

  function openLogFilter(k, btn) {
    if (!window.ColFilter) return;
    ColFilter.open(btn, {
      values: logColValues(k), selected: LFILT[k] || null, num: !!logCol(k).num, mobile: compactMQ.matches,
      onApply: set => { if (set) LFILT[k] = set; else delete LFILT[k]; logViewChanged(); },
      onSort: dir => { LSORT = { col: k, dir }; logViewChanged(); },
    });
  }

  // фильтр и сортировка таблицы переживают переход в другой раздел (как поля над таблицей)
  function saveLogView() {
    if (!window.PageState) return;
    const filt = {};
    Object.entries(LFILT).forEach(([k, set]) => { filt[k] = [...set]; });
    PageState.save('studs-log-view', { tab: LTAB, sort: LSORT, filt });
  }
  function restoreLogView() {
    const s = window.PageState && PageState.load('studs-log-view');
    if (!s) return;
    if (LOG_TABS[s.tab]) LTAB = s.tab;
    if (s.sort && logCol(s.sort.col)) LSORT = { col: s.sort.col, dir: s.sort.dir === -1 ? -1 : 1 };
    Object.entries(s.filt || {}).forEach(([k, arr]) => { if (logCol(k) && Array.isArray(arr)) LFILT[k] = new Set(arr.map(String)); });
  }

  function logViewChanged() {
    saveLogView();
    logShown = LOG_PAGE;
    renderLog();
  }

  // «Сбросить все фильтры» — даты, поиск, ▾-фильтры и сортировка; вкладка остаётся (как в «Дефектах»)
  function clearLogView() {
    const dated = $('fFrom').value || $('fTo').value;
    $('fFrom').value = $('fTo').value = $('fQ').value = '';
    if (logSnap) logSnap();
    LFILT = {};
    LSORT = { col: null, dir: 1 };
    logViewChanged();
    if (dated) loadLog();
  }

  // дата по местному времени (toISOString — UTC: до 5 утра «сегодня» было бы вчера); периоды — как в «Дефектах»
  const isoLocal = d => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
  function setDates(from, to) {
    $('fFrom').value = from;
    $('fTo').value = to;
    if (logSnap) logSnap();
    if (anOn) { logAsk++; logOld = true; renderLog(); } else loadLog();   // у аналитики записи за всё время; таблицу спросим, когда к ней вернутся
  }
  function periodOf(p) {
    const to = new Date(), from = new Date();
    if (p === 'week') from.setDate(from.getDate() - 6);
    else if (p === 'month') from.setMonth(from.getMonth() - 1);
    return [isoLocal(from), isoLocal(to)];
  }

  // лента недель над журналом: столбики — по открытой вкладке, выбранный период — в fFrom / fTo
  let logStrip = null, logDays = {}, logToday = '';
  function stripDays() {
    const days = {};
    if (anOn) {
      AN.rows().filter(r => LOG_TABS[LTAB](r) && SHARED.every(k => !LFILT[k] || LFILT[k].has(String(logCol(k).val(r)))))
        .forEach(r => { days[r.day] = (days[r.day] || 0) + r.qty; });
    } else Object.entries(logDays).forEach(([d, n]) => { if (n[LTAB]) days[d] = n[LTAB]; });
    return days;
  }
  function renderStrip() {
    if (!logStrip) return;
    logStrip.set({ days: stripDays(), first: Object.keys(logDays).sort()[0] || '', today: logToday || isoLocal(new Date()), from: $('fFrom').value, to: $('fTo').value });
  }
  async function loadDays() {
    try {
      const r = await fetch('/api/studs/days').then(readJson);
      if (r.status !== 'success') return;
      logDays = r.days;
      logToday = r.today;
      renderStrip();
    } catch { /* журнал работает и без чисел на ленте */ }
  }

  function logQuery() {
    const p = new URLSearchParams({ status: 'all', limit: String(LOG_LOAD) });
    if ($('fFrom').value) p.set('date_from', $('fFrom').value);
    if ($('fTo').value) p.set('date_to', $('fTo').value);
    return '/api/studs/records?' + p.toString();
  }

  let logAsk = 0;   // ответ на прежний период, пришедший позже нового, не показываем
  let logOld = true;   // строки таблицы не за выбранные дни: даты сменили в аналитике или журнал ещё не спрашивали
  async function loadLog() {
    if (anOn) { logAsk++; logOld = true; return loadAn(); }
    const ask = ++logAsk;
    renderStrip();
    loadDays();
    try {
      const r = await fetch(logQuery()).then(readJson);
      if (ask !== logAsk) return;
      if (r.status !== 'success') throw new Error(r.message);
      logRows = r.records;
      logTotal = r.total;
      logOld = false;
      logShown = LOG_PAGE;
      renderLog();
    } catch {
      if (ask !== logAsk) return;
      $('logBody').innerHTML = `<tr class="empty-row"><td colspan="${LOG_SPAN}">Не удалось загрузить журнал. <button class="btn btn-ghost btn-sm" type="button" id="logRetry">↻ Повторить</button></td></tr>`;
    }
  }

  function renderLogTabs() {
    if (LTAB === 'none' && !topRows().some(LOG_TABS.none)) LTAB = 'all';   // всем задали BS / GA — вкладки больше нет
    document.querySelectorAll('#logTabs .dtab').forEach(b => {
      const n = qtySum(rowsOf(b.dataset.tab)), on = b.dataset.tab === LTAB;   // дефектов, как на неделях и плитках
      b.querySelector('.cnt').textContent = n;
      b.classList.toggle('active', on);
      b.setAttribute('aria-pressed', String(on));
      if (b.dataset.tab === 'none') b.hidden = !n;
    });
  }

  // итог под фильтрами: сколько дефектов в списке и каких видов
  function renderLogSum(rows) {
    const f = $('fFrom').value, t = $('fTo').value, day = d => d.split('-').reverse().join('.');
    const period = !f && !t ? 'за всё время' : f === t ? 'за ' + day(f) : [f && 'с ' + day(f), t && 'по ' + day(t)].filter(Boolean).join(' ');
    const n = qtySum(rows), all = qtySum(tabRows());
    $('logSum').hidden = false;
    $('logSum').innerHTML = `Дефектов ${period}: <b>${n}</b>${n < all ? ` из ${all}` : ''}${n > rows.length ? `, записей — ${rows.length}` : ''}`;
  }

  // ── вид дефекта — рисунком и цветом, источник — своим цветом (static/defect-pics.js; цвета источников — studs.html) ──
  const catKey = r => (window.DefectPics && DefectPics[r.category] ? r.category : 'unknown');
  const catPic = k => (window.DefectPics ? `<span class="sp-dk" style="--k:${DefectColors[k]}">${DefectPics[k]}</span>` : '');
  // Остальные столбцы — спокойно (просьба 2026-12-22): цветом говорят только вид и источник, здесь жирным — главное
  // (последние 4 знака VIN, № шпильки, количество больше одного), приглушённым — то, что повторяется
  const quiet = s => `<span class="q">${esc(s)}</span>`;
  const cell = s => s ? esc(s) : quiet('—');
  const vinHtml = v => v ? (v.length > 4 ? quiet(v.slice(0, -4)) : '') + `<b>${esc(v.slice(-4))}</b>` : quiet('—');
  const lineHtml = s => s ? `<span class="sp-ln">${esc(s)}</span>` : quiet('—');
  const qtyHtml = n => n > 1 ? `<b>×${n}</b>` : quiet(n);
  const whenHtml = ts => { const m = /^(\d\d\.\d\d)\.(\d{4}) ?(.*)$/.exec(fmtDay(ts)); return m ? m[1] + (+m[2] === new Date().getFullYear() ? '' : '.' + m[2]) + (m[3] ? ' ' + quiet(m[3]) : '') : cell(fmtDay(ts)); };
  const catHtml = r => `<span class="sp-cat">${catPic(catKey(r))}<span class="tx">${esc(r.category ? r.category_label : 'не указана')}</span></span>`;
  const srcKey = label => Object.keys(C.probable_sources).find(k => C.probable_sources[k] === label) || 'other';
  const srcHtml = r => `<span class="sp-src s-${srcKey(r.probable_source_label)}${r.probable_source ? '' : ' auto'}">${esc(r.probable_source_label)}</span>`;

  // Нажали плитку: из «все» — только она; дальше — добавить / убрать; сняли последнюю или выбраны все — снова все (null).
  function tileToggle(cur, v, all) {
    const s = new Set(cur ? [...cur].filter(x => all.includes(x)) : []);
    if (!s.delete(v)) s.add(v);
    return !s.size || all.every(x => s.has(x)) ? null : s;
  }

  // Плитки над таблицей: сколько дефектов каждого вида и из какого источника, нажатие — фильтр. Это тот же фильтр, что ▾
  // у столбца; числа — по вкладке, датам, поиску и остальным фильтрам.
  const TILE_ORDER = {
    cat: () => CAT_ORDER.map(k => C.categories[k]),        // без «Не указана»: такие записи — в списке и в ▾ у столбца
    psrc: () => ['body', 'assembly', 'supplier', 'paint', 'other'].map(k => C.probable_sources[k]),
  };
  const tileValues = k => {
    const have = new Set((anOn ? AN.rows(true) : tabRows()).map(r => String(logCol(k).val(r))));   // в аналитике ряд плиток от кузова не меняется
    return TILE_ORDER[k]().filter(v => have.has(v));
  };
  function renderTiles() {
    const box = $('logTiles'), act = box.contains(document.activeElement) ? document.activeElement.dataset : null;
    const group = (k, name, face) => {
      const vals = tileValues(k), on = LFILT[k], n = {};
      if (vals.length < 2) return '';
      filtRows(k).forEach(r => { const v = String(logCol(k).val(r)); n[v] = (n[v] || 0) + qtyOf(r); });
      return `<div class="sp-tg ${k}${on ? ' some' : ''}" style="--n:${vals.length}" role="group" aria-label="${name}">` + vals.map(v => {
        const f = face(v);
        return `<button type="button" class="sp-tile ${f.cls}${n[v] ? '' : ' zero'}" style="${f.style || ''}" data-k="${k}" data-v="${esc(v)}" title="${esc(f.title)}" ` +
          `aria-pressed="${!on || on.has(v)}">${f.pic || ''}<span><b>${n[v] || 0}</b><i>${esc(f.name).replace('/', '/<wbr>')}</i></span></button>`;
      }).join('') + '</div>';
    };
    const catOf = v => Object.keys(C.categories).find(k => C.categories[k] === v) || 'unknown';
    box.innerHTML = group('cat', 'Категория дефекта', v => ({ cls: 'cat', pic: catPic(catOf(v)), title: v,
      style: window.DefectColors ? `--sc:${DefectColors[catOf(v)]}` : '', name: v.replace(/ \(.*\)| шпильки$/, '') }))
      + group('psrc', 'Предполагаемый источник', v => ({ cls: 'src s-' + srcKey(v),
        pic: window.SourcePics ? `<span class="sp-dk" style="--k:var(--sc)">${SourcePics[srcKey(v)]}</span>` : '', title: 'Предполагаемый источник: ' + v, name: v }));
    box.hidden = !box.innerHTML;
    if (act) { const b = [...box.querySelectorAll('button')].find(x => x.dataset.k === act.k && x.dataset.v === act.v); if (b) b.focus(); }
  }

  function renderLogMore(n) {
    const parts = [];
    if (n > logShown) parts.push(`<button class="btn btn-ghost btn-sm" type="button" id="logNext">Показать ещё ${Math.min(LOG_PAGE, n - logShown)}</button><span>Показано ${logShown} из ${n}</span>`);
    const total = logTotal, got = logRows.length;
    if (total > got) parts.push(`<span>Загружены последние ${got} записей из ${total}, числа на вкладках — по ним. Более ранние — выберите их неделю на ленте.</span>`);
    $('logMore').hidden = !parts.length;
    $('logMore').innerHTML = parts.join('');
  }

  function renderTop() {
    renderLogTabs();
    renderStrip();
    renderTiles();
    updateFilterCount();
  }
  function renderLog() {
    renderTop();
    if (anOn) AN.set({ from: $('fFrom').value, to: $('fTo').value, tab: LTAB, cat: LFILT.cat || null, psrc: LFILT.psrc || null });
    else renderTable();
  }

  function renderTable() {
    const body = $('logBody'), rows = viewRows();
    document.querySelector('table.sp-log').classList.toggle('cn', LTAB === 'cn');
    renderLogHead();
    renderLogSum(rows);
    renderLogMore(rows.length);
    renderFilterWindow(rows.length);
    if (!rows.length) {
      const filtered = tabRows().length > 0;
      body.innerHTML = `<tr class="empty-row"><td colspan="${LOG_SPAN}">` + (filtered
        ? 'Под фильтры ничего не попало. <button class="btn btn-ghost btn-sm" type="button" id="logClearCols">✕ Сбросить все фильтры</button>'
        : 'Записей нет') + '</td></tr>';
      return;
    }
    // .lng — на компьютере, .sht — в строке телефона (studs.html); фото на телефоне — только в окне записи
    const compact = compactMQ.matches;
    // № — место строки в том порядке, что сейчас на экране: сортировка и фильтр нумеруют заново
    body.innerHTML = rows.slice(0, logShown).map((r, i) => `<tr data-id="${rowId(r)}" tabindex="0" aria-haspopup="dialog" class="s-${srcKey(r.probable_source_label)}${rowId(r) === lastLogId ? ' board-row-active' : ''}">
      <td class="rn">${i + 1}</td>
      <td data-col="line">${lineHtml(r.source_label)}</td>
      <td data-col="vin" title="${esc(r.vin)}"><span class="sp-vn">${vinHtml(r.vin)}</span></td>
      <td data-col="model" title="${esc(r.scheme_title || '')}">${cell(r.model)}</td>
      <td data-col="when" title="${esc(fmtDay(r.created_at))}"><span class="lng">${whenHtml(r.created_at)}</span><span class="sht">${esc(fmtShort(r.created_at))}</span></td>
      <td data-col="week" title="${esc(r.week)}">${esc(r.week.slice(5))}</td>
      <td data-col="cat" title="${esc(r.category_label || 'Категория не указана')}">${catHtml(r)}</td>
      <td data-col="photo"><span class="sp-ph">${r.has_photo && !compact ? `<img class="sp-thumb" loading="lazy" src="${photoUrl(r)}" alt="${esc(photoAlt(r))}">` : (r.has_photo ? '📷' : quiet('—'))}${r.photos > 1 ? `<b class="sp-phn" title="Фото: ${r.photos}">${r.photos}</b>` : ''}</span></td>
      <td data-col="psrc"${r.probable_source ? '' : ' title="Поставлен сайтом по категории дефекта — выбрать другой можно в окне записи"'}>${srcHtml(r)}</td>
      <td data-col="station" title="${esc(r.station_label || '')}">${cell(r.station_label)}</td>
      <td data-col="qty">${qtyHtml(qtyOf(r))}</td>
      <td data-col="op">${cell(r.operator)}</td>
      <td data-col="stud" title="${esc(r.view_title || '')}">${r.stud_label ? `<b>${esc(r.stud_label)}</b>` : quiet('—')}</td></tr>`).join('');
  }

  // «Фильтры · N» на телефоне: сколько условий сужают список (поиск и вкладка видны и так)
  function updateFilterCount() {
    const own = liveCols(), cols = own.filter(c => LFILT[c.k]).length, dated = $('fFrom').value || $('fTo').value ? 1 : 0;
    const n = cols + dated + (!anOn && own.some(c => c.k === LSORT.col) ? 1 : 0);
    $('fCount').textContent = n ? '· ' + n : '';
    const clear = $('fClearAll');
    clear.textContent = cols ? `✕ Сбросить все фильтры (${cols})` : '✕ Сбросить все фильтры';
    clear.disabled = !(n || !anOn && $('fQ').value.trim());
  }

  // телефон: сортировка и фильтры столбцов — в этом же окне, шапка таблицы там занята шириной колонок
  function renderFilterWindow(shown) {
    const own = tabCols();
    $('fSort').innerHTML = '<option value="">— новые сверху —</option>' + own.flatMap(c => [1, -1].map(d =>
      `<option value="${c.k}:${d}"${LSORT.col === c.k && LSORT.dir === d ? ' selected' : ''}>${esc(colName(c.k))} ${d === 1 ? '▲' : '▼'}</option>`)).join('');
    $('fColBtns').innerHTML = own.map(c => `<button type="button" class="btn btn-ghost${LFILT[c.k] ? ' on' : ''}" data-col="${c.k}">${esc(colName(c.k))}${LFILT[c.k] ? ' · ' + LFILT[c.k].size : ''} <span aria-hidden="true">▾</span></button>`).join('');
    $('fToggle').title = `В списке: ${shown}`;
  }

  function setFiltersOpen(open) {
    $('logFilters').classList.toggle('open', open);
    $('fToggle').setAttribute('aria-expanded', String(open));
  }

  function saveFile(blob, name) {
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 60000);
  }

  // «Отчёт PDF»: один день или неделя, в которую попадает дата; у недели лишние дни можно снять.
  // Числа — /api/studs/report, страницы рисует studs-report.js
  const REP = { week: false, days: [], off: new Set() };
  function openReport() {
    const today = isoLocal(new Date());
    $('repDate').max = today;
    if (!$('repDate').value) $('repDate').value = today;
    repDays();
    $('repDlg').showModal();
    history.pushState({ studsDlg: 1 }, '');
  }

  function repDays() {
    const v = $('repDate').value, d = v ? new Date(v + 'T12:00') : null;
    REP.off.clear();
    REP.days = !d ? [] : !REP.week ? [v] : Array.from({ length: 7 }, (_, i) => {
      const x = new Date(d);
      x.setDate(d.getDate() - (d.getDay() + 6) % 7 + i);
      return isoLocal(x);
    });
    paintRep();
  }

  function paintRep() {
    const today = isoLocal(new Date()), names = ['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'];
    $('repPer').querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String((b.dataset.p === 'week') === REP.week)));
    $('repDateLbl').textContent = REP.week ? 'Любой день нужной недели' : 'Дата';
    $('repDays').hidden = !REP.week || !REP.days.length;
    $('repDays').innerHTML = REP.week ? REP.days.map((d, i) =>
      `<button type="button" data-d="${d}" aria-pressed="${d <= today && !REP.off.has(d)}"${d > today ? ' disabled' : ''}>${names[i]}<br>${d.slice(8)}.${d.slice(5, 7)}</button>`).join('') : '';
    $('repMake').disabled = !REP.days.some(d => d <= today && !REP.off.has(d));
    say($('repStatus'), 'info', '');
  }

  async function makeReport() {
    const btn = $('repMake'), days = REP.days.filter(d => !REP.off.has(d));
    btn.disabled = true;
    btn.textContent = 'Готовлю отчёт…';
    try {
      const r = await fetch('/api/studs/report?days=' + days.join(',')).then(readJson);
      if (r.status !== 'success') say($('repStatus'), 'danger', esc(r.message || 'Отчёт не получился — повторите'));
      else if (!r.report.total.defects) say($('repStatus'), 'info', 'За выбранные дни записей нет.');
      else {
        const pages = await window.StudsReport.pages(r.report, { photoUrl, logo: '/static/icons/report-logo.png' });
        saveFile(await window.StudsReport.pdf(pages), r.report.file);
        say($('repStatus'), 'info', `Готово: ${esc(r.report.file)}, страниц — ${pages.length}.`);
      }
    } catch {
      say($('repStatus'), 'danger', 'Отчёт не получился — обновите страницу и повторите');
    } finally {
      btn.disabled = false;
      btn.textContent = 'Скачать PDF';
    }
  }

  // «Выгрузка в Excel»: журнал в форме реестра цеха (/api/studs/export.xlsx) — весь или за недели, отмеченные в окне. Открывается
  // на неделях, что выбраны в журнале; остальные фильтры на файл не влияют. all — «Все», отдельные недели тогда не отмечены.
  const EXP = { weeks: [], on: new Set(), all: true, busy: false };
  async function openExport() {
    if (!Object.keys(logDays).length) await loadDays();
    const today = logToday || isoLocal(new Date()), from = $('fFrom').value, to = $('fTo').value;
    EXP.weeks = WeekStrip.weeks(Object.keys(logDays).sort()[0] || today, today);
    EXP.on = new Set(!from && !to ? [] : EXP.weeks.filter(w => (!from || w.to >= from) && (!to || w.from <= to)).map(w => w.key));
    EXP.all = !EXP.on.size;
    const years = EXP.weeks[0].key.slice(0, 4) !== today.slice(0, 4), dm = d => d.slice(8) + '.' + d.slice(5, 7);
    $('expWeeks').innerHTML = EXP.weeks.map(w =>
      `<button type="button" data-w="${w.key}">${w.key.slice(5)}${years ? "'" + w.key.slice(2, 4) : ''}<br><small>${w.from.slice(5, 7) === w.to.slice(5, 7) ? w.from.slice(8) : dm(w.from)}–${dm(w.to)}</small></button>`).join('');
    say($('expStatus'), 'info', '');
    paintExport();
    $('expDlg').showModal();
    $('expWeeks').scrollTop = $('expWeeks').scrollHeight;            // свежие недели — внизу
    history.pushState({ studsDlg: 1 }, '');
  }

  // «W45, W49–W51»
  function expName() {
    const runs = [];
    EXP.weeks.forEach((w, i) => {
      if (!EXP.on.has(w.key)) return;
      if (i && EXP.on.has(EXP.weeks[i - 1].key)) runs[runs.length - 1][1] = w.key;
      else runs.push([w.key, w.key]);
    });
    return runs.map(([a, b]) => a.slice(5) + (a === b ? '' : '–' + b.slice(5))).join(', ');
  }

  const expLast = n => EXP.weeks.slice(-n).map(w => w.key);
  function paintExport() {
    const same = n => !EXP.all && EXP.on.size === expLast(n).length && expLast(n).every(k => EXP.on.has(k));
    $('expQuick').querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.n === 'all' ? EXP.all : same(+b.dataset.n))));
    $('expWeeks').querySelectorAll('button').forEach(b => b.setAttribute('aria-pressed', String(EXP.on.has(b.dataset.w))));
    $('expMake').disabled = EXP.busy || !EXP.all && !EXP.on.size;
    $('expMake').textContent = EXP.busy ? 'Готовлю файл…' : EXP.all ? 'Скачать: все недели' : EXP.on.size ? 'Скачать: ' + expName() : 'Выберите неделю';
  }
  function pickWeek(key) {
    EXP.all = false;
    if (!EXP.on.delete(key)) EXP.on.add(key);
    say($('expStatus'), 'info', '');
    paintExport();
  }
  function pickQuick(n) {
    EXP.all = n === 'all';
    EXP.on = new Set(EXP.all ? [] : expLast(+n));
    say($('expStatus'), 'info', '');
    paintExport();
  }

  async function makeExport() {
    if (EXP.busy) return;
    const weeks = EXP.all ? '' : '?weeks=' + [...EXP.on].sort().join(',');
    EXP.busy = true;
    say($('expStatus'), 'info', '');
    paintExport();
    try {
      const r = await fetch('/api/studs/export.xlsx' + weeks);
      if (!r.ok || !(r.headers.get('Content-Type') || '').includes('spreadsheetml')) {
        const e = await r.json().catch(() => ({}));                  // вход истёк — вместо файла придёт страница входа
        throw new Error(e.message || 'Файл не выгрузился — обновите страницу и повторите');
      }
      const name = (/filename="?([^";]+)/.exec(r.headers.get('Content-Disposition') || '') || [])[1] || 'Stud Defect Register.xlsx';
      saveFile(await r.blob(), name);
      say($('expStatus'), 'info', 'Готово: ' + esc(name));
    } catch (e) {
      say($('expStatus'), 'danger', esc(e instanceof TypeError ? 'Нет связи с сервером — повторите' : e.message));
    } finally {
      EXP.busy = false;
      paintExport();
    }
  }

  // «Объём производства»: кузовов за неделю по GA и BS (/api/studs/volumes) — для процента дефектности в «Аналитике» и в выгрузке
  async function openVolumes() {
    const btn = $('volOpen');
    btn.disabled = true;
    try {
      const r = await fetch('/api/studs/volumes').then(readJson);
      if (r.status !== 'success') throw new Error();
      const cell = (w, line) => `<td><input type="text" inputmode="numeric" maxlength="5" autocomplete="off" data-week="${esc(w.week)}" data-line="${line}" value="${w[line] || ''}" aria-label="${esc(C.sources[line])}, ${esc(w.week.slice(5))}"></td>`;
      $('volBody').innerHTML = r.weeks.map(w => `<tr><td>${esc(w.week.slice(5))} <small class="text-muted">${esc(w.week.slice(0, 4))}</small></td>${cell(w, 'TRIM')}${cell(w, 'FL')}</tr>`).join('');
      say($('volStatus'), 'info', '');
      $('volDlg').showModal();
      history.pushState({ studsDlg: 1 }, '');
    } catch {
      toast('Не открылось — обновите страницу и повторите', true);
    } finally { btn.disabled = false; }
  }

  async function saveVolumes() {
    const btn = $('volSave');
    if (btn.disabled) return;
    const items = [...document.querySelectorAll('#volBody input')].filter(i => i.value.trim() !== i.defaultValue)
      .map(i => ({ week: i.dataset.week, line: i.dataset.line, bodies: i.value.trim() }));
    if (!items.length) { closeReview(); return; }
    btn.disabled = true;
    try {
      const res = await fetch('/api/studs/volumes', {
        method: 'PUT', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ items }),
      }).then(readJson);
      if (res.status !== 'success') { say($('volStatus'), 'danger', esc(res.message || 'Не сохранено')); return; }
      toast('Сохранено');
      closeReview();
    } catch {
      say($('volStatus'), 'danger', 'Нет связи с сервером — не сохранено, повторите');
    } finally { btn.disabled = false; }
  }

  // «Загрузить из Excel»: прошлые недели из реестра цеха (/api/studs/history). Сначала сверка — что на сайте уже есть,
  // что похоже, чего нет, — в базу ничего не пишется; потом «Добавить». Похожие добавляются, только если отмечены.
  // Реестр — файлом или ссылкой SharePoint (её скачивает сервер, app/stud_link.py); ссылку помнит этот браузер.
  const REG_STORE = 'studs-register-url';
  let regSrc = null, regInfo = null, regBusy = false;               // regSrc — {file} или {url}
  function openRegister() {
    regSrc = regInfo = null;
    try { $('regUrl').value = localStorage.getItem(REG_STORE) || ''; } catch { /* приватный режим */ }
    $('regBody').innerHTML = '';
    $('regSave').hidden = true;
    $('regPick').textContent = 'Выбрать файл Excel';
    say($('regStatus'), 'info', '');
    $('regDlg').showModal();
    history.pushState({ studsDlg: 1 }, '');
  }

  async function postRegister(more) {
    const fd = new FormData();
    Object.entries({ ...regSrc, ...more }).forEach(([k, v]) => fd.append(k, v));
    const res = await fetch('/api/studs/history', { method: 'POST', body: fd }).then(readJson);
    if (res.status !== 'success') throw new Error(res.message || 'Файл не принят');
    return res;
  }

  const regPicked = () => [...document.querySelectorAll('#regBody input:checked')].map(i => i.value);
  function paintRegSave() {
    const n = regInfo ? regInfo.count.new + regPicked().length : 0;
    const photos = regInfo ? regInfo.photos : 0;           // фото — и к новым записям, и к загруженным раньше без него
    $('regSave').hidden = !regInfo || !(n || photos || regInfo.volumes.length);
    $('regSave').disabled = regBusy;
    $('regSave').textContent = n ? `Добавить записей: ${n}` : photos ? `Добавить фото: ${photos}` : 'Добавить объём производства';
  }

  function regLock(on) {
    regBusy = on;
    ['regPick', 'regGo', 'regUrl'].forEach(id => { $(id).disabled = on; });
    paintRegSave();
  }

  async function checkRegister(src) {
    if (regBusy || src.file === undefined && src.url === undefined) return;
    if (src.url === '') { say($('regStatus'), 'danger', 'Вставьте ссылку на реестр'); $('regUrl').focus(); return; }
    regSrc = src;
    regInfo = null;
    $('regBody').innerHTML = '';
    regLock(true);
    say($('regStatus'), 'info', src.url ? 'Скачиваю реестр и сверяю с сайтом — до минуты…' : 'Сверяю с записями сайта…');
    try {
      regInfo = await postRegister();
      say($('regStatus'), 'info', '');
      renderRegister();
      if (src.url) { try { localStorage.setItem(REG_STORE, src.url); } catch { /* приватный режим */ } }
    } catch (e) {
      say($('regStatus'), 'danger', esc(e instanceof TypeError ? 'Нет связи с сервером — повторите' : e.message));
    } finally {
      regLock(false);
      if (src.file) $('regPick').textContent = 'Выбрать другой файл';
    }
  }

  function renderRegister() {
    const { count, weeks, similar, volumes, skipped, sources, photos } = regInfo;
    const num = v => `<td class="n${v ? '' : ' z'}">${v}</td>`;
    const total = k => weeks.reduce((n, w) => n + w[k], 0);
    const have = w => w.same + w.loaded;
    const side = s => `<td><b>${esc(s.stud || 'без номера')}</b><small>${esc([s.line, s.station].filter(Boolean).join(' · ') || '—')}</small></td>`;
    const notes = [
      count.new ? `Новых записей — <b>${count.new}</b>, добавлю их.` : 'Новых записей нет.',
      count.same + count.loaded ? `Уже на сайте — <b>${count.same + count.loaded}</b>, повторять не буду.` : '',
      count.similar ? `Похожих — <b>${count.similar}</b>, сам не добавляю: проверьте ниже.` : '',
      count.later ? `Текущая неделя — ${count.later}, не беру: её ведёт сайт.` : '',
      photos ? `Фото из Excel — <b>${photos}</b>, добавлю к записям.` : '',
      volumes.length ? `Объём производства: ${volumes.map(w => esc(w.slice(5))).join(', ')} — впишу в пустые клетки.` : '',
      skipped.length ? `Пропущено: ${skipped.map(esc).join('; ')}.` : ''].filter(Boolean);
    $('regBody').innerHTML = `<div class="alert alert-info">${notes.join('<br>')}</div>
      <h4>Дефектов по неделям</h4>
      <div class="sp-reg"><table class="tbl"><thead><tr><th>Неделя</th><th class="n">В Excel</th><th class="n">На сайте</th><th class="n">Похожие</th><th class="n">Новые</th></tr></thead>
        <tbody>${weeks.map(w => `<tr><td>${esc(w.week.slice(5))} · ${esc(sources[w.line])}</td>${num(w.total)}${num(have(w))}${num(w.similar)}${num(w.new)}</tr>`).join('')}</tbody>
        <tfoot><tr><td>Всего</td>${num(total('total'))}${num(total('same') + total('loaded'))}${num(total('similar'))}${num(total('new'))}</tr></tfoot></table></div>
      ${similar.length ? `<h4>Похожие — проверьте</h4>
      <p class="note">Машина та же, но отличается номер шпильки или количество. Скорее всего, это та же запись. Отметьте, только если это ещё один дефект.</p>
      <div class="sp-reg"><table class="tbl"><thead><tr><th aria-label="Добавить"></th><th>Машина</th><th>В Excel</th><th>На сайте</th></tr></thead>
        <tbody>${similar.map(s => `<tr><td><label><input type="checkbox" value="${esc(s.ref)}" aria-label="Добавить: ${esc(s.line)} № ${esc(s.reg_no)}"></label></td><td><b>${esc(s.excel.vin || 'без VIN')}</b> · ${esc(fmtShort(s.excel.day))}<small>${esc(s.excel.category || 'без категории')}${s.qty > 1 ? ` · ${s.qty} шт.` : ''}</small></td>${side(s.excel)}${side(s.site)}</tr>`).join('')}</tbody></table></div>` : ''}`;
  }

  async function saveRegister() {
    if (regBusy || !regInfo) return;
    regLock(true);
    say($('regStatus'), 'info', 'Добавляю…');
    try {
      const res = await postRegister({ apply: '1', stamp: regInfo.stamp, add: JSON.stringify(regPicked()) });
      toast('✓ ' + res.message);
      closeReview();
      loadLog();
    } catch (e) {
      // ответ мог не дойти, когда записи уже добавлены: повтор безопасен — сверка их узнает
      say($('regStatus'), 'danger', esc(e instanceof TypeError ? 'Нет связи с сервером — нажмите «Добавить» ещё раз, повторов не будет' : e.message));
    } finally {
      regLock(false);
    }
  }

  // Диалог разбора: «назад» на Android закрывает диалог, а не уводит со страницы.
  function openReview(rec) {
    revRec = rec;
    lastLogId = rowId(rec);
    const dlg = $('revDlg');
    const model = rec.scheme_title || rec.scheme_code || rec.model || '—';
    $('revTitle').textContent = rec.china ? `Шпилька поставщика · ${model}` : `Шпилька ${rec.stud_label} · ${model}`;
    $('revPhoto').src = rec.has_photo ? photoUrl(rec) : '';
    $('revPhotos').hidden = !(rec.photos > 1);          // несколько фото — ряд маленьких под большим
    $('revPhotos').innerHTML = rec.photos > 1 ? Array.from({ length: rec.photos }, (_, n) =>
      `<button type="button" data-n="${n}" aria-pressed="${!n}" aria-label="Фото ${n + 1} из ${rec.photos}"><img src="${photoUrl(rec, n)}" alt=""></button>`).join('') : '';
    $('revPhotoBtn').hidden = !rec.has_photo;
    dlg.classList.toggle('with-photo', !!rec.has_photo);
    if (rec.excel) $('revTitle').textContent = `${rec.supplier ? 'Шпилька поставщика' : rec.stud_label ? 'Шпилька ' + rec.stud_label : 'Без номера шпильки'} · ${model}`;
    const info = [['GA / BS', rec.source_label || '— (у оператора не задано BS / GA)'], ['VIN код', rec.vin],
      ['Модель', rec.model && rec.model !== model ? `${rec.model} · ${model}` : model], ['Дата выявления', `${fmtDay(rec.created_at)} · ${rec.week.slice(5)}`],
      ['Расположение', rec.station_label || '—'],
      ['Исполнитель', rec.operator || '—'], ...(rec.china ? [] : rec.excel ? [['Количество', qtyOf(rec)], ['Категория', rec.category_label, catHtml(rec)], ['Источник', rec.probable_source_label, srcHtml(rec)], ['Откуда', `реестр Excel, № ${rec.reg_no || '—'}`]] : [['Вид', rec.view_title], ['Артикул', rec.part]])];
    $('revForm').hidden = !!rec.excel;
    if (rec.reviewed_at && !rec.excel) info.push(['Разобрал', `${rec.reviewer || '—'} · ${fmtTime(rec.reviewed_at)}`]);
    $('revInfo').innerHTML = info.map(([k, v, html]) => `<dt>${esc(k)}</dt><dd>${html || esc(v || '—')}</dd>`).join('');
    const opts = (map, cur, order) => '<option value="">— не выбрано —</option>' +
      order.filter(k => map[k]).map(k => [k, map[k]]).map(([k, v]) => `<option value="${esc(k)}"${k === cur ? ' selected' : ''}>${esc(v)}</option>`).join('');
    $('revCat').innerHTML = opts(C.categories, rec.category, CAT_ORDER);
    $('revPsrc').innerHTML = opts(C.probable_sources, rec.probable_source, SRC_ORDER);
    showAutoSource();
    $('revComment').value = rec.comment || '';
    const can = C.can_review;
    ['revCat', 'revPsrc', 'revComment'].forEach(id => { $(id).disabled = !can; });
    if (rec.china) $('revPsrc').disabled = true;       // у шпильки поставщика источник один
    $('revSave').hidden = !can || !!rec.excel;
    $('revDelete').hidden = !canDelete();
    $('revFoot').hidden = $('revSave').hidden && $('revDelete').hidden;
    say($('revStatus'), 'info', can || rec.excel ? '' : 'Категорию и источник ставят ИТО и УЗК.');
    if (!dlg.open) {
      dlg.showModal();
      history.pushState({ studsDlg: 1 }, '');
    }
  }

  // источник не выбран — первая строка списка говорит, какой поставит сайт; зависит от категории
  function showAutoSource() {
    const auto = C.auto_sources[revRec.line === 'FL' ? 'FL' : ''][$('revCat').value];
    $('revPsrc').options[0].textContent = 'По категории: ' + auto;
    $('revCatPic').innerHTML = catPic(catKey({ category: $('revCat').value }));         // рисунок вида и цвет источника — по выбранному
    $('revPsrc').className = 's-' + ($('revPsrc').value || srcKey(auto));
  }

  const closeDialogs = () => ['revDlg', 'volDlg', 'expDlg', 'regDlg', 'repDlg'].forEach(id => { if ($(id).open) $(id).close(); });

  function closeReview() {
    if (history.state && history.state.studsDlg) history.back();
    else closeDialogs();
  }

  async function saveReview() {
    const btn = $('revSave');
    if (btn.disabled || !revRec) return;
    btn.disabled = true;
    try {
      const review = { category: $('revCat').value, comment: $('revComment').value, probable_source: $('revPsrc').value };
      const res = await fetch(recUrl(revRec), {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(review),
      }).then(readJson);
      if (res.status !== 'success') { say($('revStatus'), 'danger', esc(res.message || 'Не сохранено')); return; }
      toast('Сохранено');
      closeReview();
      loadLog();
    } catch {
      say($('revStatus'), 'danger', 'Нет связи с сервером — не сохранено, повторите');
    } finally { btn.disabled = false; }
  }

  // ── картинки схем (WeldTeam) ───────────────────────────────────────────────

  function renderImgList() {
    // «Дополнительно»: загрузка из Excel — по доступу «Кнопки журнала», картинки и модели — WeldTeam
    $('logExtra').hidden = !(C.can_manage || C.can_tools);
    $('regCard').hidden = !C.can_tools;
    $('imgCard').hidden = !C.can_manage;
    if (!C.can_manage) return;
    const badge = has => (has ? '<span class="badge bs">загружена</span>' : '<span class="badge bd">нет</span>');
    const views = C.schemes.flatMap(s => s.views.map(v =>
      `<li><span><code>${esc(v.view_key)}</code> · ${esc(s.title)} — ${esc(v.title)}</span><span>${badge(v.has_image)}</span></li>`));
    const models = {};
    C.studs.forEach(s => {
      const k = partKey(s);
      const t = (schemeByCode[s.scheme_code] || {}).title || s.scheme_code;
      if (k) (models[k] = models[k] || new Set()).add(t);
    });
    const parts = (C.parts || []).map(p =>
      `<li><span><code>${esc(p.key)}</code> · вид шпильки ${esc(p.part)}, кружок ${esc(COLOUR_NAMES[p.colour] || p.colour)} — ${esc([...(models[p.key] || [])].join(', '))}</span><span>${badge(p.has_image)}</span></li>`);
    $('imgList').innerHTML = views.join('') + (parts.length ? '<li class="sp-imgs-h"><b>Вид шпилек (легенда под схемой)</b></li>' + parts.join('') : '');
  }

  async function uploadImages() {
    const files = $('imgFiles').files;
    if (!files.length) { say($('imgStatus'), 'warn', 'Выберите файлы картинок'); return; }
    const btn = $('imgUpload');
    btn.disabled = true;
    say($('imgStatus'), 'info', 'Загружаю…');
    try {
      const fd = new FormData();
      [...files].forEach(f => fd.append('images', f));
      const res = await fetch('/api/studs/views/images', { method: 'POST', body: fd }).then(readJson);
      const skipped = (res.skipped || []).map(s => `${esc(s.name)} — ${esc(s.reason)}`).join('<br>');
      say($('imgStatus'), res.status === 'success' ? 'success' : 'danger', esc(res.message || 'Ошибка') + (skipped ? '<br>' + skipped : ''));
      await loadCatalog();
      renderImgList();
      if (S.scheme) renderMap();
      $('imgFiles').value = '';
    } catch {
      say($('imgStatus'), 'danger', 'Нет связи с сервером — не загружено');
    } finally { btn.disabled = false; }
  }

  // ── модели из QR (WeldTeam): модель верхнего QR → схема ────────────────────

  function renderTokenList() {
    $('tokenCard').hidden = !C.can_manage;
    if (!C.can_manage) return;
    const rows = C.model_tokens || [];
    $('tokenList').innerHTML = rows.length ? rows.map(t => {
      const sc = schemeByCode[t.scheme_code];
      const who = t.who ? `запомнил ${esc(t.who)}` : 'задано заранее';
      const target = t.scheme_code ? esc(sc ? sc.title : t.scheme_code) : '<i>схемы шпилек нет</i>';
      return `<li><span><code>${esc(t.token)}</code> → ${target} <span class="text-muted text-sm">· ${who}, ${esc(fmtTime(t.created_at))}</span></span>
        <button class="btn btn-ghost btn-sm" type="button" data-forget="${esc(t.token)}">забыть</button></li>`;
    }).join('') : '<li class="text-muted">Пока ни одной</li>';
  }

  async function forgetToken(token) {
    if (!confirm(`Забыть модель ${token}? При следующем скане её выберут заново. Записи журнала не изменятся.`)) return;
    try {
      const res = await fetch('/api/studs/model-tokens/' + encodeURIComponent(token), { method: 'DELETE' }).then(readJson);
      say($('tokenStatus'), res.status === 'success' ? 'success' : 'danger', esc(res.message || 'Ошибка'));
      if (res.status === 'success') { await loadCatalog(); renderTokenList(); }
    } catch {
      say($('tokenStatus'), 'danger', 'Нет связи с сервером — не изменено');
    }
  }

  // ── вкладки ────────────────────────────────────────────────────────────────

  // ── аналитика на месте таблицы (stud_analytics.js) ──
  // Грузится, когда её открыли впервые: журнал и «Записать» от неё не тяжелее. 3D — ещё позже, когда выберут кузов.
  const files = {};
  function addFile(url) {                              // скрипт или стили — один раз; не пришли — при следующем нажатии снова
    files[url] = files[url] || new Promise((ok, fail) => {
      const css = /\.css\b/.test(url), e = document.createElement(css ? 'link' : 'script');
      e.onload = ok;
      e.onerror = () => { delete files[url]; e.remove(); fail(new Error('нет связи')); };
      if (css) { e.rel = 'stylesheet'; e.href = url; } else e.src = url;
      document.head.append(e);
    });
    return files[url];
  }
  async function startAn() {
    const t = $('anTpl');
    const [data] = await Promise.all([getJson('/api/studs/analytics'), addFile(t.dataset.js), addFile(t.dataset.css)]);
    if (!data.rows) throw new Error(data.message);
    $('logAn').append(t.content.cloneNode(true));
    document.querySelectorAll('#logAn [data-liquid]').forEach(Liquid.attach);
    AN = StudAnalytics(data, renderTop);
  }
  let anRun = 0, anStart = null;                       // anRun — ответ, пришедший, когда уже ушли на другую вкладку, ничего не переключает
  async function showAn(on) {
    const run = ++anRun, first = on && !AN;
    if (first) {
      $('anBtn').setAttribute('aria-busy', 'true');
      await (anStart = anStart || startAn()).catch(() => {});
      anStart = null;
      $('anBtn').removeAttribute('aria-busy');
      if (run !== anRun) return;
      if (!AN) { toast('Не удалось открыть аналитику — проверьте связь', true); return showTab('log'); }
    }
    anOn = on;
    $('logCard').classList.toggle('an', on);
    document.documentElement.classList.toggle('an-on', on);
    $('logAn').hidden = !on;
    $('logTitle').textContent = on ? 'Шпильки · аналитика дефектов' : 'Шпильки · журнал дефектов';
    $('anBtn').href = on ? '#log' : '#an';
    if (on) { AN.wake(); renderLog(); return first ? undefined : loadAn(); }
    if (logOld) $('logBody').innerHTML = `<tr class="empty-row"><td colspan="${LOG_SPAN}">Загрузка…</td></tr>`; else renderLog();
    return loadLog();
  }
  async function loadAn() {                            // свежие записи — при каждом открытии, по «Обновить» и после правки объёма производства
    const run = anRun, d = await getJson('/api/studs/analytics').catch(() => null);
    if (run !== anRun) return;
    if (!d || !d.rows) { toast('Не удалось обновить аналитику — проверьте связь', true); return; }
    AN.load(d);
    renderLog();
  }

  // 'rec' — «Записать», 'log' — журнал, 'an' — журнал с аналитикой. Адрес помнит, где мы: телефон, перезапустивший страницу
  // во время съёмки, вернётся на «Записать», а не в журнал, где человек был до того
  function showTab(tab) {
    const log = tab !== 'rec';
    if (location.hash.slice(1) !== tab && (log || location.hash)) history.replaceState(history.state, '', '#' + tab);
    $('tabRec').hidden = log;
    $('tabLog').hidden = !log;
    $('tabRecBtn').setAttribute('aria-selected', String(!log));
    $('tabLogBtn').setAttribute('aria-selected', String(log));
    document.querySelector('.sp').classList.toggle('wide', log);
    if (log) return showAn(tab === 'an');
    anRun++;
    if (AN) AN.sleep();
  }

  // ── события ────────────────────────────────────────────────────────────────

  function wire() {
    $('tabRecBtn').addEventListener('click', () => showTab('rec'));
    $('tabLogBtn').addEventListener('click', () => showTab(anOn ? 'an' : 'log'));

    $('qrBtn').addEventListener('click', () => { $('fileQrCam').value = ''; $('fileQrCam').click(); });
    $('qrGalleryBtn').addEventListener('click', () => { $('fileQrGal').value = ''; $('fileQrGal').click(); });
    ['fileQrCam', 'fileQrGal'].forEach(id => $(id).addEventListener('change', e => {
      const f = e.target.files && e.target.files[0];
      if (f) onQrFile(f);
    }));
    $('vinManualBtn').addEventListener('click', () => { $('vinForm').hidden = false; $('vinInput').focus(); });
    $('vinForm').addEventListener('submit', e => {
      e.preventDefault();
      const raw = $('vinInput').value.trim();
      if (raw) openCar({ vin: raw });
    });
    $('qrStatus').addEventListener('click', e => { if (e.target.id === 'qrRetry' && carAsk) openCar(carAsk); });
    $('mapNote').addEventListener('click', e => {
      if (e.target.id !== 'map3dOff') return;
      S.recView = 'sheet';
      mapFsWanted = false;
      save();
      renderCar();
      $('schemeCard').scrollIntoView({ behavior: 'smooth', block: 'start' });
    });
    window.addEventListener('beforeunload', e => { if (sending || pendingPhotos) e.preventDefault(); });   // снятое фото не пропадает молча

    $('schemeBtns').addEventListener('click', e => {
      const b = e.target.closest('[data-scheme]');
      if (b) pickScheme(b.dataset.scheme);
    });
    $('changeModelBtn').addEventListener('click', () => {
      $('schemePickNote').textContent = 'Выберите другую модель:';
      $('schemePick').hidden = false;
    });
    $('newCarBtn').addEventListener('click', () => {
      if (!mayLeave()) return;
      forget();
      pendingPhotos = null;
      carRecords = [];
      say($('qrStatus'), '', '');
      say($('cnStatus'), '', '');
      renderCar();
      window.scrollTo({ top: 0 });
    });
    setNumsOpen((() => { try { return localStorage.getItem(NUMS_STORE) === '1'; } catch { return false; } })(), false);
    $('mapNumsBtn').addEventListener('click', () => setNumsOpen($('mapNumsBody').hidden, true));
    $('mapStations').addEventListener('click', e => {
      const b = e.target.closest('button[data-st]'), w = mapWin();
      if (b && w && w.SM && w.SM.station) w.SM.station(b.dataset.st);   // камера к участку; список — по нему
    });
    $('mapNumGrid').addEventListener('click', e => {
      const b = e.target.closest('button[data-no]'), w = mapWin();
      if (!b) return;
      const adding = !pickedLabels().includes(b.dataset.no);
      if (adding && w && w.SM && w.SM.select) w.SM.select(b.dataset.no);   // камера — к добавленной шпильке
      onMapPick(b.dataset.no);
    });
    $('viewMode').addEventListener('click', e => {
      const b = e.target.closest('button[data-v]');
      if (!b || b.dataset.v === S.recView) return;
      S.recView = b.dataset.v;
      save();
      renderCar();
    });

    $('viewChips').addEventListener('click', e => {
      const b = e.target.closest('[data-view]');
      if (!b) return;
      S.view = b.dataset.view;
      save();
      renderViews();
      renderMap(true);
    });
    $('map').addEventListener('click', e => {
      const b = e.target.closest('.mk');
      if (b) toggleStud(+b.dataset.no);
    });
    $('zoomIn').addEventListener('click', () => applyZoom(ZOOMS[Math.min(ZOOMS.length - 1, ZOOMS.indexOf(zoom) + 1)]));
    $('zoomOut').addEventListener('click', () => applyZoom(ZOOMS[Math.max(0, ZOOMS.indexOf(zoom) - 1)]));
    $('labelsChk').addEventListener('change', () => applyZoom(zoom, false));
    // поворот телефона / изменение окна / рамка стала видимой — пересчитать размер схемы
    let wrapW = 0;
    if (window.ResizeObserver) {
      new ResizeObserver(() => {
        const bw = $('mapWrap').offsetWidth;
        if (bw === wrapW) return;
        wrapW = bw;                       // скрыта → 0: при показе пересчитаем, даже если ширина та же
        if (!bw || !S.view) return;
        const first = chooseDefaultZoom();
        applyZoom(zoom, !first);
        if (first) centerMap();
      }).observe($('mapWrap'));
    }

    $('catBtns').addEventListener('click', e => {
      const b = e.target.closest('button[data-cat]');
      if (!b || sending) return;
      S.cat = b.dataset.cat;
      save();
      renderCats();
      if (pendingPhotos) send();        // фото уже было (обрыв связи) — уходит с выбранным видом
    });
    $('photoBtn').addEventListener('click', () => startPhoto('filePhotoCam'));
    $('photoGalleryBtn').addEventListener('click', () => startPhoto('filePhotoGal'));
    ['filePhotoCam', 'filePhotoGal'].forEach(id => $(id).addEventListener('change', e => {
      const files = [...(e.target.files || [])];
      if (files.length) onPhotoFiles(files); else { S.cam = 0; save(); }
    }));
    $('selCancelBtn').addEventListener('click', clearPicks);
    $('cnBtn').addEventListener('click', () => setCn(true));
    $('cnOff').addEventListener('click', () => setCn(false));
    $('areaBtns').addEventListener('click', e => {
      const b = e.target.closest('[data-area]');
      if (!b || sending) return;
      S.area = b.dataset.area;
      save();
      renderAreas();
    });
    $('cnCatBtns').addEventListener('click', e => {
      const b = e.target.closest('[data-cat]');
      if (!b || sending) return;
      S.cat = b.dataset.cat;
      save();
      renderAreas();
    });
    $('cnPhotoBtn').addEventListener('click', () => startPhoto('filePhotoCam'));
    $('cnGalleryBtn').addEventListener('click', () => startPhoto('filePhotoGal'));
    $('cnStatus').addEventListener('click', e => { if (e.target.id === 'cnRetry') sendCn(); });
    $('sendStatus').addEventListener('click', e => { if (e.target.id === 'retryBtn') send(); });
    $('carRecords').addEventListener('click', e => {
      const b = e.target.closest('[data-del]');
      const rec = b && carRecords.find(r => rowId(r) === b.dataset.del);
      if (rec) deleteRecord(rec, () => { renderCarRecords(); refreshMarks(); });
    });

    logStrip = WeekStrip.create($('logWeeks'), { onChange: setDates, preset: periodOf });
    document.querySelectorAll('.fper').forEach(b => b.addEventListener('click', () => setDates(...periodOf(b.dataset.p))));
    ['logRefresh', 'logRefresh2'].forEach(id => $(id).addEventListener('click', loadLog));
    $('logTiles').addEventListener('click', e => {
      const b = e.target.closest('button[data-k]');
      if (!b) return;
      const k = b.dataset.k, set = tileToggle(LFILT[k], b.dataset.v, tileValues(k));
      if (set) LFILT[k] = set; else delete LFILT[k];
      logViewChanged();
    });
    $('logTabs').addEventListener('click', e => {
      const b = e.target.closest('.dtab');
      if (!b) return;
      LTAB = b.dataset.tab;
      logViewChanged();
    });
    $('fSort').addEventListener('change', () => {
      const [col, dir] = $('fSort').value.split(':');
      LSORT = col ? { col, dir: +dir } : { col: null, dir: 1 };
      logViewChanged();
    });
    $('fColBtns').addEventListener('click', e => { const b = e.target.closest('[data-col]'); if (b) openLogFilter(b.dataset.col, b); });
    $('logMore').addEventListener('click', e => { if (e.target.id === 'logNext') { logShown += LOG_PAGE; renderLog(); } });
    $('fToggle').addEventListener('click', () => setFiltersOpen(!$('logFilters').classList.contains('open')));
    $('colReset').addEventListener('click', () => { if (window.ColResize) ColResize.reset('studs-log'); toast('Ширина колонок — по умолчанию'); });
    compactMQ.addEventListener('change', () => { if (logRows.length) renderLog(); });   // фото-миниатюры — только на компьютере
    let qTimer = 0;
    $('fQ').addEventListener('input', () => { clearTimeout(qTimer); qTimer = setTimeout(logViewChanged, 200); });
    $('fClearAll').addEventListener('click', clearLogView);
    $('logExport').addEventListener('click', openExport);
    $('expClose').addEventListener('click', closeReview);
    $('expDlg').addEventListener('cancel', e => { e.preventDefault(); closeReview(); });
    $('expQuick').addEventListener('click', e => { const b = e.target.closest('button'); if (b) pickQuick(b.dataset.n); });
    $('expWeeks').addEventListener('click', e => { const b = e.target.closest('button'); if (b) pickWeek(b.dataset.w); });
    $('expMake').addEventListener('click', makeExport);
    $('repOpen').addEventListener('click', openReport);
    $('repClose').addEventListener('click', closeReview);
    $('repDlg').addEventListener('cancel', e => { e.preventDefault(); closeReview(); });
    $('repPer').addEventListener('click', e => { const b = e.target.closest('button'); if (b) { REP.week = b.dataset.p === 'week'; repDays(); } });
    $('repDate').addEventListener('change', repDays);
    $('repDays').addEventListener('click', e => {
      const b = e.target.closest('button');
      if (!b) return;
      REP.off.has(b.dataset.d) ? REP.off.delete(b.dataset.d) : REP.off.add(b.dataset.d);
      paintRep();
    });
    $('repMake').addEventListener('click', makeReport);
    // шапка таблицы: заголовок — сортировка (на телефоне заголовок тянут за ширину — не сортируем), ▾ — фильтр
    document.querySelector('table.sp-log thead').addEventListener('click', e => {
      const b = e.target.closest('.lfbtn');
      if (b) { e.stopPropagation(); openLogFilter(b.dataset.col, b); return; }
      const th = e.target.closest('tr:first-child th[data-col]');
      if (th && !e.target.closest('.cr-h') && !compactMQ.matches) cycleLogSort(th.dataset.col);
    });
    $('logBody').addEventListener('click', e => {
      if (e.target.id === 'logRetry') { loadLog(); return; }
      if (e.target.id === 'logClearCols') { clearLogView(); return; }
      // маленькое фото — сразу крупно; фото несколько — окно записи, там видны все
      if (e.target.matches('.sp-thumb:only-child')) { PhotoZoom.open(e.target.src, e.target.alt); return; }
      const tr = e.target.closest('tr[data-id]');
      if (!tr) return;
      const rec = tabRows().find(r => rowId(r) === tr.dataset.id);
      if (rec) openReview(rec);
    });
    // файла фото на сервере нет — слово вместо значка «битая картинка» (error не всплывает — ловим по пути вниз)
    $('logBody').addEventListener('error', e => { if (e.target.matches('.sp-thumb')) e.target.replaceWith('нет файла'); }, true);
    $('logBody').addEventListener('keydown', e => {          // строка — как кнопка: Enter / пробел
      if ((e.key === 'Enter' || e.key === ' ') && e.target.matches('tr[data-id]')) { e.preventDefault(); e.target.click(); }
    });
    $('revClose').addEventListener('click', closeReview);
    $('revPhotos').addEventListener('click', e => {
      const b = e.target.closest('[data-n]');
      if (!b) return;
      $('revPhoto').src = photoUrl(revRec, +b.dataset.n);
      for (const x of $('revPhotos').children) x.setAttribute('aria-pressed', x === b);
    });
    $('revPhotoBtn').addEventListener('click', () => PhotoZoom.open($('revPhoto').src, photoAlt(revRec)));
    $('revDlg').addEventListener('cancel', e => { e.preventDefault(); closeReview(); });
    window.addEventListener('popstate', closeDialogs);
    $('volOpen').addEventListener('click', openVolumes);
    $('volClose').addEventListener('click', closeReview);
    $('volDlg').addEventListener('cancel', e => { e.preventDefault(); closeReview(); });
    $('volForm').addEventListener('submit', e => { e.preventDefault(); saveVolumes(); });
    $('regOpen').addEventListener('click', openRegister);
    $('regClose').addEventListener('click', closeReview);
    $('regDlg').addEventListener('cancel', e => { if (e.target !== $('regDlg')) return; e.preventDefault(); closeReview(); });
    $('regLink').addEventListener('submit', e => { e.preventDefault(); checkRegister({ url: $('regUrl').value.trim() }); });
    $('regPick').addEventListener('click', () => { $('regFile').value = ''; $('regFile').click(); });
    $('regFile').addEventListener('change', () => checkRegister({ file: $('regFile').files[0] }));
    $('regBody').addEventListener('change', paintRegSave);
    $('regSave').addEventListener('click', saveRegister);
    $('revSave').addEventListener('click', saveReview);
    $('revCat').addEventListener('change', showAutoSource);
    $('revPsrc').addEventListener('change', showAutoSource);
    // окно записи закрыто: в журнале подсвечена строка, откуда пришли (на телефоне — среди десятков похожих)
    $('revDlg').addEventListener('close', () => {
      if ($('tabLog').hidden || !logRows.length) return;
      renderLog();
      const tr = document.querySelector(`#logBody tr[data-id="${lastLogId}"]`);
      if (tr) { tr.focus({ preventScroll: true }); tr.scrollIntoView({ block: 'nearest' }); }
    });
    $('revDelete').addEventListener('click', async () => {
      if (revRec && await deleteRecord(revRec)) { closeReview(); renderLog(); }
    });
    $('imgUpload').addEventListener('click', uploadImages);
    $('tokenList').addEventListener('click', e => {
      const b = e.target.closest('[data-forget]');
      if (b) forgetToken(b.dataset.forget);
    });
    window.addEventListener('hashchange', () => {
      if (['#log', '#an', '#rec'].includes(location.hash)) showTab(location.hash.slice(1));
    });
  }

  async function init() {
    wire();
    try {
      await loadCatalog();
    } catch {
      $('loadAlert').innerHTML = '<div class="alert alert-danger">Не удалось загрузить схемы. <button class="btn btn-ghost btn-sm" type="button" onclick="location.reload()">↻ Повторить</button></div>';
      return;
    }
    // фильтры журнала переживают переход в другой раздел сайта (static/page-state.js)
    if (window.PageState) {
      const LOG_FILTERS = ['fQ', 'fFrom', 'fTo'];
      PageState.restoreFields('studs-log', LOG_FILTERS);
      logSnap = PageState.trackFields('studs-log', LOG_FILTERS);
      restoreLogView();
    }
    // ширина колонок журнала на телефоне — своя у каждого (static/col-resize.js)
    if (window.ColResize) ColResize.attach(document.querySelector('table.sp-log'), { key: 'studs-log', enabled: compactMQ });
    ['volOpen', 'logExport', 'repOpen'].forEach(id => { $(id).hidden = !C.can_tools; });   // как и удаление — по доступу
    renderImgList();
    renderTokenList();
    initMap();

    const prev = restore();
    const CAM_LOST = 'Страница перезапустилась во время съёмки — телефону не хватило памяти. Снимите ещё раз или сфотографируйте камерой телефона и выберите фото из галереи.';
    if (prev && prev.vinKey) {
      S = prev;
      if (S.scheme && !schemeByCode[S.scheme]) S.scheme = '';
      if (!Array.isArray(S.sels)) S.sels = S.sel ? [S.sel] : [];   // сохранено прежней версией (одна шпилька)
      delete S.sel;
      S.sels = S.sels.filter(n => studByNo[n]);
      renderCar();
      loadCarRecords();
      if ((S.cn || S.sels.length) && S.cam) {
        if (S.cn) say($('cnStatus'), 'warn', CAM_LOST); else openSheet(CAM_LOST);
        S.cam = 0;
        save();
      }
    } else {
      renderCar();
    }

    // «Шпильки» всегда открываются на «Записать» (оператор пришёл записать дефект); «Журнал» — по ссылке /studs#log
    showTab({ '#log': 'log', '#an': 'an' }[location.hash] || 'rec');
  }

  // для проверок в браузере/тестах: чтение VIN из текста QR
  window.StudsQR = { vinFromText, readQr };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
  else init();
})();
