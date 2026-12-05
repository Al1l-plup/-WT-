/* Регрессионная проверка ColResize._split (static/col-resize.js) без браузера: граница между
   колонками меняет только две соседние, сумма та же, ни одна не уже минимума.
   Вызывается из tests/test_col_resize.py. Выход 0 — ок, 1 — провал. */
const path = require('path');
global.window = { addEventListener() {} };
global.document = { head: null, documentElement: { classList: { add() {}, remove() {} } } };
require(path.join(__dirname, '..', '..', 'app', 'static', 'col-resize.js'));
const CR = global.window.ColResize;

let fail = 0;
const eq = (name, got, want) => {
  const a = JSON.stringify(got), b = JSON.stringify(want);
  if (a !== b) { console.error('FAIL', name, '\n  got ', a, '\n  want', b); fail++; }
  else console.log('ok  ', name);
};
const sum = a => a.reduce((x, y) => x + y, 0);

if (!CR || typeof CR._split !== 'function' || typeof CR.attach !== 'function' || typeof CR.reset !== 'function') {
  console.error('window.ColResize { attach, reset, _split } не найден'); process.exit(1);
}
const w = [30, 50, 80, 60];
eq('станцию шире: левая +20, правая −20', CR._split(w, 1, 20, 24), [30, 70, 60, 60]);
eq('уже: левая −10, правая +10', CR._split(w, 2, -10, 24), [30, 50, 70, 70]);
eq('остальные колонки не трогаются', CR._split(w, 0, 5, 24).slice(2), [80, 60]);
eq('сумма ширин та же', sum(CR._split(w, 1, 37, 24)), sum(w));
eq('правая не уже минимума', CR._split(w, 1, 500, 24), [30, 106, 24, 60]);
eq('левая не уже минимума', CR._split(w, 1, -500, 24), [30, 24, 106, 60]);
eq('граница за последней колонкой — без изменений', CR._split(w, 3, 10, 24), w);
eq('две колонки уже 2×минимум — не меняем', CR._split([20, 20], 0, 5, 24), [20, 20]);
eq('исходный массив не меняется', (CR._split(w, 1, 20, 24), w), [30, 50, 80, 60]);

process.exit(fail ? 1 : 0);
