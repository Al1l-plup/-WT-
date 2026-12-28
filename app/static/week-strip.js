/* «Лента недель» — выбор периода: столбик на каждую неделю (высота и число — сколько дефектов), точные дни —
 * «Свои даты» (на компьютере календарь, на телефоне два колёсика, «с» и «по»). Стоит в «Шпильки» → «Журнал» — над таблицей и над аналитикой (просьба 2026-12-22).
 *
 *   const strip = WeekStrip.create(host, { onChange(from, to) {…}, preset });
 *   strip.set({ days: {'2026-12-16': 19, …}, first, today, from, to });   // можно часть полей
 *
 * from / to — дни YYYY-MM-DD, пустые — весь журнал. Выбранный период хранит страница: лента сообщает о нажатии
 * (onChange), страница применяет его и возвращает через set. first — с какого дня показывать недели (не задан — с
 * первого дня в days). Кнопки, которые уже лежат в host в .ws-btns («Сегодня» и другие), остаются между «Все» и
 * «Свои даты»; preset(p) — дни кнопки с data-p, [from, to]: по ним видно, что выбрана она.
 *
 * Нажатия: неделя → только она; вторая неделя → период между ними; следующая → снова одна; ещё раз по единственной
 * выбранной → весь журнал. Стили — week-strip.css, цвета — переменные страницы.
 */
