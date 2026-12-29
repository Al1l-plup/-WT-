// Период в «Кейсах по гану» (app/static/defect-cases.js): в кейс, в «Взять часть» и в группу попадают только карточки периода.
const assert = require('node:assert'), fs = require('node:fs'), path = require('node:path'), vm = require('node:vm');
const TODAY = '2026-12-29';
const els = {}, sent = [], store = {};
const el = id => (els[id] ||= {id, on: {}, value: '', hidden: false, files: [], addEventListener(t, f){ this.on[t] = f; }, focus(){}});
const card = (id, last, more = {}) => ({UniqueID: id, gun_id: 7, g_num: 383, gun_model: 'X', problem_code: 'SN', status: 'in_review', current_stage_dept: 'ИТО',
  station_name: 'BS L-40', df_date: last, last_date: last, mine: true, assigned_worker_id: null, spot_number: String(id), ...more});
const ctx = {
  console, setTimeout, clearTimeout, ME: {dept: 'ИТО', uid: 5}, TAB: 'cases', CAUSE_GRP: {}, CK_WHY_BTN: '',
  BOARD: {open: [card(1, TODAY), card(2, TODAY, {df_date: '2026-11-04', is_serial: 1}), card(3, '2026-12-28'), card(4, '2026-12-23'), card(5, '2026-12-22'),
                 card(6, '2026-11-04'), card(7, TODAY, {current_stage_dept: 'Производство', mine: false}),
                 card(8, '2026-11-10', {gun_id: 8, g_num: 12})], unresolved: []},
  isoLocal: d => new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 10), isoToday: () => TODAY,
  $: el, esc: x => String(x), deptLabel: x => x, cameChip: () => '', isCompact: () => true, toast(){}, setBusy(){}, isBusy: () => false, loadBoard(){},
  readJson: r => r, jsonReq: (method, body) => ({method, body}), fetch: async (url, o) => { sent.push([url, o.body]); return {status: 'error', message: 'проверка'}; },
  document: {addEventListener(){}, querySelector: () => null}, PageState: {load: k => store[k] || null, save: (k, v) => { store[k] = v; }},
};
ctx.window = ctx;
vm.createContext(ctx);
const src = fs.readFileSync(path.join(__dirname, '../../app/static/defect-cases.js'), 'utf8');
const load = () => { vm.runInContext(src, ctx); ctx.CaseView.render(el('defectList')); };
// нажатие: target.closest(sel) находит кнопку с этим атрибутом
const press = async (sel, data) => { const list = sel === '[data-per]' ? el('csPer').on.click : el('csList').onclick;
  await list({target: {closest: s => s === sel ? {dataset: data} : null}}); await new Promise(r => setTimeout(r, 0)); };
const html = () => el('defectList').innerHTML;
const rows = () => [...html().matchAll(/data-open="(\d+)"/g)].map(m => +m[1]).sort((a, b) => a - b);
(async () => {
  load();
  assert.equal(ctx.CaseView.count(), 2);
  await press('.cs-head', {gun: '7'});
  assert.deepEqual(rows(), [1, 2, 3, 4, 5, 6, 7]);
  assert.match(html(), /7 карточек/); assert.doesNotMatch(html(), /cs-rest/);

  const picked = {today: [1, 2, 7], yesterday: [3], week: [1, 2, 3, 4, 7], month: [1, 2, 3, 4, 5, 7], all: [1, 2, 3, 4, 5, 6, 7]};
  for (const [per, ids] of Object.entries(picked)){ await press('[data-per]', {per}); assert.deepEqual(rows(), ids, per); }

  // за сегодня: «3 из 7», остальные названы, второй ган без сегодняшних дефектов в списке не стоит, на вкладке — все
  await press('[data-per]', {per: 'today'});
  assert.match(html(), /3 из 7/); assert.match(html(), /Ещё 4 карточки этого гана за другие дни/); assert.doesNotMatch(html(), /G\.12</);
  assert.equal(ctx.CaseView.count(), 2);
  // «Взять часть» и «Все» → группа: только сегодняшние карточки своей части
  await press('[data-claim]', {claim: '7|ИТО'});
  assert.deepEqual(JSON.parse(JSON.stringify(sent.pop())), ['/api/cases/claim', {ids: [1, 2]}]);
  await press('[data-pick]', {pick: '7|ИТО', code: '*'});
  assert.match(html(), /Отработать выбранные \(2\)/);
  await press('[data-group]', {group: '7|ИТО'});
  assert.deepEqual(JSON.parse(JSON.stringify(sent.pop())), ['/api/cases/checklist', {ids: [1, 2]}]);

  // сменили период — отмеченное снято: скрытая карточка в группу не уйдёт
  await press('[data-per]', {per: 'yesterday'});
  assert.doesNotMatch(html(), /Отработать выбранные/); await press('[data-per]', {per: 'today'}); assert.doesNotMatch(html(), /Отработать выбранные/);

  // свои даты: только старые; «с» и «по» перепутаны; период помнится при возвращении на страницу
  await press('[data-per]', {per: 'dates'});
  el('csFrom').value = ''; el('csTo').value = '2026-12-22'; el('csTo').on.change();
  const listRows = () => [...el('csList').innerHTML.matchAll(/data-open="(\d+)"/g)].map(m => +m[1]);
  assert.deepEqual(listRows(), [5, 6]); assert.match(el('csList').innerHTML, /по 22\.12\.2026/);
  el('csFrom').value = '2026-12-28'; el('csFrom').on.change();
  assert.deepEqual(listRows(), [3, 4, 5]); assert.match(el('csList').innerHTML, /с 22\.12\.2026 по 28\.12\.2026/);
  assert.deepEqual(JSON.parse(JSON.stringify(store['defect-cases'])), {per: 'dates', from: '2026-12-28', to: '2026-12-22'});
  load(); await press('.cs-head', {gun: '7'}); assert.deepEqual(rows(), [3, 4, 5]);

  // пусто за период — видно, что кейсы есть, и кнопка возвращает всё время
  el('csFrom').value = '2020-01-01'; el('csTo').value = '2020-01-02'; el('csTo').on.change();
  assert.match(el('csList').innerHTML, /кейсов нет с 01\.01\.2020 по 02\.01\.2020/); assert.match(el('csList').innerHTML, /Показать за всё время \(2\)/);
  await press('[data-alltime]', {}); assert.match(html(), /G\.12</);
  console.log('ok');
})().catch(e => { console.error(e); process.exit(1); });
