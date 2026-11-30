/* «Аналитика» → «Шпильки»: панель «Карта дефектов шпилек» прежней карты (перенос её кода из сборки
 * app/static/stud-map/app.*.js, коммит b86fb92: те же блоки, подписи, цвета и поведение) над новой 3D по CAD.
 *
 * Данные — записи журнала «Шпильки» в странице (#smData, app/blueprints/stud_map.py: panel_data) в формате
 * прежней карты: model, week, date, category, studs, stud_no (номер, если шпилька есть на 3D), location,
 * body_no, part, mass. Выпуска кузовов (Excel-реестр) нет — проценты «от выпуска» не считаются, как у прежней
 * карты без реестра. Модель выбирают кнопками на 3D (фрейм /studs/3d?ctx=analytics); неделя и категории
 * перекрашивают шпильки в 3D (window.SM.setDefects); шпилька, нажатая на 3D или в списке, — в карточке.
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
  const bt = r => String(r).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  const SVG = 'http://www.w3.org/2000/svg';
  const Qt = (tag, attrs, parent) => { const e = document.createElementNS(SVG, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; };
  const Dh = r => r.body_no || '?' + r.date;

  const D = JSON.parse(se('smData').textContent);
  const n = { rows: D.rows, stationStuds: D.stationStuds || {}, models: D.models, studs: D.studs || {} };
  const s = [...new Set(n.rows.map(p => p.week))].sort();
  const wy = new Set(s.map(k => k.slice(0, 4))).size;
  const wf = k => { const q = /^(\d{4})-(W\d+)$/.exec(k); return q ? q[2] + (wy > 1 ? "'" + q[1].slice(2) : '') : k; };
  const l = { model: D.start, week: 'all', cats: new Set(Ui.map(p => p.key)), selected: null, trendHidden: new Set(), catBase: 'all' };
  const g = p => l.week === 'all' || p.week === l.week;
  const _ = () => n.rows.filter(p => p.model === l.model);
  const modelOf = id => n.models.find(m => m.id === id) || { id, brand: '' };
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
      if (m && m !== l.model) { l.model = m; l.selected = null; l.catBase = 'all'; qi(); }
      push();
    });
  });
  function Mr(no) {                                        // шпилька из списка: карточка + камера к ней
    l.selected = no;
    zs(); Fs();
    const w = win();
    if (w && w.SM && w.SM.select) w.SM.select(no);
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

  // ── полосы «Виды дефектов» / «Станции» ──
  function Pl(p, x, S) {
    p.replaceChildren();
    if (!x.length) { p.appendChild(de('span', 'empty', 'Нет дефектов в этой неделе.')); return; }
    const N = Math.max(...x.map(d => d.v), 1e-9);
    x.forEach(d => {
      const k = de('span', 'lbl');
      if (d.color) { const m = de('span', 'dot'); m.style.background = d.color; k.appendChild(m); }
      k.appendChild(document.createTextNode(d.label));
      if (d.title) k.title = d.title;
      const B = de('span', 'track'), X = de('span', 'fill');
      X.style.width = 100 * d.v / N + '%';
      X.style.background = d.color || 'var(--accent)';
      B.appendChild(X);
      const v = de('span', 'v', bt(d.v));
      v.appendChild(de('small', '', ' ' + Math.round(100 * d.v / S) + '%'));
      p.append(k, B, v);
    });
  }

  // ── итоги, «Виды дефектов», «Станции» ──
  function Ll() {
    const p = modelOf(l.model);
    const x = _().filter(g).filter(r => l.cats.has(r.category));
    const S = x.reduce((a, r) => a + r.studs, 0), M = x.filter(r => r.stud_no != null).reduce((a, r) => a + r.studs, 0);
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
    se('locUnit').textContent = '· доля дефектов';
    const Me = n.stationStuds[l.model] || {}, xe = Object.values(Me).reduce((a, v) => a + v, 0);
    const Fe = {};
    x.forEach(r => { Fe[r.location] = (Fe[r.location] || 0) + r.studs; });
    const Qe = [...new Set([...Object.keys(Me), ...Object.keys(Fe)])].filter(k => k !== 'Не указано')
      .sort((a, b) => (Me[b] || 0) - (Me[a] || 0) || (Fe[b] || 0) - (Fe[a] || 0));
    if (l.catBase !== 'all' && !Qe.includes(l.catBase)) l.catBase = 'all';
    const qe = l.catBase, at = se('catBase');
    at.replaceChildren();
    [['all', 'Весь кузов', xe]].concat(Qe.map(k => [k, k, Me[k] || 0])).forEach(([k, t, c]) => {
      const b = de('button', 'chip');
      b.type = 'button';
      b.setAttribute('aria-pressed', String(k === qe));
      b.append(document.createTextNode(t));
      b.appendChild(de('span', 'n', c ? c + ' шп.' : '—'));
      b.title = c ? (k === 'all' ? 'Все шпильки кузова: ' : 'Шпилек станции: ') + c : 'Шпилек этой станции на 3D нет';
      b.onclick = () => { l.catBase = k; Ll(); };
      at.appendChild(b);
    });
    const _t = qe === 'all' ? x : x.filter(r => r.location === qe), En = _t.reduce((a, r) => a + r.studs, 0);
    se('catUnit').textContent = (qe === 'all' ? '' : '· ' + qe + ' ') + '· доля дефектов';
    const Ke = {};
    _t.forEach(r => { Ke[r.category] = (Ke[r.category] || 0) + r.studs; });
    const Ye = Ui.filter(K => Ke[K.key]).map(K => ({ label: K.short, v: Ke[K.key], color: K.color })).sort((a, b) => b.v - a.v);
    if (Ye.length) Pl(se('catBars'), Ye, Math.max(1, En));
    else se('catBars').replaceChildren(de('p', 'empty', 'На этой станции нет дефектов в выбранном фильтре.'));
    const wt = Object.entries(Fe).map(([k, v]) => ({ label: Me[k] ? k + ' · ' + Me[k] + ' шп.' : k, v, title: Me[k] ? '' : 'Шпилек этой станции на 3D нет' }))
      .sort((a, b) => (a.label === 'Не указано') - (b.label === 'Не указано') || b.v - a.v);
    Pl(se('locBars'), wt, Math.max(1, S));
  }

  // ── «По неделям»: линии по видам дефекта ──
  function Jh(p, int) {
    if (!(p > 0)) return 1;
    const S = 10 ** Math.floor(Math.log10(p)), M = p / S, N = int && S < 10 ? [1, 2, 5, 10] : [1, 2, 2.5, 5, 10];
    let d = 10;
    for (const B of N) if (B >= M - 1e-9) { d = B; break; }
    const k = d * S;
    return int ? Math.max(1, Math.round(k)) : k;
  }
  function Sr() {
    se('trendUnit').textContent = '· ' + l.model + ' · шпилек';
    const rows = _().filter(q => l.cats.has(q.category));
    const k = Ui.filter(q => rows.some(r => r.category === q.key));
    const B = s.map(w => {
      const Ie = rows.filter(r => r.week === w);
      const seg = k.map(c => { const W = Ie.filter(r => r.category === c.key), nn = W.reduce((a, r) => a + r.studs, 0); return { c, n: nn, v: nn }; });
      const tot = Ie.reduce((a, r) => a + r.studs, 0);
      return { w, seg, n: tot, total: tot };
    });
    const X = se('trend');
    X.replaceChildren();
    const ae = Math.max(300, Math.round(X.clientWidth || 340)), Me = ae > 560 ? 310 : 240, xe = ae >= 440;
    const he = 40, Se = xe ? 182 : 10, Fe = 22, Qe = 26, qe = ae - he - Se, at = Me - Fe - Qe, ht = l.trendHidden;
    const zt = Math.max(4, ...B.flatMap(q => k.map((c, i) => ht.has(c.key) ? 0 : q.seg[i].v || 0)));
    const Ht = Jh(zt / 3, true), En = zt * 1.1;
    const Ke = q => Fe + at - at * q / En;
    const Ye = q => B.length > 1 ? he + 16 + (qe - 32) * q / (B.length - 1) : he + qe / 2;
    const wt = Qt('svg', { viewBox: `0 0 ${ae} ${Me}`, width: ae, height: Me, role: 'img', 'aria-label': 'Дефекты по неделям: по видам. Значения — в таблице ниже.' });
    const ticks = [];
    for (let q = 0; q <= zt + Ht * 1e-6; q += Ht) ticks.push(+q.toFixed(6));
    ticks.forEach(q => {
      Qt('line', { x1: he, x2: he + qe, y1: Ke(q), y2: Ke(q), class: q ? 'grid' : 'base' }, wt);
      Qt('text', { x: he - 6, y: Ke(q) + 3.5, class: 'tick', 'text-anchor': 'end' }, wt).textContent = bt(q);
    });
    const et = B.findIndex(q => q.w === l.week);
    if (et >= 0) Qt('rect', { x: Ye(et) - 16, y: Fe - 10, width: 32, height: at + 10, rx: 5, class: 'selband' }, wt);
    const cross = Qt('line', { x1: 0, x2: 0, y1: Fe - 10, y2: Fe + at, class: 'cross' }, wt);
    cross.style.display = 'none';
    // плавная кривая (монотонная, как в прежней карте)
    const path = pts => {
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
    const labels = [];
    const lines = k.map((c, i) => ({ c, vals: B.map(q => q.seg[i].v), sum: B.reduce((a, q) => a + q.seg[i].n, 0) }))
      .filter(q => !ht.has(q.c.key)).sort((a, b) => a.sum - b.sum);
    const top = Math.max(1, ...lines.map(q => q.sum));
    lines.forEach(q => {
      const minor = q.sum < top * 0.15;
      Qt('path', { d: path(q.vals.map((v, i) => [Ye(i), Ke(v)])), fill: 'none', stroke: q.c.color, 'stroke-width': minor ? 1.5 : 2.5, 'stroke-opacity': minor ? 0.6 : 1, 'stroke-linejoin': 'round', 'stroke-linecap': 'round' }, wt);
      q.vals.forEach((v, i) => Qt('circle', { cx: Ye(i), cy: Ke(v), r: minor ? 2.5 : 3.5, fill: q.c.color, 'fill-opacity': minor ? 0.7 : 1, stroke: 'var(--panel)', 'stroke-width': 1.5 }, wt));
      const last = q.vals.length - 1;
      if (last >= 0) labels.push({ y0: Ke(q.vals[last]), x0: Ye(last), text: q.c.short, val: bt(q.vals[last]), color: q.c.color, minor });
    });
    if (xe && labels.length) {                             // подписи линий справа, не налезают
      labels.sort((a, b) => a.y0 - b.y0);
      const gap = 16;
      labels.forEach((d, i) => { d.y = i ? Math.max(d.y0, labels[i - 1].y + gap) : d.y0; });
      const bottom = Fe + at + 4, N = labels.length;
      if (labels[N - 1].y > bottom) { labels[N - 1].y = bottom; for (let i = N - 2; i >= 0; i--) labels[i].y = Math.min(labels[i].y, labels[i + 1].y - gap); }
      const cx = he + qe + 10;
      labels.forEach(d => {
        Qt('path', { d: `M${d.x0 + 5},${d.y0}L${cx - 6},${d.y}`, class: 'elink' }, wt);
        Qt('circle', { cx, cy: d.y, r: 3.5, fill: d.color }, wt);
        const t = Qt('text', { x: cx + 8, y: d.y + 4, class: 'elab' + (d.minor ? ' minor' : '') }, wt);
        t.textContent = d.text + ' ';
        Qt('tspan', { class: 'ev' }, t).textContent = d.val;
      });
    }
    B.forEach((q, i) => { Qt('text', { x: Ye(i), y: Me - 6, class: 'wk' + (i === et ? ' on' : ''), 'text-anchor': 'middle' }, wt).textContent = wf(q.w); });
    const tip = de('div', 'ttip');
    tip.hidden = true;
    const show = (q, i) => {
      tip.replaceChildren(de('div', 'th', wf(q.w) + ' · всего ' + bt(q.n) + ' шт'));
      q.seg.slice().sort((a, b) => b.n - a.n).forEach(d => {
        if (!d.n) return;
        const r = de('div', 'tr'), dot = de('span', 'dot');
        dot.style.background = d.c.color;
        r.append(dot, de('span', '', d.c.short), de('b', '', bt(d.n)));
        tip.appendChild(r);
      });
      if (!q.n) tip.appendChild(de('div', 'tv', 'дефектов нет'));
      cross.setAttribute('x1', Ye(i)); cross.setAttribute('x2', Ye(i)); cross.style.display = '';
      const left = i < B.length / 2;
      tip.style.left = (Ye(i) + (left ? 14 : -14)) / ae * 100 + '%';
      tip.style.transform = left ? 'none' : 'translateX(-100%)';
      tip.hidden = false;
    };
    const hide = () => { tip.hidden = true; cross.style.display = 'none'; };
    B.forEach((q, i) => {
      const x0 = i === 0 ? he : (Ye(i - 1) + Ye(i)) / 2, x1 = i === B.length - 1 ? he + qe : (Ye(i) + Ye(i + 1)) / 2;
      const r = Qt('rect', { x: x0, y: 0, width: x1 - x0, height: Me, class: 'hit', tabindex: 0, role: 'button', 'aria-pressed': String(l.week === q.w), 'aria-label': wf(q.w) + ': ' + bt(q.n) + ' дефектных шпилек. Нажмите, чтобы выбрать неделю.' }, wt);
      r.addEventListener('pointerenter', () => show(q, i)); r.addEventListener('focus', () => show(q, i));
      r.addEventListener('pointerleave', hide); r.addEventListener('blur', hide);
      const pick = () => { l.week = l.week === q.w ? 'all' : q.w; qi(); };
      r.addEventListener('click', pick);
      r.addEventListener('keydown', e => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(); } });
    });
    X.append(wt, tip);
    const lg = se('trendLegend');
    lg.replaceChildren();
    k.forEach(c => {
      const b = de('button', 'li');
      b.type = 'button';
      b.setAttribute('aria-pressed', String(!ht.has(c.key)));
      b.title = ht.has(c.key) ? 'Показать' : 'Скрыть';
      const sw = Qt('svg', { viewBox: '0 0 22 10', width: 22, height: 10, 'aria-hidden': 'true' });
      Qt('line', { x1: 1, x2: 21, y1: 5, y2: 5, stroke: c.color, 'stroke-width': 2.5, 'stroke-linecap': 'round' }, sw);
      Qt('circle', { cx: 11, cy: 5, r: 3, fill: c.color }, sw);
      b.append(sw, document.createTextNode(c.short));
      b.onclick = () => { if (ht.has(c.key)) ht.delete(c.key); else ht.add(c.key); Sr(); };
      lg.appendChild(b);
    });
    // «Таблица»: дефекты по видам × недели
    const tb = se('trendTable');
    tb.replaceChildren();
    const table = de('table', 'ttab'), hr = de('tr');
    hr.appendChild(de('th', '', 'Дефектов, шт'));
    B.forEach(q => hr.appendChild(de('th', l.week === q.w ? 'on' : '', wf(q.w))));
    const thead = de('thead'); thead.appendChild(hr); table.appendChild(thead);
    const body = de('tbody');
    const row = (label, vals, cls, color) => {
      const tr = de('tr', cls || ''), td = de('td');
      if (color) { const dot = de('span', 'dot'); dot.style.background = color; td.appendChild(dot); }
      td.appendChild(document.createTextNode(label));
      tr.appendChild(td);
      vals.forEach((v, i) => tr.appendChild(de('td', l.week === B[i].w ? 'on' : '', v)));
      body.appendChild(tr);
    };
    k.forEach((c, i) => row(c.short, B.map(q => bt(q.seg[i].n)), '', c.color));
    row('Всего', B.map(q => bt(q.total)), 'tot');
    table.appendChild(body);
    tb.appendChild(table);
  }
  const TBL = 'stud-map.trendTable';
  const setTable = (open, remember) => {
    se('trendTable').hidden = !open;
    se('tblMore').setAttribute('aria-expanded', String(open));
    se('tblMore').firstChild.textContent = open ? 'Скрыть таблицу' : 'Таблица';
    if (remember) { try { localStorage.setItem(TBL, open ? '1' : '0'); } catch { /* ок */ } }
  };
  setTable((() => { try { return localStorage.getItem(TBL) === '1'; } catch { return false; } })(), false);
  se('tblMore').onclick = () => setTable(se('trendTable').hidden, true);
  se('kMore').onclick = () => {
    const open = se('kMore').getAttribute('aria-expanded') !== 'true';
    se('kMore').setAttribute('aria-expanded', String(open));
    se('kMore').textContent = open ? 'Скрыть' : 'Ещё 2';
    se('kBodiesT').hidden = se('kMapT').hidden = !open;
  };
  se('cbMore').onclick = () => {
    const open = se('catBase').hidden;
    se('catBase').hidden = !open;
    se('cbMore').setAttribute('aria-expanded', String(open));
  };
  let lastW = 0;
  new ResizeObserver(() => { const w = Math.round(se('trend').clientWidth); if (w && Math.abs(w - lastW) > 8) { lastW = w; Sr(); } }).observe(se('trend'));

  // ── «Дефектные шпильки на кузове» ──
  function zs() {
    const p = se('studList');
    p.replaceChildren();
    se('studsTitle').textContent = 'Дефектные шпильки на кузове';
    const S = Ne();
    const list = [...S.entries()].map(([no, rs]) => ({ no, rs, part: (rs.find(r => r.part) || {}).part || '' }))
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
    // шпилька карты: [деталь, вид на схеме, фото] — как у прежней карты (фото, номер детали, «Схема: …»)
    const S = ((n.studs || {})[l.model] || {})[l.selected] || [];
    const part = S[0] || (N.find(r => r.part) || {}).part || '';
    const card = de('div', 'card'), head = de('div', 'head'), txt = de('div');
    if (S[2]) {
      const ph = de('img', 'photo');
      ph.src = S[2]; ph.alt = 'Фото шпильки ' + part; ph.loading = 'lazy'; ph.width = 64; ph.height = 64;
      head.appendChild(ph);
    }
    txt.append(de('div', 'title', 'Шпилька №' + l.selected), de('div', 'pn', part || '—'));
    head.appendChild(txt);
    card.appendChild(head);
    const st = [...new Set(N.map(r => r.location))].join(', ');
    const view = S[1] ? S[1][0].toUpperCase() + S[1].slice(1) : '—';
    card.appendChild(de('p', 'note', 'Схема: ' + view + (st ? ' · станция: ' + st : '') + ' · всего записей: ' + N.length));
    if (N.length) {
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
    } else card.appendChild(de('p', 'note', 'Записей в журнале по этой шпильке нет.'));
    p.appendChild(card);
  }

  function qi() { qh(); Zh(); Ll(); Sr(); zs(); Fs(); push(); }
  qi();
})();
