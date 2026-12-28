/* «Шпильки»: картинки схем, модели из QR, вкладки, события и запуск. Подключается последним (после studs.js и studs-log.js). */
'use strict';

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
  // «Отчёты»: выбрали пункт или нажали мимо — список закрывается
  $('repMenu').addEventListener('click', e => { if (e.target.closest('button')) $('repMenu').open = false; });
  document.addEventListener('click', e => { if (!$('repMenu').contains(e.target)) $('repMenu').open = false; });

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
  $('repMenu').hidden = !C.can_tools;                    // как и удаление — по доступу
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
window.StudsQR = { vinFromText: QrRead.vinFromText, readQr: QrRead.read };

if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
else init();
