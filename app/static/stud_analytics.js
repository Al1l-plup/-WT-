/* Аналитика шпилек — в «Журнале», на месте таблицы (studs.js: showAn; разметка — app/templates/_stud_analytics.html).
 *
 *   const an = StudAnalytics(data, changed);   // data — /api/studs/analytics (app/blueprints/stud_map.py: panel_data)
 *   an.set({ from, to, tab, cat, psrc })       // выбранное сверху — недели, вкладка, виды и источники (Set подписей, null — все)
 *   an.load(data)                              // свежие записи; показать их — тот же set
 *   an.rows(whole)                             // записи выбранного кузова и участка (whole — всех) — для чисел сверху
 *   an.sleep(), an.wake()                      // выгрузить 3D и вернуть
 *
 * Недели, вкладки и плитки — у журнала, они общие с таблицей. Здесь выбирают только кузов и участок (строка над 3D);
 * выбрали — changed(): журнал пересчитывает числа сверху. Под строкой — 3D и панель:
 * как в еженедельной презентации «Дефекты приварных шпилек» (слайды 2–5), GA и BS отдельно:
 *   • GA (код TRIM): тренд 9 недель столбиками по брендам, под столбиком — прирост шпилек к объёму прошлой недели
 *     (формула Excel), и станции Парето за 3 недели с двумя частыми видами; виды дефектов — линии и таблица;
 *   • BS (код FL): 3 недели столбиками с датами и объёмом, модель · станция по дням двух недель; виды дефектов
 *     по дням — линии и таблица «виды, бренды, всего»;
 *   • записи без участка — отдельной строкой, сколько их. Объём производства — из окна «Объём производства»;
 *   • «Дополнительно» (свёрнуто по умолчанию): «Повторы по точкам» — шпильки (номера), попавшие в журнал
 *     дважды и больше за 2 недели, и «<бренд> · по станциям и точкам» — то же для модели на 3D;
 *   • «Дефектные шпильки на кузове» и карточка «Шпилька» — как у прежней карты (app/static/stud-map, коммит b86fb92).
 * Окна недель кончаются неделей последнего выбранного дня (или текущей, «*» — неделя ещё идёт); виды и источники фильтруют всё.
 *
 * Кузов: «Все» — 3D закрыто, цифры по всем кузовам; выбран кузов — 3D открыто (фрейм /studs/3d?ctx=analytics), и вся
 * страница, GA и BS тоже, только о нём. Неделя и виды перекрашивают шпильки в 3D (window.SM.setDefects); шпилька,
 * нажатая на 3D, в списке или в повторах, — в карточке.
 */
