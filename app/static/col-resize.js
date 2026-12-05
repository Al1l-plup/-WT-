/* Ширина колонок таблицы-списка на телефоне: палец тянет границу между заголовками колонок.
 *
 * Таблица на телефоне — table-layout:fixed во всю ширину экрана (вбок не листается, иначе телефон
 * уменьшает всю страницу). Поэтому граница меняет две соседние колонки: левая шире — правая уже на
 * столько же, сумма та же. Касание без сдвига — обычное нажатие (сортировка по заголовку и т.п.);
 * вертикальное движение листает список, как раньше.
 *
 * Ширины хранятся в localStorage — навсегда на этом телефоне, у каждого человека свои. Отдельно для
 * каждого набора видимых колонок: стоя и лёжа, на разных вкладках колонки разные — и ширины тоже.
 * Без хранилища (приватный режим) всё работает, только ширины не запоминаются.
 *
 *   ColResize.attach(table, { key: 'defects', enabled: mediaQueryList })  — после каждой отрисовки шапки
 *   ColResize.reset('defects')                                           — вернуть ширины по умолчанию (CSS)
 *   ColResize._split(widths, i, dx, min)                                 — расчёт границы (для тестов)
 */
(function () {
  'use strict';
  const STORE = 'wt-colw:v1';
  const MIN = 24;            // уже — колонку не прочитать и границу не поймать пальцем
  const SLOP = 6;            // сдвиг меньше — это нажатие, а не перетаскивание
  const entries = [];        // {table, opts}

  // Граница i — между колонками i и i+1: левая +dx, правая −dx, обе не уже min.
  function split(widths, i, dx, min) {
    const out = widths.slice();
    const l = widths[i], r = widths[i + 1];
    if (l === undefined || r === undefined || l + r < 2 * min) return out;
    const d = Math.max(min - l, Math.min(dx, r - min));
    out[i] = l + d;
    out[i + 1] = r - d;
    return out;
  }

  function readAll() {
    try { return JSON.parse(localStorage.getItem(STORE) || '{}') || {}; } catch { return {}; }
  }
  function writeAll(all) {
    try { localStorage.setItem(STORE, JSON.stringify(all)); } catch { /* нет хранилища — не запоминаем */ }
  }

  const isOn = e => (typeof e.opts.enabled === 'function' ? e.opts.enabled() : !!(e.opts.enabled && e.opts.enabled.matches));
  const headCells = table => (table.tHead && table.tHead.rows[0] ? [...table.tHead.rows[0].cells] : []);
  const colKey = (th, i) => th.dataset.col || (th.classList.contains('rn') ? 'rn' : 'c' + i);
  const visibleCells = table => headCells(table).filter(th => getComputedStyle(th).display !== 'none');
  const sigOf = cells => cells.map((th, i) => colKey(th, i)).join('|');

  function apply(e) {
    const { table, opts } = e;
    const all = headCells(table);
    all.forEach(th => { th.style.width = ''; th.querySelectorAll('.cr-h').forEach(h => h.remove()); });
    const on = isOn(e);
    table.classList.toggle('cr-on', on);
    if (!on) return;
    const cells = visibleCells(table);
    const saved = ((readAll()[opts.key] || {})[sigOf(cells)]) || null;
    if (saved && cells.every((th, i) => saved[colKey(th, i)] > 0)) {
      cells.forEach((th, i) => { th.style.width = saved[colKey(th, i)] + '%'; });
    }
    // у каждой границы — две половинки по 12px: справа в левом заголовке и слева в правом
    // (вылезти за свой заголовок нельзя: у ячейки overflow:hidden)
    cells.forEach((th, i) => {
      if (i > 0) th.appendChild(handle(e, i - 1, 'cr-l'));
      if (i < cells.length - 1) th.appendChild(handle(e, i, 'cr-r'));
    });
  }

  function handle(e, b, side) {
    const h = document.createElement('span');
    h.className = 'cr-h ' + side;
    h.dataset.b = String(b);
    h.setAttribute('aria-hidden', 'true');
    h.addEventListener('pointerdown', ev => startDrag(e, b, ev));
    return h;
  }

  function startDrag(e, b, ev) {
    if (!isOn(e) || (ev.pointerType === 'mouse' && ev.button !== 0)) return;
    const { table } = e;
    const cells = visibleCells(table);
    const start = cells.map(th => th.getBoundingClientRect().width);
    const x0 = ev.clientX, target = ev.currentTarget, id = ev.pointerId;
    let dragging = false, widths = start;

    const mark = act => table.querySelectorAll(`.cr-h[data-b="${b}"]`).forEach(h => h.classList.toggle('cr-act', act));
    const move = m => {
      if (m.pointerId !== id) return;
      const dx = m.clientX - x0;
      if (!dragging) {
        if (Math.abs(dx) < SLOP) return;
        dragging = true;
        try { target.setPointerCapture(id); } catch { /* палец уже отпущен */ }
        document.documentElement.classList.add('cr-dragging');
        mark(true);
      }
      m.preventDefault();
      widths = split(start, b, dx, MIN);
      cells.forEach((th, i) => { th.style.width = widths[i] + 'px'; });
    };
    const end = u => {
      if (u.pointerId !== id) return;
      target.removeEventListener('pointermove', move);
      target.removeEventListener('pointerup', end);
      target.removeEventListener('pointercancel', end);
      document.removeEventListener('pointermove', move);
      document.removeEventListener('pointerup', end);
      document.removeEventListener('pointercancel', end);
      if (!dragging) return;
      document.documentElement.classList.remove('cr-dragging');
      mark(false);
      save(e, cells, widths);
      // нажатие после перетаскивания — не сортировка и не открытие строки
      const stop = c => { c.stopPropagation(); c.preventDefault(); };
      table.addEventListener('click', stop, { capture: true, once: true });
      setTimeout(() => table.removeEventListener('click', stop, { capture: true }), 400);
    };
    // до захвата указателя события идут документу, после — элементу: слушаем оба
    target.addEventListener('pointermove', move);
    target.addEventListener('pointerup', end);
    target.addEventListener('pointercancel', end);
    document.addEventListener('pointermove', move, { passive: false });
    document.addEventListener('pointerup', end);
    document.addEventListener('pointercancel', end);
  }

  function save(e, cells, widths) {
    const sum = widths.reduce((a, w) => a + w, 0);
    if (!(sum > 0)) return;
    const pct = {};
    cells.forEach((th, i) => {
      const p = Math.round(widths[i] / sum * 1000) / 10;
      pct[colKey(th, i)] = p;
      th.style.width = p + '%';
    });
    const all = readAll();
    all[e.opts.key] = all[e.opts.key] || {};
    all[e.opts.key][sigOf(cells)] = pct;
    writeAll(all);
  }

  function live() {
    for (let i = entries.length - 1; i >= 0; i--) if (!entries[i].table.isConnected) entries.splice(i, 1);
    return entries;
  }

  function attach(table, opts) {
    if (!table || !opts || !opts.key) return;
    let e = live().find(x => x.table === table);
    if (!e) {
      e = { table, opts };
      entries.push(e);
      if (opts.enabled && opts.enabled.addEventListener && !opts.enabled.__crBound) {
        opts.enabled.__crBound = true;
        opts.enabled.addEventListener('change', () => live().forEach(apply));
      }
    } else e.opts = opts;
    apply(e);
  }

  function reset(key) {
    const all = readAll();
    delete all[key];
    writeAll(all);
    live().filter(e => e.opts.key === key).forEach(apply);
  }

  // поворот телефона: видимые колонки другие — свои ширины
  let rt = 0;
  window.addEventListener('resize', () => { clearTimeout(rt); rt = setTimeout(() => live().forEach(apply), 150); });

  if (typeof document !== 'undefined' && document.head && !document.getElementById('cr-style')) {
    const s = document.createElement('style');
    s.id = 'cr-style';
    // :where — нулевая специфичность: страница может закрепить шапку (position:sticky), это тоже годится
    s.textContent =
      ':where(table.cr-on) thead th{position:relative}' +
      'table.cr-on thead th + th{box-shadow:inset 1px 0 0 var(--border,#30363d)}' +
      '.cr-h{position:absolute;top:0;bottom:0;width:12px;z-index:3;touch-action:pan-y;cursor:col-resize}' +
      '.cr-h.cr-l{left:0}.cr-h.cr-r{right:0}' +
      '.cr-h.cr-act{background:color-mix(in srgb,var(--accent,#2f81f7) 45%,transparent)}' +
      'html.cr-dragging,html.cr-dragging *{cursor:col-resize !important;user-select:none;-webkit-user-select:none}';
    document.head.appendChild(s);
  }

  window.ColResize = { attach, reset, _split: split };
})();
