/* «Шпильки» → «Журнал»: таблица, фильтры, карточка записи и разбор. Общее состояние — в studs.js. */
'use strict';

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