window.StudAnalytics = function (data, changed) {
  'use strict';
  const Ui = [
    { key: 'Непровар (SW)', short: 'Непровар', color: '#D3922A', pic: 'stick' },
    { key: 'Отсутствует', short: 'Отсутствует', color: '#CF4339', pic: 'missing' },
    { key: 'Сломана по резьбе', short: 'Сломана по резьбе', color: '#7652C4', pic: 'broken' },
    { key: 'Погнута', short: 'Погнута', color: '#0E9C82', pic: 'bent' },
    { key: 'Сорвана (сварка ок)', short: 'Сорвана', color: '#3570BF', pic: 'torn' },
    { key: 'Смещение', short: 'Смещение', color: '#C2458A', pic: 'shifted' },
    { key: 'Не указано', short: 'Не указано', color: '#8A8F97', pic: 'unknown' },
  ];
  const ai = Object.fromEntries(Ui.map(r => [r.key, r]));
  const oc = k => ai[k] || ai['Не указано'];
  const se = id => document.getElementById(id);
  const de = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const Ro = d => d.slice(8, 10) + '.' + d.slice(5, 7);
  const bt = r => String(r).replace(/\B(?=(\d{3})+(?!\d))/g, ' ');
  const sum = rows => rows.reduce((a, r) => a + r.studs, 0);

  let D, n, ALLW, NOW, wy, BRANDS, SRC, VOL, TODAY;
  function load(d) {
    D = d;
    n = { rows: D.rows, stationStuds: D.stationStuds || {}, models: D.models, studs: D.studs || {} };
    const s = [...new Set(n.rows.map(p => p.week))].sort();
    ALLW = (D.weeks && D.weeks.length ? D.weeks : s).slice();
    NOW = D.today_week || '';
    wy = new Set(ALLW.concat(s).map(k => k.slice(0, 4))).size;
    BRANDS = D.brands || [];
    SRC = D.sources || {}; VOL = D.volumes || {};         // участок записи: код → подпись; объём производства
    TODAY = D.today || '9999';
  }
  load(data);
  const wf = k => { const q = /^(\d{4})-(W\d+)$/.exec(k || ''); return q ? q[2] + (wy > 1 ? "'" + q[1].slice(2) : '') : (k || ''); };
  const wl = k => wf(k) + (k === NOW ? '*' : '');           // «W49*» — неделя ещё идёт
  // вкладки — как в журнале (LOG_TABS в studs.js): шпилька поставщика есть и в «Все», и в своём участке
  const TABS = {
    all: () => true,
    ga: r => r.source === 'TRIM',
    bs: r => r.source === 'FL',
    cn: r => !!r.supplier,
    none: r => !r.source,
  };
  const l = { tab: 'all', model: '', area: '', from: '', to: '', cat: null, psrc: null, selected: null, pendingSel: null };
  const chosen = r => (!l.cat || l.cat.has(r.cat)) && (!l.psrc || l.psrc.has(r.psrc));   // вид и источник — плитки и ▾ журнала
  const g = p => (!l.from || p.date >= l.from) && (!l.to || p.date <= l.to);
  const inArea = r => !l.area || r.area === l.area;         // участок 3D («FF-30»), выбран в строке под шапкой
  const inBody = r => !l.model || r.model === l.model;      // '' — «Все» кузова
  const whole = () => n.rows.filter(p => inBody(p) && TABS[l.tab](p));
  const _ = () => whole().filter(inArea);
  const F = () => _().filter(chosen);                       // выбранное в строке, вкладке и плитках — за все недели
  const modelOf = id => n.models.find(m => m.id === id) || { id, brand: '' };
  const brandOf = m => BRANDS.find(b => b.models.includes(m)) || { key: '', label: m, models: [m] };
  const LBL = m => (D.labels || {})[m] || m;
  // бренды для столбиков; выбран кузов — только он, цвет (номер i) остаётся своим
  function brandsNow() {
    const all = BRANDS.map((b, i) => ({ ...b, i }));
    return l.model ? all.filter(b => b.models.includes(l.model)).map(b => ({ ...b, label: b.key + ' ' + LBL(l.model), models: [l.model] })) : all;
  }
  const SHORT = m => (D.short || {})[m] || m;
  const plural = (k, one, few, many) => { const a = Math.abs(k) % 100, b = a % 10; return a > 10 && a < 20 ? many : b === 1 ? one : b >= 2 && b <= 4 ? few : many; };
  const pct = (v, d = 1) => (v > 0 ? '+' : v < 0 ? '−' : '') + Math.abs(v).toFixed(d).replace('.', ',') + ' %';
  // окно недель: последние k недель до выбранной (у периода — до последней в нём), не выбрана — до текущей
  const weeksBack = k => {
    const end = l.to ? WeekStrip.weekOf(l.to).key : ALLW[ALLW.length - 1];
    let i = ALLW.indexOf(end);
    if (i < 0) { ALLW.push(end); ALLW.sort(); i = ALLW.indexOf(end); }
    return ALLW.slice(Math.max(0, i - k + 1), i + 1);
  };
  // участок — как в «Журнале» и Excel: FRONT FLOOR, WHEEL HOUSE, UB
  const stn = k => k === 'UNDERBODY' ? 'UB' : !k || k === 'Не указано' ? 'участок не указан' : k;

  // дефектные шпильки модели с номером на 3D в выбранном фильтре: номер → записи
  function Ne() {
    const S = new Map();
    for (const M of _()) {
      if (M.stud_no == null || !g(M) || !chosen(M)) continue;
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
  function openUrl(url) {                                  // без записи в истории: «Назад» ведёт к таблице, а не к прошлому кузову
    try { frame.contentWindow.location.replace(url); } catch { frame.src = url; }
  }
  function push() {
    const w = win();
    if (!l.model || want || !w || !w.SM || !w.SM.ready || !w.SM.setDefects) return;
    const out = { source: 'Журнал «Шпильки»', rows: 0, weeks: [], unnumbered: {}, studs: {},
      kinds: Ui.map(K => [K.short, K.color]) };                // кнопка «по виду дефекта» на 3D красит шпильки цветами плиток
    for (const r of whole()) {                             // участок 3D отбирает само
      if (!g(r) || !chosen(r)) continue;
      out.rows++;
      if (r.stud_no == null) { out.unnumbered[r.location] = (out.unnumbered[r.location] || 0) + r.studs; continue; }
      const t = out.studs[r.stud_no] || (out.studs[r.stud_no] = { total: 0, cats: {}, weeks: {}, zones: {}, last: '' });
      t.total += r.studs; t.cats[oc(r.category).short] = (t.cats[oc(r.category).short] || 0) + r.studs;
      t.weeks[r.week] = (t.weeks[r.week] || 0) + r.studs; t.zones[r.location] = (t.zones[r.location] || 0) + r.studs;
      if (r.date > t.last) t.last = r.date;
    }
    out.weeks = [...new Set(whole().filter(g).map(r => r.week))].sort();
    w.SM.setDefects(out);
  }
  frame.addEventListener('load', () => {
    const w = win();
    if (!w) return;
    w.__smPickStud = x => { l.selected = x ? x.no : null; if (l.selected != null) openFold('studs'); zs(); Fs(); };
    if (w.SM && w.SM.onChange) w.SM.onChange(() => from3d(w));
  });

  // ── «Модель · Участок»: строка над 3D, при прокрутке стоит под шапкой сайта. В самом 3D такая же — только «во весь экран»
  const pinM = se('pinModel'), pinS = se('pinArea');
  let want = null, goT = 0;                                // want — модель, которую 3D ещё загружает
  let areas = [];                                          // участки модели — их знает 3D
  function pinRow(host, list, on, off) {                   // те же кнопки не рисуем заново: с нажатой сбился бы фокус
    const key = list.map(x => x[0]).join('|');
    if (host.dataset.key !== key) {
      host.dataset.key = key;
      host.replaceChildren(...list.map(([v, long, short]) => {
        const b = de('button');
        b.type = 'button'; b.dataset.v = v;
        if (short) b.title = long;
        if (short) b.append(de('span', 'lng', long), de('span', 'sht', short)); else b.textContent = long;
        return b;
      }));
    }
    for (const b of host.querySelectorAll('button')) {
      b.setAttribute('aria-pressed', b.dataset.v === on);
      b.disabled = !!off;
      // ряд шире экрана (телефон) — выбранная кнопка по середине ряда; саму страницу это не двигает
      if (b.dataset.v === on && host.scrollWidth > host.clientWidth) host.scrollLeft = b.offsetLeft - (host.clientWidth - b.offsetWidth) / 2;
    }
  }
  function pins() {
    pinRow(pinM, [['', 'Все'], ...n.models.map(m => [m.id, m.title || m.id, (D.short || {})[m.id] || m.id])], l.model);
    pinS.hidden = !l.model;
    pinRow(pinS, [['', 'Весь кузов', 'Весь'], ...areas.map(k => [k, k])], l.area, want);
  }
  // страница стоит на месте (просьба 2026-12-22): 3D открылось или закрылось, таблицы стали короче — то, на что смотрят,
  // остаётся, где было. Своя поправка вместо браузерной (в Safari её нет)
  const CHARTS = /\bs-(wk|typ|pts)\b/;                     // графики стоят по центру высоты соседней таблицы — за них не держимся
  function still(change) {
    const panel = se('panel'), top = e => e.getBoundingClientRect().top, line = pinM.parentElement.getBoundingClientRect().bottom;
    const depth = line - top(panel), was = frame.hidden;
    const list = [...panel.children].filter(e => !e.hidden && !CHARTS.test(e.className)).map(e => [e, top(e)]);
    const past = list.filter(x => x[1] < line).reverse(), seen = list.find(x => x[1] >= line && x[1] < line + (innerHeight - line) / 2);
    change();
    const opened = was && !frame.hidden;
    let by = 0;
    if (!past.length || opened && depth < frame.offsetHeight / 2) by = Math.min(0, top(opened ? frame : panel) - line);   // у начала: 3D (или панель) — сразу под строкой
    else { const hold = [seen, ...past].find(x => x && !x[0].hidden); if (hold) by = top(hold[0]) - hold[1]; }
    if (by) scrollBy({ top: by, behavior: 'instant' });
  }
  function showModel(m) {                                  // панель — сразу, 3D — следом: ползунок успевает доехать; '' — «Все»
    want = m || null;
    clearTimeout(goT);
    still(() => { l.model = m; l.area = ''; l.selected = null; frame.hidden = !m; pins(); qi(); changed(); });
    if (m) goT = setTimeout(load3d, 240);
  }
  function load3d() {
    const w = win(), at = w && w.SM && w.SM.ready && w.SM.info();
    if (!at || at.model !== want || w.location.hash.slice(1).split('-')[0] !== want) openUrl(frameSrc(want + (l.area ? '-' + l.area : '')));
    else if (at.station) w.SM.station('');                 // 3D уже то, грузить нечего; остался участок — показать весь кузов
    else from3d(w);
  }
  function from3d(w) {                                     // 3D загрузилось, или в нём выбрали модель / участок
    if (!l.model) return;                                  // пока 3D грузилось, нажали «Все»
    const at = w.SM.info();
    if (want && at.model !== want) { openUrl(frameSrc(want)); return; }
    want = null;
    areas = at.stations.map(x => x.k);
    const model = at.model || l.model, area = at.station || '';
    if (model !== l.model || area !== l.area) still(() => { l.model = model; l.area = area; l.selected = null; pins(); qi(); changed(); }); else { pins(); push(); }
    if (l.pendingSel && l.pendingSel.model === l.model) { const no = l.pendingSel.no; l.pendingSel = null; Mr(no); }
  }
  pinM.addEventListener('click', e => {
    const b = e.target.closest('button');
    if (!b || b.dataset.v === l.model) return;
    showModel(b.dataset.v);
  });
  pinS.addEventListener('click', e => {                    // 3D покажет участок и сообщит о нём — from3d пересчитает панель
    const b = e.target.closest('button'), w = win();
    if (!b || want || !w || !w.SM || !w.SM.ready) return;
    w.SM.station(b.dataset.v);
  });
  function Mr(no) {                                        // шпилька из списка: карточка + камера к ней
    l.selected = no;
    if (l.selected != null) openFold('studs');
    zs(); Fs();
    if (want) { l.pendingSel = { model: want, no }; return; }                     // 3D ещё грузится — камера подъедет потом
    const w = win(), at = l.area && no != null && w && w.SM && w.SM.ready && w.SM.info().stations.find(x => x.k === l.area);
    if (at && !at.nums.includes(String(no))) {             // на выбранном участке её нет — показать весь кузов
      l.pendingSel = { model: l.model, no };
      w.SM.station('');
      return;
    }
    if (w && w.SM && w.SM.select) w.SM.select(no);
  }
  function pick(model, no) {                               // шпилька из «повторов»: другая модель — сначала 3D
    if (model === l.model) { Mr(no); return; }
    if (!n.models.some(m => m.id === model)) return;       // модели без 3D (P01) на карте нет
    l.pendingSel = { model, no };
    showModel(model);
    frame.scrollIntoView({ behavior: 'smooth', block: 'start' });
  }

  const fullName = m => [modelOf(m).brand, m].filter(Boolean).join(' ');      // как в итогах: «Chery A13T»

  // ── сворачивание: GA (оба блока), BS (оба), повторы, дефектные шпильки с карточкой — у каждого одна кнопка; состояние запоминается ──
  const OPEN = { ga: true, bs: true, pts: false, studs: false };
  const foldKey = k => 'stud-map.' + k + 'More';
  for (const k in OPEN) { try { OPEN[k] = (localStorage.getItem(foldKey(k)) || (OPEN[k] ? '1' : '0')) === '1'; } catch { /* ок */ } }
  // не показывать блок: на вкладке GA или BS — чужой (без GA / BS — оба), на любой — закрытый; на «Все» — тот, что об одном кузове (data-body)
  const isOff = (d, tab, open, body) => !!d.line && tab !== 'all' && tab !== 'cn' && d.line !== tab || !!d.fold && !open[d.fold] || 'body' in d && !body;
  function foldView() {
    document.querySelectorAll('.panel [data-line], .panel [data-fold], .panel [data-body]').forEach(e => { e.hidden = isOff(e.dataset, l.tab, OPEN, l.model); });
    document.querySelectorAll('.panel [data-more]').forEach(b => b.setAttribute('aria-expanded', String(OPEN[b.dataset.more])));
  }
  function openFold(k) { if (!OPEN[k]) { OPEN[k] = true; foldView(); } }
  document.querySelectorAll('.panel [data-more]').forEach(b => { b.onclick = () => {
    const k = b.dataset.more;
    OPEN[k] = !OPEN[k];
    try { localStorage.setItem(foldKey(k), OPEN[k] ? '1' : '0'); } catch { /* ок */ }
    foldView();
    if (OPEN[k] && (k === 'ga' || k === 'bs')) { gaTypes(); bsTypes(); }       // в закрытом блоке у графика не было ширины
  }; });

  // ── общее для блоков «GA» и «BS» ──
  // куда идёт число: before — позапрошлая неделя (undefined — её в таблице нет)
  function trend(prev, cur, curW, before) {
    if (!cur) return [prev ? '0 в ' + wf(curW) : before === 0 ? '0 три недели' : '0 две недели', prev ? 'td' : 'tl'];
    if (!prev) return ['↑\u00a0появились', 'tn'];
    return cur > prev ? ['↑\u00a0растёт', 'tu'] : cur < prev ? ['↓\u00a0снижается', 'td'] : ['→\u00a0на уровне', 'tl'];
  }
  const trendAt = (v, w) => { const L = v.length; return L > 1 ? trend(v[L - 2], v[L - 1], w, v[L - 3]) : ['', 'tl']; };
  const delta = (prev, cur) => { const d = 100 * (cur - prev) / prev; return [(d > 0 ? '↑ ' : d < 0 ? '↓ ' : '→ ') + pct(d, 0), d > 0 ? 'tu' : d < 0 ? 'td' : 'tl']; };
  // число в таблице (спокойный вид, 2026-12-22): текущая неделя — в мягкой плашке, прошлые приглушены, красная — только
  // самый плохой день BS; null — день ещё не наступил
  function cell(v, now, hot, cls) {
    const td = de('td', 'hv' + (cls ? ' ' + cls : ''));
    if (v === null) return td;
    td.appendChild(v ? de('span', 'hb' + (hot ? ' hot' : now ? ' now' : ''), bt(v)) : de('span', 'hz', '—'));
    return td;
  }
  // самый плохой день: самое большое число по дням; одна-две шпильки — ещё не «плохой день» (0 — красить нечего)
  function worst(v) {
    const m = Math.max(0, ...v);
    return m > 2 ? m : 0;
  }
  // подпись строки «модель участок»: модель тише, участок жирным — если на текущей неделе дефекты есть; нет нигде — вся строка тише
  function areaLabel(c, v) {
    const td = de('td', 'tl0' + (v[v.length - 1] ? ' on' : v.some(Boolean) ? '' : ' none'));
    if (c.model) td.append(de('span', 'ar-m', c.model), ' ');
    td.appendChild(de('span', 'ar-p', c.place || c.label));
    return td;
  }
  const swatch = (color, cls) => { const i = de('i', 'sw' + (cls ? ' ' + cls : '')); if (color) i.style.background = color; return i; };
  // «Частые виды»: два самых частых вида дефекта с числом; pic — у первого рисунок вида, как в журнале
  const topCats = rows => Ui.map(K => [K, sum(rows.filter(r => r.category === K.key))]).filter(x => x[1]).sort((a, b) => b[1] - a[1]).slice(0, 2);
  function catsInto(el, rows, pic) {
    const top = topCats(rows);
    if (!top.length) el.appendChild(de('span', 'hz', '—'));
    if (pic && top.length) { const i = de('span', 'pic'); i.innerHTML = window.DefectPics[top[0][0].pic]; i.style.setProperty('--c', top[0][0].color); el.appendChild(i); }
    top.forEach(([K, v], i) => { if (i) el.append(' '); const s1 = de('span', 'fc' + (i ? ' fc2' : ''), K.short + ' '); s1.appendChild(de('b', '', bt(v))); el.appendChild(s1); });
    return el;
  }
  // подсказка над столбиком или неделей графика: мышью — при наведении, на телефоне — нажатием
  function tipOn(box, el, title, items) {
    const hide = () => { const t = box.querySelector('.tip'); if (t) t.remove(); };
    const show = () => {
      hide();
      const t = de('div', 'tip');
      t.appendChild(de('b', 'tth', title));
      items.filter(x => x[2]).forEach(([color, text, v]) => { const p = de('span', 'tir'); if (color) p.appendChild(swatch(color[0] === '#' ? color : '', color[0] === '#' ? '' : color)); p.append(de('span', '', text), de('b', '', String(v))); t.appendChild(p); });
      box.appendChild(t);
      const b = box.getBoundingClientRect(), r = el.getBoundingClientRect();
      t.style.left = Math.max(0, Math.min(b.width - t.offsetWidth, r.left - b.left + r.width / 2 - t.offsetWidth / 2)) + 'px';
      t._for = el;
    };
    el.addEventListener('pointerenter', e => { if (e.pointerType === 'mouse') show(); });
    el.addEventListener('pointerleave', e => { if (e.pointerType === 'mouse') hide(); });
    el.addEventListener('pointerup', e => { if (e.pointerType === 'mouse') return; const t = box.querySelector('.tip'); if (t && t._for === el) hide(); else show(); });
  }

  // ── участки: GA (код TRIM) — по неделям, BS (код FL) — по неделям и дням; как слайды презентации ──
  const GA = 'TRIM', BS = 'FL';
  const lname = k => SRC[k] || k;
  const lineRows = k => F().filter(r => r.source === k);
  const bodiesOf = (k, w) => l.model ? 0 : (VOL[k] || {})[w] || 0;   // объём производства, 0 — не введён; он на весь цех, для одного кузова его нет
  const span = W => wf(W[0]) + (W.length > 1 ? '–' + wl(W[W.length - 1]) : '');
  const DAYMS = 864e5;
  const mondayOf = k => { const [y, w] = k.split('-W').map(Number), j4 = Date.UTC(y, 0, 4); return j4 + ((w - 1) * 7 - (new Date(j4).getUTCDay() + 6) % 7) * DAYMS; };
  // дни недели: Пн–Пт; суббота и воскресенье — только если в этот день на участке есть записи
  const daysOf = (line, k) => [0, 1, 2, 3, 4, 5, 6].map(i => new Date(mondayOf(k) + i * DAYMS).toISOString().slice(0, 10))
    .filter((d, i) => i < 5 || n.rows.some(r => r.source === line && r.date === d));
  const rangeOf = ds => { const a = ds[0], z = ds[ds.length - 1]; return (a.slice(5, 7) === z.slice(5, 7) ? a.slice(8, 10) : Ro(a)) + '–' + Ro(z); };
  // «Модель · станция»: по одной строке на пару; больше LIST строк — хвост в «Остальные»
  const LIST = 10;
  function stationList(rows, order) {
    const map = new Map();
    rows.forEach(r => { const k = r.model + '|' + r.location; if (!map.has(k)) map.set(k, { label: LBL(r.model) + ' · ' + stn(r.location), model: l.model ? '' : LBL(r.model), place: stn(r.location), rows: [] }); map.get(k).rows.push(r); });
    const all = [...map.values()].map(c => ({ ...c, key: order(c.rows) }))
      .sort((a, b) => { for (let i = 0; i < a.key.length; i++) if (a.key[i] !== b.key[i]) return b.key[i] - a.key[i]; return a.label.localeCompare(b.label, 'ru'); });
    if (all.length <= LIST) return all;
    const rest = all.slice(LIST - 1);
    return all.slice(0, LIST - 1).concat({ label: 'Остальные · ' + rest.length, rows: rest.flatMap(c => c.rows), rest: true });
  }
  const setEmpty = (id, text) => { se(id).hidden = !text; se(id).textContent = text || ''; };
  const noneText = W => 'За ' + span(W) + ' в выбранном фильтре дефектов нет.';

  // столбики по неделям, по брендам; foot — подписи под столбиком
  function weekBars(pre, line, W, foot) {
    const rows = lineRows(line), at = w => sum(rows.filter(r => r.week === w)), B = brandsNow();
    se(pre + 'WkLegend').replaceChildren(...B.map(b => { const s1 = de('span', 'lg'); s1.append(swatch('', 'b' + b.i), document.createTextNode(b.label)); return s1; }));
    const data = W.map(w => {
      const r = rows.filter(x => x.week === w), prevW = ALLW[ALLW.indexOf(w) - 1];
      return { w, tot: sum(r), per: B.map(b => sum(r.filter(x => b.models.includes(x.model)))), prevW, prev: prevW ? at(prevW) : null };
    });
    const max = Math.max(1, ...data.map(d => d.tot)), box = se(pre + 'WkChart');
    box.replaceChildren();
    box.style.setProperty('--cols', W.length);
    data.forEach((d, i) => {
      const last = i === data.length - 1, col = de('div', 'wcol'), bar = de('div', 'wbar'), st = de('div', 'wst');
      bar.appendChild(de('b', 'wtot' + (last ? ' now' : ''), bt(d.tot)));
      st.style.height = (100 * d.tot / max) * 0.82 + '%';
      d.per.forEach((v, bi) => { if (!v) return; const seg = de('i', 'ws b' + B[bi].i); seg.style.flexGrow = v; st.appendChild(seg); });
      bar.appendChild(st);
      const bodies = bodiesOf(line, d.w), rate = bodies ? pct(100 * d.tot / bodies, 1).replace('+', '').replace(' ', '\u00a0') : '';
      col.append(bar, de('span', 'wlab' + (i >= data.length - 2 ? ' on' : ''), wl(d.w)), ...foot(d, bodies, rate));
      tipOn(box, col, wl(d.w) + ' · шпилек: ' + d.tot, B.map((b, bi) => ['b' + b.i, b.label, d.per[bi]])
        .concat([['', 'объём, кузовов', bodies && bt(bodies)], ['', 'дефектность', rate]]));
      box.appendChild(col);
    });
    return data;
  }

  // ── GA, слайд «Тренд и станции Парето»: 9 недель столбиками, 3 недели по станциям ──
  function gaTrend() {
    const W = weeksBack(9), T = weeksBack(3), name = lname(GA);
    se('gaTitle1').textContent = name + ': тренд ' + span(W) + ' и участки Парето';
    // % — как в Excel и презентации: прирост шпилек к объёму прошлой недели
    weekBars('ga', GA, W, d => {
      if (l.model) return [];
      const p = de('span', 'wpct', '—'), v = d.prevW ? bodiesOf(GA, d.prevW) : 0;
      if (v) {
        const x = 100 * (d.tot - d.prev) / v;
        p.textContent = pct(x, 2).replace(' %', '');
        p.appendChild(de('i', 'pu', ' %'));
        p.classList.add(x > 0 ? 'up' : x < 0 ? 'dn' : 'eq');
      }
      return [p];
    });

    const wc = T[T.length - 1], rows = lineRows(GA).filter(r => W.includes(r.week)), at = (rs, w) => sum(rs.filter(r => r.week === w));
    const t = se('gaBstTable');
    t.replaceChildren();
    setEmpty('gaBstEmpty', rows.length ? '' : noneText(W));
    if (!rows.length) return;
    const list = stationList(rows, rs => T.slice().reverse().map(w => at(rs, w)).concat(sum(rs))).map(c => ({ ...c, v: T.map(w => at(c.rows, w)) }));
    const hr = de('tr');
    hr.appendChild(de('th', 'tl0', l.model ? 'Участок' : 'Бренд · участок'));
    T.forEach(w => hr.appendChild(de('th', 'tw' + (w === wc ? ' now' : ''), wl(w))));
    hr.append(de('th', 'tt', T.length > 1 ? wf(T[T.length - 2]) + ' → ' + wf(wc) : ''), de('th', 'tm', 'Частые виды · ' + wf(wc)));
    const th = de('thead'), tb = de('tbody');
    th.appendChild(hr);
    list.forEach(c => {
      const tr = de('tr'), lab = areaLabel(c, c.v), cur = c.rows.filter(r => r.week === wc), [tx, cls] = trendAt(c.v, wc);
      if (cur.length) lab.appendChild(catsInto(de('small', 'tm2'), cur));        // на телефоне частые виды — под подписью
      tr.appendChild(lab);
      c.v.forEach((v, i) => tr.appendChild(cell(v, T[i] === wc)));
      tr.append(de('td', 'tt ' + cls, tx), catsInto(de('td', 'tm'), cur, true));
      tb.appendChild(tr);
    });
    t.append(th, tb);
  }

  // ── линии по видам дефекта (по неделям и по дням) ──
  const SVGNS = 'http://www.w3.org/2000/svg';
  const sv = (tag, attrs, parent) => { const e = document.createElementNS(SVGNS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); if (parent) parent.appendChild(e); return e; };
  const niceStep = max => { const raw = max / 5, p = 10 ** Math.floor(Math.log10(raw || 1)); for (const k of [1, 2, 2.5, 5, 10]) if (k * p >= raw && Number.isInteger(k * p)) return k * p; return Math.max(1, 10 * p); };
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
  // X — подписи точек (короткая — для узкого экрана), band — [с какой точки, подпись] выделенной недели;
  // v: null — день ещё не наступил, линия до него не идёт
  function lineChart(pre, X, series, band, none, what) {
    const box = se(pre + 'TypChart'), leg = se(pre + 'TypLegend');
    box.replaceChildren(); leg.replaceChildren();
    if (!series.length) { box.appendChild(de('p', 'empty', none)); return; }
    const Wd = Math.max(280, Math.round(box.clientWidth || 520)), H = 300, L = 40, R = 14, T = 16, B = 34, N = X.length;
    const iw = Wd - L - R, ih = H - T - B;
    const max = Math.max(4, ...series.flatMap(s => s.v)), step = niceStep(max), top = Math.ceil(max / step) * step;
    const gap = N > 1 ? (iw - 40) / (N - 1) : iw, small = gap < 46;
    const x = i => N > 1 ? L + 20 + gap * i : L + iw / 2;
    const y = v => T + ih - ih * v / top;
    const svg = sv('svg', { viewBox: `0 0 ${Wd} ${H}`, width: Wd, height: H, role: 'img', class: small ? 'sm' : '',
      'aria-label': what + ': ' + series.map(s => s.K.short + ' ' + s.v.filter(v => v !== null).join(', ')).join('; ') });
    const bx = Math.max(L, x(band[0]) - Math.min(gap, 120) / 2), bw = L + iw - bx;
    sv('rect', { x: bx, y: T - 10, width: bw, height: ih + 10, class: 'band' }, svg);
    if (band[1]) sv('text', { x: bx + bw / 2, y: T + 15, class: 'wk', 'text-anchor': 'middle' }, svg).textContent = band[1];
    for (let v = 0; v <= top + 1e-9; v += step) {
      sv('line', { x1: L, x2: L + iw, y1: y(v), y2: y(v), class: v ? 'grid' : 'base' }, svg);
      sv('text', { x: L - 8, y: y(v) + 4, class: 'tick', 'text-anchor': 'end' }, svg).textContent = bt(Math.round(v * 100) / 100);
    }
    X.forEach((p, i) => { sv('text', { x: x(i), y: H - 8, class: 'wk' + (i >= band[0] ? '' : ' old'), 'text-anchor': 'middle' }, svg).textContent = small ? p.short : p.text; });
    series.forEach(s => {
      const dash = s.K.key === 'Не указано', P = s.v.map((v, i) => [x(i), v === null ? null : y(v)]).filter(p => p[1] !== null);
      const path = sv('path', { d: smooth(P), fill: 'none', stroke: s.K.color, class: 'ln' }, svg);
      if (dash) path.setAttribute('stroke-dasharray', '7 6');
      P.forEach(p => sv('circle', { cx: p[0], cy: p[1], r: small ? 4 : 5.5, fill: s.K.color, class: 'pt' }, svg));
      const li = de('span', 'lg');
      li.append(lineSwatch(s.K.color, dash), document.createTextNode(s.K.short));
      leg.appendChild(li);
    });
    box.appendChild(svg);
    X.forEach((p, i) => {
      if (series[0].v[i] === null) return;
      const hit = sv('rect', { x: x(i) - gap / 2, y: T - 10, width: gap, height: ih + 10 + B, class: 'hit' }, svg);
      tipOn(box, hit, p.title + ' · шпилек: ' + sum(series.map(s => ({ studs: s.v[i] }))), series.map(s => [s.K.color, s.K.short, s.v[i]]));
    });
  }
  const kindsOf = rows => Ui.filter(K => rows.some(r => r.category === K.key));
  const kindLabel = (text, color) => { const td = de('td', 'tl0'); if (color) { const mk = de('i', 'mk'); mk.style.background = color; td.appendChild(mk); } td.appendChild(document.createTextNode(text)); return td; };

  // ── GA, слайд «Виды дефектов»: линии за 9 недель, таблица за 3 ──
  function gaTypes() {
    const W = weeksBack(9), T = weeksBack(3), rows = lineRows(GA).filter(r => W.includes(r.week));
    const val = (rs, WW) => WW.map(w => sum(rs.filter(r => r.week === w)));
    se('gaTitle2').textContent = lname(GA) + ': виды дефектов ' + span(W);
    const kinds = kindsOf(rows).map(K => ({ K, rows: rows.filter(r => r.category === K.key) }));
    lineChart('ga', W.map(w => ({ text: wl(w), short: wl(w), title: wl(w) })), kinds.map(k => ({ K: k.K, v: val(k.rows, W) })),
      [W.length - 1, ''], noneText(W), 'Виды дефектов по неделям');
    const t = se('gaTypTable');
    t.replaceChildren();
    setEmpty('gaTypEmpty', rows.length ? '' : noneText(W));
    if (!rows.length) return;
    const L = T.length, wc = T[L - 1], hr = de('tr'), th = de('thead'), tb = de('tbody');
    hr.appendChild(de('th', 'tl0', 'Вид дефекта'));
    T.forEach(w => hr.appendChild(de('th', 'tw' + (w === wc ? ' now' : ''), wl(w))));
    hr.appendChild(de('th', 'tt', L > 1 ? wf(T[L - 2]) + ' → ' + wf(wc) : ''));
    th.appendChild(hr);
    const list = kinds.map(k => ({ ...k, v: val(k.rows, T) })), tot = val(rows, T);
    const row = (label, color, v, cls) => {
      const tr = de('tr', cls), [tx, c] = cls && L > 1 && v[L - 2] && v[L - 1] ? delta(v[L - 2], v[L - 1]) : trendAt(v, wc);
      tr.append(kindLabel(label, color), ...v.map((x, i) => cell(x, i === L - 1)), de('td', 'tt ' + c, tx));
      tb.appendChild(tr);
    };
    list.forEach(k => row(k.K.short, k.K.color, k.v, ''));
    row('Всего', '', tot, 'tot');
    t.append(th, tb);
  }

  // ── BS, слайд «W51 — 68 шпилек»: 3 недели столбиками, 2 недели по станциям и дням ──
  // шапка таблицы по дням: «W50 | W51» над датами; sums — ещё и столбцы «за неделю» перед днями
  function dayHead(first, G, sums, last) {
    const th = de('thead'), a = de('tr', 'grp'), b = de('tr'), cur = g1 => g1 === G[G.length - 1] ? ' now' : '';
    a.appendChild(de('th', 'tl0')); b.appendChild(de('th', 'tl0', first));
    if (sums) { const x = de('th'); x.colSpan = G.length; a.appendChild(x); G.forEach(g1 => b.appendChild(de('th', 'tw' + cur(g1), wl(g1.w)))); }
    G.forEach(g1 => { const x = de('th', 'gw' + cur(g1)); x.colSpan = g1.days.length; x.appendChild(de('span', '', wl(g1.w))); a.appendChild(x); g1.days.forEach((d, i) => { const c = de('th', 'dd' + (i ? '' : ' d0') + cur(g1), d.slice(8, 10)); c.title = Ro(d); b.appendChild(c); }); });
    if (last) { a.appendChild(de('th', 'tm')); b.appendChild(de('th', 'tm', last)); }
    th.append(a, b);
    return th;
  }
  const dayVals = (rows, G) => G.flatMap(g1 => g1.days.map(d => d > TODAY ? null : sum(rows.filter(r => r.date === d))));
  const dayCells = (v, G, hot) => { let i = 0; return G.flatMap(g1 => g1.days.map((d, j) => { const x = v[i++]; return cell(x, g1 === G[G.length - 1], !!x && x === hot, 'dd' + (j ? '' : ' d0')); })); };
  const bsGroups = () => weeksBack(2).map(w => ({ w, days: daysOf(BS, w) }));
  function bsDays() {
    const W = weeksBack(3), G = bsGroups(), wc = W[W.length - 1], name = lname(BS);
    const data = weekBars('bs', BS, W, (d, bodies, rate) =>
      [de('span', 'wsub', rangeOf(daysOf(BS, d.w))), de('span', 'wsub', bodies ? bt(bodies) + '\u00a0' + plural(bodies, 'кузов', 'кузова', 'кузовов') + ' · ' + rate : '')]);
    const cur = data[data.length - 1].tot;
    se('bsTitle1').textContent = name + ': ' + wl(wc) + ' — ' + bt(cur) + ' ' + plural(cur, 'шпилька', 'шпильки', 'шпилек');
    const rows = lineRows(BS).filter(r => G.some(g1 => g1.w === r.week)), t = se('bsDayTable');
    t.replaceChildren();
    setEmpty('bsDayEmpty', rows.length ? '' : noneText(G.map(g1 => g1.w)));
    if (!rows.length) return;
    const list = stationList(rows, rs => G.slice().reverse().map(g1 => sum(rs.filter(r => r.week === g1.w)))).map(c => ({ ...c, v: dayVals(c.rows, G) }));
    const hot = worst(list.flatMap(c => c.v)), tot = dayVals(rows, G), tb = de('tbody');
    list.forEach(c => {
      const now = c.rows.filter(r => r.week === wc), tr = de('tr'), lab = areaLabel(c, [sum(c.rows) - sum(now), sum(now)]);
      if (now.length) lab.appendChild(catsInto(de('small', 'tm2'), now));
      tr.append(lab, ...dayCells(c.v, G, hot), catsInto(de('td', 'tm'), now, true));
      tb.appendChild(tr);
    });
    const tr = de('tr', 'tot');
    tr.append(de('td', 'tl0', 'Всего'), ...dayCells(tot, G), de('td', 'tm'));
    tb.appendChild(tr);
    t.append(dayHead(l.model ? 'Участок' : 'Модель · участок', G, false, 'Частые виды · ' + wf(wc)), tb);
    t.parentElement.scrollLeft = t.parentElement.scrollWidth;            // на телефоне — сразу свежая неделя, прошлая левее
  }

  // ── BS, слайд «Виды дефектов по дням»: линии по дням 2 недель, таблица — виды и бренды по дням ──
  function bsTypes() {
    const G = bsGroups(), W = G.map(g1 => g1.w), rows = lineRows(BS).filter(r => W.includes(r.week)), days = G.flatMap(g1 => g1.days);
    se('bsTitle2').textContent = lname(BS) + ': виды дефектов по дням';
    const kinds = kindsOf(rows).map(K => ({ K, rows: rows.filter(r => r.category === K.key) }));
    lineChart('bs', days.map(d => ({ text: Ro(d), short: d.slice(8, 10), title: Ro(d) })), kinds.map(k => ({ K: k.K, v: dayVals(k.rows, G) })),
      [days.length - G[G.length - 1].days.length, wl(W[W.length - 1])], noneText(W), 'Виды дефектов по дням');
    const t = se('bsTypTable');
    t.replaceChildren();
    setEmpty('bsTypEmpty', rows.length ? '' : noneText(W));
    se('bsTypNote').textContent = rows.length ? G.map(g1 => wl(g1.w) + ' — ' + rangeOf(g1.days)).join(' · ') : '';
    if (!rows.length) return;
    const line = (label, color, rs) => ({ label, color, w: W.map(w => sum(rs.filter(r => r.week === w))), d: dayVals(rs, G) });
    const byKind = kinds.map(k => line(k.K.short, k.K.color, k.rows));
    const tb = de('tbody');
    const put = (list, cls, hot) => list.forEach(x => {
      const tr = de('tr', cls);
      tr.append(kindLabel(x.label, x.color), ...x.w.map((v, i) => cell(v, i === W.length - 1)), ...dayCells(x.d, G, hot));
      tb.appendChild(tr);
    });
    put(byKind, '', worst(byKind.flatMap(x => x.d)));
    if (!l.model) {
      const sec = de('tr', 'sec'), sh = de('th', 'tl0', 'Бренд');
      sh.colSpan = 1 + W.length + days.length;
      sec.appendChild(sh); tb.appendChild(sec);
      const byBrand = BRANDS.map(b => line(b.label, '', rows.filter(r => b.models.includes(r.model))));
      put(byBrand, '');
    }
    put([line('Всего', '', rows)], 'tot');
    t.append(dayHead('Вид дефекта', G, true, ''), tb);
  }

  // записи без участка (у оператора не указан) — ни в GA, ни в BS: сказать, сколько их, а не терять молча
  function noLine() {
    const W = weeksBack(9), k = sum(F().filter(r => !SRC[r.source] && W.includes(r.week)));
    se('noLine').hidden = !k;
    se('noLine').textContent = k ? 'Ещё ' + bt(k) + ' ' + plural(k, 'шпилька', 'шпильки', 'шпилек') + ' за ' + span(W) + ' без участка — в ' + lname(GA) + ' и ' + lname(BS) + ' не вошли. Участок оператора ставят в «Пользователях».' : '';
  }
  let typW = 0;                                             // на вкладке GA или BS виден только один из двух графиков
  const typSize = new ResizeObserver(() => { const w = Math.round(se('gaTypChart').clientWidth || se('bsTypChart').clientWidth); if (w && Math.abs(w - typW) > 8) { typW = w; gaTypes(); bsTypes(); } });
  ['gaTypChart', 'bsTypChart'].forEach(id => typSize.observe(se(id)));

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
    se('ptsNote').textContent = '% — доля во всех дефектах ' + wf(wc) + (l.model ? ' у ' + fullName(l.model) + (l.area ? ' · ' + l.area : '') : '') + ' · нажмите на точку — шпилька на 3D и её карточка';
  }

  // ── «<бренд> · по станциям и точкам»: модель на 3D, 2 недели ──
  function modelPoints() {
    if (!l.model) return;                                  // на «Все» блок скрыт: номера у кузовов повторяются
    const W = weeksBack(2), wc = W[W.length - 1], wp = W.length > 1 ? W[0] : null;
    const b = brandOf(l.model), p0 = modelOf(l.model);
    se('ptabTitle').textContent = (p0.brand || b.key || l.model) + ' ' + LBL(l.model) + (l.area ? ' · ' + l.area : '') + ' · по участкам и точкам · шпилек за неделю';
    const rows = F().filter(r => W.includes(r.week));
    const t = se('ptabTable');
    t.replaceChildren();
    if (!rows.length) { se('ptabEmpty').hidden = false; se('ptabEmpty').textContent = 'За ' + W.map(wl).join(' и ') + ' у ' + LBL(l.model) + (l.area ? ' · ' + l.area : '') + ' в выбранном фильтре дефектов нет.'; return; }
    se('ptabEmpty').hidden = true;
    const val = rs => [wp ? sum(rs.filter(r => r.week === wp)) : 0, sum(rs.filter(r => r.week === wc))];
    const byLoc = new Map();
    rows.forEach(r => { if (!byLoc.has(r.location)) byLoc.set(r.location, []); byLoc.get(r.location).push(r); });
    const locs = [...byLoc.entries()].sort((a, c) => sum(c[1]) - sum(a[1]));
    const main = locs.slice(0, 2), rest = locs.slice(2);
    const lines = [];                                     // [подпись, [W-1, W], вид строки, номер шпильки]
    main.forEach(([loc, rs]) => {
      lines.push([stn(loc), val(rs), 'st']);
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
    if (rest.length) lines.push(['Прочие участки', val(rest.flatMap(([, rs]) => rs)), 'st']);
    const tot = val(rows);
    const hr = de('tr');
    hr.appendChild(de('th', 'tl0', 'Участок · №'));
    if (wp) hr.appendChild(de('th', 'tw', wl(wp)));
    hr.appendChild(de('th', 'tw now', wl(wc)));
    hr.appendChild(de('th', 'tt', wp ? wf(wp) + ' → ' + wf(wc) : ''));
    const th = de('thead'); th.appendChild(hr);
    const tb = de('tbody');
    const row = (label, v, kind, no) => {
      const tr = de('tr', kind);
      const td = de('td', 'tl0');
      if (no != null) { const a = de('button', 'lnk', label); a.type = 'button'; a.title = 'Показать шпильку на 3D'; a.onclick = () => Mr(no); td.appendChild(a); } else td.textContent = label;
      tr.appendChild(td);
      if (wp) tr.appendChild(cell(v[0], false));
      tr.appendChild(cell(v[1], true));
      const [tx, cls] = trend(v[0], v[1], wc);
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

  // ── «Дефектные шпильки на кузове» ──
  function zs() {
    if (!l.model) return;
    const p = se('studList');
    p.replaceChildren();
    se('studsTitle').textContent = 'Дефектные шпильки на кузове' + (l.area ? ' · ' + l.area : '');
    const S = Ne(), C = n.studs[l.model] || {};
    const list = [...S.entries()].map(([no, rs]) => ({ no, rs, part: (C[no] || [])[0] || (rs.find(r => r.part) || {}).part || '' }))
      .sort((a, b) => b.rs.length - a.rs.length || String(a.no).localeCompare(String(b.no), 'ru', { numeric: true }));
    if (!list.length) { p.appendChild(de('p', 'empty', (l.area ? 'На участке ' + l.area : 'У этой модели') + ' нет дефектных шпилек с номером в выбранном фильтре.')); return; }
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
    const st = [...new Set(N.map(r => stn(r.location)))].join(', ');
    card.appendChild(de('p', 'note', 'Схема: ' + (S[2] || '—') + (st ? ' · участок: ' + st : '') + ' · всего записей: ' + N.length));
    const hist = de('div', 'hist');
    N.forEach(r => {
      const d = de('div');
      if (!g(r) || !chosen(r) || !TABS[l.tab](r)) d.className = 'off';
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

  function qi() { foldView(); gaTrend(); gaTypes(); bsDays(); bsTypes(); noLine(); repeatPoints(); modelPoints(); zs(); Fs(); push(); }

  // ушли на «Записать» — 3D выгружаем: память телефона нужна камере; вернулись — тот же кузов и участок
  function sleep() {
    if (!l.model) return;
    clearTimeout(goT);
    want = l.model;
    openUrl('about:blank');
  }
  function wake() { if (want) load3d(); }
  // выбранное в журнале
  function set(f) {
    if (f.tab !== l.tab) l.selected = null;
    Object.assign(l, f);
    qi();
  }
  // записи — полями журнала: сверху их считают те же функции, что и строки таблицы
  const forLog = r => ({ line: r.source, supplier: r.supplier, category: r.cat, category_label: r.cat, probable_source_label: r.psrc, qty: r.studs, day: r.date });
  const rows = whole => (whole ? n.rows : n.rows.filter(r => inBody(r) && inArea(r))).map(forLog);
  pins();
  return { load, set, rows, sleep, wake };
};
