/* «Жидкий» ползунок, как переключатели в iPhone: выбранная кнопка — капля. Она перетекает к нажатой кнопке, и её
 * можно тащить пальцем или мышью: отпустил — выбрана ближайшая.
 *
 *   <div data-liquid> <button aria-pressed="true">…</button> <button aria-pressed="false">…</button> … </div>
 *
 * Только для «один из нескольких». Страница о ползунке не знает: выбранную кнопку он узнаёт по aria-pressed /
 * aria-selected / .active, а выбор делает нажатием на ту же кнопку. Кнопки можно рисовать заново (innerHTML), прятать
 * и менять им текст. Кнопка с aria-expanded открывает окно — на неё капля не прыгает, пока выбор не сделан.
 * Блок, который создан позже, — Liquid.attach(el). Вид — liquid.css, цвета — переменные --lq… на самом блоке.
 */
(function () {
  'use strict';
  const ON = '[aria-pressed="true"],[aria-selected="true"],.active';
  // пружины краёв [жёсткость, трение]: передний край быстрее заднего — капля тянется; под пальцем — туже
  const FLY = [[420, 34], [170, 23]], HAND = [[1100, 60], [420, 38]];
  const HOLD = 400;       // мс: страница отвечает не сразу — капля ждёт на нажатой кнопке, а не скачет назад

  // ── счёт, без страницы ──
  const at = b => ({ l: b.l, r: b.r, t: b.t, b: b.b, vl: 0, vr: 0, vt: 0, vb: 0 });

  // один кадр: true — ещё едет, false — встала ровно на место
  function step(s, to, dt, hand) {
    const [lead, trail] = hand ? HAND : FLY, right = to.l + to.r >= s.l + s.r;
    const K = { l: right ? trail : lead, r: right ? lead : trail, t: lead, b: lead };
    const n = Math.max(1, Math.ceil(Math.min(dt, 1 / 20) * 240));
    let moving = false;
    for (const k of ['l', 'r', 't', 'b']) {
      const v = 'v' + k;
      for (let i = 0; i < n; i++) {
        s[v] += (K[k][0] * (to[k] - s[k]) - K[k][1] * s[v]) / 240;
        s[k] += s[v] / 240;
      }
      if (Math.abs(to[k] - s[k]) > .3 || Math.abs(s[v]) > 12) moving = true;
    }
    if (s.r < s.l + 8) s.r = s.l + 8;
    if (!moving) Object.assign(s, at(to));
    return moving;
  }

  // номер ближайшей кнопки; сначала ряд, потом место в нём: палец, ушедший вниз от одного ряда, выбора не меняет
  function near(boxes, x, y) {
    let best = -1, min = Infinity;
    boxes.forEach((b, i) => {
      const dy = Math.max(b.t - y, 0, y - b.b), dx = Math.max(b.l - x, 0, x - b.r), d = dy * 1e4 + dx;
      if (d < min) { min = d; best = i; }
    });
    return best;
  }

  // ── на странице ──
  function attach(host) {
    if (host.classList.contains('lq')) return;
    const calm = matchMedia('(prefers-reduced-motion: reduce)');
    const drop = document.createElement('span'), seen = new WeakSet();
    let s = null, goal = null, raf = 0, last = 0, press = null, drag = false, over = null, hold = null, ended = 0;
    drop.className = 'lq-drop';
    drop.setAttribute('aria-hidden', 'true');

    const items = () => [...host.children].filter(b => b !== drop && b.matches('button,a') && b.offsetWidth);
    const box = b => ({ l: b.offsetLeft, r: b.offsetLeft + b.offsetWidth, t: b.offsetTop, b: b.offsetTop + b.offsetHeight });
    const free = b => !b.disabled && !b.hasAttribute('aria-expanded');
    const picked = () => items().find(b => b.matches(ON)) || null;
    const point = e => {
      const r = host.getBoundingClientRect();
      return { x: e.clientX - r.left - host.clientLeft + host.scrollLeft, y: e.clientY - r.top - host.clientTop + host.scrollTop };
    };

    function paint() {
      const w = s.r - s.l, thin = 1 - Math.min(.14, Math.max(0, w / Math.max(1, goal.r - goal.l) - 1) * .16);
      drop.style.width = w.toFixed(2) + 'px';
      drop.style.height = (s.b - s.t).toFixed(2) + 'px';
      drop.style.transform = `translate(${s.l.toFixed(2)}px,${s.t.toFixed(2)}px) scaleY(${thin.toFixed(3)})`;
    }
    function frame(now) {
      raf = 0;
      if (!s || !goal) return;
      const moving = step(s, goal, last ? (now - last) / 1000 : 1 / 60, drag);
      last = now;
      paint();
      if (moving) raf = requestAnimationFrame(frame); else last = 0;
    }
    function go(to, jump) {
      goal = to;
      if (!s || jump || calm.matches) { s = at(to); last = 0; paint(); return; }
      if (!raf) raf = requestAnimationFrame(frame);
    }
    function mark(b) { for (const x of host.children) if (x !== drop) x.classList.toggle('lq-on', x === b); }

    // поставить каплю туда, где выбор; jump — без перелёта (размер поменялся, блок только показали).
    // Свои же правки (классы, капля) наблюдателю не показываем: иначе он вызывал бы нас без конца и страница висла
    function aim(jump) {
      place(jump);
      watch.takeRecords();
    }
    function place(jump) {
      if (drop.parentNode !== host) host.append(drop);
      for (const b of host.children) if (b !== drop && !seen.has(b)) { seen.add(b); sizes.observe(b); }
      const end = Math.max(0, ...items().map(b => b.offsetLeft + b.offsetWidth));
      host.classList.toggle('lq-scroll', end > host.clientWidth + 1 && /auto|scroll/.test(getComputedStyle(host).overflowX));
      if (drag) return;
      const now = picked();
      if (hold && (hold === now || !hold.isConnected)) hold = null;
      const b = hold || now;
      mark(b);
      if (drop.hidden === !!b) drop.hidden = !b;
      if (b) go(box(b), jump); else s = null;
    }
    function wait(b) {
      hold = b;
      setTimeout(() => { if (hold === b) { hold = null; aim(); } }, HOLD);
      aim();
    }

    // ── тащить ──
    function down(e) {
      if (e.button || !e.isPrimary || press) return;
      const b = e.target.closest('button,a');
      if (!b || b.parentNode !== host || !s) return;
      if (host.classList.contains('lq-scroll') && !b.classList.contains('lq-on')) return;   // ряд листают пальцем — тащат только каплю
      const p = point(e), mid = (s.l + s.r) / 2;
      press = { id: e.pointerId, x: e.clientX, y: e.clientY, off: b.classList.contains('lq-on') ? p.x - mid : 0 };
      addEventListener('pointermove', move);
      addEventListener('pointerup', up);
      addEventListener('pointercancel', up);
    }
    function move(e) {
      if (!press || e.pointerId !== press.id) return;
      const dx = Math.abs(e.clientX - press.x), dy = Math.abs(e.clientY - press.y);
      if (!drag) {
        if (Math.max(dx, dy) < 6) return;
        if (dy > dx) { finish(); return; }
        drag = true;
        host.classList.add('lq-grab');
        try { host.setPointerCapture(e.pointerId); } catch (err) { /* палец уже отпущен */ }
      }
      const list = items().filter(free), boxes = list.map(box), p = point(e), i = near(boxes, p.x - press.off, p.y);
      if (i < 0) return;
      const b = boxes[i], half = (b.r - b.l) / 2, row = boxes.filter(o => o.t < b.b && o.b > b.t).map(o => (o.l + o.r) / 2);
      const lo = Math.min(...row), hi = Math.max(...row), x = p.x - press.off;
      const mid = x < lo ? lo - Math.min(10, (lo - x) * .2) : x > hi ? hi + Math.min(10, (x - hi) * .2) : x;   // за крайнюю — туго
      over = list[i];
      mark(over);
      if (host.classList.contains('lq-scroll')) over.scrollIntoView({ block: 'nearest', inline: 'nearest' });
      go({ l: mid - half, r: mid + half, t: b.t, b: b.b });
    }
    function finish() {
      press = null;
      drag = false;
      host.classList.remove('lq-grab');
      removeEventListener('pointermove', move);
      removeEventListener('pointerup', up);
      removeEventListener('pointercancel', up);
    }
    function up(e) {
      if (!press || e.pointerId !== press.id) return;
      const b = drag && e.type === 'pointerup' ? over : null, was = drag;
      finish();
      over = null;
      if (!was) return;
      ended = e.timeStamp;
      if (b && b !== picked()) { wait(b); b.click(); } else aim();
    }
    host.addEventListener('pointerdown', down);
    host.addEventListener('dragstart', e => e.preventDefault());      // вкладка-ссылка: тащим каплю, а не адрес
    host.addEventListener('click', e => {                             // браузер после перетаскивания добавляет своё нажатие
      if (e.isTrusted && ended && e.timeStamp - ended < 80) { e.preventDefault(); e.stopPropagation(); }
    }, true);
    host.addEventListener('click', e => {
      const b = e.target.closest('button,a');
      if (b && b.parentNode === host && free(b) && b !== hold) wait(b);
    });

    const sizes = new ResizeObserver(() => aim(!raf)), watch = new MutationObserver(() => aim());
    host.classList.add('lq');
    aim(true);
    sizes.observe(host);
    watch.observe(host, {
      childList: true, subtree: true, attributes: true, attributeFilter: ['aria-pressed', 'aria-selected', 'class', 'hidden'],
    });
  }

  window.Liquid = { attach, near, step, at };
  if (typeof document === 'undefined') return;
  const all = () => document.querySelectorAll('[data-liquid]').forEach(attach);
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', all); else all();
})();
