/* Чтение QR с фото прямо в телефоне: фото никуда не отправляется.
 *
 * «Шпильки»: верхний QR контрольной карты — VIN и модель.
 * Нужен static/vendor/jsQR.js, подключённый раньше.
 *   QrRead.read(файл, шаг => …) → { vin, text, card, info };  vin — null, если QR не прочитан
 *   QrRead.shrinkPhoto(файл)    → фото до 2000 px (меньше места на сервере и быстрее по связи)
 *   QrRead.vinFromText(текст)   → VIN или null */
window.QrRead = (() => {
  'use strict';
  const VIN_AT_START = /^[A-HJ-NPR-Z0-9]{17}/; // нижний QR = VIN; верхний начинается с VIN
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

  return { read: readQr, shrinkPhoto, vinFromText };
})();
