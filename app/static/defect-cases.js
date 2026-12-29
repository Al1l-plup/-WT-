// Кейсы по гану (вкладка «Кейсы» на странице «Дефекты»; решения Алибека 2026-12-18).
// Кейс — открытые карточки одного гана. У каждого отдела своя часть — карточки на его этапе.
// Отдел отмечает в своей части карточки с одной причиной и отрабатывает их одним действием:
// один чек-лист, одно фото точки, один шильдик. Что закроется, что уйдёт и куда, что останется
// в кейсе — считает сервер (/api/cases/plan, то же правило, что при сохранении), страница только
// показывает. Период (просьба Алибека 2026-12-29): в кейс собираются только карточки, где дефект последний раз
// нашли в эти дни, — сегодняшние 4 из 59 можно взять и отработать отдельно, остальные ждут в кейсе.
// На согласовании УЗК карточки видны в кейсе, но отрабатываются по одной, как раньше.
// Список кейсов собирается из доски (BOARD, поле gun_id) — отдельного запроса нет.
// Пользуется общими функциями страницы defects.html: $, esc, toast, setBusy, isBusy, readJson,
// jsonReq, compressImage, deptLabel, loadBoard, openDefectSheet, loadDetail, isCompact, CAUSE_GRP, cameChip.
(function(){
  const S = {open: null, all: false, q: '', sel: {}, group: null,   // open — ган раскрытого кейса; sel — ган → Set(id)
             per: 'all', from: '', to: ''};                          // период: ключ PERIODS, для 'dates' — свои даты
  const PERIODS = {all: 'Всё время', today: 'Сегодня', yesterday: 'Вчера', week: '7 дней', month: '30 дней', dates: 'Свои даты'};
  const saved = window.PageState && PageState.load('defect-cases');  // переживает переход в другой раздел, как и остальные фильтры
  if (saved && PERIODS[saved.per]) Object.assign(S, {per: saved.per, from: String(saved.from || ''), to: String(saved.to || '')});
  const PART_ORDER = ['Производство', 'WeldTeam', 'ИТО', 'ОТО'];
  const OUT_LABEL = {close: 'закроются → на согласование УЗК', handover: 'уйдут отделу причины', to_oto: 'уйдут в ОТО',
                     pass: 'уйдут дальше по маршруту',
                     delegate_oto: 'уйдут в ОТО', bounce: 'вернутся отделу', oto: 'вернутся с контрмерой ОТО'};
  const PLATE_OUT = ['to_oto', 'handover', 'pass', 'delegate_oto'];

  const myDept = () => ME.dept;
  const canPart = dept => !!(ME.is_admin || ME.privileged || ME.dept === 'WeldTeam' || (ME.dept && ME.dept === dept));

  // ── период ──
  // [с, по] включительно; null — за всё время. Дата карточки — последнее выявление: повтор сегодня — сегодняшний дефект.
  function range(){
    const back = n => { const d = new Date(isoToday() + 'T12:00'); d.setDate(d.getDate() - n); return isoLocal(d); };
    if (S.per === 'today') return [back(0), back(0)];
    if (S.per === 'yesterday') return [back(1), back(1)];
    if (S.per === 'week') return [back(6), back(0)];
    if (S.per === 'month') return [back(29), back(0)];
    if (S.per === 'dates' && (S.from || S.to)) return [dates()[0] || '0000-00-00', dates()[1] || '9999-12-31'];
    return null;
  }
  const dates = () => S.from && S.to && S.from > S.to ? [S.to, S.from] : [S.from, S.to];       // «с» позже «по» — перепутали местами
  const foundOn = d => String(d.last_date || d.df_date || '').slice(0, 10);
  const dm = v => v.split('-').reverse().join('.');
  function periodName(){
    if (S.per !== 'dates') return {today: 'за сегодня', yesterday: 'за вчера', week: 'за 7 дней', month: 'за 30 дней'}[S.per] || 'за всё время';
    const [f, t] = dates();
    return f && t ? (f === t ? 'за ' + dm(f) : `с ${dm(f)} по ${dm(t)}`) : f ? 'с ' + dm(f) : t ? 'по ' + dm(t) : 'за всё время';
  }
  function setPeriod(per, from = S.from, to = S.to){
    Object.assign(S, {per, from, to, sel: {}, group: null});         // отмеченное за другой период не должно уйти в группу
    if (window.PageState) PageState.save('defect-cases', {per, from, to});
  }

  // ── кейсы из доски ──
  // rng — период: в кейсе только его карточки (c.total — сколько их у гана всего); кейсов без таких карточек нет
  function cases(rng = range()){
    const by = new Map();
    BOARD.open.concat(BOARD.unresolved || []).forEach(d => {
      if (d.gun_id == null) return;
      if (!by.has(d.gun_id)) by.set(d.gun_id, []);
      by.get(d.gun_id).push(d);
    });
    return [...by].map(([gun, all]) => {
      const cards = rng ? all.filter(d => foundOn(d) >= rng[0] && foundOn(d) <= rng[1]) : all;
      if (!cards.length) return null;
      const parts = {}, otk = [], unres = [];
      cards.forEach(d => {
        if (d.status === 'pending_otk') otk.push(d);
        else if (d.status === 'unresolved') unres.push(d);
        else (parts[d.current_stage_dept || '—'] = parts[d.current_stage_dept || '—'] || []).push(d);
      });
      const codes = {};
      cards.forEach(d => { codes[d.problem_code || '—'] = (codes[d.problem_code || '—'] || 0) + 1; });
      const stations = [...new Set(cards.map(d => d.station_name).filter(s => s && s !== '—'))];
      const first = cards.reduce((m, d) => (!m || (d.df_date || '') < m) ? d.df_date : m, '');
      const mine = cards.filter(d => d.mine).length;
      return {gun, g: cards[0].g_num, type: cards[0].gun_model, cards, total: all.length, parts, otk, unres, codes, stations, first, mine};
    }).filter(Boolean);
  }
  function visible(){
    const q = S.q.trim().toLowerCase().replace(/^g\.?/, '');
    return cases().filter(c => (S.all || c.mine) && (!q || String(c.g).includes(q)
        || c.stations.some(s => s.toLowerCase().includes(q))))
      .sort((a, b) => b.mine - a.mine || b.cards.length - a.cards.length || a.g - b.g);
  }
  function count(){ return cases(null).filter(c => c.mine).length; }       // число на вкладке — за всё время

  const chip = (txt, cls = '') => `<span class="cs-chip ${cls}">${txt}</span>`;
  const codeChips = codes => Object.entries(codes).sort((a, b) => b[1] - a[1])
    .map(([k, n]) => chip(`${esc(k)} ${n}`)).join('');
  const sortedParts = parts => Object.keys(parts).sort((a, b) =>
    (b === myDept()) - (a === myDept()) || PART_ORDER.indexOf(a) - PART_ORDER.indexOf(b));

  // ── список ──
  function render(host){
    const list = visible();
    host.innerHTML = `<div class="zone-note">🧩 <b>Кейс</b> — открытые карточки одного гана. У каждого отдела своя часть.
        Отметьте карточки с одной причиной и отработайте их одним действием: один чек-лист, одно фото, один шильдик.
        Остальные останутся в кейсе. Кейс закроется, когда уйдёт последняя карточка. Нужны только свежие или только старые
        дефекты — выберите период (считается по дню, когда дефект нашли последний раз).</div>
      <div class="dfm cs-bar">
        <input id="csSearch" type="search" placeholder="🔎 G или станция" aria-label="Поиск кейса по G или станции" autocomplete="off" value="${esc(S.q)}">
        <label class="cs-all"><input type="checkbox" id="csAll"${S.all ? ' checked' : ''}> Все кейсы, не только мои</label>
      </div>
      <div class="cs-per" id="csPer" role="group" aria-label="За какой период собрать кейсы (день, когда нашли дефект)">
        <span class="muted">Дефекты за:</span>
        ${Object.entries(PERIODS).map(([k, t]) => `<button type="button" class="btn btn-ghost btn-sm" data-per="${k}" aria-pressed="${S.per === k}">${t}</button>`).join('')}
        ${S.per === 'dates' ? `<span class="cs-dates"><label>с <input type="date" id="csFrom" value="${esc(S.from)}"></label> <label>по <input type="date" id="csTo" value="${esc(S.to)}"></label></span>` : ''}
      </div>
      <div id="csList">${listHtml(list)}</div>`;
    $('csSearch').addEventListener('input', e => { S.q = e.target.value; relist(); });
    $('csAll').addEventListener('change', e => { S.all = e.target.checked; render(host); });
    $('csPer').addEventListener('click', e => {
      const b = e.target.closest('[data-per]');
      if (!b || b.dataset.per === S.per) return;
      setPeriod(b.dataset.per); rerender();
      const f = document.querySelector(`#csPer [data-per="${S.per}"]`); if (f) f.focus();
    });
    ['csFrom', 'csTo'].forEach(id => { const el = $(id); if (el) el.addEventListener('change', () => { setPeriod('dates', $('csFrom').value, $('csTo').value); relist(); }); });   // только список: дату набирают по цифре
    bindCase();
  }
  function relist(){ const l = $('csList'); if (l){ l.innerHTML = listHtml(visible()); bindCase(); } }   // без панели сверху: курсор остаётся в поле
  function listHtml(list){
    if (list.length) return list.map(caseHtml).join('');
    const rng = range(), other = rng ? cases(null).filter(c => S.all || c.mine).length : 0;
    return `<div class="muted" style="padding:1rem;text-align:center">${S.q.trim() ? 'По этому запросу кейсов нет' : S.all ? 'Открытых кейсов нет' : 'В ваших входящих кейсов нет'}${rng ? ' ' + periodName() : S.all || S.q.trim() ? '' : ' — отметьте «Все кейсы»'}${
      other ? `<div style="margin-top:.6rem"><button type="button" class="btn btn-ghost btn-sm" data-alltime>Показать за всё время (${other})</button></div>` : ''}</div>`;
  }
  function caseHtml(c){
    const open = S.open === c.gun;
    const parts = sortedParts(c.parts).map(p => chip(`${esc(deptLabel(p))} ${c.parts[p].length}`, p === myDept() ? 'mine' : '')).join('')
      + (c.otk.length ? chip(`УЗК согласование ${c.otk.length}`, 'otk') : '') + (c.unres.length ? chip(`не выявлены ${c.unres.length}`, 'unres') : '');
    return `<div class="cs-case${open ? ' open' : ''}" data-gun="${c.gun}">
      <button type="button" class="cs-head" aria-expanded="${open}" data-gun="${c.gun}">
        <span class="cs-g">G.${esc(String(c.g))}</span> <span class="muted">${esc(c.type && c.type !== '—' ? c.type : '')}</span>
        <span class="cs-n">${c.cards.length < c.total ? `${c.cards.length} из ${c.total}` : `${c.cards.length} ${plural(c.cards.length)}`}</span>
        <span class="cs-st muted">${esc(c.stations.slice(0, 2).join(', '))}${c.stations.length > 2 ? ' …' : ''}${c.first && !range() ? ' · с ' + esc(c.first) : ''}</span>
        <span class="cs-chips">${parts}</span><span class="cs-chips">${codeChips(c.codes)}</span>
      </button>
      ${open ? `<div class="cs-body">${bodyHtml(c)}</div>` : ''}
    </div>`;
  }
  function plural(n){ const m = n % 10, h = n % 100; return m === 1 && h !== 11 ? 'карточка' : (m >= 2 && m <= 4 && (h < 12 || h > 14) ? 'карточки' : 'карточек'); }

  function bodyHtml(c){
    const sel = S.sel[c.gun] || (S.sel[c.gun] = new Set());
    const present = new Set(c.cards.map(d => d.UniqueID));
    [...sel].forEach(id => { if (!present.has(id)) sel.delete(id); });   // ушла из кейса — из выбора тоже
    let html = sortedParts(c.parts).map(p => partHtml(c, p, sel)).join('');
    if (c.otk.length) html += `<div class="cs-part"><div class="cs-ph">На согласовании УЗК — ${c.otk.length} <span class="muted">(УЗК согласует каждую карточку отдельно, как раньше)</span></div>${c.otk.map(d => rowHtml(d, false)).join('')}</div>`;
    if (c.unres.length) html += `<div class="cs-part"><div class="cs-ph">Не выявлены — ${c.unres.length} <span class="muted">(недельный разбор)</span></div>${c.unres.map(d => rowHtml(d, false)).join('')}</div>`;
    if (c.cards.length < c.total) html += `<div class="cs-rest muted">Показаны дефекты ${periodName()}. Ещё ${c.total - c.cards.length} ${plural(c.total - c.cards.length)} этого гана за другие дни — отработка их не затронет.
      <button type="button" class="btn btn-ghost btn-sm" data-alltime>Показать все ${c.total}</button></div>`;
    return html;
  }
  function partHtml(c, p, sel){
    const cards = c.parts[p], act = canPart(p) && p !== 'ОТК';
    const mineN = cards.filter(d => d.assigned_worker_id === ME.uid).length;
    const free = cards.filter(d => !d.assigned_worker_id);
    const busy = cards.length - mineN - free.length;
    const picked = cards.filter(d => sel.has(d.UniqueID));
    const byCode = {};
    cards.forEach(d => (byCode[d.problem_code || '—'] = byCode[d.problem_code || '—'] || []).push(d));
    const key = `${c.gun}|${p}`;
    const g = S.group && S.group.key === key ? S.group : null;
    return `<div class="cs-part${p === myDept() ? ' mine' : ''}" data-part="${esc(p)}">
      <div class="cs-ph">${esc(deptLabel(p))} — ${cards.length} ${plural(cards.length)}
        <span class="muted">${mineN ? ` · у вас в работе ${mineN}` : ''}${busy ? ` · у других ${busy}` : ''}${free.length ? ` · свободно ${free.length}` : ''}</span></div>
      ${act ? `<div class="cs-tools">
          ${free.length ? `<button type="button" class="btn btn-primary btn-sm" data-claim="${esc(key)}">✋ Взять часть (${free.length})</button>` : ''}
          ${Object.keys(byCode).length > 1 ? Object.entries(byCode).map(([k, ds]) => `<button type="button" class="btn btn-ghost btn-sm" data-pick="${esc(key)}" data-code="${esc(k)}" title="Отметить все карточки с кодом ${esc(k)}">☑ ${esc(k)} (${ds.length})</button>`).join('') : ''}
          <button type="button" class="btn btn-ghost btn-sm" data-pick="${esc(key)}" data-code="*">☑ Все</button>
          ${picked.length ? `<button type="button" class="btn btn-ghost btn-sm" data-unpick="${esc(key)}">✕ Снять</button>` : ''}
        </div>` : ''}
      ${cards.map(d => rowHtml(d, act, sel, mineN > 0)).join('')}
      ${act && picked.length ? `<div class="cs-go"><button type="button" class="btn btn-success" data-group="${esc(key)}">🧩 Отработать выбранные (${picked.length})</button></div>` : ''}
      ${g ? `<div class="cs-group" id="csGroup">${groupHtml(g)}</div>` : ''}
    </div>`;
  }
  function rowHtml(d, act, sel, partMine){
    const who = d.status === 'pending_otk' ? chip('ждёт решения УЗК', 'otk')
      : d.status === 'unresolved' ? chip('недельный разбор', 'unres')
      : d.assigned_worker_id === ME.uid ? chip('в работе у вас', 'mine')
      : d.assigned_worker_id ? chip('в работе: ' + esc(d.assignee_name || '—'))
      : (partMine ? chip('🆕 новая — не взята', 'new') : chip('свободна'));
    const spot = d.spot_number && d.spot_number !== '—' ? 'т. ' + esc(d.spot_number) : '';
    const flags = (d.is_b_point ? '⚠B ' : '') + (d.is_serial ? '🔁 ' : '');
    return `<div class="cs-row">
      ${act ? `<label class="cs-cb"><input type="checkbox" data-id="${d.UniqueID}"${sel && sel.has(d.UniqueID) ? ' checked' : ''} aria-label="Отметить карточку #${d.UniqueID}"></label>` : ''}
      <button type="button" class="cs-card" data-open="${d.UniqueID}" title="Открыть карточку">
        <b>${esc(d.problem_code || '—')}</b> ${flags}${spot} <span class="muted">${esc(d.model || '')} · ${esc(d.last_date || d.df_date || '')} · #${d.UniqueID}</span> ${who} ${cameChip(d)}
      </button>
    </div>
    ${!isCompact() ? `<div class="cs-detail" id="csd-${d.UniqueID}" hidden><div class="dcard-body" id="body-${d.UniqueID}"></div></div>` : ''}`;
  }

  // ── события ──
  function findCase(gun){ return cases().find(c => c.gun === gun); }
  function rerender(){ const host = $('defectList'); if (host && TAB === 'cases') render(host); }
  function bindCase(){
    const list = $('csList'); if (!list) return;
    list.onclick = e => {
      const h = e.target.closest('.cs-head');
      if (h){ const gun = +h.dataset.gun; S.open = S.open === gun ? null : gun; S.group = null; rerender(); return; }
      if (e.target.closest('[data-alltime]')){ setPeriod('all'); rerender(); return; }
      const o = e.target.closest('[data-open]');
      if (o){ openCard(+o.dataset.open); return; }
      const cl = e.target.closest('[data-claim]');
      if (cl){ claimPart(cl.dataset.claim); return; }
      const pk = e.target.closest('[data-pick]');
      if (pk){ pick(pk.dataset.pick, pk.dataset.code); return; }
      const up = e.target.closest('[data-unpick]');
      if (up){ const [gun] = up.dataset.unpick.split('|'); S.sel[+gun] = new Set(); S.group = null; rerender(); return; }
      const gr = e.target.closest('[data-group]');
      if (gr){ openGroup(gr.dataset.group); }
    };
    list.onchange = e => {
      const cb = e.target.closest('.cs-cb input'); if (!cb) return;
      const gun = S.open, sel = S.sel[gun] || (S.sel[gun] = new Set());
      cb.checked ? sel.add(+cb.dataset.id) : sel.delete(+cb.dataset.id);
      S.group = null;            // выбор изменился — панель группы собирается заново
      rerender();
    };
  }
  function partCards(key){
    const [gun, part] = [+key.split('|')[0], key.slice(key.indexOf('|') + 1)];
    const c = findCase(gun);
    return c ? (c.parts[part] || []) : [];
  }
  function pick(key, code){
    const gun = +key.split('|')[0], sel = S.sel[gun] || (S.sel[gun] = new Set());
    partCards(key).forEach(d => { if (code === '*' || (d.problem_code || '—') === code) sel.add(d.UniqueID); });
    S.group = null; rerender();
  }
  function openCard(id){
    if (isCompact()){ openDefectSheet(id); return; }
    const box = $('csd-' + id); if (!box) return;
    box.hidden = !box.hidden;
    if (!box.hidden) loadDetail(id);
  }
  async function claimPart(key){
    if (isBusy()) return;
    const ids = partCards(key).filter(d => !d.assigned_worker_id).map(d => d.UniqueID);
    setBusy(true, 'Берём в работу…');
    let msg = '';
    try {
      const r = await fetch('/api/cases/claim', jsonReq('POST', {ids})).then(readJson);
      msg = r.message || '';
    } catch { msg = 'Нет связи с сервером — не взято, повторите'; }
    finally { setBusy(false); toast(msg); loadBoard(); }
  }

  // ── группа: чек-лист / «Закрыть» и «Дальше», план, фото ──
  async function openGroup(key){
    const gun = +key.split('|')[0];
    const ids = partCards(key).map(d => d.UniqueID).filter(id => S.sel[gun] && S.sel[gun].has(id));
    S.group = {key, ids, loading: true};
    rerender();
    let r;
    try { r = await fetch('/api/cases/checklist', jsonReq('POST', {ids})).then(readJson); }
    catch { r = {status: 'error', message: 'Нет связи с сервером'}; }
    if (!S.group || S.group.key !== key) return;
    if (r.status !== 'success'){ S.group = {key, ids, error: r.message}; rerender(); return; }
    S.group = {key, ids, mode: r.mode, dept: r.dept, items: r.items, brief: r.brief || [], passOnly: !!r.pass_only,
               byId: Object.fromEntries(r.items.map(i => [i.id, i])), marks: {},
               action: {checklist: 'checklist', oto: 'oto'}[r.mode] || (r.pass_only ? 'pass' : 'close'), plan: null, seq: 0};
    // вернулись от ОТО с одной и той же контрмерой — не печатать её второй раз
    if (r.mode === 'plain' && S.group.brief.length === 1) S.group.cm = S.group.brief[0].text;
    rerender();
    refreshPlan();
  }
  function groupHtml(g){
    if (g.loading) return '<div class="d-loading"><span class="spin" aria-hidden="true"></span>Собираем чек-лист группы…</div>';
    if (g.error) return `<div class="alert alert-danger">${esc(g.error)}</div>`;
    if (g.mode === 'mixed') return `<div class="alert alert-warn">Часть отмеченных карточек вернулась от ОТО (у них только «Закрыть» / «Дальше»), часть — через чек-лист. Отработайте их разными группами.</div>`;
    const head = `<div class="ck-head">Группа: ${g.ids.length} ${plural(g.ids.length)} · ${esc(deptLabel(g.dept))}</div>`;
    let body = '';
    if (g.mode === 'checklist'){
      const many = ckGrouped(g.items);
      let grp = null;
      body = `<div class="muted">Отметьте найденное. Причина относится только к карточкам с галочкой у их кода — остальные останутся в кейсе. Ничего не нашли — сразу кнопка внизу.</div>${CK_WHY_BTN}`;
      g.items.forEach(it => {
        if (many && it.grp !== grp){ grp = it.grp; body += `<div class="ck-grp">${esc(CAUSE_GRP[grp] || grp)}</div>`; }
        const m = g.marks[it.id], single = it.choices.length === 1;
        body += `<div class="ck-item">
          <button type="button" class="ck-tog" aria-pressed="${!!m}" data-ck="${it.id}">${esc(it.text)} <span class="cs-codes">${it.codes.map(esc).join(', ')} · ${it.ids.length} шт.</span>${ckWhy(it)}</button>
          <div class="ck-res"${m ? '' : ' hidden'}>
            ${it.hint ? `<div class="ck-hint">Что сделать: ${esc(it.hint)}</div>` : ''}
            ${it.choices.map(r => `<button type="button" data-ckr="${it.id}" data-r="${r}" aria-pressed="${!!m && (single || m.result === r)}">${esc(ckChoiceLabel(it, r))}</button>`).join('')}
            ${it.other ? `<input type="text" maxlength="200" data-cko="${it.id}" placeholder="Что именно нашли (обязательно)" value="${esc(m ? m.text : '')}">` : ''}
          </div></div>`;
      });
    } else if (g.mode === 'oto'){
      body = briefHtml('Что просят сделать', g.brief) + `<div class="muted">Сделайте и напишите, что сделали. Карточки вернутся отделу, который их передал, — он перепроверит и закроет.</div>
        <div class="fgroup" style="margin-top:.5rem"><label class="lbl" for="csCm">Что сделали (обязательно)</label><textarea id="csCm" maxlength="500">${esc(g.cm || '')}</textarea></div>`;
    } else {
      body = briefHtml('✓ Вернулись из ОТО — контрмера выполнена', g.brief) + `<div class="muted">Перепроверьте точки и отметьте итог — чек-лист заново не нужен.</div>
        <div class="cs-acts">
          <label${g.passOnly ? ' class="muted"' : ''}><input type="radio" name="csAct" value="close"${g.action === 'close' ? ' checked' : ''}${g.passOnly ? ' disabled' : ''}> ✓ Закрыть → УЗК${g.passOnly ? ' — пока нельзя: осталась причина за другим отделом' : ''}</label>
          <label><input type="radio" name="csAct" value="pass"${g.action === 'pass' ? ' checked' : ''}> → Передать дальше</label>
        </div>
        ${g.action === 'close' ? `<div class="fgroup"><label class="lbl" for="csCause">Причина</label><input type="text" id="csCause" maxlength="500" value="${esc(g.cause || '')}"></div>
          <div class="fgroup"><label class="lbl" for="csCm">Контрмера (обязательно)</label><textarea id="csCm" maxlength="500">${esc(g.cm || '')}</textarea></div>`
        : `<div class="fgroup"><label class="lbl" for="csNote">Комментарий${g.passOnly ? ' (по желанию) — причина уже записана' : ' — что проверили и почему передаёте'}</label><textarea id="csNote" maxlength="500">${esc(g.note || '')}</textarea></div>`}`;
    }
    const p = g.plan;
    const need = p && p.ok ? p : {};
    return head + body + `
      ${g.mode === 'checklist' ? `<div class="fgroup" style="margin-top:.6rem"><label class="lbl" for="csComment">Комментарий (по желанию)</label><textarea id="csComment" maxlength="500">${esc(g.comment || '')}</textarea></div>` : ''}
      <div class="fgroup" id="csVinBox"${need.need_vin ? '' : ' hidden'}><label class="lbl" for="csVin">VIN — на каком авто проверили (обязательно, станция MB/UB)</label><input type="text" id="csVin" value="${esc(g.vin || '')}"></div>
      <div class="fgroup" id="csPhotoBox"${need.need_photo ? '' : ' hidden'}><label class="lbl" for="csPhoto">Фото точки после контрмеры — одно на группу (обязательно)</label><input type="file" accept="image/*" id="csPhoto" data-pm-mark="off"></div>
      <div class="fgroup" id="csPlateBox"${need.need_plate ? '' : ' hidden'}><label class="lbl" for="csPlate">Фото шильдика сварочного пистолета — одно на группу (обязательно)</label><input type="file" accept="image/*" id="csPlate" data-pm-mark="off"></div>
      <div class="ck-out" id="csPlan">${planHtml(g)}</div>
      <div id="csAlert" class="hidden"></div>
      <button type="button" class="btn btn-success" id="csSubmit"${p && p.ok && p.acting ? '' : ' disabled'}>${esc(p && p.ok && p.acting ? `Сохранить: ${p.acting} ${plural(p.acting)}` : 'Сохранить')}</button>`;
  }
  function briefHtml(title, list){   // что просили ОТО / что ОТО сделал: каждое — отдельной строкой
    return list.length ? `<div class="cz"><div class="cz-h">${esc(title)}</div><ol>${list.map(x =>
      `<li><div><div class="cz-x">${esc(x.text)}</div><div class="cz-m">${x.n} ${plural(x.n)}</div></div></li>`).join('')}</ol></div>` : '';
  }
  function planHtml(g){
    const p = g.plan;
    if (!p) return '<span class="muted">Считаем, что будет с карточками…</span>';
    if (!p.ok) return `<span class="muted">${esc(p.message)}</span>`;
    const groups = {};
    p.plan.forEach(x => {
      const k = x.outcome ? x.outcome + '|' + (x.to || '') : 'stay|' + (x.stay === 'pending' ? x.to || '' : '');
      (groups[k] = groups[k] || []).push(x.code || '—');
    });
    const codes = arr => { const n = {}; arr.forEach(c => { n[c] = (n[c] || 0) + 1; }); return Object.entries(n).map(([c, k]) => `${esc(c)}×${k}`).join(', '); };
    return Object.entries(groups).map(([k, arr]) => {
      const [oc, to] = k.split('|');
      if (oc === 'stay') return `<div>⏸ Останутся в кейсе: <b>${arr.length}</b> (${codes(arr)}) — ${to
        ? `осталась причина за отделом «${esc(deptLabel(to))}», закрыть нельзя: выберите «Передать дальше»` : 'причина не к их коду'}</div>`;
      const where = oc === 'pass' ? (to ? `дальше: ${esc(deptLabel(to))}` : 'в «не выявленные»') : (to && !['close'].includes(oc) ? esc(deptLabel(to)) : '');
      return `<div>${oc === 'close' ? '✓' : '→'} <b>${arr.length}</b> (${codes(arr)}) ${esc(OUT_LABEL[oc] || oc)}${where ? ' — ' + where : ''}</div>`;
    }).join('');
  }
  function collect(g){
    const causes = Object.entries(g.marks).map(([id, m]) => ({id: +id, result: m.result, text: (m.text || '').trim()}));
    return {ids: g.ids, action: g.action, causes};
  }
  let planTimer = null;
  function refreshPlan(){
    const g = S.group; if (!g || !g.mode || g.mode === 'mixed') return;
    clearTimeout(planTimer);
    if (Object.values(g.marks).some(m => !m.result)){
      g.plan = {ok: false, message: 'Для каждой найденной причины выберите: исправили или нет'}; paintPlan(); return;
    }
    planTimer = setTimeout(async () => {
      const seq = ++g.seq;
      let r;
      try { r = await fetch('/api/cases/plan', jsonReq('POST', collect(g))).then(readJson); }
      catch { r = {status: 'error', message: 'Нет связи с сервером'}; }
      if (S.group !== g || seq !== g.seq) return;
      g.plan = r.status === 'success'
        ? {ok: true, plan: r.plan, need_photo: r.need_photo, need_plate: r.need_plate, need_vin: r.need_vin,
           acting: r.plan.filter(x => x.outcome).length}
        : {ok: false, message: r.message};
      paintPlan();
    }, 200);
  }
  function paintPlan(){   // без перерисовки всей панели: выбранные файлы и набранный текст не теряются
    const g = S.group, p = g.plan || {};
    const set = (id, on) => { const el = $(id); if (el) el.hidden = !on; };
    set('csVinBox', p.ok && p.need_vin); set('csPhotoBox', p.ok && p.need_photo); set('csPlateBox', p.ok && p.need_plate);
    const pl = $('csPlan'); if (pl) pl.innerHTML = planHtml(g);
    const b = $('csSubmit');
    if (b){ const ok = p.ok && p.acting; b.disabled = !ok; b.textContent = ok ? `Сохранить: ${p.acting} ${plural(p.acting)}` : 'Сохранить'; }
  }
  function keepText(g){   // перед перерисовкой панели — сохранить набранное
    const v = id => { const el = $(id); return el ? el.value : undefined; };
    ['comment:csComment', 'vin:csVin', 'cause:csCause', 'cm:csCm', 'note:csNote'].forEach(s => {
      const [k, id] = s.split(':'); const x = v(id); if (x !== undefined) g[k] = x;
    });
  }
  document.addEventListener('click', e => {
    const g = S.group; if (!g || !e.target.closest('#csGroup')) return;
    const t = e.target.closest('[data-ck]');
    if (t){
      const id = +t.dataset.ck, it = g.byId[id];
      keepText(g);
      if (g.marks[id]) delete g.marks[id]; else g.marks[id] = {result: it.choices.length === 1 ? it.choices[0] : null, text: ''};
      repaintGroup(); refreshPlan(); return;
    }
    const r = e.target.closest('[data-ckr]');
    if (r){ const m = g.marks[+r.dataset.ckr]; if (m){ keepText(g); m.result = r.dataset.r; repaintGroup(); refreshPlan(); } return; }
    if (e.target.closest('#csSubmit')) submit();
  });
  document.addEventListener('input', e => {
    const g = S.group; if (!g) return;
    const o = e.target.closest('[data-cko]');
    if (o){ const m = g.marks[+o.dataset.cko]; if (m) m.text = o.value; }
  });
  document.addEventListener('change', e => {
    const g = S.group; if (!g || !e.target.matches('#csGroup input[name=csAct]')) return;
    keepText(g); g.action = e.target.value; repaintGroup(); refreshPlan();
  });
  function repaintGroup(){
    const box = $('csGroup'); if (!box) return;
    const files = ['csPhoto', 'csPlate'].map(id => $(id) && $(id).files.length ? $(id).files : null);
    box.innerHTML = groupHtml(S.group);
    // выбранные файлы не теряем: перерисовка — только разметка, файлы переносим в новые поля
    ['csPhoto', 'csPlate'].forEach((id, i) => { if (files[i] && $(id)){ try { $(id).files = files[i]; } catch { /* старый браузер */ } } });
  }
  function alertGroup(type, msg){ const el = $('csAlert'); if (el) showAlert(el, type, msg); else toast(msg); }
  async function submit(){
    const g = S.group; if (!g || isBusy()) return;
    keepText(g);
    const p = g.plan;
    if (!p || !p.ok || !p.acting) return alertGroup('warn', (p && p.message) || 'Подождите — считаем, что будет с карточками');
    const causes = collect(g).causes;
    if (causes.some(c => g.byId[c.id] && g.byId[c.id].other && !c.text)) return alertGroup('warn', '«Другое» — коротко напишите, что нашли');
    if (g.action === 'close' && g.mode === 'plain' && !(g.cm || '').trim()) return alertGroup('warn', 'Укажите контрмеру');
    if (g.action === 'oto' && !(g.cm || '').trim()) return alertGroup('warn', 'Напишите, что сделали');
    if (g.action === 'pass' && p.plan.some(x => x.outcome === 'pass') && !(g.note || '').trim()) return alertGroup('warn', 'Добавьте комментарий — что проверили и почему передаёте');
    if (p.need_vin && !(g.vin || '').trim()) return alertGroup('warn', 'Станция MB/UB — укажите VIN');
    const photo = $('csPhoto'), plate = $('csPlate');
    if (p.need_photo && !(photo && photo.files.length)) return alertGroup('warn', 'Сфотографируйте точку после контрмеры — одно фото на группу');
    if (p.need_plate && !(plate && plate.files.length)) return alertGroup('warn', 'Сфотографируйте шильдик сварочного пистолета — одно фото на группу');
    setBusy(true, 'Сохраняем группу…');
    let done = '';
    try {
      const fd = new FormData();
      fd.append('ids', JSON.stringify(g.ids));
      fd.append('action', g.action);
      fd.append('causes', JSON.stringify(causes));
      fd.append('comment', g.comment || '');
      fd.append('vin', g.vin || '');
      fd.append('cause', g.cause || '');
      fd.append('countermeasure', g.cm || '');
      fd.append('note', g.note || '');
      if (p.need_photo && photo.files.length) fd.append('photo', await compressImage(photo.files[0]), 'spot.jpg');
      if (p.need_plate && plate.files.length) fd.append('plate', await compressImage(plate.files[0]), 'nameplate.jpg');
      const r = await fetch('/api/cases/act', {method: 'POST', body: fd}).then(readJson);
      if (r.status === 'success'){
        done = r.message;
        const gun = +g.key.split('|')[0];
        if (S.sel[gun]) g.ids.forEach(id => S.sel[gun].delete(id));
        S.group = null;
        loadBoard();
      } else alertGroup('danger', r.message);
    } catch { alertGroup('danger', 'Нет связи с сервером — группа не сохранена, повторите'); }
    finally { setBusy(false); if (done) toast(done); }
  }

  window.CaseView = {render, count};
})();
