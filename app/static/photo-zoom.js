/* Просмотр фото во весь экран с приближением: PhotoZoom.open(адрес, подпись).

   Телефон — двумя пальцами, компьютер — колесом мыши (к месту под пальцами или курсором); двойное нажатие
   приближает и возвращает; приближенное фото двигают пальцем или мышью. Закрывается кнопкой ✕, клавишей Esc и «назад» на телефоне.

   - Сама страница не увеличивается и не листается: жесты забирает окно (touch-action:none в стилях страницы,
     wheel и gesturestart с preventDefault).
   - Окно лежит в истории браузера, как карточка под ним: «назад» закрывает только фото. Поэтому скрипт
     подключают ДО основного скрипта страницы — его popstate должен сработать первым (так же photo-mark.js). */
(function () {
  'use strict';

  const MAX = 8;                       // во сколько раз можно приблизить
  const TAP_ZOOM = 3;                  // двойным нажатием
  const pts = new Map();               // пальцы (и мышь) на фото: pointerId → {x, y}
  let dlg, stage, img, note;
  let s = 1, x = 0, y = 0;             // масштаб и сдвиг от середины окна
  let down = null, tap = null;         // начало нажатия и прошлое короткое нажатие — для двойного
  let skipPop = false;                 // окно закрыл сам браузер — свой history.back() странице не нужен

  function build() {
    dlg = document.createElement('dialog');
    dlg.className = 'pz';
    dlg.setAttribute('aria-label', 'Фото крупно');
    dlg.innerHTML = '<div class="pz-stage"><img alt="" draggable="false"><p class="pz-note" hidden>Фото не загрузилось</p></div>' +
      '<button type="button" class="pz-x" aria-label="Закрыть фото">✕</button>';
    document.body.append(dlg);
    stage = dlg.querySelector('.pz-stage');
    img = stage.querySelector('img');
    note = stage.querySelector('.pz-note');
    dlg.querySelector('.pz-x').addEventListener('click', close);
    dlg.addEventListener('cancel', e => { e.preventDefault(); close(); });
    dlg.addEventListener('close', () => {          // браузер закрыл окно сам — убираем и запись из истории
      if (history.state && history.state.photoZoom) { skipPop = true; history.back(); }
    });
    img.addEventListener('error', () => { img.hidden = true; note.hidden = false; });
    stage.addEventListener('pointerdown', e => {
      if (e.button) return;
      stage.setPointerCapture(e.pointerId);
      pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
      down = pts.size === 1 ? { x: e.clientX, y: e.clientY, t: e.timeStamp } : null;   // второй палец — уже не нажатие
    });
    stage.addEventListener('pointerup', onTap);
    stage.addEventListener('pointermove', onMove);
    for (const t of ['pointerup', 'pointercancel', 'lostpointercapture']) stage.addEventListener(t, e => pts.delete(e.pointerId));
    stage.addEventListener('wheel', e => {
      e.preventDefault();
      const dy = e.deltaY * (e.deltaMode === 1 ? 33 : 1);      // Firefox считает строками
      zoomAt(e.clientX, e.clientY, Math.exp(-dy * (e.ctrlKey ? .01 : .0015)));   // ctrlKey — щипок на тачпаде
      apply();
    }, { passive: false });
    stage.addEventListener('gesturestart', e => e.preventDefault());   // Safari: щипок не увеличивает страницу
    window.addEventListener('resize', () => { if (dlg.open) apply(); });
  }

  function onMove(e) {
    const p = pts.get(e.pointerId);
    if (!p) return;
    const [a, b] = [...pts.values()];
    const was = b && { d: Math.hypot(a.x - b.x, a.y - b.y), x: (a.x + b.x) / 2, y: (a.y + b.y) / 2 };
    const dx = e.clientX - p.x, dy = e.clientY - p.y;
    p.x = e.clientX; p.y = e.clientY;
    if (was) {                                      // два пальца: приближаем и двигаем за их серединой
      const mx = (a.x + b.x) / 2, my = (a.y + b.y) / 2;
      x += mx - was.x; y += my - was.y;
      zoomAt(mx, my, Math.hypot(a.x - b.x, a.y - b.y) / (was.d || 1));
    } else { x += dx; y += dy; }
    apply();
  }

  // Два коротких нажатия в одно место: приблизить к нему, а приближенное — вернуть целиком. Считаем сами:
  // dblclick на телефонах с выключенным масштабом страницы приходит не всегда.
  function onTap(e) {
    const near = (a, d) => Math.hypot(e.clientX - a.x, e.clientY - a.y) < d;
    const short = down && e.timeStamp - down.t < 300 && near(down, 10);
    down = null;
    if (!short) { tap = null; return; }
    if (tap && e.timeStamp - tap.t < 350 && near(tap, 30)) {
      tap = null;
      zoomAt(e.clientX, e.clientY, s > 1 ? 1 / s : TAP_ZOOM);
      apply();
    } else tap = { x: e.clientX, y: e.clientY, t: e.timeStamp };
  }

  // точка (cx, cy) экрана остаётся на месте
  function zoomAt(cx, cy, k) {
    const r = stage.getBoundingClientRect(), px = cx - r.left - r.width / 2, py = cy - r.top - r.height / 2;
    const n = Math.min(MAX, Math.max(1, s * k)), q = n / s;
    x = px - (px - x) * q; y = py - (py - y) * q; s = n;
  }

  // край фото не уходит внутрь окна: фото нельзя потерять за экраном
  function apply() {
    const lim = (size, box) => Math.max(0, (size * s - box) / 2);
    const mx = lim(img.offsetWidth, stage.clientWidth), my = lim(img.offsetHeight, stage.clientHeight);
    x = Math.min(mx, Math.max(-mx, x)); y = Math.min(my, Math.max(-my, y));
    img.style.transform = `translate(${x}px, ${y}px) scale(${s})`;
    stage.classList.toggle('zoomed', s > 1);
  }

  function open(src, alt) {
    if (!dlg) build();
    if (dlg.open) return;
    pts.clear(); down = tap = null; s = 1; x = y = 0;
    img.hidden = false; note.hidden = true;
    img.alt = alt || 'Фото';
    img.src = src;
    apply();
    dlg.showModal();
    history.pushState({ ...history.state, photoZoom: 1 }, '');
  }

  function close() {
    if (history.state && history.state.photoZoom) history.back();     // дальше — popstate
    else dlg.close();
  }

  window.addEventListener('popstate', e => {
    if (skipPop) { skipPop = false; e.stopImmediatePropagation(); return; }
    if (dlg && dlg.open) { dlg.close(); e.stopImmediatePropagation(); }   // карточка под фото остаётся открытой
  });

  window.PhotoZoom = { open };
})();
