/* «Парты УЗК» в форме дефекта: одна кнопка, парты открываются под ней (страница «Дефекты», app/blueprints/uzk_parts.py).
 *
 * Специалист выбирает бренд и берёт один или несколько партов; видно, что взяли другие и что уже
 * проверено за неделю. 3D-карта открывается сразу на своих партах (UzkParts.mine).
 * Под партами: «Кто сегодня» (не вышел, раздача партов), «Итог смены» и у старшего «Настройка» (app/uzk_shift.py).
 *   UzkParts.init(host)     — показать блок (вызывает страница, если вошёл УЗК);
 *   UzkParts.mine(modelId)  — мои парты на сегодня у бренда этой модели: [2, 4];
 *   UzkParts.model()        — модель моего бренда: id, '' — моделей несколько, null — партов не брал.
 */
window.UzkParts = (() => {
  const css = document.createElement('style');
  css.textContent = `.uzp .uzp-o{display:flex;align-items:center;gap:.8rem;width:100%;min-height:56px;padding:.55rem 1rem;border-radius:18px;background:var(--tile);text-align:left}.uzp-o span{flex:1;min-width:0}.uzp-o b{display:block;font-size:17px;line-height:1.25}.uzp-o small{display:block;font-size:14px;color:var(--muted);overflow-wrap:anywhere}
    .uzp-o svg{flex:none;width:20px;height:20px;fill:none;stroke:var(--muted);stroke-width:2.2;stroke-linecap:round;stroke-linejoin:round;transition:transform .25s}.uzp-o[aria-expanded=true] svg{transform:rotate(180deg)}.uzp-o[aria-expanded=true]{margin-bottom:1rem}
    .uzp{--tile:color-mix(in srgb,var(--text) 7%,var(--card));margin-bottom:1rem;padding-bottom:1.1rem;border-bottom:1px solid var(--border);max-width:640px}
    .uzp button{font:inherit;color:inherit;cursor:pointer;border:0;background:none;-webkit-tap-highlight-color:transparent;transition:transform .18s cubic-bezier(.3,1.4,.5,1),background .25s,color .25s}
    .uzp button:not(:disabled):active{transform:scale(.95)}.uzp button:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
    .uzp-h{display:flex;align-items:center;gap:.8rem;margin-bottom:.8rem}.uzp-h div{flex:1;min-width:0}.uzp-h b{display:block;font-size:20px;letter-spacing:-.01em;line-height:1.25}.uzp-h span{font-size:14px;color:var(--muted)}
    .uzp-r{flex:none;width:54px;height:54px}.uzp-r circle{fill:none;stroke-width:5;stroke:var(--tile)}.uzp-r .v{stroke:var(--success);stroke-linecap:round;transform:rotate(-90deg);transform-origin:50% 50%;transition:stroke-dashoffset .6s}
    .uzp-r text{fill:var(--text);font-size:15px;font-weight:700;text-anchor:middle}
    .uzp-b{position:relative;display:grid;grid-template-columns:repeat(var(--n),minmax(0,1fr));padding:2px;border-radius:14px;background:var(--tile);margin-bottom:.7rem}
    .uzp-b i{position:absolute;top:2px;bottom:2px;left:2px;width:calc((100% - 4px)/var(--n));border-radius:12px;background:var(--card);background:color-mix(in srgb,var(--text) 12%,var(--card));box-shadow:0 2px 8px #0003;transform:translateX(calc(100%*var(--i)));transition:transform .32s cubic-bezier(.3,1.25,.5,1)}
    :root[data-theme=light] .uzp-b i{background:#fff}
    .uzp-b button{position:relative;min-height:44px;font-weight:600;color:var(--muted)}.uzp-b button[aria-pressed=true]{color:var(--text)}
    .uzp-g{display:grid;gap:.6rem;grid-template-columns:repeat(3,minmax(0,1fr))}
    .uzp .uzp-g button{position:relative;min-height:92px;padding:.7rem .75rem;border-radius:20px;background:var(--tile);text-align:left;display:flex;flex-direction:column;justify-content:space-between;overflow:hidden}
    .uzp-g b{font-size:28px;line-height:1;font-weight:700}.uzp-g small{display:block;font-size:13px;line-height:1.3;color:var(--muted);max-width:100%;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
    .uzp-g button>span{max-width:100%;min-width:0}.uzp-g .s{color:var(--text);font-weight:600}.uzp-g button:disabled{cursor:default}
    .uzp-g .busy{opacity:.62}.uzp .uzp-g .mine{background:#0b63d1;color:#fff}.uzp-g .mine small{color:#fff}
    .uzp-g em{position:absolute;right:.7rem;top:.7rem;width:24px;height:24px;border-radius:50%;background:var(--success);display:grid;place-items:center}.uzp-g em svg{width:14px;height:14px;stroke:#fff;fill:none;stroke-width:3;stroke-linecap:round;stroke-linejoin:round}:root:not([data-theme=light]) .uzp-g em svg{stroke:#0d1117}
    .uzp-g .pop{animation:uzp-pop .45s cubic-bezier(.3,1.5,.5,1)}@keyframes uzp-pop{0%{transform:scale(.88)}}
    .uzp-m{display:flex;align-items:center;flex-wrap:wrap;gap:.5rem;margin-top:.6rem;padding:.6rem .6rem .6rem 1rem;border-radius:18px;background:var(--tile)}.uzp-m span{flex:1 0 auto;font-weight:600}.uzp-m div{display:flex;gap:.5rem;margin-left:auto}
    .uzp .uzp-m button{min-height:44px;padding:0 1.05rem;border-radius:22px;font-weight:600;background:color-mix(in srgb,var(--text) 10%,var(--card))}.uzp .uzp-m .ok{background:#0b63d1;color:#fff}
    .uzp-e{margin-top:.6rem;color:var(--danger)}.uzp-e:empty{display:none}
    .uzp-n{margin-top:.6rem;color:var(--success);font-weight:600}.uzp-n:empty{display:none}
    .uzp-t{display:flex;flex-wrap:wrap;gap:.5rem;margin-top:.7rem}.uzp-t button{flex:1 1 auto}
    .uzp-t button,.uzp-w button,.uzp-w select,.uzd button{font:inherit;min-height:44px;padding:0 1rem;border-radius:22px;font-weight:600;border:0;color:var(--text);background:color-mix(in srgb,var(--text) 10%,var(--card));cursor:pointer}
    .uzp-w{margin-top:.6rem;padding:.3rem 1rem .8rem;border-radius:20px;background:var(--tile)}.uzp .uzp-w select{flex:0 1 auto;width:auto;max-width:60%;padding:0 .8rem}
    .uzp-p{display:flex;align-items:center;gap:.6rem;padding:.5rem 0;border-bottom:1px solid var(--border)}.uzp-p span{flex:1;min-width:0;font-weight:600;overflow-wrap:anywhere}.uzp-p small{display:block;font-weight:400;font-size:14px;color:var(--muted)}.uzp-p.away span{opacity:.6}
    .uzp-s{margin-top:.8rem}.uzp-s b{display:block;margin-bottom:.4rem}.uzp-c{display:flex;flex-wrap:wrap;gap:.4rem;margin-bottom:.6rem}
    .uzp .uzp-c [aria-pressed=true],.uzp .uzp-s .ok,.uzd .ok,.uzd [aria-pressed=true]{background:#0b63d1;color:#fff}.uzp-s .uzp-p{border:0;padding:.25rem 0}
    .uzd{width:min(560px,calc(100vw - 24px));max-height:calc(100dvh - 24px);margin:auto;padding:1.1rem;border:0;border-radius:22px;background:var(--card);color:var(--text);overflow:auto}.uzd::backdrop{background:#0008}
    .uzd h3{margin:0 0 .8rem;font-size:20px}.uzd p{margin:.9rem 0 .4rem;font-weight:600}.uzd-c{display:flex;flex-wrap:wrap;gap:.4rem}.uzd-c input{flex:1 1 150px;min-width:0;min-height:44px;font:inherit;font-size:16px}
    .uzd textarea{width:100%;height:min(46dvh,380px);margin-top:.7rem;font:inherit;font-size:16px;line-height:1.45;resize:vertical}.uzd-f{display:flex;gap:.5rem;margin-top:.9rem}.uzd-f button{flex:1}.uzd-e{margin-top:.6rem;color:var(--danger)}
    @media(prefers-reduced-motion:reduce){.uzp *{transition:none!important;animation:none!important}}`;
  document.head.append(css);
  const DAYS = ['вс', 'пн', 'вт', 'ср', 'чт', 'пт', 'сб'];
  const esc = s => String(s ?? '').replace(/[&<>"']/g, m => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[m]));
  let host = null, S = null, brand = 0, busy = false, seq = 0, seg = null, fresh = '', open = false, team = false, picked = null;      // open — парты раскрыты; team — открыт список «Кто сегодня»; picked — кому раздать поровну
  const CHECK = '<em><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 13l5 5 9-11"/></svg></em>';
  const points = n => { const x = n % 10, y = n % 100; return n + (x === 1 && y !== 11 ? ' точка' : x > 1 && x < 5 && (y < 12 || y > 14) ? ' точки' : ' точек'); };
  const count = b => window.WeldMap3D && WeldMap3D.partPoints ? WeldMap3D.partPoints(b.models) : {};   // точки в партах — из 3D-карты

  const minePart = p => p.today && p.today.mine;
  const myBrands = () => (S ? S.brands : []).filter(b => b.parts.some(minePart));

  function render(error, note){
    const b = S.brands.find(x => x.id === brand) || myBrands()[0] || S.brands[0];
    if (!b){ host.innerHTML = ''; return; }
    brand = b.id;
    const left = b.parts.filter(p => !p.week).map(p => p.part);
    const pts = count(b), done = b.parts.length - left.length, len = 2 * Math.PI * 23;
    const cell = p => {
      const t = p.today, note = t ? (t.mine ? 'Ваш' : t.who || 'Занят') : p.week ? 'Проверен ' + DAYS[new Date(p.week + 'T00:00').getDay()] : 'Свободен';
      const pop = fresh === `${b.id}:${p.part}` ? 'pop' : '';
      const state = [t ? (t.mine ? 'mine' : 'busy') : '', p.week ? 'done' : '', pop].filter(Boolean).join(' ');
      return `<button type="button" data-part="${p.part}" class="${state}"${t ? ' disabled' : ''} aria-label="Парт ${p.part}: ${esc(note)}${p.week ? ', на этой неделе проверен' : ''}"><b>${p.part}</b>${p.week ? CHECK : ''}<span><small class="s">${esc(note)}</small>${pts[p.part] ? `<small>${points(pts[p.part])}</small>` : ''}</span></button>`;
    };
    const mine = S.brands.flatMap(x => x.parts.filter(minePart).map(p => ({x, p})));
    const away = (S.people || []).filter(p => p.absent).length;
    const at = S.brands.indexOf(b), was = seg === null ? at : seg;
    const own = myBrands().map(x => `${x.brand} ${x.parts.filter(minePart).map(p => p.part).join(', ')}`).join('; ');
    const head = `<button type="button" class="uzp-o" data-open aria-expanded="${open}"><span><b>Парты УЗК</b><small>${own ? 'Мои сегодня: ' + esc(own) : 'Сегодня не выбраны'}</small></span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button>`;
    if (!open){ host.innerHTML = `<div class="uzp">${head}</div>`; seg = at; return; }
    host.innerHTML = `<div class="uzp">${head}<div class="uzp-h"><div><b>Парты на сегодня</b><span>${left.length ? `${esc(b.brand)}, эта неделя: осталось проверить ${left.join(', ')}` : `${esc(b.brand)}: за неделю проверен весь`}</span></div>
      <svg class="uzp-r" viewBox="0 0 54 54" role="img" aria-label="За неделю проверено ${done} из ${b.parts.length}"><circle cx="27" cy="27" r="23"/>${done ? `<circle class="v" cx="27" cy="27" r="23" stroke-dasharray="${len}" stroke-dashoffset="${len * (1 - done / b.parts.length)}"/>` : ''}<text x="27" y="32">${done}/${b.parts.length}</text></svg></div>
      <div class="uzp-b" style="--n:${S.brands.length};--i:${was}"><i></i>${S.brands.map(x => `<button type="button" data-brand="${x.id}" aria-pressed="${x.id === brand}">${esc(x.brand)}</button>`).join('')}</div>
      <div class="uzp-g">${b.parts.map(cell).join('')}</div>
      ${mine.map(({x, p}) => `<div class="uzp-m" data-b="${x.id}" data-p="${p.part}"><span>${esc(x.brand)}, парт ${p.part}${p.today.done ? ': проверен' : ''}</span><div>${p.today.done
        ? '<button type="button" data-act="undone">Вернуть</button>'
        : '<button type="button" data-act="drop">Отказаться</button><button type="button" class="ok" data-act="done">Проверен</button>'}</div></div>`).join('')}
      <div class="uzp-e" role="alert">${esc(error || '')}</div><div class="uzp-n" role="status">${esc(note || '')}</div>
      <div class="uzp-t">${S.people ? `<button type="button" data-team aria-expanded="${team}">Кто сегодня${away ? `, не вышли: ${away}` : ''}</button>` : ''}<button type="button" data-sum>Итог смены</button>${S.setup ? '<button type="button" data-set>Настройка</button>' : ''}</div>
      ${team && S.people ? people(b) : ''}</div>`;
    fresh = ''; seg = at;
    if (was !== at){ const s = host.querySelector('.uzp-b'); s.offsetWidth; s.style.setProperty('--i', at); }      // бегунок доезжает до нового бренда
  }

  // ── кто сегодня: «Не вышел» и раздача свободных партов выбранного бренда ──
  function people(b){
    const has = p => p.parts.map(x => `${S.brands.find(y => y.id === x.brand_id)?.brand || ''} ${x.part}`).join(', ');
    const row = p => `<div class="uzp-p${p.absent ? ' away' : ''}"><span>${esc(p.name)}<small>${p.absent ? 'Не вышел(а)' : p.parts.length ? 'Парты: ' + esc(has(p)) : 'Без партов'}</small></span>${S.manage ? `<button type="button" data-away="${p.id}" data-on="${p.absent ? '' : 1}">${p.absent ? 'Вернуть' : 'Не вышел'}</button>` : ''}</div>`;
    const free = b.parts.filter(p => !p.today && !p.week).map(p => p.part), here = S.people.filter(p => !p.absent);
    let give = '';
    if (S.manage && free.length && here.length){
      if (S.rules.split === 'manual') give = `<div class="uzp-s"><b>${esc(b.brand)}: кому отдать парт</b>${free.map(n => `<div class="uzp-p"><span>Парт ${n}</span><select data-give="${n}" aria-label="Кому отдать парт ${n}"><option value="">Выберите</option>${here.map(p => `<option value="${p.id}">${esc(p.name)}</option>`).join('')}</select></div>`).join('')}</div>`;
      else {
        const on = picked || here.filter(p => p.parts.some(x => x.brand_id === b.id)).map(p => p.id);
        give = `<div class="uzp-s"><b>${esc(b.brand)}, свободные парты: ${free.join(', ')}. Кто проверяет?</b><div class="uzp-c">${here.map(p => `<button type="button" data-who="${p.id}" aria-pressed="${on.includes(p.id)}">${esc(p.name)}</button>`).join('')}</div><button type="button" class="ok" data-share>Распределить поровну</button></div>`;
      }
    }
    return `<div class="uzp-w">${S.people.map(row).join('') || 'Специалистов УЗК нет в списке сотрудников'}${give}${S.manage ? '' : '<div class="uzp-s">Отмечает «Не вышел» и раздаёт парты старший УЗК</div>'}</div>`;
  }

  async function send(what, body){
    if (busy) return '';
    busy = true; seq++;
    let error = '', note = '';
    try {
      const r = await fetch('/api/uzk/' + what, {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}).then(x => x.json());
      if (r.brands) S = r;
      if (r.status === 'success') note = r.note || ''; else error = r.message || 'Не получилось сохранить';
    } catch { error = 'Нет связи с сервером, попробуйте ещё раз'; }
    busy = false; picked = null;
    render(error, note);
    return error;
  }

  // ── окна «Итог смены» и «Настройка» ──
  function dialog(html){
    const d = document.createElement('dialog');
    d.className = 'uzd'; d.innerHTML = html;
    d.addEventListener('close', () => d.remove());
    d.addEventListener('click', e => { if (e.target === d || e.target.closest('[data-x]')) d.close(); });
    document.body.append(d); d.showModal();
    return d;
  }
  function summary(){
    const d = dialog(`<h3>Итог смены</h3><div class="uzd-c"><input type="date" aria-label="День" value="${S.day}" max="${S.day}"></div><textarea readonly aria-label="Текст итога">Собираем…</textarea><div class="uzd-f"><button type="button" class="ok" data-copy disabled>Скопировать</button><button type="button" data-x>Закрыть</button></div>`);
    const day = d.querySelector('input'), text = d.querySelector('textarea'), copy = d.querySelector('[data-copy]');
    const show = async () => {
      copy.disabled = true; copy.textContent = 'Скопировать';
      try { const r = await fetch('/api/uzk/summary?day=' + day.value).then(x => x.json()); text.value = r.text || r.message; copy.disabled = !r.text; }
      catch { text.value = 'Нет связи с сервером, попробуйте ещё раз'; }
    };
    day.onchange = show;
    copy.onclick = async () => {                               // на адресе без https буфер браузера закрыт — копируем выделенный текст
      let ok = false;
      try { await navigator.clipboard.writeText(text.value); ok = true; } catch { text.focus(); text.select(); text.setSelectionRange(0, text.value.length); ok = document.execCommand('copy'); }
      copy.textContent = ok ? 'Скопировано' : 'Выделено, скопируйте сами';
    };
    show();
  }
  function setup(){
    const v = {...S.rules, seniors: [...S.rules.seniors]};
    const d = dialog('');
    const seg = (k, list) => `<div class="uzd-c">${list.map(([x, t]) => `<button type="button" data-k="${k}" data-v="${x}" aria-pressed="${String(v[k]) === String(x)}">${t}</button>`).join('')}</div>`;
    const draw = error => {
      d.innerHTML = `<h3>Настройка партов</h3><p>Кто отмечает «Не вышел» и раздаёт парты</p>${seg('by', [['any', 'Любой УЗК'], ['senior', 'Только старший']])}
        <p>Старшие: меняют настройки</p><div class="uzd-c">${S.people.map(p => `<button type="button" data-s="${p.id}" aria-pressed="${v.seniors.includes(p.id)}">${esc(p.name)}</button>`).join('')}</div>
        <p>Как делить парты</p>${seg('split', [['auto', 'Сайт сам поровну'], ['manual', 'Вручную']])}
        ${error ? `<div class="uzd-e" role="alert">${esc(error)}</div>` : ''}<div class="uzd-f"><button type="button" class="ok" data-save>Сохранить</button><button type="button" data-x>Закрыть</button></div>`;
    };
    d.addEventListener('click', async e => {
      const b = e.target.closest('button');
      if (!b) return;
      if (b.dataset.k){ v[b.dataset.k] = b.dataset.v; draw(); }
      else if (b.dataset.s){ const id = +b.dataset.s; v.seniors = v.seniors.includes(id) ? v.seniors.filter(x => x !== id) : [...v.seniors, id]; draw(); }
      else if (b.dataset.save !== undefined){ const error = await send('rules', v); if (error) draw(error); else d.close(); }
    });
    draw();
  }

  async function load(){
    const n = ++seq;
    try {
      const r = await fetch('/api/uzk/parts').then(x => x.json());
      if (n !== seq || busy || r.status !== 'success') return;
      if (JSON.stringify(S) === JSON.stringify(r)) return;                  // ничего не изменилось: открытый список не дёргаем
      S = r; render();
    } catch { /* нет связи — остаётся прежнее состояние, форма дефекта работает */ }
  }

  async function act(brandId, part, action){
    if (busy) return;
    busy = true; seq++;
    let error = '';
    try {
      const r = await fetch('/api/uzk/parts', {method: 'POST', headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({brand_id: brandId, part, action})}).then(x => x.json());
      if (r.brands) S = r;
      if (r.status !== 'success') error = r.message || 'Не получилось сохранить';
      else if (action === 'take'){ fresh = `${brandId}:${part}`; setModel(brandId); }
    } catch { error = 'Нет связи с сервером, попробуйте ещё раз'; }
    busy = false;
    render(error);
  }

  // взял парт — форма сразу на модели этого бренда; уже вписанные точки не трогаем
  function setModel(brandId){
    const b = S.brands.find(x => x.id === brandId), sel = document.getElementById('regModelSelect');
    if (b.models.includes(+sel.value) || [...document.querySelectorAll('#regPoints .rp-spot')].some(i => i.value.trim())) return;
    sel.value = b.models.length === 1 ? b.models[0] : '';
    sel.dispatchEvent(new Event('change'));
  }

  return {
    init(el){
      host = el;
      host.addEventListener('click', e => {
        const t = e.target.closest('button');
        if (!t) return;
        if (t.dataset.open !== undefined){ open = !open; render(); host.querySelector('[data-open]').focus(); }
        else if (t.dataset.brand){ brand = +t.dataset.brand; picked = null; render(); }
        else if (t.dataset.part) act(brand, +t.dataset.part, 'take');
        else if (t.dataset.team !== undefined){ team = !team; picked = null; render(); }
        else if (t.dataset.sum !== undefined) summary();
        else if (t.dataset.set !== undefined) setup();
        else if (t.dataset.away) send('absent', {worker_id: +t.dataset.away, on: !!t.dataset.on});
        else if (t.dataset.who){
          picked = [...host.querySelectorAll('[data-who][aria-pressed=true]')].map(x => +x.dataset.who);
          const id = +t.dataset.who;
          picked = picked.includes(id) ? picked.filter(x => x !== id) : [...picked, id];
          render();
        }
        else if (t.dataset.share !== undefined) send('share', {brand_id: brand, people: [...host.querySelectorAll('[data-who][aria-pressed=true]')].map(x => +x.dataset.who)});
        else if (t.dataset.act){ const r = t.closest('.uzp-m'); act(+r.dataset.b, +r.dataset.p, t.dataset.act); }
      });
      host.addEventListener('change', e => { const x = e.target; if (x.dataset.give && x.value) send('give', {brand_id: brand, part: +x.dataset.give, worker_id: +x.value}); });
      load();
      if (window.WeldMap3D) WeldMap3D.ready.then(() => { if (S && !busy) render(); });             // пришло число точек
      setInterval(() => { if (!document.hidden) load(); }, 60000);       // что взяли другие
      document.addEventListener('visibilitychange', () => { if (!document.hidden) load(); });
    },
    mine(modelId){
      const b = (S ? S.brands : []).find(x => x.models.includes(+modelId));
      return b ? b.parts.filter(minePart).map(p => p.part) : [];
    },
    model(){
      const m = [...new Set(myBrands().flatMap(b => b.models))];
      return !m.length ? null : m.length === 1 ? String(m[0]) : '';
    },
  };
})();
