/* «Аналитика» → «Шпильки» под новой 3D по CAD.
 *
 * Сверху — как у прежней карты (перенос её кода из app/static/stud-map/app.*.js, коммит b86fb92): «Карта
 * дефектов шпилек», «Неделя», «Категория дефекта», итоги модели с «Ещё 2». Внизу — тоже как было:
 * «Дефектные шпильки на кузове» и карточка «Шпилька». Между ними — новая аналитика:
 *   • «По неделям» — все бренды, 5 недель столбиками, % — изменение числа шпилек к прошлой неделе;
 *   • «Бренды и станции» — 3 недели в ячейках-«тепловой карте», куда идёт и главный вид дефекта;
 *   • «Виды дефектов по неделям» — линии по видам за 5 недель; «Виды дефектов и откуда» — 3 недели по видам
 *     и по источнику (участок оператора FL / TRIM), «Всего» с % к прошлой неделе;
 *   • «Дополнительно» (свёрнуто по умолчанию): «Повторы по точкам» — шпильки (номера), попавшие в журнал
 *     дважды и больше за 2 недели, и «<бренд> · по станциям и точкам» — то же для модели на 3D.
 * Окна недель кончаются выбранной неделей (или текущей, «*» — неделя ещё идёт); категории фильтруют всё.
 *
 * Данные — записи журнала «Шпильки» в странице (#smData, app/blueprints/stud_map.py: panel_data): model,
 * week, date, category, studs, stud_no, location, body_no, part, mass; бренды, подписи моделей, недели подряд.
 * Модель выбирают кнопками на 3D (фрейм /studs/3d?ctx=analytics); неделя и категории перекрашивают шпильки в
 * 3D (window.SM.setDefects); шпилька, нажатая на 3D, в списке или в повторах, — в карточке.
 */