(function () {
  'use strict';
  const DAY = 864e5, MAX_WEEKS = 104;
  const WD = ['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];
  const MONTHS = ['янв', 'фев', 'мар', 'апр', 'мая', 'июн', 'июл', 'авг', 'сен', 'окт', 'ноя', 'дек'];

  // ── счёт дней: только UTC, чтобы часовой пояс и перевод часов не сдвигали день ──
  const ms = d => Date.parse(d + 'T00:00:00Z');
  const iso = t => new Date(t).toISOString().slice(0, 10);
  const add = (d, n) => iso(ms(d) + n * DAY);
  const pad = n => String(n).padStart(2, '0');

  // неделя дня: ISO-номер, понедельник и воскресенье
  function weekOf(day) {
    const from = add(day, -((new Date(ms(day)).getUTCDay() + 6) % 7)), thu = add(from, 3);
    const n = 1 + Math.floor((ms(thu) - Date.UTC(+thu.slice(0, 4), 0, 1)) / DAY / 7);
    return { key: thu.slice(0, 4) + '-W' + pad(n), from, to: add(from, 6) };
  }
  // недели подряд, старые — первыми; не больше двух лет
  function weeks(first, today) {
    const last = weekOf(today).from, oldest = add(last, -7 * MAX_WEEKS), out = [];
    let d = weekOf(first && first < today ? first : today).from;
    if (d < oldest) d = oldest;
    for (; d <= last; d = add(d, 7)) out.push(weekOf(d));
    return out;
  }
  // понедельник недели '2026-W52'
  const mondayOf = key => { const jan4 = key.slice(0, 4) + '-01-04'; return add(weekOf(jan4).from, 7 * (+key.slice(6) - 1)); };
  const whole = (from, to) => !!from && !!to && weekOf(from).from === from && weekOf(to).to === to;

  // что выбрано после нажатия на неделю w
  function next(from, to, w) {
    if (whole(from, to) && add(from, 6) === to) {                      // выбрана ровно одна неделя
      if (from === w.from) return ['', ''];
      return [from < w.from ? from : w.from, to > w.to ? to : w.to];
    }
    return [w.from, w.to];
  }

  const dm = d => d.slice(8, 10) + '.' + d.slice(5, 7);
  // «W51», «W49–W51», «16.12», «16.12–18.12»; разные годы — с годом
  function label(from, to) {
    if (!from && !to) return '';
    if (whole(from, to)) {
      const a = weekOf(from).key, b = weekOf(to).key, y = a.slice(0, 4) !== b.slice(0, 4);
      const name = k => k.slice(5) + (y ? "'" + k.slice(2, 4) : '');
      return a === b ? name(a) : name(a) + '–' + name(b);
    }
    if (!from || !to) return from ? 'с ' + dm(from) : 'по ' + dm(to);
    const y = from.slice(0, 4) !== to.slice(0, 4), name = d => dm(d) + (y ? '.' + d.slice(0, 4) : '');
    return from === to ? name(from) : name(from) + '–' + name(to);
  }
  const count = (days, from, to) => Object.keys(days).reduce((n, d) => n + ((!from || d >= from) && (!to || d <= to) ? days[d] : 0), 0);
  function plural(n, one, few, many) {
    const a = Math.abs(n) % 100, b = a % 10;
    return a > 10 && a < 20 ? many : b === 1 ? one : b >= 2 && b <= 4 ? few : many;
  }

  // ── колёсики «Свои даты» ──
  // дни подряд от первой записи до сегодня, не больше двух лет
  function dayList(first, today) {
    const oldest = add(weekOf(today).from, -7 * MAX_WEEKS), out = [];
    let d = first && first < today ? first : today;
    if (d < oldest) d = oldest;
    for (; d <= today; d = add(d, 1)) out.push(d);
    return out;
  }
  // на чём стоят, когда открыли: выбранный период; не выбран — эта неделя по сегодня
  function wheelStart(from, to, list) {
    const lo = list[0], hi = list[list.length - 1], fit = d => (d < lo ? lo : d > hi ? hi : d);
    const b = fit(to || hi), a = fit(from || (to ? lo : weekOf(hi).from));
    return [a > b ? b : a, b];
  }
  // «с» позже «по» не бывает: крутят колёсико moved (0 — «с», 1 — «по»), второе едет следом
  const push = (from, to, moved) => (from <= to ? [from, to] : moved ? [to, to] : [from, from]);
  const dayName = (d, today) => WD[new Date(ms(d)).getUTCDay()] + ', ' + +d.slice(8) + ' ' + MONTHS[+d.slice(5, 7) - 1]
    + (d.slice(0, 4) === today.slice(0, 4) ? '' : ' ' + d.slice(0, 4));

  // ── календарь «Свои даты» ──
  const MONTH = ['Январь', 'Февраль', 'Март', 'Апрель', 'Май', 'Июнь', 'Июль', 'Август', 'Сентябрь', 'Октябрь', 'Ноябрь', 'Декабрь'];
  const addMonth = (m, n) => iso(Date.UTC(+m.slice(0, 4), +m.slice(5, 7) - 1 + n, 1)).slice(0, 7);
  // клетки месяца «2026-12» с понедельника; пустые — ''. Всегда шесть строк, чтобы окошко не прыгало
  function monthDays(m) {
    const first = m + '-01', skip = (new Date(ms(first)).getUTCDay() + 6) % 7;
    return Array.from({ length: 42 }, (_, i) => { const d = add(first, i - skip); return d.slice(0, 7) === m ? d : ''; });
  }
  // нажали день d: первый → последний → снова первый
  const tap = (a, b, d) => (a && !b ? (d < a ? [d, a] : [a, d]) : [d, '']);

  // ── на странице ──
  const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text !== undefined) e.textContent = text; return e; };
  const btn = (cls, text) => { const b = el('button', cls, text); b.type = 'button'; return b; };
  const full = (from, to) => (from === to ? '' : dm(from) + '–') + dm(to) + '.' + to.slice(0, 4);
  const defects = n => n + ' ' + plural(n, 'дефект', 'дефекта', 'дефектов');

  let made = 0;
  function create(host, opts) {
    const uid = ++made;
    const S = { days: {}, first: '', today: iso(Date.now() - new Date().getTimezoneOffset() * 6e4), from: '', to: '' };
    let shown = '', placed = false;
    host.classList.add('ws');
    const scroll = el('div', 'ws-scroll'), cap = el('div', 'ws-cap');
    const btns = host.querySelector('.ws-btns') || el('div', 'ws-btns');
    const all = btn('ws-b', 'Все'), own = btn('ws-b', 'Свои даты'), cal = el('div', 'ws-cal');
    scroll.setAttribute('role', 'group');
    scroll.setAttribute('aria-label', 'Недели');
    cap.setAttribute('aria-live', 'polite');
    cal.hidden = true;
    cal.setAttribute('role', 'dialog');
    cal.setAttribute('aria-label', 'Свои даты');
    own.setAttribute('aria-expanded', 'false');
    all.title = 'Весь журнал, все недели';
    btns.prepend(all);
    btns.append(own);
    btns.dataset.liquid = '';                         // выбранный период — «жидкий» ползунок (static/liquid.js)
    const foot = el('div', 'ws-foot');
    foot.append(btns, cap, cal);
    host.append(scroll, foot);
    if (window.Liquid) window.Liquid.attach(btns);

    const pick = (from, to) => { S.from = from; S.to = to; draw(); opts.onChange(from, to); };
    const within = (a, b) => (!S.from || b >= S.from) && (!S.to || a <= S.to);

    function drawBars() {
      const first = S.first || Object.keys(S.days).sort()[0] || '', W = weeks(first, S.today);
      const n = W.map(w => count(S.days, w.from, w.to)), max = Math.max(1, ...n), dated = !!(S.from || S.to);
      const focus = scroll.contains(document.activeElement) && document.activeElement.dataset.w, left = scroll.scrollLeft;
      scroll.replaceChildren(...W.map((w, i) => {
        const b = btn('ws-w'), bar = el('span', 'ws-bar'), fill = el('i');
        const on = dated && within(w.from, w.to), part = on && !((!S.from || S.from <= w.from) && (!S.to || S.to >= w.to));
        b.dataset.w = w.key;
        b.classList.toggle('on', on);
        b.classList.toggle('part', part);
        b.setAttribute('aria-pressed', String(on));
        fill.style.height = n[i] ? `max(2px, calc(var(--ws-h) * ${(n[i] / max).toFixed(3)}))` : '0px';   // --ws-h — самый большой столбик
        bar.append(el('span', 'ws-n', n[i]), fill);
        b.append(bar, el('span', 'ws-k', w.key.slice(5)), el('span', 'ws-d', dm(w.from)));
        b.title = `${w.key.slice(5)} · ${full(w.from, w.to)} · ${defects(n[i])}${w.to >= S.today ? ' · неделя ещё идёт' : ''}`;
        b.setAttribute('aria-label', b.title);
        b.onclick = () => { closeCal(); pick(...next(S.from, S.to, w)); };
        return b;
      }));
      scroll.scrollLeft = left;
      if (focus) { const b = scroll.querySelector(`[data-w="${focus}"]`); if (b) b.focus({ preventScroll: true }); }
      const sig = W.length + '|' + S.from + '|' + S.to;
      if (sig !== shown) { shown = sig; placed = false; }
      place();
    }
    // выбранная (или последняя) неделя — на виду; пока лента спрятана, ширины нет — ждём, когда её откроют
    function place() {
      if (placed || !scroll.clientWidth) return;
      placed = true;
      const on = scroll.querySelectorAll('.ws-w.on'), a = on[0], b = on[on.length - 1] || scroll.lastElementChild;
      if (!b) return;
      const x = scroll.getBoundingClientRect().left - scroll.scrollLeft;
      const left = (a || b).getBoundingClientRect().left - x, right = b.getBoundingClientRect().right - x;
      if (right > scroll.scrollLeft + scroll.clientWidth) scroll.scrollLeft = right - scroll.clientWidth;
      else if (left < scroll.scrollLeft) scroll.scrollLeft = left;
    }
    if (window.ResizeObserver) new ResizeObserver(place).observe(scroll);

    // подпись рядом с кнопками, две короткие строки: какой период и сколько дефектов; как выбирать — при наведении
    function drawCap() {
      const week = whole(S.from, S.to), all = !S.from && !S.to, name = all ? 'Все недели' : label(S.from, S.to);
      const text = (week ? `${dm(S.from)}–${dm(S.to)} · ` : '') + defects(count(S.days, S.from, S.to));
      cap.replaceChildren(el('b', '', name), el('span', '', text));
      cap.title = `${name} · ${text}`;
      scroll.title = 'Нажмите на неделю. Вторая неделя — период между ними';
    }

    // ── «Свои даты» на телефоне: два колёсика, как будильник. Крутят пальцем, мышью, колесом или стрелками; период
    //    применяется, когда оба остановились («Готово» только закрывает) ──
    const ROW = 44, calm = window.matchMedia && matchMedia('(prefers-reduced-motion:reduce)');      // ROW — высота дня в week-strip.css
    let list = [], turned = false, act = 0, base = -1, held = false, idle = 0;      // base — где стояло второе колёсико, пока не тронули это
    const wheels = [wheel('С', 'Первый день'), wheel('По', 'Последний день')], done = btn('ws-done');
    const pair = el('div', 'ws-wheels');
    pair.append(...wheels.map(w => w.box));
    const month = el('div', 'ws-month'), mouse = window.matchMedia && matchMedia('(hover:hover) and (pointer:fine)');
    let grid = false;                                // мышь — календарь, палец — колёсики
    cal.append(pair, month, done);
    done.onclick = () => { if (turned || (!S.from && !S.to)) apply(); closeCal(); own.focus({ preventScroll: true }); };

    // ── «Свои даты» на компьютере: календарь. Первый день, последний день — период применён, окошко закрыто; только один
    //    день — нажать его дважды или «Готово». Стрелки ходят по дням, PageUp / PageDown — по месяцам ──
    const R = { a: '', b: '', over: '', m: '' };     // выбрано с a по b (b пусто — ждём последний день), мышь над over, месяц m
    const head = el('b', 'ws-mn'), days = el('div', 'ws-days'), prev = btn('ws-go', '‹'), nextM = btn('ws-go', '›'), bar = el('div', 'ws-mh');
    prev.setAttribute('aria-label', 'Предыдущий месяц');
    nextM.setAttribute('aria-label', 'Следующий месяц');
    head.setAttribute('aria-live', 'polite');
    bar.append(prev, head, nextM);
    month.append(bar, days);
    prev.onclick = () => showMonth(addMonth(R.m, -1));
    nextM.onclick = () => showMonth(addMonth(R.m, 1));
    const span = () => { const z = R.b || R.over || R.a; return z < R.a ? [z, R.a] : [R.a, z]; };      // пока ждём последний день — до мыши
    function showMonth(m, focus) {
      R.m = m;
      R.over = '';
      head.textContent = MONTH[+m.slice(5) - 1] + ' ' + m.slice(0, 4);
      prev.disabled = m <= list[0].slice(0, 7);
      nextM.disabled = m >= S.today.slice(0, 7);
      days.replaceChildren(...['Пн', 'Вт', 'Ср', 'Чт', 'Пт', 'Сб', 'Вс'].map(n => el('span', '', n)), ...monthDays(m).map(d => {
        if (!d) return el('i');
        const b = btn('', +d.slice(8));
        b.dataset.d = d;
        b.disabled = d < list[0] || d > S.today;
        if (d === S.today) b.setAttribute('aria-current', 'date');
        b.append(el('small'));
        return b;
      }));
      paintDays();
      const free = [...days.querySelectorAll('button:not(:disabled)')], stop = free.find(b => b.dataset.d === (focus || R.b || R.a || S.today)) || free[0];
      free.forEach(b => { b.tabIndex = b === stop ? 0 : -1; });
      if (focus && stop) stop.focus({ preventScroll: true });
    }
    function paintDays() {
      const [a, z] = span();
      days.querySelectorAll('button').forEach(b => {
        const d = b.dataset.d, on = !!a && d >= a && d <= z, n = S.days[d] || 0;
        b.className = (on ? 'in' : '') + (on && d === a ? ' a' : '') + (on && d === z ? ' z' : '');
        b.setAttribute('aria-pressed', String(on));
        b.setAttribute('aria-label', dayName(d, S.today) + ', ' + defects(n));
        b.lastChild.textContent = n || '';
      });
      total();
    }
    const over = d => { if (R.a && !R.b && d !== R.over) { R.over = d; paintDays(); } };
    const dayOf = e => { const b = e.target.closest('button[data-d]'); return b && !b.disabled ? b.dataset.d : ''; };
    days.addEventListener('pointerover', e => over(dayOf(e)));
    days.addEventListener('pointerleave', () => over(''));
    days.addEventListener('focusin', e => over(dayOf(e)));
    days.addEventListener('click', e => {
      const d = dayOf(e);
      if (!d) return;
      [R.a, R.b] = tap(R.a, R.b, d);
      R.over = '';
      turned = true;
      if (R.b) { closeCal(); own.focus({ preventScroll: true }); } else paintDays();
    });
    days.addEventListener('keydown', e => {
      const n = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 }[e.key], m = { PageUp: -1, PageDown: 1 }[e.key], d = dayOf(e);
      if (!d || !(n || m)) return;
      e.preventDefault();
      let to = n ? add(d, n) : addMonth(d.slice(0, 7), m) + d.slice(7);
      if (m) while (iso(ms(to) || 0) !== to) to = to.slice(0, 8) + pad(+to.slice(8) - 1);      // 31-го в том месяце нет
      if (to < list[0]) to = list[0];
      if (to > S.today) to = S.today;
      if (to.slice(0, 7) !== R.m) { showMonth(to.slice(0, 7), to); return; }
      days.querySelectorAll('button').forEach(b => { b.tabIndex = b.dataset.d === to ? 0 : -1; });
      days.querySelector(`[data-d="${to}"]`).focus({ preventScroll: true });
    });

    function wheel(name, hint) {
      const box = el('div', 'ws-wheel'), ul = el('ul'), w = { box, ul, i: 0, aim: 0, bent: [] };
      let drag = null, frame = 0, last = 0, dragged = false;
      const mine = () => {
        const k = wheels.indexOf(w);
        if (base < 0 || act !== k) base = wheels[1 - k].i;
        turned = true;
        act = k;
      };
      const step = n => { mine(); go(w, w.aim + n, true); };
      ul.tabIndex = 0;
      ul.setAttribute('role', 'listbox');
      ul.setAttribute('aria-label', hint);
      box.append(el('span', 'ws-wn', name), ul);
      ul.addEventListener('scroll', () => {
        if (!frame) frame = requestAnimationFrame(() => { frame = 0; turn(w); });
        rest();
      }, { passive: true });
      ul.addEventListener('touchstart', () => { mine(); held = true; }, { passive: true });
      ['touchend', 'touchcancel'].forEach(t => ul.addEventListener(t, () => { held = false; rest(); }, { passive: true }));
      // колесо мыши: щелчок — один день (сам браузер прокрутил бы три); тачпад и быстрое вращение — как обычно
      ul.addEventListener('wheel', e => {
        const click = (e.deltaMode || Math.abs(e.deltaY) >= 100) && e.timeStamp - last > 60;
        last = e.timeStamp;
        if (click) { e.preventDefault(); step(Math.sign(e.deltaY)); } else mine();
      }, { passive: false });
      ul.addEventListener('keydown', e => {
        const n = { ArrowUp: -1, ArrowDown: 1, PageUp: -7, PageDown: 7, Home: -list.length, End: list.length }[e.key];
        if (n) { e.preventDefault(); step(n); } else if (e.key === 'Enter') done.click();
      });
      // мышью колёсико тянут так же, как пальцем
      ul.addEventListener('pointerdown', e => {
        dragged = false;
        if (e.pointerType === 'mouse' && !e.button) drag = { y: e.clientY, top: ul.scrollTop, on: false, v: 0, py: e.clientY, t: e.timeStamp };
      });
      ul.addEventListener('pointermove', e => {
        if (!drag || (!drag.on && Math.abs(e.clientY - drag.y) < 4)) return;
        if (!drag.on) { drag.on = held = true; mine(); ul.setPointerCapture(e.pointerId); ul.classList.add('grab'); }
        if (e.timeStamp > drag.t) drag.v = (drag.py - e.clientY) / (e.timeStamp - drag.t);
        drag.py = e.clientY;
        drag.t = e.timeStamp;
        ul.scrollTop = drag.top + drag.y - e.clientY;
      });
      const drop = e => {
        const d = drag;
        drag = null;
        if (!d || !d.on) return;
        held = false;
        dragged = true;
        const fly = e.timeStamp - d.t < 80 ? Math.max(-14, Math.min(14, d.v * 180 / ROW)) : 0;      // отпустили на ходу — докручивается само
        go(w, Math.round(ul.scrollTop / ROW + fly), true);
        rest();
      };
      ul.addEventListener('pointerup', drop);
      ul.addEventListener('pointercancel', drop);
      ul.addEventListener('click', e => {
        const li = e.target.closest('li');
        if (!li || dragged) return;
        mine();
        go(w, [...ul.children].indexOf(li), true);
      });
      return w;
    }
    const clamp = i => Math.max(0, Math.min(list.length - 1, i));
    function go(w, i, smooth) {
      w.aim = clamp(i);
      w.ul.scrollTo({ top: w.aim * ROW, behavior: smooth && !(calm && calm.matches) ? 'smooth' : 'auto' });
    }
    // колёсико сдвинулось: что посередине — выбрано, соседние дни уходят за край
    function turn(w) {
      const y = w.ul.scrollTop / ROW, i = clamp(Math.round(y)), li = w.ul.children;
      if (!li.length) return;
      w.bent.forEach(e => { e.style.transform = e.style.opacity = ''; });
      w.bent = [];
      for (let k = Math.max(0, i - 3); k <= Math.min(li.length - 1, i + 3); k++) {
        const o = k - y;
        if (!(calm && calm.matches)) li[k].style.transform = `perspective(420px) rotateX(${(-o * 20).toFixed(1)}deg) scale(${Math.max(.8, 1.06 - Math.abs(o) * .06).toFixed(3)})`;
        li[k].style.opacity = Math.max(.25, 1 - Math.abs(o) * .27).toFixed(2);
        w.bent.push(li[k]);
      }
      if (i !== w.i || !li[i].classList.contains('on')) {
        const was = li[w.i];
        if (was) { was.classList.remove('on'); was.setAttribute('aria-selected', 'false'); }
        w.i = i;
        li[i].classList.add('on');
        li[i].setAttribute('aria-selected', 'true');
        w.ul.setAttribute('aria-activedescendant', li[i].id);
      }
      const k = wheels.indexOf(w), other = wheels[1 - k];
      if (turned && k === act && base >= 0) {
        const p = k ? push(list[base], list[i], 1) : push(list[i], list[base], 0), to = list.indexOf(p[1 - k]);
        if (to !== other.i) { go(other, to); turn(other); }
      }
      total();
    }
    const chosen = () => (grid ? span() : wheels.map(w => list[w.i]));
    const total = () => { const [a, b] = chosen(); done.textContent = 'Готово' + (a ? ' · ' + defects(count(S.days, a, b)) : ''); };
    function rest() {
      clearTimeout(idle);
      idle = setTimeout(() => {
        if (held) return;
        wheels.forEach(w => { w.ul.classList.remove('grab'); w.aim = w.i; });
        base = -1;
        if (!cal.hidden && turned) apply();
      }, 180);
    }
    function apply() {
      R.over = '';
      const [from, to] = chosen();
      if (from && (from !== S.from || to !== S.to)) pick(from, to);
    }
    // дни и сколько в каждом дефектов
    function fill() {
      wheels.forEach((w, k) => {
        w.bent = [];
        w.ul.replaceChildren(...list.map((d, i) => {
          const li = el('li');
          li.id = `ws-${uid}-${k}-${i}`;
          li.setAttribute('role', 'option');
          li.setAttribute('aria-selected', 'false');
          li.append(el('span', '', dayName(d, S.today)), el('small', '', S.days[d] || ''));
          return li;
        }));
      });
    }
    // период открыт, а числа сменились (другая вкладка, новая запись) — меняем только их
    function recount() {
      if (grid) { paintDays(); return; }
      wheels.forEach(w => list.forEach((d, i) => {
        const e = w.ul.children[i].lastChild, n = String(S.days[d] || '');
        if (e.textContent !== n) e.textContent = n;
      }));
      total();
    }
    function openCal() {
      turned = held = false;
      base = -1;
      grid = !!(mouse && mouse.matches);
      pair.hidden = grid;
      month.hidden = !grid;
      list = dayList(S.first || Object.keys(S.days).sort()[0] || '', S.today);
      if (!grid) fill();
      cal.hidden = false;
      own.setAttribute('aria-expanded', 'true');
      const at = wheelStart(S.from, S.to, list);
      if (grid) {                                    // период не выбран — в календаре ничего не отмечено
        [R.a, R.b] = S.from || S.to ? at : ['', ''];
        showMonth((R.b || S.today).slice(0, 7));
      } else at.forEach((d, k) => { go(wheels[k], list.indexOf(d)); turn(wheels[k]); });
      cal.scrollIntoView({ block: 'nearest', behavior: calm && calm.matches ? 'auto' : 'smooth' });      // не помещается — чуть подвинуть страницу
      document.addEventListener('pointerdown', outside, true);
      document.addEventListener('keydown', esc, true);
    }
    function closeCal() {
      if (cal.hidden) return;
      if (turned) apply();                             // крутили и сразу нажали мимо — выбор не теряется
      clearTimeout(idle);
      cal.hidden = true;
      own.setAttribute('aria-expanded', 'false');
      document.removeEventListener('pointerdown', outside, true);
      document.removeEventListener('keydown', esc, true);
    }
    const outside = e => { if (!cal.contains(e.target) && !own.contains(e.target)) closeCal(); };
    const esc = e => { if (e.key === 'Escape') { e.stopPropagation(); if (grid) turned = false; closeCal(); own.focus({ preventScroll: true }); } };

    function draw() {
      drawBars();
      drawCap();
      const days = !!(S.from || S.to) && !whole(S.from, S.to);
      all.setAttribute('aria-pressed', String(!S.from && !S.to));
      const presets = opts.preset ? [...btns.querySelectorAll('[data-p]')] : [];
      const named = presets.find(b => { const r = opts.preset(b.dataset.p); return r[0] === S.from && r[1] === S.to; });
      presets.forEach(b => b.setAttribute('aria-pressed', String(b === named)));
      own.setAttribute('aria-pressed', String(days && !named));
      if (!cal.hidden) recount();
    }
    all.onclick = () => { closeCal(); pick('', ''); };
    own.onclick = () => (cal.hidden ? openCal() : closeCal());

    return { set(o) { Object.assign(S, o); draw(); } };
  }

  window.WeekStrip = { create, weekOf, mondayOf, weeks, next, whole, label, count, plural, dayList, wheelStart, push, dayName, monthDays, addMonth, tap };
})();
