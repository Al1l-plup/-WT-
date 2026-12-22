/* Рисунки и цвета видов дефекта шпильки: «Журнал» и аналитика в нём (просьба 2026-12-22).
 *
 * Вид сбоку: внизу лист металла, на нём шпилька с резьбой. Как выглядит каждый вид — по фото из журнала.
 * Ключи — коды видов в базе (app/studs.py: CATEGORIES), 'unknown' — вид не записан, 'all' — все виды.
 * Цвета: металл — цвет текста (currentColor), сам дефект — var(--c), его задаёт страница. */
(function () {
  'use strict';
  const LIST = '<path d="M3 35h50" stroke="currentColor" stroke-width="5" stroke-linecap="round" opacity=".38"/>';
  // стержень вдоль линии d, поверх — риски резьбы; colour — чем красить
  const rod = (d, colour) => `<path d="${d}" stroke="${colour || 'currentColor'}" stroke-width="8"${colour ? '' : ' opacity=".8"'}/>`
    + `<path d="${d}" stroke="var(--surf,#fff)" stroke-width="8" stroke-dasharray="1.1 2.4" stroke-dashoffset="-2" opacity=".75"/>`;
  const foot = (x, y, half = 8) => `<path d="M${x - half} ${y}h${half * 2}" stroke="currentColor" stroke-width="4" stroke-linecap="round" opacity=".8"/>`;
  const c = 'stroke="var(--c)" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"';
  const ghost = x => `<path d="M${x - 4} 27V8.5q0-2 2-2h4q2 0 2 2V27M${x - 9} 31v-2q0-2 2-2h14q2 0 2 2v2" ${c} stroke-dasharray="3 3.4"/>`;
  const pic = body => `<svg class="dp" viewBox="0 0 56 40" width="56" height="40" fill="none" aria-hidden="true">${body}</svg>`;

  // цвет вида — одинаковый на графиках аналитики (stud_analytics.js: Ui) и в журнале
  window.DefectColors = {
    missing: '#CF4339', stick: '#D3922A', broken: '#7652C4', torn: '#3570BF', bent: '#0E9C82', shifted: '#C2458A', unknown: '#8A8F97',
  };
  window.DefectPics = {
    // места шпильки пустые — только контур
    missing: pic(LIST + ghost(28)),
    // пятно сварки на металле, шпилька над ним — не приварилась
    stick: pic(LIST + '<path d="M14 32.5q5-1 6.5-4 2.5 2.2 5 1.2l2-3.2 2.2 3.2q2.8 1 5-1.2 1.8 3 7.3 4z" fill="var(--c)"/>'
      + `<g transform="rotate(12 28 20)">${rod('M29 18V3')}${foot(29, 20)}</g>`),
    // пенёк приварен, верх отломан по резьбе
    broken: pic(LIST + foot(19, 30.5) + rod('M19 28.5V21.5') + `<path d="M13.5 21l2.8-3.4 2.4 3 2.4-3 3.4 3.4" ${c}/>`
      + `<g transform="rotate(28 40 10)">${rod('M40 15V1.5')}<path d="M34.5 16l2.8 3.2 2.4-3 2.4 3 3.4-3.2" ${c}/></g>`),
    // дыра с рваными краями, шпилька ушла вместе с куском металла
    torn: pic('<path d="M3 35h13M40 35h13" stroke="currentColor" stroke-width="5" stroke-linecap="round" opacity=".38"/>'
      + `<path d="M17 31.5l3 1.6-2.2 1.9 3 2.8M39 31.5l-3 1.6 2.2 1.9-3 2.8" ${c}/>` + rod('M28 14V1.5') + foot(28, 16)
      + '<path d="M19 18.6h18l-1.4 3.6-3.2-.8-2 3-3-2.2-3 2.4-1.6-3-2.8.4z" fill="var(--c)"/>'),
    // стоит на месте, стержень согнут
    bent: pic(LIST + foot(23, 30.5) + rod('M23 28.5V20Q23 12 39 9', 'var(--c)')),
    // место — контур, шпилька приварена рядом
    shifted: pic(LIST + ghost(16) + foot(40, 30.5) + rod('M40 28.5V7') + `<path d="M23.5 17h8M28.5 13.8l3.2 3.2-3.2 3.2" ${c}/>`),
    unknown: pic(LIST + '<path d="M22.5 13q0-6 5.8-6t5.8 5.4q0 3.4-3.3 5.3-2.5 1.5-2.5 4.3" stroke="var(--c)" stroke-width="3" stroke-linecap="round"/><circle cx="28.3" cy="27.3" r="2" fill="var(--c)"/>'),
    all: pic(LIST + [12, 28, 44].map(x => foot(x, 30.5, 5) + rod(`M${x} 28.5V9`)).join('')),
  };

  // источник дефекта — тем же размером, одним цветом (--c): кузов без колёс, ключ, грузовик, капля краски, вопрос
  const line = (d, t) => pic(`<g transform="${t}" stroke="var(--c)" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round">${d}</g>`);
  window.SourcePics = {
    body: line('<path d="M2 20v-4.6q0-1.4 1.4-1.8l5.7-1.4 4.2-5.6q.8-1 2.1-1h9.2q1.3 0 2.1 1l4.3 5.7 2.5.6q1.5.4 1.5 1.9V20h-3.2a4 4 0 0 0-8 0H13.3a4 4 0 0 0-8 0zM11.6 12.4h16.6M19.6 5.8v6.6"/>', 'translate(3 2) scale(1.35)'),
    assembly: line('<path d="M14.7 6.3a1 1 0 0 0 0 1.4l1.6 1.6a1 1 0 0 0 1.4 0l3.77-3.77a6 6 0 0 1-7.94 7.94l-6.91 6.91a2.12 2.12 0 0 1-3-3l6.91-6.91a6 6 0 0 1 7.94-7.94z"/>', 'translate(10 1) scale(1.5)'),
    supplier: line('<path d="M14 18V6a2 2 0 0 0-2-2H4a2 2 0 0 0-2 2v11a1 1 0 0 0 1 1h2M15 18H9M19 18h2a1 1 0 0 0 1-1v-3.65a1 1 0 0 0-.22-.62l-3.48-4.35A1 1 0 0 0 17.52 8H14"/><circle cx="7" cy="18" r="2"/><circle cx="17" cy="18" r="2"/>', 'translate(9 1) scale(1.6)'),
    paint: line('<path d="M12 22a7 7 0 0 0 7-7c0-2-1-3.9-3-5.5s-3.5-4-4-6.5c-.5 2.5-2 4.9-4 6.5C6 11.1 5 13 5 15a7 7 0 0 0 7 7z"/>', 'translate(10 1) scale(1.5)'),
    other: line('<circle cx="12" cy="12" r="9"/><path d="M9.2 9.3a2.9 2.9 0 0 1 5.6 1c0 1.9-2.8 2.8-2.8 2.8M12 16.6v.1"/>', 'translate(10 1) scale(1.5)'),
  };
})();