(function () {
  'use strict';
  const Ui = [
    { key: 'Непровар (SW)', short: 'Непровар', color: '#D3922A' },
    { key: 'Отсутствует', short: 'Отсутствует', color: '#CF4339' },
    { key: 'Сломана по резьбе', short: 'Сломана по резьбе', color: '#7652C4' },
    { key: 'Погнута', short: 'Погнута', color: '#0E9C82' },
    { key: 'Сорвана (сварка ок)', short: 'Сорвана', color: '#3570BF' },
    { key: 'Смещение', short: 'Смещение', color: '#C2458A' },
    { key: 'Не указано', short: 'Не указано', color: '#8A8F97' },
  ];
  const ai = Object.fromEntries(Ui.map(r => [r.key, r]));
  const oc = k => ai[k] || ai['Не указано'];
  const se = id => document.getElementById(id);
  const de = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const Ro = d => d.slice(8, 10) + '.' + d.slice(5, 7);
  const bt = r => String(r).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  const Dh = r => r.body_no || '?' + r.date;
  const sum = rows => rows.reduce((a, r) => a + r.studs, 0);

  const D = JSON.parse(se('smData').textContent);
  const n = { rows: D.rows, stationStuds: D.stationStuds || {}, models: D.models, studs: D.studs || {} };
  const s = [...new Set(n.rows.map(p => p.week))].sort();
  const ALLW = (D.weeks && D.weeks.length ? D.weeks : s).slice(), NOW = D.today_week || '';
  const wy = new Set(ALLW.concat(s).map(k => k.slice(0, 4))).size;
  const wf = k => { const q = /^(\d{4})-(W\d+)$/.exec(k || ''); return q ? q[2] + (wy > 1 ? "'" + q[1].slice(2) : '') : (k || ''); };
  const wl = k => wf(k) + (k === NOW ? '*' : '');           // «W49*» — неделя ещё идёт
  const l = { model: D.start, week: 'all', cats: new Set(Ui.map(p => p.key)), selected: null, pendingSel: null };
  const g = p => l.week === 'all' || p.week === l.week;
  const _ = () => n.rows.filter(p => p.model === l.model);
  const F = () => n.rows.filter(r => l.cats.has(r.category));   // все модели, выбранные категории
  const modelOf = id => n.models.find(m => m.id === id) || { id, brand: '' };
  const BRANDS = D.brands || [];
  const brandOf = m => BRANDS.find(b => b.models.includes(m)) || { key: '', label: m, models: [m] };
  const LBL = m => (D.labels || {})[m] || m;
  const SHORT = m => (D.short || {})[m] || m;
  const plural = (k, one, few, many) => { const a = Math.abs(k) % 100, b = a % 10; return a > 10 && a < 20 ? many : b === 1 ? one : b >= 2 && b <= 4 ? few : many; };
  const pct = (v, d = 1) => (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(d).replace('.', ',') + ' %';
  // окно недель: последние k недель до выбранной (или до текущей)
  const weeksBack = k => {
    const end = l.week === 'all' ? ALLW[ALLW.length - 1] : l.week;
    let i = ALLW.indexOf(end);
    if (i < 0) { ALLW.push(end); ALLW.sort(); i = ALLW.indexOf(end); }
    return ALLW.slice(Math.max(0, i - k + 1), i + 1);
  };
  const STN = { 'FRONT FLOOR': 'передний пол', 'REAR FLOOR': 'задний пол', 'ENGINE COMP': 'моторный отсек',
    'WHEEL HOUSE': 'колёсные арки', 'FR WHEEL HOUSE': 'передние арки', 'BODY SIDE': 'боковина',
    'UNDERBODY': 'днище', 'Не указано': 'станция не указана' };
  const stn = k => STN[k] || String(k || '').toLowerCase();
  const Stn = k => { const t = stn(k); return t.charAt(0).toUpperCase() + t.slice(1); };

  // дефектные шпильки модели с номером на 3D в выбранном фильтре: номер → записи
  function Ne() {
    const S = new Map();
    for (const M of _()) {
      if (M.stud_no == null || !g(M) || !l.cats.has(M.category)) continue;
      if (!S.has(M.stud_no)) S.set(M.stud_no, []);
      S.get(M.stud_no).push(M);
    }
    return S;
  }

  // ── 3D сверху ──
  const frame = se('smFrame');
  const FPSQ = /[?&]fps=1\b/.test(location.search) ? '&fps=1' : '';
  const win = () => { try { return frame.contentWindow; } catch { return null; } };
  const frameSrc = m => '/studs/3d?ctx=analytics&weeks=0' + FPSQ + '#' + m;
  frame.src = '/studs/3d?ctx=analytics&weeks=0' + FPSQ + '#' + l.model;
  function push() {
    const w = win();
    if (!w || !w.SM || !w.SM.ready || !w.SM.setDefects) return;
    const out = { source: 'Журнал «Шпильки»', rows: 0, weeks: [], unnumbered: {}, studs: {} };
    for (const r of _()) {
      if (!g(r) || !l.cats.has(r.category)) continue;
      out.rows++;
      if (r.stud_no == null) { out.unnumbered[r.location] = (out.unnumbered[r.location] || 0) + r.studs; continue; }
      const t = out.studs[r.stud_no] || (out.studs[r.stud_no] = { total: 0, cats: {}, weeks: {}, zones: {}, last: '' });
      t.total += r.studs; t.cats[oc(r.category).short] = (t.cats[oc(r.category).short] || 0) + r.studs;
      t.weeks[r.week] = (t.weeks[r.week] || 0) + r.studs; t.zones[r.location] = (t.zones[r.location] || 0) + r.studs;
      if (r.date > t.last) t.last = r.date;
    }
    out.weeks = [...new Set(_().filter(g).map(r => r.week))].sort();
    w.SM.setDefects(out);
  }
  frame.addEventListener('load', () => {
    const w = win();
    if (!w) return;
    w.__smPickStud = x => { l.selected = x ? x.no : null; zs(); Fs(); };
    if (w.SM && w.SM.onChange) w.SM.onChange(() => {
      const m = w.SM.info().model;                         // модель выбрали кнопкой на 3D
      if (m && m !== l.model) { l.model = m; l.selected = null; qi(); }
      push();
      if (l.pendingSel && l.pendingSel.model === l.model) { const no = l.pendingSel.no; l.pendingSel = null; Mr(no); }
    });
  });
  function Mr(no) {                                        // шпилька из списка: карточка + камера к ней
    l.selected = no;
    zs(); Fs();
    const w = win();
    if (w && w.SM && w.SM.select) w.SM.select(no);
  }
  function pick(model, no) {                               // шпилька из «повторов»: другая модель — сначала 3D
    if (model === l.model) { Mr(no); return; }
    if (!n.models.some(m => m.id === model)) return;       // модели без 3D (P01) на карте нет
    l.pendingSel = { model, no };
    frame.src = frameSrc(model);
    frame.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  // ── Неделя ──
  function qh() {
    const p = se('weeks');
    p.replaceChildren();
    const x = _().filter(k => l.cats.has(k.category));
    [['all', 'Все']].concat(s.map(S => [S, wf(S)])).forEach(([S, M]) => {
      const N = x.filter(k => S === 'all' || k.week === S).reduce((k, B) => k + B.studs, 0);
      const b = de('button', 'chip');
      b.type = 'button';
      b.setAttribute('aria-pressed', String(l.week === S));
      b.append(de('span', '', M), de('span', 'n', bt(N)));
      b.onclick = () => { l.week = S; qi(); };
      p.appendChild(b);
    });
  }

  // ── Категория дефекта ──
  function Zh() {
    const p = se('cats');
    p.replaceChildren();
    const x = _().filter(g);
    const present = Ui.filter(K => n.rows.some(k => k.category === K.key));
    const all = present.every(K => l.cats.has(K.key));
    p.classList.toggle('all', all);
    const a = de('button', 'chip');
    a.type = 'button'; a.dataset.all = '1';
    a.setAttribute('aria-pressed', String(all));
    a.append(de('span', '', 'Все'), de('span', 'n', bt(x.reduce((k, B) => k + B.studs, 0))));
    a.onclick = () => { l.cats = new Set(Ui.map(S => S.key)); qi(); };
    p.appendChild(a);
    present.forEach(S => {
      const M = x.filter(k => k.category === S.key).reduce((k, B) => k + B.studs, 0);
      const b = de('button', 'chip cat');
      b.type = 'button';
      b.setAttribute('aria-pressed', String(l.cats.has(S.key)));
      const dot = de('span', 'dot'); dot.style.background = S.color;
      b.append(dot, de('span', '', S.short), de('span', 'n', bt(M)));
      b.onclick = () => {
        if (all) l.cats = new Set([S.key]);
        else { if (l.cats.has(S.key)) l.cats.delete(S.key); else l.cats.add(S.key); if (!l.cats.size) l.cats = new Set(Ui.map(K => K.key)); }
        qi();
      };
      p.appendChild(b);
    });
  }

  // ── итоги модели ──
  function Ll() {
    const p = modelOf(l.model);
    const x = _().filter(g).filter(r => l.cats.has(r.category));
    const S = sum(x), M = sum(x.filter(r => r.stud_no != null));
    const present = Ui.filter(K => n.rows.some(r => r.category === K.key));
    se('sumTitle').textContent = (p.brand ? p.brand + ' ' : '') + p.id + ' · ' + (l.week === 'all' ? 'все недели' : wf(l.week)) +
      (present.every(K => l.cats.has(K.key)) ? '' : ' · ' + present.filter(K => l.cats.has(K.key)).map(K => K.short).join(', '));
    const weeks = l.week === 'all' ? s : [l.week];
    const bodies = weeks.reduce((a, w) => a + new Set(x.filter(r => r.week === w).map(Dh)).size, 0);
    se('kProd').textContent = '—';
    se('kProdLbl').textContent = l.week === 'all' ? 'выпуск не указан' : 'выпуск за ' + wf(l.week) + ' не указан';
    se('kProd').parentElement.title = 'Выпуск кузовов брался из Excel-реестра цеха — его сайт больше не читает';
    se('kBodies').textContent = bt(bodies);
    se('kBodiesLbl').textContent = 'кузовов с дефектом';
    se('kTotal').textContent = bt(S);
    se('kTotalLbl').textContent = 'дефектных шпилек';
    se('kMap').textContent = bt(M);
    se('kMap').parentElement.title = 'Из ' + bt(S) + ' дефектных шпилек у ' + bt(M) + ' номер есть на 3D — они окрашены на кузове. Остальные ' + bt(S - M) + ' — номера на 3D нет';
    se('kMapLbl').textContent = 'с № шпильки — точкой на схеме' + (S ? ' · из ' + bt(S) : '');
  }

  // ── общее для новых блоков ──
  // тенденция «прошлая → эта неделя»: на уровне — разница не больше 1 шпильки или 15 %
  function trend(prev, cur, curW, before) {
    if (!cur && !prev) return before ? ['0 две недели', 'tz'] : ['—', 'tz'];
    if (!cur) return ['0 в ' + wf(curW), 'tz'];
    if (!prev) return ['↑ растёт', 'tu'];
    const d = cur - prev;
    if (Math.abs(d) <= Math.max(1, 0.15 * prev)) return ['→ на уровне', 'tl'];
    return d > 0 ? ['↑ растёт', 'tu'] : ['↓ снижается', 'td'];
  }
  // ячейка «тепловой карты»: чем больше от самого большого числа в таблице, тем краснее
  function heat(v, max) {
    const td = de('td', 'hv');
    if (!v) { td.appendChild(de('span', 'hz', '—')); return td; }
    const r = v / Math.max(1, max);
    td.appendChild(de('span', 'hb h' + (r >= 0.75 ? 4 : r >= 0.35 ? 3 : r >= 0.15 ? 2 : 1), bt(v)));
    return td;
  }
  const mainCat = rows => {
    const c = {};
    rows.forEach(r => { c[r.category] = (c[r.category] || 0) + r.studs; });
    const k = Object.keys(c).sort((a, b) => c[b] - c[a] || Ui.indexOf(oc(a)) - Ui.indexOf(oc(b)))[0];
    return k ? oc(k).short : '—';
  };
  const swatch = (color, cls) => { const i = de('i', 'sw' + (cls ? ' ' + cls : '')); if (color) i.style.background = color; return i; };

  // ── «По неделям»: все бренды, 5 недель ──
  function brandWeeks() {
    const W = weeksBack(5), rows = F();
    const leg = se('wkLegend');
    leg.replaceChildren(...BRANDS.map((b, i) => { const s1 = de('span', 'lg'); s1.append(swatch('', 'b' + i), document.createTextNode(b.label)); return s1; }));
    const data = W.map(w => {
      const r = rows.filter(x => x.week === w);
      const per = BRANDS.map(b => sum(r.filter(x => b.models.includes(x.model))));
      return { w, per, tot: per.reduce((a, v) => a + v, 0) };
    });
    const max = Math.max(1, ...data.map(d => d.tot));
    const box = se('wkChart');
    box.replaceChildren();
    box.style.setProperty('--cols', W.length);
    data.forEach((d, i) => {
      const col = de('div', 'wcol'), bar = de('div', 'wbar');
      bar.appendChild(de('b', 'wtot' + (d.w === NOW ? ' now' : ''), bt(d.tot)));
      const st = de('div', 'wst');
      st.style.height = (100 * d.tot / max) * 0.82 + '%';
      d.per.forEach((v, bi) => { if (!v) return; const seg = de('i', 'ws b' + bi); seg.style.flexGrow = v; seg.title = BRANDS[bi].label + ': ' + v; st.appendChild(seg); });
      bar.appendChild(st);
      const prev = i ? data[i - 1].tot : null;
      const p = de('span', 'wpct', '—');
      if (prev) { const v = 100 * (d.tot - prev) / prev; p.textContent = pct(v, 2); p.classList.add(v > 0 ? 'up' : v < 0 ? 'dn' : 'eq'); }
      col.append(bar, de('span', 'wlab' + (i >= W.length - 2 ? ' on' : ''), wl(d.w)), p);
      col.title = wl(d.w) + ' · всего ' + d.tot + (d.per.some(Boolean) ? ': ' + BRANDS.map((b, bi) => b.label + ' ' + d.per[bi]).join(', ') : '');
      box.appendChild(col);
    });
    se('wkNote').textContent = '% — изменение числа шпилек к прошлой неделе' + (W.includes(NOW) ? ' · * — неделя ещё идёт' : '');
  }

  // ── «Бренды и станции»: 3 недели ──
  function brandStations() {
    const W = weeksBack(3), rows = F().filter(r => W.includes(r.week));
    const map = new Map();
    rows.forEach(r => {
      const k = r.model + '|' + r.location;
      if (!map.has(k)) map.set(k, { model: r.model, loc: r.location, rows: [] });
      map.get(k).rows.push(r);
    });
    const bi = m => { const i = BRANDS.findIndex(b => b.models.includes(m)); return i < 0 ? 99 : i; };
    const list = [...map.values()].map(c => ({ ...c, v: W.map(w => sum(c.rows.filter(r => r.week === w))), tot: sum(c.rows) }))
      .sort((a, b) => bi(a.model) - bi(b.model) || b.tot - a.tot);
    const max = Math.max(1, ...list.flatMap(c => c.v));
    const t = se('bstTable');
    t.replaceChildren();
    se('bstUnit').textContent = '· ' + wf(W[0]) + (W.length > 1 ? '–' + wl(W[W.length - 1]) : '') + ' · шпилек';
    if (!list.length) { se('bstEmpty').hidden = false; se('bstEmpty').textContent = 'За ' + W.map(wl).join(', ') + ' в выбранном фильтре дефектов нет.'; return; }
    se('bstEmpty').hidden = true;
    const hr = de('tr');
    hr.appendChild(de('th', 'tl0', 'Бренд · станция'));
    W.forEach(w => hr.appendChild(de('th', 'tw', wl(w))));
    hr.appendChild(de('th', 'tt', W.length > 1 ? wf(W[W.length - 2]) + ' → ' + wf(W[W.length - 1]) : ''));
    hr.appendChild(de('th', 'tm', 'Главный вид'));
    const th = de('thead'); th.appendChild(hr);
    const tb = de('tbody');
    list.forEach(c => {
      const tr = de('tr'), lab = de('td', 'tl0', LBL(c.model) + ' · ' + stn(c.loc)), mc = mainCat(c.rows);
      lab.appendChild(de('small', 'tm2', mc));               // на телефоне главный вид — под подписью
      tr.appendChild(lab);
      c.v.forEach(v => tr.appendChild(heat(v, max)));
      const L = c.v.length, [tx, cls] = trend(L > 1 ? c.v[L - 2] : 0, c.v[L - 1], W[L - 1], L > 2 ? c.v[L - 3] : 0);
      tr.appendChild(de('td', 'tt ' + cls, tx));
      tr.appendChild(de('td', 'tm', mc));
      tb.appendChild(tr);
    });
    t.append(th, tb);
  }

  // ── «Виды дефектов по неделям»: линии по видам, 5 недель ──
  const SVGNS = 'http://www.w3.org/2000/svg';
  const sv = (tag, attrs, parent) => { const e = document.createElementNS(SVGNS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; };
  const niceStep = max => { const raw = max / 5, p = 10 ** Math.floor(Math.log10(raw || 1)); for (const k of [1, 2, 2.5, 5, 10]) if (k * p >= raw) return Math.max(1, k * p); return 10 * p; };
  // плавная кривая через точки, не уходит ниже нуля и не «перелетает» значения (монотонная, как у прежней карты)
  const smooth = pts => {
    const N = pts.length, f = v => v.toFixed(1);
    if (N < 3) return pts.map((p, i) => (i ? 'L' : 'M') + f(p[0]) + ',' + f(p[1])).join('');
    const m = [], t = [];
    for (let i = 0; i < N - 1; i++) m.push((pts[i + 1][1] - pts[i][1]) / (pts[i + 1][0] - pts[i][0]));
    t[0] = m[0]; t[N - 1] = m[N - 2];
    for (let i = 1; i < N - 1; i++) t[i] = m[i - 1] * m[i] <= 0 ? 0 : (m[i - 1] + m[i]) / 2;
    for (let i = 0; i < N - 1; i++) {
      if (m[i] === 0) { t[i] = 0; t[i + 1] = 0; continue; }
      const a = t[i] / m[i], b = t[i + 1] / m[i], h = a * a + b * b;
      if (h > 9) { const c = 3 / Math.sqrt(h); t[i] = c * a * m[i]; t[i + 1] = c * b * m[i]; }
    }
    let d = 'M' + f(pts[0][0]) + ',' + f(pts[0][1]);
    for (let i = 0; i < N - 1; i++) {
      const dx = (pts[i + 1][0] - pts[i][0]) / 3;
      d += 'C' + f(pts[i][0] + dx) + ',' + f(pts[i][1] + t[i] * dx) + ' ' + f(pts[i + 1][0] - dx) + ',' + f(pts[i + 1][1] - t[i + 1] * dx) + ' ' + f(pts[i + 1][0]) + ',' + f(pts[i + 1][1]);
    }
    return d;
  };
  const lineSwatch = (color, dash) => {
    const s1 = sv('svg', { viewBox: '0 0 26 12', width: 26, height: 12, 'aria-hidden': 'true' });
    const ln = sv('line', { x1: 1, y1: 6, x2: 25, y2: 6, stroke: color, 'stroke-width': 3, 'stroke-linecap': 'round' }, s1);
    if (dash) ln.setAttribute('stroke-dasharray', '5 4');
    sv('circle', { cx: 13, cy: 6, r: 4, fill: color }, s1);
    return s1;
  };
  function typeWeeks() {
    const W = weeksBack(5), rows = F().filter(r => W.includes(r.week));
    const box = se('typChart'), leg = se('typLegend');
    box.replaceChildren(); leg.replaceChildren();
    const series = Ui.filter(K => rows.some(r => r.category === K.key))
      .map(K => ({ K, v: W.map(w => sum(rows.filter(r => r.week === w && r.category === K.key))) }));
    if (!series.length) { box.appendChild(de('p', 'empty', 'За ' + W.map(wl).join(', ') + ' в выбранном фильтре дефектов нет.')); return; }
    const Wd = Math.max(280, Math.round(box.clientWidth || 520)), H = 300, L = 40, R = 14, T = 16, B = 34;
    const iw = Wd - L - R, ih = H - T - B;
    const max = Math.max(4, ...series.flatMap(s => s.v)), step = niceStep(max), top = Math.ceil(max / step) * step;
    const gap = W.length > 1 ? (iw - 40) / (W.length - 1) : iw;
    const x = i => W.length > 1 ? L + 20 + gap * i : L + iw / 2;
    const y = v => T + ih - ih * v / top;
    const svg = sv('svg', { viewBox: `0 0 ${Wd} ${H}`, width: Wd, height: H, role: 'img',
      'aria-label': 'Виды дефектов по неделям: ' + series.map(s => s.K.short + ' ' + s.v.join(', ')).join('; ') });
    const ci = W.indexOf(NOW);
    if (ci >= 0) sv('rect', { x: x(ci) - Math.min(gap, 120) / 2, y: T - 10, width: Math.min(gap, 120), height: ih + 10, class: 'band' }, svg);
    for (let v = 0; v <= top + 1e-9; v += step) {
      sv('line', { x1: L, x2: L + iw, y1: y(v), y2: y(v), class: v ? 'grid' : 'base' }, svg);
      sv('text', { x: L - 8, y: y(v) + 4, class: 'tick', 'text-anchor': 'end' }, svg).textContent = bt(Math.round(v * 100) / 100);
    }
    W.forEach((w, i) => { sv('text', { x: x(i), y: H - 8, class: 'wk', 'text-anchor': 'middle' }, svg).textContent = wl(w); });
    series.forEach(s => {
      const dash = s.K.key === 'Не указано';
      const path = sv('path', { d: smooth(s.v.map((v, i) => [x(i), y(v)])), fill: 'none', stroke: s.K.color, class: 'ln' }, svg);
      if (dash) path.setAttribute('stroke-dasharray', '7 6');
      s.v.forEach((v, i) => { const c = sv('circle', { cx: x(i), cy: y(v), r: 5.5, fill: s.K.color, class: 'pt' }, svg); sv('title', {}, c).textContent = s.K.short + ' · ' + wl(W[i]) + ': ' + v; });
      const li = de('span', 'lg');
      li.append(lineSwatch(s.K.color, dash), document.createTextNode(s.K.short));
      leg.appendChild(li);
    });
    box.appendChild(svg);
  }
  let typW = 0;
  new ResizeObserver(() => { const w = Math.round(se('typChart').clientWidth); if (w && Math.abs(w - typW) > 8) { typW = w; typeWeeks(); } }).observe(se('typChart'));

  // ── «Виды дефектов и откуда»: 3 недели, виды и источник (участок оператора FL / TRIM) ──
  function typeSources() {
    const W = weeksBack(3), rows = F().filter(r => W.includes(r.week));
    const t = se('ttabTable');
    t.replaceChildren();
    se('ttabUnit').textContent = '· шпилек за неделю';
    if (!rows.length) { se('ttabEmpty').hidden = false; se('ttabEmpty').textContent = 'За ' + W.map(wl).join(', ') + ' в выбранном фильтре дефектов нет.'; return; }
    se('ttabEmpty').hidden = true;
    const val = rs => W.map(w => sum(rs.filter(r => r.week === w)));
    const SRC = D.sources || {};
    const cats = Ui.filter(K => rows.some(r => r.category === K.key)).map(K => ({ label: K.short, color: K.color, v: val(rows.filter(r => r.category === K.key)) }));
    const srcs = Object.keys(SRC).map(k => ({ label: SRC[k], v: val(rows.filter(r => r.source === k)) })).filter(x => x.v.some(Boolean));
    const none = rows.filter(r => !SRC[r.source]);
    if (none.length) srcs.push({ label: 'Не указано', v: val(none) });
    const tot = val(rows), L = W.length;
    const hr = de('tr');
    hr.appendChild(de('th', 'tl0', 'Вид дефекта'));
    W.forEach(w => hr.appendChild(de('th', 'tw', wl(w))));
    hr.appendChild(de('th', 'tt', L > 1 ? wf(W[L - 2]) + ' → ' + wf(W[L - 1]) : ''));
    const th = de('thead'); th.appendChild(hr);
    const tb = de('tbody');
    const row = (x, max, cls) => {
      const tr = de('tr', cls || '');
      const td = de('td', 'tl0');
      if (x.color) { const mk = de('i', 'mk'); mk.style.background = x.color; td.appendChild(mk); }
      td.appendChild(document.createTextNode(x.label));
      tr.appendChild(td);
      x.v.forEach(v => tr.appendChild(heat(v, max)));
      if (cls === 'tot' && L > 1 && x.v[L - 2]) {
        const d = 100 * (x.v[L - 1] - x.v[L - 2]) / x.v[L - 2];
        tr.appendChild(de('td', 'tt ' + (d > 0 ? 'tu' : d < 0 ? 'td' : 'tl'), (d > 0 ? '↑ ' : d < 0 ? '↓ ' : '→ ') + pct(d, 0)));
      } else {
        const [tx, c] = trend(L > 1 ? x.v[L - 2] : 0, x.v[L - 1], W[L - 1], L > 2 ? x.v[L - 3] : 0);
        tr.appendChild(de('td', 'tt ' + c, L > 1 ? tx : ''));
      }
      tb.appendChild(tr);
    };
    const mc = Math.max(1, ...cats.flatMap(c => c.v));
    cats.forEach(c => row(c, mc));
    const sec = de('tr', 'sec'), sh = de('th', '', 'Откуда дефект');
    sh.colSpan = L + 2;
    sec.appendChild(sh); tb.appendChild(sec);
    const ms = Math.max(1, ...srcs.flatMap(c => c.v));
    srcs.forEach(c => row(c, ms));
    row({ label: 'Всего', v: tot }, Math.max(1, ...tot), 'tot');
    t.append(th, tb);
  }

  // ── «Повторы по точкам»: шпильки, попавшие в журнал ≥ 2 раз за 2 недели (топ 7) ──
  const TOP_POINTS = 7;
  function repeatPoints() {
    const W = weeksBack(2), wc = W[W.length - 1], wp = W.length > 1 ? W[0] : null;
    const all = F(), rows = all.filter(r => r.stud_no != null && W.includes(r.week));
    const map = new Map();
    rows.forEach(r => {
      const k = r.model + '|' + r.stud_no;
      if (!map.has(k)) map.set(k, { model: r.model, no: r.stud_no, loc: r.location, prev: 0, cur: 0, cats: {} });
      const p = map.get(k);
      if (r.week === wc) { p.cur += r.studs; p.cats[r.category] = (p.cats[r.category] || 0) + r.studs; } else p.prev += r.studs;
    });
    const pts = [...map.values()].filter(p => p.prev + p.cur >= 2)
      .sort((a, b) => b.cur - a.cur || b.prev - a.prev || String(a.no).localeCompare(String(b.no), 'ru', { numeric: true })).slice(0, TOP_POINTS);
    const totCur = sum(all.filter(r => r.week === wc)), ptsCur = pts.reduce((a, p) => a + p.cur, 0);
    const weeksTxt = wp ? wf(wp) + ' и ' + wf(wc) : wf(wc);
    se('ptsTitle').textContent = pts.length
      ? pts.length + ' ' + plural(pts.length, 'точка', 'точки', 'точек') + ': ' + weeksTxt + ' — в ' + wf(wc) + ' ' + bt(ptsCur) + ' из ' + bt(totCur) + ' шпилек' + (totCur ? ', ' + Math.round(100 * ptsCur / totCur) + ' %' : '')
      : 'Повторы по точкам · ' + weeksTxt;
    const leg = se('ptsLegend'), box = se('ptsChart');
    leg.replaceChildren(); box.replaceChildren();
    if (!pts.length) {
      se('ptsNote').textContent = 'Повторов нет: за ' + weeksTxt + ' ни одна шпилька не попала в журнал дважды в выбранном фильтре.';
      return;
    }
    const cats = Ui.filter(K => pts.some(p => p.cats[K.key]));
    if (wp) { const a = de('span', 'lg'); a.append(swatch('', 'pv'), document.createTextNode(wf(wp))); leg.appendChild(a); }
    leg.appendChild(de('span', 'lg lgw', wl(wc) + ':'));
    cats.forEach(K => { const a = de('span', 'lg'); a.append(swatch(K.color), document.createTextNode(K.short)); leg.appendChild(a); });
    const max = Math.max(1, ...pts.map(p => Math.max(p.prev, p.cur)));
    const top = Math.max(...pts.map(p => p.cur));
    pts.forEach(p => {
      const col = de('button', 'pcol');
      col.type = 'button';
      col.title = '№' + p.no + ' · ' + LBL(p.model) + ' · ' + stn(p.loc) + (wp ? ' · ' + wf(wp) + ': ' + p.prev : '') + ' · ' + wf(wc) + ': ' + p.cur;
      if (l.selected === p.no && p.model === l.model) col.setAttribute('aria-current', 'true');
      const bars = de('span', 'pbars');
      if (wp) {
        const a = de('span', 'pb');
        if (p.prev) { const seg = de('i', 'ps pv'); seg.style.height = 100 * p.prev / max + '%'; seg.appendChild(de('b', '', bt(p.prev))); a.appendChild(seg); }
        else a.appendChild(de('b', 'p0', '0'));
        bars.appendChild(a);
      }
      const c = de('span', 'pb');
      if (p.cur) {
        const parts = Ui.filter(K => p.cats[K.key]);
        if (parts.length > 1) c.appendChild(de('b', 'ptot', bt(p.cur)));
        const st = de('span', 'pst');
        st.style.height = 100 * p.cur / max + '%';
        parts.forEach(K => { const seg = de('i', 'ps'); seg.style.background = K.color; seg.style.flexGrow = p.cats[K.key]; seg.appendChild(de('b', '', bt(p.cats[K.key]))); st.appendChild(seg); });
        c.appendChild(st);
      } else c.appendChild(de('b', 'p0 ok', '0'));
      bars.appendChild(c);
      const share = totCur ? 100 * p.cur / totCur : 0;
      col.append(bars, de('span', 'pno', '№' + p.no), de('span', 'pmd', SHORT(p.model)),
        de('span', 'ppc' + (!p.cur ? ' ok' : p.cur === top && pts.length > 1 ? ' hi' : ''), share ? share.toFixed(1).replace('.', ',') + ' %' : '0 %'));
      col.onclick = () => pick(p.model, p.no);
      box.appendChild(col);
    });
    se('ptsNote').textContent = '% — доля во всех дефектах ' + wf(wc) + ' · нажмите на точку — шпилька на 3D и её карточка';
  }

  // ── «<бренд> · по станциям и точкам»: модель на 3D, 2 недели ──
  function modelPoints() {
    const W = weeksBack(2), wc = W[W.length - 1], wp = W.length > 1 ? W[0] : null;
    const b = brandOf(l.model), p0 = modelOf(l.model);
    se('ptabTitle').textContent = (p0.brand || b.key || l.model) + ' ' + LBL(l.model) + ' · по станциям и точкам · шпилек за неделю';
    const rows = _().filter(r => l.cats.has(r.category) && W.includes(r.week));
    const t = se('ptabTable');
    t.replaceChildren();
    if (!rows.length) { se('ptabEmpty').hidden = false; se('ptabEmpty').textContent = 'За ' + W.map(wl).join(' и ') + ' у ' + LBL(l.model) + ' в выбранном фильтре дефектов нет.'; return; }
    se('ptabEmpty').hidden = true;
    const val = rs => [wp ? sum(rs.filter(r => r.week === wp)) : 0, sum(rs.filter(r => r.week === wc))];
    const byLoc = new Map();
    rows.forEach(r => { if (!byLoc.has(r.location)) byLoc.set(r.location, []); byLoc.get(r.location).push(r); });
    const locs = [...byLoc.entries()].sort((a, c) => sum(c[1]) - sum(a[1]));
    const main = locs.slice(0, 2), rest = locs.slice(2);
    const lines = [];                                     // [подпись, [W-1, W], вид строки, номер шпильки]
    main.forEach(([loc, rs]) => {
      lines.push([Stn(loc), val(rs), 'st']);
      const pts = new Map();
      rs.filter(r => r.stud_no != null).forEach(r => { if (!pts.has(r.stud_no)) pts.set(r.stud_no, []); pts.get(r.stud_no).push(r); });
      const rep = [...pts.entries()].filter(([, x]) => sum(x) >= 2)
        .sort((a, c) => sum(c[1]) - sum(a[1]) || val(c[1])[1] - val(a[1])[1]).slice(0, 4);
      rep.forEach(([no, x]) => lines.push(['№' + no, val(x), 'pt', no]));
      if (rep.length) {
        const used = new Set(rep.map(([no]) => no)), others = rs.filter(r => !used.has(r.stud_no));
        if (others.length) lines.push(['остальные', val(others), 'pt']);
      }
    });
    if (rest.length) lines.push(['Прочие станции', val(rest.flatMap(([, rs]) => rs)), 'st']);
    const tot = val(rows);
    const max = Math.max(1, ...lines.flatMap(x => x[1]), ...tot);
    const hr = de('tr');
    hr.appendChild(de('th', 'tl0', 'Станция · №'));
    if (wp) hr.appendChild(de('th', 'tw', wl(wp)));
    hr.appendChild(de('th', 'tw', wl(wc)));
    hr.appendChild(de('th', 'tt', wp ? wf(wp) + ' → ' + wf(wc) : ''));
    const th = de('thead'); th.appendChild(hr);
    const tb = de('tbody');
    const row = (label, v, kind, no) => {
      const tr = de('tr', kind);
      const td = de('td', 'tl0');
      if (no != null) { const a = de('button', 'lnk', label); a.type = 'button'; a.title = 'Показать шпильку на 3D'; a.onclick = () => Mr(no); td.appendChild(a); } else td.textContent = label;
      tr.appendChild(td);
      if (wp) tr.appendChild(heat(v[0], max));
      tr.appendChild(heat(v[1], max));
      const [tx, cls] = trend(v[0], v[1], wc, 0);
      if (kind === 'tot' && v[0]) {
        const d = 100 * (v[1] - v[0]) / v[0];
        tr.appendChild(de('td', 'tt ' + cls, (d > 0 ? '↑ ' : d < 0 ? '↓ ' : '→ ') + pct(d, 0)));
      } else tr.appendChild(de('td', 'tt ' + cls, wp ? tx : ''));
      tb.appendChild(tr);
    };
    lines.forEach(x => row(...x));
    row('Всего', tot, 'tot');
    t.append(th, tb);
  }

  // «Ещё 2» у итогов — раскрыто или нет, запоминается (ключ тот же, что у прежней карты)
  const KPI = 'stud-map.kpiMore';
  const setKpi = (open, remember) => {
    se('kBodiesT').hidden = se('kMapT').hidden = !open;
    se('kMore').setAttribute('aria-expanded', String(open));
    se('kMore').firstChild.textContent = open ? 'Скрыть' : 'Ещё 2';
    if (remember) { try { localStorage.setItem(KPI, open ? '1' : '0'); } catch { /* ок */ } }
  };
  setKpi((() => { try { return localStorage.getItem(KPI) === '1'; } catch { return false; } })(), false);
  se('kMore').onclick = () => setKpi(se('kMore').getAttribute('aria-expanded') !== 'true', true);
  // «Дополнительно»: повторы по точкам и станции модели — свёрнуто по умолчанию, раскрыто или нет — запоминается
  const PTS = 'stud-map.ptsMore';
  const setPts = (open, remember) => {
    se('ptsSec').hidden = se('ptabSec').hidden = !open;
    se('ptsMore').setAttribute('aria-expanded', String(open));
    if (remember) { try { localStorage.setItem(PTS, open ? '1' : '0'); } catch { /* ок */ } }
  };
  setPts((() => { try { return localStorage.getItem(PTS) === '1'; } catch { return false; } })(), false);
  se('ptsMore').onclick = () => setPts(se('ptsSec').hidden, true);

  // ── «Дефектные шпильки на кузове» ──
  function zs() {
    const p = se('studList');
    p.replaceChildren();
    se('studsTitle').textContent = 'Дефектные шпильки на кузове';
    const S = Ne(), C = n.studs[l.model] || {};
    const list = [...S.entries()].map(([no, rs]) => ({ no, rs, part: (C[no] || [])[0] || (rs.find(r => r.part) || {}).part || '' }))
      .sort((a, b) => b.rs.length - a.rs.length || String(a.no).localeCompare(String(b.no), 'ru', { numeric: true }));
    if (!list.length) { p.appendChild(de('p', 'empty', 'У этой модели нет дефектных шпилек с номером в выбранном фильтре.')); return; }
    list.forEach(({ no, rs, part }) => {
      const b = de('button', 'studbtn');
      b.type = 'button';
      if (l.selected === no) b.setAttribute('aria-current', 'true');
      const mid = de('span', 'mid');
      [...new Set(rs.map(r => r.category))].forEach(c => { const dot = de('span', 'dot'); dot.style.background = oc(c).color; dot.title = c; mid.appendChild(dot); });
      mid.appendChild(de('span', 'pn', part));
      b.append(de('span', 'no', '№' + no), mid, de('span', 'cnt', '×' + rs.reduce((a, r) => a + r.studs, 0)));
      b.onclick = () => Mr(no);
      p.appendChild(b);
    });
  }

  // ── «Шпилька»: история записей ──
  function Fs() {
    const p = se('info');
    p.replaceChildren();
    if (l.selected == null) { p.appendChild(de('p', 'empty', 'Нажмите на шпильку на схеме или в списке.')); return; }
    const N = n.rows.filter(r => r.model === l.model && r.stud_no === l.selected).sort((a, b) => a.date.localeCompare(b.date));
    // шпилька: [деталь, название, виды схемы, фото] — те же поля, что у карточки прежней карты
    const S = ((n.studs || {})[l.model] || {})[l.selected] || [];
    const part = S[0] || (N.find(r => r.part) || {}).part || '';
    const card = de('div', 'card'), head = de('div', 'head'), txt = de('div');
    const ph = de(S[3] ? 'img' : 'span', 'photo');
    if (S[3]) { ph.src = S[3]; ph.alt = 'Фото шпильки ' + part; ph.loading = 'lazy'; ph.width = 64; ph.height = 64; }
    txt.append(de('div', 'title', 'Шпилька №' + l.selected), de('div', 'pn', part || '—'), de('div', 'note', S[1] || ''));
    head.append(ph, txt);
    card.appendChild(head);
    const st = [...new Set(N.map(r => r.location))].join(', ');
    card.appendChild(de('p', 'note', 'Схема: ' + (S[2] || '—') + (st ? ' · станция: ' + st : '') + ' · всего записей: ' + N.length));
    const hist = de('div', 'hist');
    N.forEach(r => {
      const d = de('div');
      if (!g(r) || !l.cats.has(r.category)) d.className = 'off';
      const c = de('span', 'c'), dot = de('span', 'dot');
      dot.style.background = oc(r.category).color;
      c.append(dot, document.createTextNode(r.category));
      const x = de('span', 'x', 'кузов ' + (r.body_no || '—'));
      if (r.mass) x.appendChild(de('span', 'tag', 'массовое'));
      d.append(de('span', '', Ro(r.date)), de('span', '', wf(r.week)), c, x);
      hist.appendChild(d);
    });
    card.appendChild(hist);
    p.appendChild(card);
  }

  function qi() { qh(); Zh(); Ll(); brandWeeks(); brandStations(); typeWeeks(); typeSources(); repeatPoints(); modelPoints(); zs(); Fs(); push(); }
  qi();
})();
