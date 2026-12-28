/* Запись без связи: что не ушло на сервер, ждёт в этом телефоне и уходит само, когда связь появится.
 *
 * Дефекты с фото лежат в IndexedDB. У каждой записи свой номер (req): сервер помнит принятые номера, поэтому повтор не запишет дефект второй раз.
 *   Outbox.init(host, me, onSent) — показать, что ждёт отправки (страница «Дефекты»);
 *   Outbox.defect(url, fields, photos, req) — положить дефект в очередь;
 *   Outbox.flush() — отправить сейчас.
 * Записи уходят только под тем же специалистом, который их сделал. Страница должна быть уже открыта:
 * без связи новую страницу браузер не загрузит.
 */
window.Outbox = (() => {
  const EVERY = 20000;
  const esc = s => String(s ?? '').replace(/[&<>"']/g, m => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[m]));
  const today = () => { const d = new Date(); return new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10); };
  const plural = (n, a, b, c) => { const x = n % 10, y = n % 100; return `${n} ${x === 1 && y !== 11 ? a : x > 1 && x < 5 && (y < 12 || y > 14) ? b : c}`; };
  let host = null, me = null, sent = null, going = null, note = '';

  // ── хранилище ──
  const open = () => new Promise((ok, bad) => {
    const q = indexedDB.open('uzk-outbox', 1);
    q.onupgradeneeded = () => q.result.createObjectStore('defects', {keyPath: 'req'});
    q.onsuccess = () => ok(q.result);
    q.onerror = () => bad(q.error);
  });
  const store = async (mode, work) => {
    const db = await open();
    try {
      return await new Promise((ok, bad) => {
        const t = db.transaction('defects', mode), q = work(t.objectStore('defects'));
        t.oncomplete = () => ok(q.result);
        t.onerror = t.onabort = () => bad(t.error);
      });
    } finally { db.close(); }
  };
  const all = () => store('readonly', s => s.getAll()).then(l => l.sort((a, b) => a.at - b.at));
  async function defect(url, fields, photos, req){
    const files = [];
    for (const p of photos) files.push({name: p.name, type: p.blob.type || 'image/jpeg', data: await p.blob.arrayBuffer()});
    await store('readwrite', s => s.put({req, url, fields, files, uid: me.uid, day: today(), at: Date.now(), error: ''}));
    render();
  }

  // ── отправка ──
  const post = (url, opt, ms) => { const c = new AbortController(), t = setTimeout(() => c.abort(), ms); return fetch(url, {...opt, signal: c.signal}).finally(() => clearTimeout(t)); };
  async function run(){
    const list = await all().catch(() => []);
    if (!list.some(d => !d.error)){ note = ''; return; }
    let who;
    try {
      const r = await post('/api/me', {cache: 'no-store'}, 15000);
      if (r.status === 401){ note = 'Войдите на сайт ещё раз: записи уйдут после входа'; return; }
      who = (await r.json()).uid;
    } catch { note = 'Связи нет. Уйдёт само, когда связь появится'; return; }
    const alien = list.some(d => d.uid !== who);
    note = alien ? 'Есть записи другого специалиста: они уйдут, когда он войдёт' : '';
    let ok = 0;
    for (const d of list.filter(x => x.uid === who && !x.error)){
      const fd = new FormData();
      Object.entries(d.fields).forEach(([k, v]) => fd.append(k, v));
      fd.append('req', d.req);
      fd.append('day', d.day);
      d.files.forEach(f => fd.append('photo', new Blob([f.data], {type: f.type}), f.name));
      let r, j;
      try { r = await post(d.url, {method: 'POST', body: fd}, 180000); j = await r.json(); }
      catch { note = 'Связи нет. Уйдёт само, когда связь появится'; break; }
      if (j.status === 'success'){ await store('readwrite', s => s.delete(d.req)); ok++; }
      else if (r.status >= 500 || r.status === 401){ note = 'Сайт не ответил. Повторим сами'; break; }
      else await store('readwrite', s => s.put({...d, error: j.message || 'Сайт не принял запись'}));
    }
    if (ok && sent) sent(ok);
  }
  function flush(){
    going = going || run().finally(() => { going = null; render(); });
    return going;
  }

  // ── что ждёт ──
  const what = d => {
    let pts = [];
    try { pts = d.fields.points ? JSON.parse(d.fields.points) : [d.fields]; } catch { /* покажем только время */ }
    return pts.map(p => [p.spot_number ? '№ ' + p.spot_number : p.g_num ? 'клещи ' + p.g_num : 'без номера точки', p.problem_code].filter(Boolean).join(' ')).join(', ');
  };
  async function render(){
    if (!host) return;
    const list = await all().catch(() => []);
    host.hidden = !list.length;
    if (host.hidden){ host.innerHTML = ''; return; }
    host.innerHTML = `<div class="obx-h"><div><b>Ждут отправки: ${plural(list.length, 'запись', 'записи', 'записей')}</b><span>${esc(note || 'Лежат в этом телефоне, уйдут сами')}</span></div><button type="button" class="btn btn-primary btn-sm" data-go>Отправить сейчас</button></div>
      ${list.map(d => `<div class="obx-i"><span>${esc(what(d))}${d.files.length ? `, фото: ${d.files.length}` : ''}<small>${new Date(d.at).toLocaleString('ru-RU', {day: '2-digit', month: '2-digit', hour: '2-digit', minute: '2-digit'})}</small>${d.error ? `<em>${esc(d.error)}</em>` : ''}</span>${d.error ? `<button type="button" class="btn btn-ghost btn-sm" data-again="${esc(d.req)}">Повторить</button><button type="button" class="btn btn-ghost btn-sm" data-del="${esc(d.req)}">Удалить</button>` : ''}</div>`).join('')}`;
  }
  async function click(e){
    const b = e.target.closest('button');
    if (!b) return;
    if (b.dataset.go !== undefined){ b.disabled = true; b.textContent = 'Отправляем…'; await flush(); }
    else if (b.dataset.again){
      const d = (await all()).find(x => x.req === b.dataset.again);
      if (d) await store('readwrite', s => s.put({...d, error: ''}));
      await flush();
    }
    else if (b.dataset.del){                                   // второе нажатие подтверждает
      if (b.dataset.sure){ await store('readwrite', s => s.delete(b.dataset.del)); render(); }
      else { b.dataset.sure = '1'; b.textContent = 'Точно удалить?'; }
    }
  }

  addEventListener('online', flush);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) flush(); });
  setInterval(() => { if (!document.hidden) flush(); }, EVERY);

  return {
    init(el, user, onSent){
      host = el; me = user; sent = onSent;
      const css = document.createElement('style');
      css.textContent = `.obx{padding:.8rem 1rem;margin-bottom:1rem;border-radius:16px;background:var(--card);border:1px solid var(--warn,#c98a00)}
        .obx-h{display:flex;flex-wrap:wrap;align-items:center;gap:.6rem 1rem}.obx-h div{flex:1 1 200px}.obx-h b,.obx-h span{display:block}.obx-h span,.obx small{color:var(--muted);font-size:14px}
        .obx-i{display:flex;flex-wrap:wrap;align-items:center;gap:.5rem;margin-top:.6rem;padding-top:.6rem;border-top:1px solid var(--border)}.obx-i span{flex:1 1 200px;min-width:0;overflow-wrap:anywhere}.obx-i small,.obx-i em{display:block;font-style:normal}.obx-i em{color:var(--danger)}`;
      document.head.append(css);
      host.className = 'obx';
      host.addEventListener('click', click);
      render(); flush();
    },
    defect, flush,
  };
})();
