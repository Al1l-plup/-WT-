/* «Дефекты» ↔ 3D-карта точек сварки (/defects/3d, app/static/weldmap3d.js).
 *
 * Карта открывается окном поверх страницы — форма УЗК, карточка и список под ней остаются как были.
 *   WeldMap3D.record()         — форма УЗК: выбрать точки на кузове, номера встанут в поля формы;
 *   WeldMap3D.defect(id)       — карточка: показать точку этого дефекта;
 *   WeldMap3D.all()            — журнал: все текущие дефекты.
 * Кнопки видны, только когда у модели есть 3D (info.json). Подключается ДО основного скрипта страницы:
 * «назад» телефона сначала закрывает карту, а не окно под ней.
 */
window.WeldMap3D = (() => {
  const css = document.createElement('style');
  css.textContent = `.wm3d-on{overflow:hidden!important}.wm3d{position:fixed;inset:0;width:100%;height:100vh;height:100dvh;max-width:none;max-height:none;margin:0;padding:0;border:0;background:var(--bg)}
    .wm3d iframe{display:block;width:100%;height:100%;border:0}.wm3d-off [data-wm3d]{display:none!important}`;
  document.head.append(css);
  document.documentElement.classList.add('wm3d-off');
  let MODELS = {}, PARTS = {}, dlg = null, after = null;
  const ready = fetch('/defects/3d/info.json').then(r => r.json()).then(j => {
    MODELS = j.models || {}; PARTS = j.parts || {};
    document.documentElement.classList.toggle('wm3d-off', !Object.keys(MODELS).length);
  }).catch(() => {});

  function open(url){
    if (dlg) return;
    dlg = document.createElement('dialog');
    dlg.className = 'wm3d';
    dlg.setAttribute('aria-label', '3D-карта точек сварки');
    const f = document.createElement('iframe');
    f.title = '3D-карта точек сварки'; f.src = url;
    dlg.append(f);
    dlg.addEventListener('cancel', e => { e.preventDefault(); close(); });
    document.body.append(dlg);
    document.documentElement.classList.add('wm3d-on');       // прокрутка страницы под картой не нужна: её полоса закрывала край карты
    history.pushState({...(history.state || {}), wm3d: true}, '', location.href);
    dlg.showModal();
  }
  // then — что сделать, когда карта уже закрыта (запись истории снята)
  function close(then){ if (dlg){ after = then || null; history.back(); } }
  window.addEventListener('popstate', e => {
    if (!dlg) return;
    e.stopImmediatePropagation();
    dlg.remove(); dlg = null;
    document.documentElement.classList.remove('wm3d-on');
    const f = after; after = null;
    if (f) f();
  });

  const rows = () => [...document.querySelectorAll('#regPoints .rp-row')];
  const spot = r => r.querySelector('.rp-spot');
  const code = r => r.querySelector('.rp-code');
  const setCode = (r, v) => { const s = code(r); s.dataset.want = v; s.value = v; if (v) s.dataset.own = '1'; else delete s.dataset.own; };    // own — код первой строки его не перепишет
  const key = s => String(s).trim().replace(/^0+(?=\d)/, '');

  return {
    ready,
    record(){
      const sel = document.getElementById('regModelSelect'), al = document.getElementById('regAlert');
      const own = sel.value ? null : UzkParts.model();     // модель не выбрана — берём бренд своих партов
      if (own){ sel.value = own; sel.dispatchEvent(new Event('change')); }
      let model = MODELS[sel.value];
      if (!sel.value && own === null && Object.keys(MODELS).length === 1){   // 3D одна — её и берём
        sel.value = Object.keys(MODELS)[0]; sel.dispatchEvent(new Event('change')); model = MODELS[sel.value];
      }
      if (!model){ showAlert(al, 'warn', sel.value ? 'У этой модели пока нет 3D — впишите номер точки' : 'Сначала выберите модель'); return; }
      open('/defects/3d?ctx=record#' + encodeURIComponent(model));
    },
    defect(id){ open('/defects/3d?d=' + id); },
    all(){ open('/defects/3d'); },
    has: modelId => !!MODELS[modelId],
    missing: modelId => !!modelId && Object.keys(MODELS).length > 0 && !MODELS[modelId],      // модель есть, а 3D для неё ещё не сделали
    partPoints: modelIds => PARTS[modelIds.map(id => MODELS[id]).find(Boolean)] || {},     // {парт: точек}, если у бренда есть 3D
    // ── вызывает карта из фрейма ──
    close: () => close(),
    parts: () => UzkParts.mine(document.getElementById('regModelSelect').value),
    already: () => rows().filter(r => spot(r).value.trim()).map(r => ({no: key(spot(r).value), station: r.dataset.wm3d || '', code: code(r).value})),
    picked(list){
      close(() => {
        const same = (r, p) => key(spot(r).value) === p.no;
        // точку сняли на карте — убираем её поле; вписанное руками, чего на карте нет, не трогаем
        rows().forEach(r => { if (r.dataset.wm3d !== undefined && r.dataset.wm3dNo === key(spot(r).value) && !list.some(p => same(r, p))){
          const c = document.getElementById('regComment'), t = `№ ${r.dataset.wm3dNo}: станция ${r.dataset.wm3d}`;       // строка о станции, которую карта дописала сама
          c.value = c.value.split('\n').filter(x => x !== t).join('\n');
          spot(r).value = ''; delete r.dataset.wm3d; setCode(r, ''); spot(r).dispatchEvent(new Event('input')); } });
        for (const p of list){
          let r = rows().find(x => same(x, p));
          if (!r){
            r = rows().find(x => !spot(x).value.trim());
            if (!r){ document.getElementById('regAddPoint').click(); r = rows().pop(); }
            spot(r).value = p.no;
            spot(r).dispatchEvent(new Event('input'));          // форма сама проверит ган и станцию
          }
          r.dataset.wm3d = p.station; r.dataset.wm3dNo = p.no;
          setCode(r, p.code || '');                           // вид, выбранный на карте; в форме его можно поменять
          if (p.twin){                                          // номер есть на двух станциях — какая из них, видно по комментарию
            const c = document.getElementById('regComment'), t = `№ ${p.no}: станция ${p.station}`;
            if (!c.value.includes(t)) c.value = [c.value.trim(), t].filter(Boolean).join('\n');
          }
        }
        const empty = rows().find(r => spot(r).value.trim() && !code(r).value);
        if (empty) code(empty).focus();
      });
    },
    openDefect(id){
      close(() => {
        const tab = BOARD.open.some(d => d.UniqueID === id) ? 'all' : 'unresolved';
        document.querySelector(`.dtab[data-tab="${tab}"]`).click();
        if (isCompact()){ openDefectSheet(id); return; }
        if (!currentRows().some(d => d.UniqueID === id)){ FILT = {}; GQ = ''; renderList(); }
        openId = id;
        renderRows();
        document.querySelector(`tr.drow[data-id="${id}"]`)?.scrollIntoView({block: 'center'});
      });
    },
  };
})();
