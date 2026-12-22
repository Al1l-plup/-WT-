/* Отчёт «Журнала» шпилек в PDF: страницы 16:9 в виде сменных отчётов качества завода (просьба 2026-12-22).
   Числа даёт /api/studs/report (app/stud_report.py), здесь — только рисование: страница — картинка на canvas,
   PDF — эти картинки подряд. Сторонних библиотек нет.
   window.StudsReport = { pages(data, opts), pdf(pages) }; opts: photoUrl(p) — адрес фото записи, logo — адрес картинки. */
(function () {
  'use strict';

  const W = 1920, H = 1080;
  const FONT = 'Roboto, "Segoe UI", system-ui, Arial, sans-serif';
  const INK = '#22262e', SOFT = '#666b76', RED = '#c00000', CARD = '#f3f4f6', EDGE = '#dfe1e6';
  const TONE = ['#4d5462', '#a3a9b5', '#d3d6dc'];                   // GA, BS, без участка — везде одни и те же
  const SRC = { 'Кузовной цех': '#2f6fd6', 'Цех сборки': '#4d5462', 'Поставщик/Китай': '#e07b00', 'Цех окраски': '#1f7a45', 'Другое': '#8a909b' };
  const num = n => String(n).replace('.', ',');

  // max — ширина: длинное слово обрезается «…», с fit — уменьшается (число обрезать нельзя)
  function text(c, s, x, y, { size = 21, bold = false, color = INK, align = 'left', max = 0, fit = false } = {}) {
    const font = px => { c.font = `${bold ? 700 : 400} ${px}px ${FONT}`; };
    font(size);
    if (fit) while (size > 12 && c.measureText(String(s)).width > max) font(--size);
    c.fillStyle = color;
    c.textAlign = align;
    let t = String(s ?? '');
    if (max && c.measureText(t).width > max) {
      while (t && c.measureText(t + '…').width > max) t = t.slice(0, -1);
      t = t.trimEnd() + '…';
    }
    c.fillText(t, x, y);
    return c.measureText(t).width;
  }

  function box(c, x, y, w, h, { fill = '', edge = '', r = 14 } = {}) {
    c.beginPath();
    c.roundRect(x, y, w, h, r);
    if (fill) { c.fillStyle = fill; c.fill(); }
    if (edge) { c.strokeStyle = edge; c.lineWidth = 1.5; c.stroke(); }
  }

  function rule(c, x1, x2, y, color = EDGE) {
    c.fillStyle = color;
    c.fillRect(x1, y, x2 - x1, 1.5);
  }

  function page(title, logo) {
    const el = document.createElement('canvas');
    el.width = W;
    el.height = H;
    const c = el.getContext('2d');
    c.fillStyle = '#fff';
    c.fillRect(0, 0, W, H);
    text(c, title, 53, 79, { size: 36, bold: true, color: '#000', max: 1380 });
    if (logo) c.drawImage(logo, W - 30 - logo.naturalWidth, 26);
    c.fillStyle = '#b3181d';
    c.fillRect(0, 121, W, 3);
    return { el, c };
  }

  // столбики: groups [{name, split}], series — подписи рядов; число — над каждым столбиком
  function bars(c, groups, series, { x, y, w, h, size = 18 }) {
    const top = Math.max(1, ...groups.flatMap(g => g.split));
    const step = w / groups.length, bw = Math.min(40, step * 0.72 / series.length);
    groups.forEach((g, i) => {
      const mid = x + step * (i + 0.5), left = mid - (bw * series.length + 5 * (series.length - 1)) / 2;
      g.split.forEach((v, k) => {
        const bh = Math.max(3, v / top * (h - 34)), bx = left + k * (bw + 5);
        c.fillStyle = TONE[k];
        c.beginPath();
        c.roundRect(bx, y + h - bh, bw, bh, [Math.min(4, bh / 2), Math.min(4, bh / 2), 0, 0]);
        c.fill();
        text(c, v, bx + bw / 2, y + h - bh - 12, { size, bold: true, align: 'center', color: v ? INK : SOFT });
      });
      c.font = `400 ${size}px ${FONT}`;                             // не влезла в ширину — по словам в две строки
      const words = c.measureText(g.name).width > step - 6 ? g.name.split(' ') : [g.name];
      [words[0], words.slice(1).join(' ')].forEach((t, k) => t && text(c, t, mid, y + h + 28 + k * 20, { size, color: SOFT, align: 'center', max: step - 6 }));
    });
    rule(c, x, x + w, y + h);
  }

  function legend(c, series, x, y) {
    series.forEach((s, k) => {
      box(c, x, y - 17, 22, 22, { fill: TONE[k], r: 5 });
      x += 30 + text(c, s, x + 30, y, { color: SOFT }) + 24;
    });
  }

  // таблица: cols [{t, x, max, align, bold, val(row, i), color(row, i)}]
  function table(c, cols, rows, { x, y, w, step = 46 }) {
    box(c, x, y, w, 46, { fill: CARD, r: 8 });
    cols.forEach(k => text(c, k.t, k.x, y + 30, { size: 20, bold: true, color: SOFT, align: k.align }));
    rows.forEach((r, i) => {
      const at = y + 46 + step * (i + 1);
      cols.forEach(k => text(c, k.val(r, i), k.x, at - step / 2 + 7,
        { size: 20, max: k.max, align: k.align, bold: !!k.bold, color: k.color ? k.color(r, i) : INK }));
      rule(c, x, x + w, at);
    });
  }

  function summary(d, logo) {
    const { el, c } = page(`Отчёт по качеству · Шпильки · ${d.title}`, logo), series = d.lines.map(l => l.label);
    const gap = 29, cw = (1805 - gap * (d.lines.length - 1)) / d.lines.length;
    d.lines.forEach((l, i) => {
      const x = 57 + i * (cw + gap), cells = [[l.defects, 'дефектов'], [l.cars, 'машин с дефектами'], [l.supplier, 'от поставщика']];
      if (l.rate !== null) cells.unshift([num(l.rate.toFixed(2)) + '%', `из ${l.bodies} кузовов`]);
      box(c, x, 151, cw, 187, { fill: CARD });
      const tw = text(c, l.label, x + 30, 190, { size: 23, bold: true });
      text(c, d.title + (d.full && l.rate === null && l.label !== 'Без GA / BS' ? ' · объём производства не введён' : ''), x + 46 + tw, 190, { size: 22, color: SOFT, max: cw - tw - 60 });
      const step = (cw - 40) / cells.length;
      cells.forEach(([v, t], k) => {
        text(c, v, x + 30 + k * step, 255, { size: 46, bold: true, color: k === 0 && l.rate !== null ? RED : INK, max: step - 12, fit: true });
        text(c, t, x + 30 + k * step, 304, { size: 21, color: SOFT, max: step - 12, fit: true });
      });
    });
    const tw = text(c, 'Итого:', 57, 368, { bold: true });
    text(c, `${d.total.defects} деф. · ${d.total.cars} машин с дефектами`, 65 + tw, 368, { color: SOFT });

    box(c, 57, 389, 807, 611, { edge: EDGE });
    text(c, 'Дефекты по категориям', 87, 433, { size: 27, bold: true });
    const main = [...d.categories].sort((a, b) => b.count - a.count)[0];
    text(c, `Больше всего: ${main.name} — ${main.count} из ${d.total.defects}`, 87, 470, { color: SOFT, max: 750 });
    legend(c, series, 87, 510);
    bars(c, d.categories, series, { x: 87, y: 530, w: 748, h: 410, size: 17 });

    box(c, 886, 389, 976, 611, { edge: EDGE });
    text(c, `ТОП-10 дефектов за ${d.days === 1 ? 'день' : d.full ? 'неделю' : 'выбранные дни'}`, 915, 433, { size: 27, bold: true });
    table(c, [
      { t: 'Модель', x: 916, max: 90, val: r => r.model },
      { t: 'Цех', x: 1020, max: 50, val: r => r.line || '—' },
      { t: 'Участок', x: 1090, max: 205, val: r => r.station },
      { t: 'Шпилька / дефект', x: 1310, max: 430, val: r => `${r.stud ? '№' + r.stud : r.supplier ? 'поставщика' : 'без номера'} — ${r.category}` },
      { t: 'Кол.', x: 1834, align: 'right', bold: true, val: r => r.count, color: (r, i) => i < 2 && r.count > 1 ? RED : INK },
    ], d.top, { x: 907, y: 461, w: 936 });
    return el;
  }

  function photoPage(d, list, no, of, imgs, logo) {
    const { el, c } = page(`Дефекты · Шпильки · ${d.title} · фото ${no}/${of}`, logo);
    const span = d.days === 1 ? 'день' : d.full ? 'неделю' : 'эти дни';
    list.forEach((p, i) => {
      const x = 57 + i * 455, img = imgs.get(p);
      box(c, x, 151, 433, 864, { edge: EDGE });
      if (img) {
        const k = Math.min(403 / img.naturalWidth, 590 / img.naturalHeight), w = img.naturalWidth * k, h = img.naturalHeight * k;
        const px = x + 15 + (403 - w) / 2, py = 166 + (590 - h) / 2;
        c.save();
        c.beginPath();
        c.roundRect(px, py, w, h, 10);
        c.clip();
        c.drawImage(img, px, py, w, h);
        c.restore();
      } else text(c, 'фото не открылось', x + 216, 460, { color: SOFT, align: 'center' });
      text(c, p.stud ? `Шпилька №${p.stud}` : p.supplier ? 'Шпилька поставщика' : 'Без номера шпильки', x + 22, 791, { size: 23, bold: true, max: 390 });
      text(c, p.category, x + 22, 819, { size: 22, max: 390 });
      text(c, p.station, x + 22, 848, { size: 20, color: SOFT, max: 390 });
      let at = x + 22;
      at += text(c, p.line || '—', at, 897, { size: 22, bold: true, color: SOFT }) + 16;
      at += text(c, `×${p.count} за ${span}`, at, 897, { size: 22, bold: true, color: RED }) + 16;
      text(c, p.model, at, 897, { size: 22, bold: true, color: SOFT, max: x + 415 - at });
      const [day, time] = p.at.split('T');
      text(c, p.vin, x + 22, 942, { size: 18, color: SOFT, max: 390 });
      text(c, [day.split('-').reverse().join('.') + (time ? ' ' + time.slice(0, 5) : ''), p.operator].filter(Boolean).join(' · '), x + 22, 965, { size: 18, color: '#8a8f99', max: 390 });
    });
    return el;
  }

  function split(d, logo) {
    const { el, c } = page(`Источник, модели, участки · Шпильки · ${d.title}`, logo), series = d.lines.map(l => l.label), all = d.total.defects;
    text(c, 'Доля по предполагаемому источнику', 57, 178, { size: 26, bold: true });
    let x = 57;
    c.save();
    c.beginPath();
    c.roundRect(57, 200, 1805, 49, 24);
    c.clip();
    d.sources.forEach(s => {
      const w = s.count / all * 1805, label = `${s.name} ${Math.round(s.count / all * 100)}%`;
      c.fillStyle = SRC[s.name] || '#8a909b';
      c.fillRect(x, 200, w, 49);
      c.font = `700 22px ${FONT}`;
      if (c.measureText(label).width < w - 36) text(c, label, x + 18, 232, { size: 22, bold: true, color: '#fff' });
      x += w;
      c.fillStyle = '#fff';
      if (x < 1860) c.fillRect(x - 1, 200, 2, 49);
    });
    c.restore();
    x = 57;                                                         // числа — под полосой: узкая доля подпись не вмещает
    d.sources.forEach(s => {
      box(c, x, 268, 20, 20, { fill: SRC[s.name] || '#8a909b', r: 5 });
      x += 28 + text(c, `${s.name} — ${s.count}`, x + 28, 286, { color: SOFT }) + 30;
    });

    const chart = d.by_day.length > 0, y = 318, h = 682;
    const [mx, mw, sx, sw] = chart ? [880, 430, 1332, 530] : [57, 892, 971, 891];
    if (chart) {
      const DAY = ['Вс', 'Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб'];
      box(c, 57, y, 801, h, { edge: EDGE });
      text(c, 'Дефекты по дням', 87, y + 44, { size: 27, bold: true });
      legend(c, series, 87, y + 86);
      bars(c, d.by_day.map(b => ({ name: `${DAY[new Date(b.day + 'T12:00').getDay()]} ${b.day.slice(8)}.${b.day.slice(5, 7)}`, split: b.split })), series,
        { x: 87, y: y + 110, w: 742, h: h - 170 });
    }
    const cols = (tx, tw, name) => {
      const right = tx + tw - 28, n = series.length, wide = (tw - 60) / (n + (chart ? 3.4 : 4.4));
      return [{ t: name, x: tx + 30, max: right - wide * (n + 1.3) - tx - 40, val: r => r.name },
        ...series.map((s, k) => ({ t: n > 2 && k === 2 ? '—' : s, x: right - wide * (n - k + 0.9), align: 'right', val: r => r.split[k] })),
        { t: 'Авто', x: right - wide * 0.9, align: 'right', val: r => r.cars },
        { t: 'Деф.', x: right, align: 'right', bold: true, val: r => r.count }];
    };
    [[mx, mw, 'По моделям', 'Модель', d.models], [sx, sw, 'По участкам', 'Участок', d.stations]].forEach(([tx, tw, title, name, rows]) => {
      box(c, tx, y, tw, h, { edge: EDGE });
      text(c, title, tx + 30, y + 44, { size: 27, bold: true });
      table(c, cols(tx, tw, name), rows.slice(0, 11), { x: tx + 20, y: y + 72, w: tw - 40 });
      if (rows.length > 11) text(c, `и ещё ${rows.length - 11}`, tx + 30, y + h - 24, { size: 20, color: SOFT });
    });
    return el;
  }

  const load = url => new Promise(done => {
    const i = new Image();
    i.onload = () => done(i);
    i.onerror = () => done(null);
    i.src = url;
  });

  async function pages(d, { photoUrl, logo }) {
    const mark = await load(logo), imgs = new Map();
    await Promise.all(d.photos.map(async p => imgs.set(p, await load(photoUrl(p)))));
    const out = [summary(d, mark)], of = Math.ceil(d.photos.length / 4);
    for (let i = 0; i < of; i++) out.push(photoPage(d, d.photos.slice(i * 4, i * 4 + 4), i + 1, of, imgs, mark));
    out.push(split(d, mark));
    return out;
  }

  // PDF: на страницу — картинка JPEG во весь лист 960×540 pt
  async function pdf(list) {
    const enc = new TextEncoder(), parts = [], at = [];
    let size = 0;
    const put = b => { const u = typeof b === 'string' ? enc.encode(b) : b; parts.push(u); size += u.length; };
    const obj = (n, head, data) => {
      at[n] = size;
      put(`${n} 0 obj\n${head}\n`);
      if (data) { put('stream\n'); put(data); put('\nendstream\n'); }
      put('endobj\n');
    };
    put('%PDF-1.4\n');
    obj(1, '<< /Type /Catalog /Pages 2 0 R >>');
    obj(2, `<< /Type /Pages /Count ${list.length} /Kids [${list.map((_, i) => `${3 + i * 3} 0 R`).join(' ')}] >>`);
    for (let i = 0; i < list.length; i++) {
      const n = 3 + i * 3, blob = await new Promise(done => list[i].toBlob(done, 'image/jpeg', 0.92));
      const jpg = new Uint8Array(await blob.arrayBuffer()), draw = enc.encode('q 960 0 0 540 0 0 cm /Im Do Q');
      obj(n, `<< /Type /Page /Parent 2 0 R /MediaBox [0 0 960 540] /Resources << /XObject << /Im ${n + 1} 0 R >> >> /Contents ${n + 2} 0 R >>`);
      obj(n + 1, `<< /Type /XObject /Subtype /Image /Width ${W} /Height ${H} /ColorSpace /DeviceRGB /BitsPerComponent 8 /Filter /DCTDecode /Length ${jpg.length} >>`, jpg);
      obj(n + 2, `<< /Length ${draw.length} >>`, draw);
    }
    const start = size;
    put(`xref\n0 ${at.length}\n0000000000 65535 f \n${at.slice(1).map(o => String(o).padStart(10, '0') + ' 00000 n \n').join('')}`);
    put(`trailer\n<< /Size ${at.length} /Root 1 0 R >>\nstartxref\n${start}\n%%EOF\n`);
    return new Blob(parts, { type: 'application/pdf' });
  }

  window.StudsReport = { pages, pdf };
})();
