/* Фильтр колонки таблицы — как автофильтр Редактора и шапка доски «Дефекты»: сортировка ↑ / ↓,
 * поиск значения, галочки, «Применить / Отмена / Сброс». На компьютере — окошко под кнопкой ▾,
 * на телефоне — панель у нижнего края экрана (поверх затемнения, кнопки от 44px).
 *
 *   ColFilter.open(button, { values, selected, num, mobile, onApply, onSort })
 *     values   — значения колонки (строки); '' показывается как «(Пустые)»
 *     selected — Set выбранных значений или null (выбраны все — фильтра нет)
 *     onApply(set | null) — null: выбраны все или «Сброс»; onSort(1 | -1)
 *   ColFilter.close()
 *   ColFilter.compare(a, b, num, dir) — натуральное сравнение: числа — числами, текст — по-русски;
 *     пустые всегда в конце, при любом направлении
 *
 * Стили — классы .cf-* на странице (сейчас studs.html). Подключён в «Шпильки → Журнал»;
 * у доски «Дефекты» такой же код свой (defects.html) — перевести её на этот модуль отдельной задачей.
 */
(function () {
  'use strict';
  const esc = s => String(s).replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const label = v => v === '' ? '(Пустые)' : v;

  function compare(a, b, num, dir) {
    a = a == null ? '' : String(a); b = b == null ? '' : String(b);
    if (a === '' || b === '') return a === b ? 0 : (a === '' ? 1 : -1);
    let r;
    if (num) { const x = parseFloat(a), y = parseFloat(b); if (!isNaN(x) && !isNaN(y) && x !== y) r = x - y; }
    if (r === undefined) r = a.localeCompare(b, 'ru', { numeric: true, sensitivity: 'base' });
    return (dir === -1 ? -1 : 1) * r;
  }

  let open_ = null;   // {pop, back, onKey, onDown}

  function close() {
    if (!open_) return;
    open_.pop.remove();
    if (open_.back) open_.back.remove();
    document.removeEventListener('keydown', open_.onKey);
    if (open_.onDown) document.removeEventListener('mousedown', open_.onDown);
    open_ = null;
  }

  function open(btn, o) {
    close();
    const vals = o.values || [], cur = o.selected || null, mob = !!o.mobile;
    const pop = document.createElement('div');
    pop.className = 'cf-pop' + (mob ? ' mob' : '');
    pop.setAttribute('role', 'dialog');
    pop.setAttribute('aria-label', 'Фильтр колонки');
    pop.innerHTML =
      `<div class="cf-sort"><button type="button" data-sort="1">${o.num ? '0 → 9' : 'А → Я'} ↑</button>` +
      `<button type="button" data-sort="-1">${o.num ? '9 → 0' : 'Я → А'} ↓</button></div>` +
      '<input class="cf-search" type="search" placeholder="Поиск значения…" autocomplete="off" aria-label="Поиск значения">' +
      '<label class="cf-all"><input type="checkbox"> (Выделить все)</label>' +
      '<div class="cf-list">' + vals.map(v =>
        `<label class="cf-item"><input type="checkbox"${!cur || cur.has(v) ? ' checked' : ''}> ${esc(label(v))}</label>`).join('') +
      '</div>' + (vals.length ? '' : '<div class="cf-empty">Нет значений</div>') +
      '<div class="cf-actions"><button type="button" class="cf-ok">Применить</button>' +
      '<button type="button" class="cf-cancel">Отмена</button><button type="button" class="cf-clear">Сброс</button></div>';
    document.body.appendChild(pop);
    const st = { pop, back: null, onKey: e => { if (e.key === 'Escape') close(); }, onDown: null };
    if (mob) {
      pop.style.height = pop.offsetHeight + 'px';   // при поиске высота не меняется: «Применить» остаётся на месте
      st.back = document.createElement('div');
      st.back.className = 'cf-back';
      st.back.addEventListener('click', close);
      document.body.insertBefore(st.back, pop);
    } else {
      const r = btn.getBoundingClientRect();
      pop.style.left = Math.max(6, Math.min(r.left, window.innerWidth - pop.offsetWidth - 8)) + 'px';
      pop.style.top = Math.max(6, Math.min(r.bottom + 4, window.innerHeight - pop.offsetHeight - 8)) + 'px';
      // нажали мимо окошка — закрыть (на телефоне это делает затемнение)
      st.onDown = e => { if (!pop.contains(e.target) && e.target !== btn) close(); };
      document.addEventListener('mousedown', st.onDown);
    }
    document.addEventListener('keydown', st.onKey);
    open_ = st;

    const list = pop.querySelector('.cf-list'), search = pop.querySelector('.cf-search');
    const all = pop.querySelector('.cf-all input');
    const items = [...list.querySelectorAll('.cf-item')];
    const shown = () => items.filter(it => it.style.display !== 'none');
    const sync = () => {
      const v = shown(), on = v.filter(it => it.firstElementChild.checked).length;
      all.checked = on > 0 && on === v.length;
      all.indeterminate = on > 0 && on < v.length;
    };
    sync();
    if (!mob) search.focus();
    search.addEventListener('input', () => {
      const q = search.value.trim().toLowerCase();
      items.forEach((it, i) => { it.style.display = label(vals[i]).toLowerCase().includes(q) ? '' : 'none'; });
      sync();
    });
    all.addEventListener('change', () => shown().forEach(it => { it.firstElementChild.checked = all.checked; }));
    list.addEventListener('change', sync);
    const done = fn => { close(); fn(); };
    pop.querySelector('.cf-ok').addEventListener('click', () => {
      const picked = new Set(vals.filter((v, i) => items[i].firstElementChild.checked));
      done(() => o.onApply(picked.size === vals.length ? null : picked));
    });
    pop.querySelector('.cf-cancel').addEventListener('click', () => { close(); if (mob) btn.focus({ preventScroll: true }); });
    pop.querySelector('.cf-clear').addEventListener('click', () => done(() => o.onApply(null)));
    pop.querySelectorAll('.cf-sort button').forEach(b => b.addEventListener('click', () => done(() => o.onSort(+b.dataset.sort))));
  }

  window.ColFilter = { open, close, compare };
})();
