/* 3D-кузов с точками контактной сварки (app/blueprints/weld_map3d.py). Режимы одной страницы:
 *   запись  (/defects/3d?ctx=record) — нажатие выбирает точку и вид дефекта, «Готово» отдаёт их форме УЗК;
 *   дефект  (/defects/3d?d=<id>)     — кузов повёрнут к точке этого дефекта;
 *   журнал  (/defects/3d)            — все текущие дефекты;
 *   обзор   (/explorer/3d)           — все точки, клещи и режим, для WeldTeam.
 * Во фрейме «Дефектов» карта говорит со страницей через window.parent.WeldMap3D (app/static/defects3d.js).
 * Кадр рисуется только когда что-то изменилось: в покое телефон не греется. */
import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';

const $ = id => document.getElementById(id);
const esc = s => String(s ?? '').replace(/[&<>"']/g, m => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[m]));
const {index: INDEX, ctx: CTX, defect: DEFECT, params: PARAMS} = window.WM;      // PARAMS — показывать клещи и режим (технологам)
const REC = CTX === 'record', VIEW = CTX === 'view';
let host = null;                                   // страница «Дефекты», если карта открыта во фрейме
try { host = window.parent !== window ? window.parent.WeldMap3D || null : null; } catch { host = null; }
const HASH = decodeURIComponent(location.hash.slice(1));

const UNITS = ['FR', 'DP', 'FF', 'RF', 'WHL', 'WHR', 'BSL', 'BSR', 'ROOF', 'RP'];
// откуда смотреть на точку узла, чтобы её не закрывал кузов (X назад, Y вправо, Z вверх)
const LOOK = {FR: [-.3, 0, 1], DP: [-.5, .1, .9], FF: [-.4, .2, .9], RF: [.4, .2, .9], WHL: [.2, -1, .3], WHR: [.2, 1, .3],
              BSL: [-.25, -1, .25], BSR: [-.25, 1, .25], ROOF: [-.3, -.3, 1], RP: [1, .2, .3]};
const DEPT = {'ОТК': 'УЗК'};
const C = {plain: '#2a78d6', b: '#1d1f24', pick: '#e0670c', ok: '#1f9d57', re: '#e0409f', gun: '#7b3fe4', bad: '#d32020', dim: '#a3a7ac'};
// раскраска по толщине: [от, до мм, цвет]. Красного нет — он только у дефектов; точки на ней чёрные, «В» — белые
const C_TH = {...C, gun: '#1d1f24', plain: '#1d1f24', b: '#ffffff'};
const SCALE = [[.7, .7, '#ffe04a'], [.8, .8, '#b3dc3f'], [.9, 1, '#55c46a'], [1.2, 1.3, '#27b3a6'], [1.4, 1.5, '#3a93dc'], [1.6, 1.8, '#6a6bd8'], [2, 2.3, '#a857c4'], [2.5, 3.5, '#8a5636']];
// третий вид — сумма листов в точке: те же цвета, свои границы
const SUMS = [[1.4, 1.6], [1.7, 1.9], [2, 2.2], [2.3, 2.5], [2.6, 2.9], [3, 3.4], [3.5, 3.8], [3.9, 6]].map((b, i) => [...b, SCALE[i][2]]);
const bandSum = t => SUMS.find(b => t > b[0] - .05 && t < b[1] + .05);
const NODATA = '#c5c8cc';
const band = t => SCALE.find(b => t > b[0] - .05 && t < b[1] + .05);
const num = t => String(t).replace('.', ',');

let ME = null;                                     // кто вошёл — чьи отметки ждут связи
let MODEL, P = [], G = [], BIN, DEFECTS = [], BYPT = new Map(), sel = -1, area = '', station = '', glass = false;
let thick = false;                                // кузов раскрашен по толщине деталей
let packs = false;                                  // точки раскрашены по сумме листов, кузов бледный
// разборка кузова: на сколько мм (назад, вправо, вверх) отъезжает узел
const PARTS = {
  FR: ['Моторный отсек', [-1250, 0, 0]], DP: ['Щиток', [-420, 0, 780]], FF: ['Пол FF', [0, 0, 0]], RF: ['Пол RF', [620, 0, 0]],
  WHL: ['WH левая', [620, -620, 60]], WHR: ['WH правая', [620, 620, 60]], BSL: ['BS левая', [0, -1500, 0]], BSR: ['BS правая', [0, 1500, 0]],
  ROOF: ['Крыша', [0, 0, 950]], RP: ['Задняя панель', [1500, 0, 0]],
};
// на узком экране крыша уезжает назад, а не вверх: иначе она закроет пол и заднюю панель
const off = u => u === 'ROOF' && H > W ? [2750, 0, 300] : PARTS[u][1];
const SH = UNITS.map(() => new THREE.Vector3()), BOX = {}, NODES = [];      // текущий сдвиг узлов, их размеры, их сетки
let boom = 0, boomTo = 0, boomT = null, only = '';                          // 0 — собран, 1 — разобран; only — показан один узел
let PALE = new Set();                                                       // узлы без точек выбранного парта — бледные
let GUN = null;                                                             // подсвечены точки одних клещей: {gun, type, set, bad}
let DONE = new Map(), OWN = [], checking = false, guided = false;           // отметки «проверено»: место точки → парты; мои парты сегодня; режим проверки
let RE = new Map(), REOK = new Set();              // точки после ремонта: место → закрытые дефекты; что из них уже проверили сейчас
let FREQ = null;                                                            // карта частых дефектов: {n: Map, days, total, off, max}
let SHOW = new Map();                                                       // узел → 2 целиком, 1 прозрачный, нет — скрыт
const picked = new Map();                           // место точки → код вида дефекта
let KINDS = [];                                    // виды дефектов, частые сверху: [{code, name}]
let part = '', MINE = [];                          // парт УЗК: '' — все, 'm' — мои на сегодня (если их несколько), '0' — вне партов, иначе номер
// участок станции: FF2-10 → FF. Свои участки у EC и OTR не показываем: EC варят на FF, OTR — на боковинах (BS)
const AREAS = ['FF', 'RF', 'BS', 'WH', 'UB', 'MB'], JOIN = {EC: 'FF', OTR: 'BS'};
const areaOf = st => { const a = (/^[A-Za-zА-Яа-я]+/.exec(st) || [''])[0]; return JOIN[a] || a; };

// ── сцена ────────────────────────────────────────────────────────────────────
const cv = $('c'), R = new THREE.WebGLRenderer({canvas: cv, antialias: true, powerPreference: 'high-performance'});
R.setPixelRatio(Math.min(devicePixelRatio, 2));
// фон — как у темы сайта
const field = () => R.setClearColor(getComputedStyle(document.documentElement).getPropertyValue('--bg').trim(), 1);
field();
addEventListener('wm-theme', () => { field(); need = true; });
const S = new THREE.Scene(), cam = new THREE.PerspectiveCamera(32, 1, 50, 60000);
cam.up.set(0, 0, 1);
S.add(new THREE.HemisphereLight('#ffffff', '#c4c8cc', 2.1));
const sun = new THREE.DirectionalLight('#fff', 1.6);
S.add(sun, sun.target);
const ctl = new OrbitControls(cam, cv);
Object.assign(ctl, {enableDamping: true, dampingFactor: .14, zoomToCursor: true, screenSpacePanning: true, minDistance: 250, maxDistance: 26000});
let need = true, W = 1, H = 1, anim = null, idle = 0;
const dirty = () => { need = true; };
ctl.addEventListener('change', dirty);

const mats = [], skins = [], lineM = new THREE.LineBasicMaterial({color: '#62676d', transparent: true, opacity: .42});
const lineG = lineM.clone(); lineG.opacity = .16;
const ghost = new THREE.MeshBasicMaterial({color: '#969ca3', side: THREE.DoubleSide, transparent: true, opacity: .07, depthWrite: false});
const pale = new THREE.MeshLambertMaterial({color: '#e6e8eb', side: THREE.DoubleSide, flatShading: true, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1});
const fadeM = new THREE.MeshBasicMaterial({color: '#969ca3', side: THREE.DoubleSide, transparent: true, opacity: .3, depthWrite: false});
const body = new THREE.Group();
S.add(body);
const arr = (T, [off, n]) => new T(BIN, off, n);
const mm = a => new Float32Array(arr(Int16Array, a)).map(v => v / 8);      // координаты хранятся в 1/8 мм

function buildBody(url){
  const flat = new THREE.MeshLambertMaterial({vertexColors: true, flatShading: true, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1});
  mats.push(flat, pale);
  for (const e of G){
    const node = new THREE.Group(), g = new THREE.BufferGeometry();
    node.userData.u = e.u; NODES.push(node); body.add(node);
    g.setAttribute('position', new THREE.BufferAttribute(mm(e.pos), 3));
    if (e.k === 'sheet'){                                        // лист с рисунком детали из карты УЗК
      g.setAttribute('uv', new THREE.BufferAttribute(arr(Uint16Array, e.uv), 2, true));
      g.setIndex(new THREE.BufferAttribute(arr(Uint16Array, e.idx), 1));
      g.computeVertexNormals();
      const t = new THREE.TextureLoader().load(url(e.tex + '.webp'), dirty);
      t.colorSpace = THREE.SRGBColorSpace; t.anisotropy = 8;
      const m = new THREE.MeshLambertMaterial({map: t, alphaTest: .5, side: THREE.DoubleSide, polygonOffset: true, polygonOffsetFactor: 1, polygonOffsetUnits: 1});
      mats.push(m);
      node.add(new THREE.Mesh(g, m));
      continue;
    }
    const c = arr(Uint8Array, e.col), n = c.length / 3, a = new Uint8Array(n * 9);
    for (let i = 0; i < n; i++) for (let k = 0; k < 9; k++) a[i * 9 + k] = c[i * 3 + k % 3];
    g.setAttribute('color', new THREE.BufferAttribute(a, 3, true));
    const mesh = new THREE.Mesh(g, flat);
    node.add(mesh);
    if (e.prt) skins.push({mesh, prt: e.prt, soft: g.attributes.color, hard: null});   // prt: [деталь, мм, треугольников] подряд
    const l = new THREE.BufferGeometry();
    l.setAttribute('position', new THREE.BufferAttribute(mm(e.ln), 3));
    node.add(new THREE.LineSegments(l, lineM));
  }
}

// цвета по толщине считаем при первом нажатии кнопки
let thOnly = null;                                                 // выбранный цвет шкалы: строка SCALE, 'no' — нет данных, null — все
function hardSkin(k){
  k.hard ||= new THREE.BufferAttribute(new Uint8Array(k.soft.array.length), 3, true);
  const a = k.hard.array, c = new THREE.Color();
  let o = 0;
  for (const [, t, n] of k.prt){
    const b = band(t);
    c.set(thOnly && thOnly !== (b || 'no') ? '#eceef1' : b ? b[2] : thOnly ? '#70757b' : NODATA);                                    // цвет вершин — в линейном пространстве
    const rgb = [c.r, c.g, c.b].map(v => Math.round(v * 255));
    for (const end = o + n * 9; o < end; o += 3) a.set(rgb, o);
  }
  k.hard.needsUpdate = true;
  return k.hard;
}
function paleSkin(k){
  if (!k.pale){
    const c = new THREE.Color('#d6d9dd'), rgb = [c.r, c.g, c.b].map(v => Math.round(v * 255));
    k.pale = new THREE.BufferAttribute(new Uint8Array(k.soft.array.length).map((_, i) => rgb[i % 3]), 3, true);
  }
  return k.pale;
}
const partAt = (k, face) => { for (const p of k.prt){ if (face < p[2]) return p; face -= p[2]; } return null; };
const ray = new THREE.Raycaster();
const bodyAt = (x, y) => bodyHit(x, y)?.part ?? null;
function bodyHit(x, y){                                            // деталь под пальцем или мышью и место на ней (кузов собран)
  if (!skins.length) return null;
  ray.setFromCamera(new THREE.Vector2(x / W * 2 - 1, 1 - y / H * 2), cam);
  const h = ray.intersectObjects(skins.map(k => k.mesh).filter(m => SHOW.get(m.parent.userData.u) === 2), false)[0];
  if (!h) return null;
  const unit = h.object.parent.userData.u;
  return {part: partAt(skins.find(k => k.mesh === h.object), h.faceIndex), unit, pos: h.point.sub(SH[UNITS.indexOf(unit)]).toArray()};
}
const thText = t => t > 0 ? num(t) + ' мм' : t < 0 ? 'крепёж' : 'толщина: нет данных';
const ptText = p => p.t ? p.t.map(num).join(' + ') + (packs ? ' = ' + num(p.tot) : '') + ' мм' : '';

// точки: big=0 — не показана, 1 — обычная, 1.2 — проверена (зелёный ободок, вид «Сумма толщин»), 2 — дефект или выбрана
// Закрыта ли точка, решает её центр: глубина металла из отдельного прохода (dep) ближе точки больше чем на 20 мм.
// Видимая точка рисуется целым кружком, закрытая — никак, без половинок на краях деталей.
const VS = `attribute vec3 color;attribute float idx;attribute float big;attribute float unit;uniform vec3 sh[10];uniform float px,lo,own,occ;uniform highp sampler2D dep;uniform vec2 nf,tx;varying vec3 vC,vI;varying float vB;
float cut;float hit(vec2 u){float d=texture2D(dep,u).x;return step(nf.x*nf.y/(nf.y-d*(nf.y-nf.x)),cut);}
void main(){vec4 p=modelViewMatrix*vec4(position+sh[int(unit+.5)],1.);gl_Position=projectionMatrix*p;bool shut=false;
if(occ>.5){vec2 u=gl_Position.xy/gl_Position.w*.5+.5;cut=-p.z-20.;
shut=hit(u)+hit(u+vec2(tx.x,0.))+hit(u-vec2(tx.x,0.))+hit(u+vec2(0.,tx.y))+hit(u-vec2(0.,tx.y))>2.5;}
p.xyz*=1.-min(300.,-p.z*.3)/max(200.,length(p.xyz));gl_Position=projectionMatrix*p;
float s=clamp(px*22./-p.z,lo,px*.022);if(big>1.5)s=max(s*1.5,lo*2.6);gl_PointSize=s;vB=big;vC=color;
vI=vec3(mod(idx+1.,256.),floor((idx+1.)/256.),0.)/255.;if(shut||big<.5||own>.5&&big<1.5)gl_Position=vec4(9.,9.,9.,1.);}`;
const FS = `uniform float pick,tot;varying vec3 vC,vI;varying float vB;
void main(){float r=length(gl_PointCoord*2.-1.);if(r>1.)discard;if(pick>.5){gl_FragColor=vec4(vI,1.);return;}
bool done=vB>1.1&&vB<1.3;vec3 rim=done?vec3(.008,.24,.06):vec3(tot>.5&&vB<1.5||vC.r*vC.g*vC.b>.9?.015:1.);float e=done?.52:tot>.5&&vB<1.5?.78:.72;
gl_FragColor=vec4(mix(vC,rim,smoothstep(e,e+.08,r)),1.);
#include <colorspace_fragment>
}`;
const U0 = {px: {value: 800}, lo: {value: 5}, pick: {value: 0}, tot: {value: 0}, own: {value: 0}, occ: {value: 1}, dep: {value: null}, nf: {value: new THREE.Vector2(cam.near, cam.far)}, tx: {value: new THREE.Vector2()}, sh: {value: SH}};
// точку закрыл металл — её не видно; увидеть всё можно кнопкой «Насквозь»
const mFront = new THREE.ShaderMaterial({vertexShader: VS, fragmentShader: FS, uniforms: U0, transparent: true});
const pg = new THREE.BufferGeometry(), front = new THREE.Points(pg, mFront);
front.renderOrder = 6; front.frustumCulled = false;
S.add(front);

// пятна частых дефектов: круг ~300 мм на кузове, соседние складываются
const heatMax = {value: 3};
const glow = new THREE.Points(pg, new THREE.ShaderMaterial({uniforms: {...U0, hm: heatMax}, transparent: true, depthTest: false, depthWrite: false,
  vertexShader: VS.replace('attribute float idx;', 'attribute float idx;attribute float heat;uniform float hm;').replace(/float s=clamp[\s\S]*$/, 'gl_PointSize=min(max(px*520./-p.z,lo*9.)*(.75+.5*min(1.,heat/hm)),1000.);vB=heat/hm;vC=color;vI=vec3(0.);if(shut||heat<.5)gl_Position=vec4(9.,9.,9.,1.);}'),
  fragmentShader: `varying vec3 vC,vI;varying float vB;void main(){float r=length(gl_PointCoord*2.-1.);if(r>1.)discard;float a=pow(1.-r,1.6)*(.45+.5*vB);
gl_FragColor=vec4(mix(vec3(1.,.62,.05),vec3(.86,.05,.03),clamp(vB*(1.3-r),0.,1.)),a);
#include <colorspace_fragment>
}`}));
glow.renderOrder = 5; glow.frustumCulled = false; glow.visible = false;
S.add(glow);

// ── мягкая тень на полу: след каждой части сверху, размытый ─────────────────
let GROUND = -330;
const shades = new THREE.Group();
S.add(shades);
function shadow(){
  const N = 64;
  for (const [u, box] of Object.entries(BOX)){
    const m = 260, x0 = box.min.x - m, y0 = box.min.y - m, w = box.max.x - box.min.x + 2 * m, d = box.max.y - box.min.y + 2 * m;
    const c = document.createElement('canvas'); c.width = c.height = N;
    const g = c.getContext('2d', {willReadFrequently: true});
    g.fillStyle = '#000';
    for (const e of G) if (e.u === u && e.k !== 'sheet'){
      const a = arr(Int16Array, e.pos), X = v => (a[v] / 8 - x0) / w * N, Y = v => (a[v + 1] / 8 - y0) / d * N;
      g.beginPath();
      for (let i = 0; i < a.length; i += 9){ g.moveTo(X(i), Y(i)); g.lineTo(X(i + 3), Y(i + 3)); g.lineTo(X(i + 6), Y(i + 6)); g.closePath(); }
      g.fill();
    }
    const im = g.getImageData(0, 0, N, N).data, r = Math.max(2, Math.round(N * 90 / Math.max(w, d)));
    let f = new Float32Array(N * N).map((_, i) => im[i * 4 + 3] / 255);
    for (let k = 0; k < 4; k++){                                    // размытие: по строкам, потом по столбцам, дважды
      const o = new Float32Array(N * N), s = k % 2 ? N : 1;
      for (let i = 0; i < N * N; i++){
        const q = k % 2 ? (i / N | 0) : i % N;
        let sum = 0;
        for (let j = -r; j <= r; j++) if (q + j >= 0 && q + j < N) sum += f[i + j * s];
        o[i] = sum / (2 * r + 1);
      }
      f = o;
    }
    const px = new Uint8Array(N * N * 4);
    f.forEach((v, i) => { px[i * 4] = 8; px[i * 4 + 1] = 10; px[i * 4 + 2] = 13; px[i * 4 + 3] = v * 80; });
    const t = new THREE.DataTexture(px, N, N); t.magFilter = t.minFilter = THREE.LinearFilter; t.needsUpdate = true;
    const q = new THREE.Mesh(new THREE.PlaneGeometry(w, d), new THREE.MeshBasicMaterial({map: t, transparent: true, depthWrite: false, toneMapped: false}));
    q.renderOrder = -1;
    q.userData = {u, x: x0 + w / 2, y: y0 + d / 2};
    q.position.set(q.userData.x, q.userData.y, GROUND);
    shades.add(q);
  }
}

const inPart = p => !part || (part === 'm' ? p.parts.some(k => MINE.includes(k)) : part === '0' ? !p.parts.length : p.parts.includes(+part));
const doneIn = p => (DONE.get(p.i) || []).some(k => part && part !== 'm' && part !== '0' ? k === +part : OWN.length ? OWN.includes(k) : true);
const isRe = p => RE.has(p.i) && !REOK.has(p.i);
const kindOf = p => {
  if (!SHOW.has(p.unit)) return '';
  if (GUN) return !GUN.set.has(p.i) ? '' : GUN.bad.has(p.i) ? 'bad' : 'gun';
  if (FREQ) return FREQ.n.has(p.i) && inPart(p) ? 'bad' : p.i === sel ? 'plain' : '';
  if (REC && picked.has(p.i)) return 'pick';
  if (REC || VIEW) return (!area || p.area === area) && (!station || p.station === station) && inPart(p) ? (VIEW && BYPT.has(p.i) ? 'bad' : REC && isRe(p) ? 're' : REC && doneIn(p) ? 'ok' : p.b ? 'b' : 'plain') : '';
  return BYPT.has(p.i) && inPart(p) ? 'bad' : p.i === sel ? 'plain' : '';
};
// в виде «Сумма толщин» выбранный цвет шкалы оставляет только свои точки
const stateOf = p => {
  let s = kindOf(p);
  if (packs && !s && !REC && !VIEW && !GUN && SHOW.has(p.unit) && inPart(p)) s = 'plain';      // «Сумма толщин» — по всем точкам
  return !packs || !thOnly || s === 'bad' || s === 'pick' || s === 're' || p.i === sel || thOnly === (bandSum(p.tot) || 'no') ? s : '';
};
function paint(){
  const col = pg.attributes.color, big = pg.attributes.big, c = new THREE.Color();
  P.forEach((p, i) => {
    const s = stateOf(p);
    const own = packs && s && s !== 'bad' && s !== 'pick' && s !== 're';
    c.set(own ? (bandSum(p.tot) || [0, 0, NODATA])[2] : (thick ? C_TH : C)[s] || C.dim);
    col.setXYZ(i, c.r, c.g, c.b);
    big.setX(i, !s ? 0 : s === 'plain' || s === 'b' || s === 'ok' ? (i === sel ? 2 : own && s === 'ok' ? 1.2 : 1) : 2);
  });
  col.needsUpdate = big.needsUpdate = true;
  dirty();
}

// ── кадр ─────────────────────────────────────────────────────────────────────
// занято сверху, снизу и слева: на широком экране и на телефоне боком карточка стоит сбоку, на телефоне прямо — снизу
const side = () => (W > 900 || W > H && H <= 500) && !$('card').hidden;
const pad = () => [$('top').offsetHeight, side() ? H - $('bar').getBoundingClientRect().top + ($('scale').hidden ? 0 : $('scale').offsetHeight + 8) : $('bot').offsetHeight + 12, side() ? $('card').offsetWidth + 24 : 0];
function lens(){
  const [t, b, l] = pad();
  cam.aspect = W / H;
  cam.setViewOffset(W, H, -l / 2, (b - t) / 2, W, H);
  cam.updateProjectionMatrix();
}
// глубина металла с текущей точки взгляда
let DT = null;
function depth(){
  U0.occ.value = glass ? 0 : 1;
  if (glass) return;
  const w = Math.round(W * 1.5), h = Math.round(H * 1.5);
  if (!DT || DT.width !== w || DT.height !== h){
    if (DT){ DT.depthTexture.dispose(); DT.dispose(); }
    DT = new THREE.WebGLRenderTarget(w, h, {depthTexture: new THREE.DepthTexture(w, h, THREE.UnsignedIntType)});
    U0.dep.value = DT.depthTexture; U0.tx.value.set(1 / w, 1 / h);
  }
  lineM.visible = lineG.visible = ghost.visible = fadeM.visible = shades.visible = front.visible = glow.visible = false;
  mats.forEach(m => { m.colorWrite = false; });
  R.setRenderTarget(DT); R.clear(); R.render(S, cam); R.setRenderTarget(null);
  mats.forEach(m => { m.colorWrite = true; });
  lineM.visible = lineG.visible = ghost.visible = fadeM.visible = shades.visible = front.visible = true;
}
function draw(){
  sun.position.copy(cam.position).add(new THREE.Vector3(0, 0, 2500));
  sun.target.position.copy(ctl.target);
  lens();
  U0.px.value = H * R.getPixelRatio() * 1.6; U0.lo.value = (packs ? 8 : 5.6) * R.getPixelRatio(); U0.tot.value = packs ? 1 : 0;
  depth();
  glow.visible = !!FREQ;
  shades.visible = !glass && cam.position.z > GROUND + 200;
  R.render(S, cam);
}
const V = new THREE.Vector3();
const at = p => V.set(...p.pos).add(SH[UNITS.indexOf(p.unit)]);       // место точки с учётом разборки
const scr = p => { at(p).project(cam); return [(V.x + 1) / 2 * W, (1 - V.y) / 2 * H, V.z]; };
function step(t){
  if (ctl.update()) need = true;
  if (anim){
    const k = Math.min(1, (t - anim.t0) / 700);
    anim.f(k < .5 ? 4 * k * k * k : 1 - (2 - 2 * k) ** 3 / 2);
    need = true;
    if (k === 1) anim = null;
  }
  if (boomT){
    const k = Math.min(1, (t - boomT.t0) / 800);
    shift(boomT.a + (boomTo - boomT.a) * (1 - (1 - k) ** 3));
    if (k === 1) boomT = null;
  }
  if (fading){
    const k = Math.min(1, (t - fading.t0) / 450);
    fadeM.opacity = .3 * (1 - k); need = true;
    if (k === 1){ const f = fading; fading = null; f.end(); }
  }
  if (need){ need = false; draw(); labels(false); idle = t; }
  else if (idle && t - idle > 140){ idle = 0; labels(true); }          // номера — когда кузов остановился
}
function loop(t){ requestAnimationFrame(loop); step(t); }
function moveTo(target, dir, dist, now){
  const p0 = cam.position.clone(), t0 = ctl.target.clone(), p1 = target.clone().addScaledVector(dir, dist);
  const f = e => { cam.position.lerpVectors(p0, p1, e); ctl.target.lerpVectors(t0, target, e); cam.lookAt(ctl.target); cam.updateMatrixWorld(); };
  if (now || matchMedia('(prefers-reduced-motion: reduce)').matches){ f(1); dirty(); } else anim = {t0: performance.now(), f};
}
// ── разобрать кузов, показать один участок ──────────────────────────────────
function shift(v){
  boom = v;
  UNITS.forEach((u, i) => SH[i].set(...off(u)).multiplyScalar(v));
  for (const n of NODES) n.position.copy(SH[UNITS.indexOf(n.userData.u)] || V.set(0, 0, 0));
  for (const m of shades.children){ const s = off(m.userData.u); m.position.set(m.userData.x + s[0] * v, m.userData.y + s[1] * v, GROUND); }
  body.updateMatrixWorld(true);
  dirty();
}
function setBoom(on){
  boomTo = on ? 1 : 0;
  if (matchMedia('(prefers-reduced-motion: reduce)').matches){ boomT = null; shift(boomTo); } else boomT = {t0: performance.now(), a: boom};
}
// Узлы выбранного участка целиком; узел, на котором лежит лишь несколько его точек, — прозрачный. MB варит весь кузов.
function pickUnits(fade){
  if (fading) fading = null;
  const was = new Set([...SHOW].filter(a => a[1] === 2).map(a => a[0]));
  const all = new Set(NODES.map(n => n.userData.u));
  SHOW = new Map();
  if (GUN) all.forEach(u => SHOW.set(u, 2));
  else if (only) SHOW.set(only, 2);
  else if (!area || area === 'MB') all.forEach(u => SHOW.set(u, 2));
  else {
    const own = P.filter(p => p.area === area);
    all.forEach(u => { const n = own.filter(p => p.unit === u).length; if (n) SHOW.set(u, n >= own.length * .04 ? 2 : 1); });
  }
  PALE = new Set(part && !GUN && !FREQ ? [...SHOW.keys()].filter(u => !P.some(p => p.unit === u && inPart(p))) : []);
  const gone = n => !!fade && !SHOW.get(n.userData.u) && was.has(n.userData.u);
  for (const n of NODES){
    const v = SHOW.get(n.userData.u), g = gone(n);
    n.visible = !!v || g;
    for (const m of n.children){
      m.userData.m ||= m.material;
      m.visible = !g || m.isMesh;
      m.material = g ? fadeM : v === 1 ? (m.isMesh ? ghost : lineG) : m.isMesh && PALE.has(n.userData.u) ? pale : m.userData.m;
    }
  }
  if (fade) fading = {t0: performance.now(), end: () => pickUnits()};
  for (const m of shades.children) m.visible = SHOW.get(m.userData.u) === 2;
  $('now').hidden = !(GUN || only);
  if (GUN) $('now').innerHTML = `<span><b>${gunNo(GUN.gun)}</b> ${GUN.set.size} ${plural(GUN.set.size, 'точка', 'точки', 'точек')}${GUN.bad.size ? ` · с дефектом ${GUN.bad.size}` : ''}</span><button aria-label="Показать все точки">×</button>`;
  else if (only) $('now').innerHTML = `<span><b>${esc(PARTS[only][0])}</b> ${(n => `${n} ${plural(n, 'точка', 'точки', 'точек')}`)(P.filter(p => p.unit === only && stateOf(p)).length)}</span><button aria-label="Показать все части">×</button>`;
  progress();
  $('boom').textContent = only ? 'Все части' : boomTo ? 'Собрать' : 'Разобрать';
  $('boom').setAttribute('aria-pressed', !!(boomTo || only));
  dirty();
}
$('boom').onclick = () => {
  if (only) only = ''; else setBoom(!boomTo);
  pickUnits(); closeCard(); home();
};
$('now').onclick = e => { if (e.target.closest('button')){ if (GUN) gunOff(); else $('boom').onclick(); } };
let fading = null;
// остальные части тают, камера плавно подлетает к выбранной
function showOnly(u){ only = u; closeCard(); pickUnits(!matchMedia('(prefers-reduced-motion: reduce)').matches); paint(); home(); }

// ── точки одних клещей ──────────────────────────────────────────────────────
let back = null;                                   // что было на экране до подсветки
async function gunOn(g){
  let d;
  try { d = await get(`/defects/3d/gun.json?m=${encodeURIComponent(MODEL)}&g=${g}`, 'json'); } catch { return; }
  back ||= {glass, only, boom: boomTo};
  GUN = {gun: d.gun, type: d.type, set: new Set(d.pts), bad: new Set(d.bad)};
  only = '';
  closeCard(); setGlass(true); pickUnits(); paint(); home();
}
function gunOff(){
  GUN = null;
  if (!back) return;
  const b = back; back = null;
  only = b.only; closeCard(); setGlass(b.glass); pickUnits(); paint(); home();
}

// ── отметки «проверено» по точкам своего парта ──────────────────────────────
function takeChecks(d){
  OWN = d.mine || [];
  DONE = new Map(Object.entries(d.done || {}).map(([i, k]) => [+i, k]));
  if (d.uid !== undefined) ME = d.uid;
  for (const w of Outbox.marks(ME, MODEL)) setDone(P[w.p], w.on);           // отметки, которые ещё ждут связи
}
function setDone(p, on){
  const was = DONE.get(p.i) || [], own = OWN.filter(k => p.parts.includes(k));
  DONE.set(p.i, on ? [...new Set([...was, ...own])] : was.filter(k => !own.includes(k)));
  if (RE.has(p.i)) REOK[on ? 'add' : 'delete'](p.i);
}
const myPart = () => part && part !== 'm' && part !== '0' ? (OWN.includes(+part) ? [+part] : []) : part === '0' ? [] : OWN;       // '' и 'm' — все мои
const toCheck = p => { const own = myPart(); return p.parts.filter(k => own.includes(k)); };
const checked = p => { const k = toCheck(p), d = DONE.get(p.i) || []; return k.length > 0 && !isRe(p) && k.every(v => d.includes(v)); };
function progress(){
  const can = REC && OWN.length > 0 && !GUN && myPart().length > 0;
  if (!can && checking) checking = false;
  $('check').hidden = !can;
  bar();
  const list = can ? P.filter(p => toCheck(p).length) : [], n = list.filter(checked).length;
  $('check').setAttribute('aria-pressed', checking);
  $('check').innerHTML = `<b>${checking ? 'Проверено' : 'Проверять точки'}</b> ${n} из ${list.length}`;
  $('check').style.setProperty('--p', list.length ? n / list.length : 0);
  $('next').hidden = !checking || n === list.length;
  const re = REC && !GUN ? P.filter(p => isRe(p) && inPart(p)) : [];
  $('re').hidden = !re.length;
  $('re').innerHTML = `<i></i>После ремонта: ${re.length}`;
}
// точки, где дефект недавно закрыли: проверить, не вернулся ли он
$('re').onclick = () => {
  const re = P.filter(p => isRe(p) && inPart(p)), p = re[(re.findIndex(q => q.i === sel) + 1) % re.length];
  if (area || station){ area = station = ''; stations(); }
  only = ''; pickUnits(); sel = p.i; guided = false; pointCard(p); paint(); fly(p);
};
async function check(p, on, then){
  const was = DONE.get(p.i), ok = REOK.has(p.i);
  setDone(p, on);                                                          // сразу на экране, потом на сервер
  progress(); paint();
  try {
    let r;
    try { r = await Outbox.post('/defects/3d/check.json', {method: 'POST', headers: {'Content-Type': 'application/json'}, body: JSON.stringify({m: MODEL, p: p.i, on})}, 15000); }
    catch { Outbox.mark({m: MODEL, p: p.i, on}, ME, p.no); progress(); return; }        // связи нет — отметка ждёт в телефоне (outbox.js)
    const d = await r.json();
    if (!r.ok){ if (d.mine) takeChecks(d); throw new Error(d.message || ''); }
  } catch (e){
    if (was) DONE.set(p.i, was); else DONE.delete(p.i);
    REOK[ok ? 'add' : 'delete'](p.i);
    progress(); pickUnits(); paint(); guided = false; sel = p.i;
    card(`<h2>Отметка не сохранилась</h2><p>№ ${esc(p.no)}. ${esc(e.message && !/fetch|JSON|load/i.test(e.message) ? e.message : 'Нет связи с сервером, попробуйте ещё раз')}</p>`);
    return;
  }
  if (then) then();
}
$('check').onclick = () => { checking = !checking; closeCard(); progress(); paint(); };
// ближайшая непроверенная: сначала на той же станции
function nextPoint(){
  const from = P[sel] || P[lastSel], left = P.filter(p => toCheck(p).length && !checked(p) && p.i !== sel && (!area || p.area === area) && (!station || p.station === station));
  if (!left.length){ card(`<h2>${area ? 'На этом участке всё проверено' : 'Все точки проверены'}</h2>`); return; }
  const o = from ? from.pos : [-700, 0, 0], d = p => Math.hypot(p.pos[0] - o[0], p.pos[1] - o[1], p.pos[2] - o[2]) + (from && p.station !== from.station ? 1e5 : 0);
  const first = left.filter(isRe), p = (first.length ? first : left).reduce((a, b) => d(b) < d(a) ? b : a);      // после ремонта — первыми
  if (only || (FREQ && !SHOW.has(p.unit))){ only = ''; pickUnits(); }
  sel = p.i; guided = true; pointCard(p); paint(); fly(p);
}
let lastSel = -1;
$('next').onclick = nextPoint;

// ── карта частых дефектов: пятно тем ярче, чем чаще здесь находили дефект ───
let freqGlass = false;                             // был ли включён «Насквозь» до карты дефектов: она показывает и места за металлом
async function freq(days){
  let d;
  try { d = await get(`/defects/3d/freq.json?m=${encodeURIComponent(MODEL)}&days=${days}`, 'json'); } catch { return; }
  const n = new Map(Object.entries(d.pts).map(([i, v]) => [+i, v]));
  if (packs) look('');
  if (!FREQ) freqGlass = glass;
  if (area || station){ area = station = ''; stations(); }             // дефекты показываем на всём кузове
  FREQ = {n, days, total: d.total, off: d.off, max: Math.max(1, ...n.values())};
  const a = pg.attributes.heat;
  P.forEach((p, i) => a.setX(i, inPart(p) ? n.get(i) || 0 : 0));
  a.needsUpdate = true; heatMax.value = Math.max(3, FREQ.max);
  setGlass(true); freqCard(); pickUnits(); paint(); title();
}
function freqCard(){
  const top = [...FREQ.n].filter(([i]) => inPart(P[i])).sort((a, b) => b[1] - a[1]).slice(0, 5), sum = FREQ.total;
  const per = [[7, '7 дней'], [30, '30 дней'], [90, '90 дней'], [0, 'Всё время']];
  card(`<h2>${sum ? `${sum} ${plural(sum, 'дефект', 'дефекта', 'дефектов')}` : 'Дефектов нет'}</h2>
    <div class="seg per" style="--n:4;--i:${per.findIndex(v => v[0] === FREQ.days)}"><i></i>${per.map(([d, t]) => `<button data-d0="${d}" aria-pressed="${d === FREQ.days}">${t}</button>`).join('')}</div>
    ${sum && sum < 10 ? '<p>Данных пока мало, частые места ещё не видны</p>' : ''}
    ${top.length ? `<div class="row">${top.map(([i, v]) => `<button class="b" data-i="${i}">№ ${esc(P[i].no)} · ${v}</button>`).join('')}</div>` : ''}
    ${FREQ.off ? `<p>Не на кузове: ${FREQ.off}</p>` : ''}`);
  $('card').querySelectorAll('[data-d0]').forEach(b => { b.onclick = () => freq(+b.dataset.d0); });
  $('card').querySelectorAll('[data-i]').forEach(b => { b.onclick = () => { const p = P[+b.dataset.i]; choose(p); fly(p); }; });
}
$('freq').onclick = async () => {
  if (FREQ){ FREQ = null; setGlass(freqGlass); pickUnits(); closeCard(); title(); }
  else await freq(30);
  $('freq').setAttribute('aria-pressed', !!FREQ);
  $('sta').hidden = !(REC || VIEW) || !!FREQ;
  dirty();
};

let atHome = false;                                // кузов вписан целиком и его не крутили: открылась карточка — вписываем заново
ctl.addEventListener('start', () => { atHome = false; });
let CLOUD = [];                                    // редкая выборка вершин кузова — чтобы вписать его в экран
let homeCard = 0;
const rowsH = () => 74;                            // два ряда подписей сверху и снизу на узком экране
const refit = () => { if (atHome && !anim && ($('card').hidden ? 0 : $('card').offsetHeight) !== homeCard) home(); };
function home(now){
  const dir = (W > H ? new THREE.Vector3(-1.05, -1.55, .85) : boomTo && !only && SHOW.size > 5 ? new THREE.Vector3(-1.1, -.34, 1) : new THREE.Vector3(-1.25, -.62, 1.2)).normalize();
  const [t, b, l] = pad(), big = boomTo && !only && !GUN && SHOW.size > 3, wide = W > 700;       // разобран: оставляем место подписям
  const h = Math.max(120, H - t - b - (big && !wide ? 2 * rowsH() : 0)), w = Math.max(160, W - l - (big && wide ? 2 * 190 : 0));
  const tv = Math.tan(cam.fov * Math.PI / 360), kx = tv * w / H * .95, ky = tv * h / H * .93;
  atHome = true; homeCard = $('card').hidden ? 0 : $('card').offsetHeight;
  const T = new THREE.PerspectiveCamera(); T.up.set(0, 0, 1); T.position.copy(dir); T.lookAt(0, 0, 0); T.updateMatrixWorld();
  const iq = T.quaternion.clone().invert(), pts = CLOUD.filter(a => SHOW.get(a[0]) === 2).map(([u, v]) => new THREE.Vector3(...off(u)).multiplyScalar(boomTo).add(v)), c = new THREE.Box3().setFromPoints(pts).getCenter(new THREE.Vector3());
  const q = pts.map(v => v.clone().sub(c).applyQuaternion(iq));
  const x = q.map(v => v.x), y = q.map(v => v.y), sx = (Math.min(...x) + Math.max(...x)) / 2, sy = (Math.min(...y) + Math.max(...y)) / 2;
  const dist = Math.max(300, ...q.map(v => v.z + Math.max(Math.abs(v.x - sx) / kx, Math.abs(v.y - sy) / ky)));
  moveTo(c.add(new THREE.Vector3(sx, sy, 0).applyQuaternion(T.quaternion)), dir, dist, now);
}
// подлететь к точке с той стороны, где её не закрывает металл: сначала обычная сторона узла, потом остальные
const AROUND = [[-1, -.5, .5], [-1, .5, .5], [1, -.5, .5], [1, .5, .5], [0, -1, .4], [0, 1, .4], [-.8, 0, .6], [.8, 0, .6], [0, 0, 1], [-.3, 0, -1], [.3, 0, -1]];
// в режимах, где металл прозрачный намеренно, он таким и остаётся
function fly(p, now){
  if (boomT){ boomT = null; shift(boomTo); }
  atHome = false;
  const to = at(p).clone(), dist = W > H ? 1700 : 2300, c0 = cam.position.clone(), t0 = ctl.target.clone();
  let dir = null;
  const keep = GUN || FREQ;
  if (glass) setGlass(false);
  for (const v of [LOOK[p.unit], ...AROUND]){
    const d = new THREE.Vector3(...v).normalize();
    cam.position.copy(to).addScaledVector(d, dist); cam.lookAt(to); cam.updateMatrixWorld();
    if (seen().has(p.i)){ dir = d; break; }
  }
  cam.position.copy(c0); ctl.target.copy(t0); cam.lookAt(t0); cam.updateMatrixWorld();
  if (!dir || keep) setGlass(true);                        // точка внутри короба: ни с одной стороны не видна — показываем насквозь
  moveTo(to, dir || new THREE.Vector3(...LOOK[p.unit]).normalize(), dist, now);
}

// ── какие точки видны (не закрыты металлом): кадр с номерами точек вместо цветов ─────────────────
const RT = new THREE.WebGLRenderTarget(4, 4);
function seen(own){                                // own — только выбранные точки и дефекты: соседи их не заслоняют
  const w = Math.round(W / 1.5), h = Math.round(H / 1.5), px = U0.px.value, lo = U0.lo.value;
  RT.setSize(w, h); lens(); depth();
  U0.px.value = h * 1.6; U0.lo.value = 5; U0.pick.value = 1; U0.own.value = own ? 1 : 0;
  body.visible = shades.visible = glow.visible = false; mFront.blending = THREE.NoBlending;
  R.setRenderTarget(RT); R.setClearColor(0, 0); R.clear(); R.render(S, cam);
  const a = new Uint8Array(w * h * 4);
  R.readRenderTargetPixels(RT, 0, 0, w, h, a);
  R.setRenderTarget(null); field();
  body.visible = true; mFront.blending = THREE.NormalBlending;
  U0.px.value = px; U0.lo.value = lo; U0.pick.value = U0.own.value = 0;
  const out = new Set();
  for (let i = 0; i < a.length; i += 4) if (a[i + 3]) out.add(a[i] + a[i + 1] * 256 - 1);
  return out;
}

// ── подписи с номерами ───────────────────────────────────────────────────────
const pool = [];
let ownSeen = new Set(), ownAt = 0, vis = null;     // видимые дефекты и выбранные; vis — все видимые точки, пока кузов стоит
function lookOwn(own){
  const s = seen(true), xy = i => scr(P[i]), far = i => cam.position.distanceTo(at(P[i]));
  const list = [...s];
  // две точки почти в одном месте: ближняя заслоняет дальнюю, но металл их не закрывает
  for (const i of own) if (!s.has(i)){
    const [x, y] = xy(i), d = far(i);
    if (list.some(j => { const [a, b] = xy(j); return Math.hypot(a - x, b - y) < 12 && Math.abs(far(j) - d) < 60; })) s.add(i);
  }
  return s;
}
function labels(full){
  let k = 0;
  const [top, bot] = pad(), boxes = [];
  const near = cam.position.distanceTo(ctl.target) < 2600;
  const own = (GUN ? [...GUN.bad] : REC ? [...picked.keys()] : FREQ ? [...FREQ.n.keys()] : [...BYPT.keys()].filter(i => stateOf(P[i]))).filter(i => SHOW.has(P[i].unit));
  if (sel >= 0 && !own.includes(sel)) own.push(sel);
  const now = performance.now();
  if (!own.length) ownSeen = new Set();
  else if (glass) ownSeen = new Set(own);
  else if (full || now - ownAt > 160){ ownSeen = lookOwn(own); ownAt = now; }
  vis = full ? (glass ? null : seen()) : null;
  const ids = new Set(own.filter(i => ownSeen.has(i)));
  if (full){
    const hid = own.filter(i => !ownSeen.has(i)).map(i => scr(P[i])).filter(([x, y, z]) => z < 1 && x > 0 && x < W && y > top && y < H - bot).length;
    $('glass').textContent = hid && !glass ? `Насквозь · ${hid}` : 'Насквозь';      // сколько своих точек сейчас за металлом
    $('glass').title = hid && !glass ? `За металлом: ${hid}` : '';
  }
  if ((REC || VIEW) && full && near) (vis || seen()).forEach(i => ids.add(i));
  boxes.push(...unitNames(full && boom > .5 && !only && !GUN && !near) || []);
  const list = [...ids].map(i => P[i]).filter(Boolean).map(p => [p, ...scr(p)])
    .filter(a => a[3] < 1 && a[1] > 0 && a[1] < W && a[2] > top && a[2] < H - bot)
    .sort((a, b) => (b[0].i === sel) - (a[0].i === sel) || own.includes(b[0].i) - own.includes(a[0].i) || a[3] - b[3]);
  for (const [p, x, y] of list){
    const strong = own.includes(p.i), n = FREQ ? FREQ.n.get(p.i) || 0 : (BYPT.get(p.i) || []).length, text = p.no + (picked.get(p.i) ? ' · ' + picked.get(p.i) : n > 1 ? ' ×' + n : packs && p.tot ? ' · ' + num(p.tot) : '');
    const w = text.length * 9 + 14, up = strong ? 26 : 18;
    // номер дефекта не пропадает: занято сверху — ставим снизу или сбоку от точки
    const spots = strong ? [[0, -up], [0, up], [w / 2 + 14, 0], [-w / 2 - 14, 0]].filter(([, b]) => y + b > top + 14 && y + b < H - bot - 12) : [[0, -up]];
    const spot = spots.map(([a, b]) => [x + a, y + b]).find(([a, b]) => !boxes.some(r => r[0] < a + w / 2 && r[2] > a - w / 2 && r[1] < b + 12 && r[3] > b - 12));
    if (!spot) continue;
    boxes.push([spot[0] - w / 2, spot[1] - 12, spot[0] + w / 2, spot[1] + 12]);
    let e = pool[k];
    if (!e){ e = pool[k] = document.createElement('button'); $('lab').append(e); }
    k++;
    e.className = p.i === sel || picked.has(p.i) ? 'me' : strong ? 'bad' : 'num';
    e.textContent = text;
    e.style.transform = `translate(${spot[0] | 0}px,${spot[1] | 0}px) translate(-50%,-50%)`;
    e.hidden = false;
    e.onclick = () => choose(p);
    if (k > 90) break;
  }
  for (; k < pool.length; k++) pool[k].hidden = true;
}

// Имена частей — у края экрана (на широком — столбцами слева и справа, на узком — рядами сверху и снизу),
// к самой части идёт тонкая линия. Нажатие оставляет только эту часть.
const names = new Map();
function unitNames(on){
  const lines = $('lines');
  const list = on ? Object.keys(PARTS).filter(u => SHOW.get(u) === 2 && BOX[u]) : [];
  names.forEach((e, u) => { e.hidden = !list.includes(u); });
  lines.innerHTML = '';
  if (!list.length) return;
  const [top, bot, left] = pad(), wide = W > 700;
  const items = list.map(u => {
    let e = names.get(u);
    if (!e){
      e = document.createElement('button'); e.className = 'unit'; e.onclick = () => showOnly(u);
      names.set(u, e); $('lab').append(e);
    }
    const n = P.filter(p => p.unit === u && stateOf(p)).length;
    e.innerHTML = wide ? `${esc(PARTS[u][0])} <small>${n}</small>` : esc(PARTS[u][0]);
    e.classList.toggle('pale', PALE.has(u));
    e.setAttribute('aria-label', `Показать только: ${PARTS[u][0]}, точек ${n}`);
    e.hidden = false;
    // линия упирается в сам металл: ближайшая к середине узла вершина
    const s = SH[UNITS.indexOf(u)], mid = BOX[u].getCenter(new THREE.Vector3()).add(s).project(cam).clone();
    let best = null, bd = 9;
    for (const [w, v] of CLOUD) if (w === u){ V.copy(v).add(s).project(cam); const d = Math.hypot(V.x - mid.x, V.y - mid.y); if (d < bd){ bd = d; best = [(V.x + 1) / 2 * W, (1 - V.y) / 2 * H]; } }
    return {u, e, x: best[0], y: best[1], w: e.offsetWidth, h: e.offsetHeight};
  }).filter(a => { const ok = a.x > left && a.x < W && a.y > top - 20 && a.y < H - bot + 20; if (!ok) a.e.hidden = true; return ok; });
  const put = [];
  if (wide){
    items.sort((a, b) => a.x - b.x);
    const half = Math.ceil(items.length / 2);
    [items.slice(0, half), items.slice(half)].forEach((col, right) => {
      col.sort((a, b) => a.y - b.y);
      const step = Math.min(56, (H - top - bot - 20) / col.length);
      // телефон на боку: в один столбец имена не помещаются, каждое второе встаёт ближе к кузову
      const tight = step < 36, inner = Math.max(...col.map(a => a.w)) + 8;
      let y = top + 10;
      col.forEach((a, k) => {
        y = Math.min(Math.max(y, a.y), H - bot - 10 - (col.length - k - .5) * step);
        const dx = 14 + (tight && k % 2 ? inner : 0);
        put.push([a, right ? W - a.w / 2 - dx : left + a.w / 2 + dx, y + (k ? 0 : a.h / 2)]);
        y = put.at(-1)[2] + step;
      });
    });
  } else {
    items.sort((a, b) => a.y - b.y);
    const half = Math.ceil(items.length / 2);
    [items.slice(0, half), items.slice(half)].forEach((row, low) => {
      // два ряда: ближе к кузову — те, кто ближе к нему и стоит; внутри ряда слева направо
      const lines2 = [[], []], fit = r => r.reduce((v, a) => v + a.w + 6, 0) < W - 12;
      row.forEach((a, k) => { const r = lines2[k < Math.floor(row.length / 2) ? 0 : 1]; r.push(a); if (!fit(r)){ r.pop(); lines2[r === lines2[0] ? 1 : 0].push(a); } });
      lines2.forEach((r, k) => {
        r.sort((a, b) => a.x - b.x);
        const free = (W - 12 - r.reduce((v, a) => v + a.w, 0)) / (r.length + 1);
        let x = 6 + free;
        for (const a of r){ put.push([a, x + a.w / 2, (low ? H - bot - 62 : top + 24) + k * 38]); x += a.w + free; }
      });
    });
  }
  lines.setAttribute('viewBox', `0 0 ${W} ${H}`);
  lines.innerHTML = put.map(([a, x, y]) => {
    const x1 = wide ? x + (a.x > x ? a.w / 2 : -a.w / 2) : Math.max(x - a.w / 2 + 14, Math.min(x + a.w / 2 - 14, a.x)), y1 = wide ? y : y + (a.y > y ? a.h / 2 : -a.h / 2);
    return `<path d="M${x1 | 0} ${y1 | 0}L${a.x | 0} ${a.y | 0}"/><circle cx="${a.x | 0}" cy="${a.y | 0}" r="3"/>`;
  }).join('');
  for (const [a, x, y] of put) a.e.style.transform = `translate(${x | 0}px,${y | 0}px) translate(-50%,-50%)`;
  return put.map(([a, x, y]) => [x - a.w / 2, y - a.h / 2, x + a.w / 2, y + a.h / 2]);
}

// ── нажатие на точку ─────────────────────────────────────────────────────────
let down = null;
// показанные точки рядом с местом нажатия; закрытую металлом нажать нельзя
const pointsAt = (x0, y0, r, seenSet) => P.filter(p => stateOf(p) && (!seenSet || seenSet.has(p.i)))
  .map(p => { const [x, y, z] = scr(p); return [p, z > 1 ? 1e9 : Math.hypot(x - x0, y - y0)]; })
  .filter(a => a[1] < r).sort((a, b) => a[1] - b[1]);
cv.addEventListener('pointerdown', e => { down = e.isPrimary ? [e.clientX, e.clientY] : null; $('q').blur(); });
// после касания браузер шлёт ещё щелчок в то же место, а там уже кнопка открывшейся карточки: она нажималась сама
cv.addEventListener('touchend', e => { if (e.cancelable) e.preventDefault(); if (document.activeElement?.tagName === 'INPUT') document.activeElement.blur(); }, {passive: false});
cv.addEventListener('pointerup', e => {
  if (!down || Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 6) return;
  const hits = pointsAt(e.clientX, e.clientY, e.pointerType === 'touch' ? 26 : 15, glass ? null : seen());
  if (!hits.length){
    const b = bodyAt(e.clientX, e.clientY);
    if (b) partCard(b); else closeCard();
    return;
  }
  // рядом несколько точек — палец не различит: пусть человек выберет номер сам
  const close = hits.filter(a => a[1] < hits[0][1] + (e.pointerType === 'touch' ? 9 : 4)).map(a => a[0]).slice(0, 6);
  if (close.length > 1) ask(close); else choose(close[0]);
});
function card(html){
  $('card').innerHTML = `<button id="x" aria-label="Закрыть">×</button>${html}`;
  $('card').hidden = false; $('card').className = ''; document.body.classList.add('oncard');
  requestAnimationFrame(refit);
  $('x').onclick = closeCard;
  dirty();
}
function partCard([name, t]){
  sel = -1;
  card(`<h2>${t > 0 ? num(t) + ' мм' : t < 0 ? 'Крепёж' : 'Толщина: нет данных'}</h2><p>Деталь ${esc(name)}</p>`);
  paint();
}
// подсказка под мышью: номер и толщины точки или толщина детали
let hover = null, busy = false;
const tip = $('tip');
function showTip(){
  busy = false;
  if (!hover || need || anim){ tip.hidden = true; return; }
  const [x, y] = hover, hit = pointsAt(x, y, 10, glass ? null : vis || (vis = seen()))[0];
  const b = hit ? null : bodyAt(x, y);
  if (!hit && !b){ tip.hidden = true; return; }
  tip.textContent = hit ? [`№ ${hit[0].no}`, ptText(hit[0])].filter(Boolean).join(' · ') : `${b[0]} · ${thText(b[1])}`;
  tip.hidden = false;
  tip.style.transform = `translate(${Math.max(8, Math.min(W - tip.offsetWidth - 8, x + 14))}px,${y + 40 > H ? y - 40 : y + 16}px)`;
}
cv.addEventListener('pointermove', e => {
  if (e.pointerType !== 'mouse') return;
  hover = e.buttons ? null : [e.clientX, e.clientY];
  if (!busy){ busy = true; requestAnimationFrame(showTip); }
});
cv.addEventListener('pointerleave', () => { hover = null; tip.hidden = true; });
function closeCard(){ if (sel >= 0) lastSel = sel; sel = -1; guided = false; $('card').hidden = true; document.body.classList.remove('oncard'); paint(); requestAnimationFrame(refit); }
function ask(list){
  sel = -1;
  card(`<h2>Какая точка?</h2><div class="row">${list.map(p => `<button class="b" data-i="${p.i}">${esc(p.no)} · ${esc(p.station)}${picked.has(p.i) ? ' ✓' : ''}</button>`).join('')}</div>`);
  $('card').querySelectorAll('[data-i]').forEach(b => { b.onclick = () => choose(P[+b.dataset.i]); });
  paint();
}
function choose(p){
  sel = lastSel = p.i;
  if (checking && toCheck(p).length){              // режим проверки: точка сразу зелёная, зелёная — открывает карточку
    guided = false;
    if (!checked(p)) check(p, true);
  }
  pointCard(p); paint();
}
const day = s => String(s || '').slice(0, 10).split('-').reverse().join('.');
const stage = d => d.status === 'closed' ? 'закрыт' : d.status === 'unresolved' ? 'не выявлен' : d.status === 'at_oto' ? 'ОТО' : DEPT[d.dept] || d.dept || '';
const kindName = k => k.name.split(' / ').at(-1);     // «Lack of Penetration / Непровар» → «Непровар»
// ── карточка точки: пакет листов, чем и на каком режиме варят, дефекты ──────
// дефект без одного места на кузове: станция — его, иначе станция точки, если она одна
const placeOf = d => d.station || (d.model === MODEL && d.pts.length === 1 ? P[d.pts[0]].station : '');
const defectHtml = d => `<h2>${esc(d.code)}${d.name ? ' · ' + esc(d.name) : ''}</h2>
  <p>№ ${esc(d.spot || '—')}${placeOf(d) ? ' · ' + esc(placeOf(d)) : ''}<br>${[day(d.day), stage(d), d.serial ? 'повтор' : ''].filter(Boolean).map(esc).join(' · ')}</p>`;
// ссылка на дефект внутри окна «Дефектов» закрывает карту и открывает его карточку
$('card').addEventListener('click', e => { const a = e.target.closest('[data-d]'); if (a && host){ e.preventDefault(); host.openDefect(+a.dataset.d); } });
const INFO = new Map(), LIVE = 1000;      // место точки → ответ сервера; данные могли измениться, поэтому каждый раз берём заново
let more = false;                                  // «Подробнее» открыто — так и остаётся для следующих точек
async function pointInfo(p){
  const c = INFO.get(p.i);
  if (c && performance.now() - c.at < LIVE) return c.d;
  const d = await get(`/defects/3d/point.json?m=${encodeURIComponent(MODEL)}&p=${p.i}`, 'json');
  INFO.set(p.i, {d, at: performance.now()});
  return d;
}
// листы в масштабе толщины, между ними ядро сварки
function stackSvg(t){
  const k = Math.min(20, 58 / t.reduce((a, b) => a + b, 0)), h = t.map(v => Math.max(9, v * k)), sum = h.reduce((a, b) => a + b, 0), H1 = sum + 6, T = 3;
  let y = T;
  const rows = t.map((v, i) => {
    const b = band(v), r = `<rect x="${i % 2 ? 22 : 4}" y="${y}" width="92" height="${h[i] - 1.5}" rx="2" fill="${b ? b[2] : NODATA}"/><text x="124" y="${y + h[i] / 2 + 4.5}">${num(v)}</text>`;
    y += h[i];
    return r;
  });
  return `<svg viewBox="0 0 156 ${H1}" width="156" height="${H1}" role="img" aria-label="Листы ${t.map(num).join(' и ')} мм">${rows.join('')}<ellipse cx="59" cy="${H1 / 2}" rx="17" ry="${Math.max(6, sum / 2 - Math.min(h[0], h.at(-1)) * .45)}" fill="#1d1f24" opacity=".82"/></svg>`;
}
// циклограмма: ширина шага — его время
function cycle(w){
  const st = [['Сжатие', w.squeeze], ['Нарастание', w.up], ['Сварка 1', w.weld_1, w.heat_1], ['Охлаждение', w.cool_1], [w.weld_1 ? 'Сварка 2' : 'Сварка', w.weld_2, w.heat_2], ['Выдержка', w.hold]].filter(s => s[1] > 0);
  return st.length ? `<div class="cyc" role="group" aria-label="Цикл сварки">${st.map(([n, ms, a]) => `<div class="${a ? 'hot' : ''}" style="flex-grow:${ms}"><i></i><b>${ms} мс</b><span>${n}</span></div>`).join('')}</div>` : '';
}
const fact = (v, name) => `<div><b>${v}</b><span>${name}</span></div>`;
const bare = s => String(s).replace(/[\s-]/g, '');      // «WH2-L10» и «WH2 L-10» — одна станция
const gunNo = n => 'G.' + String(n).padStart(3, '0');
function weldHtml(p, w){
  const main = [w.heat_1 ? fact(`${w.heat_1} А`, 'Ток 1') : '', w.heat_2 ? fact(`${w.heat_2} А`, w.heat_1 ? 'Ток 2' : 'Ток') : '', w.pressure ? fact(`${Math.round(w.pressure / 10)} daN`, 'Давление') : '', w.weld_2 && !more ? fact(`${w.weld_2} мс`, 'Сварка') : ''].join('');
  const gun = w.gun ? `<div class="gun"><button data-g="${w.gun}"${w.points ? '' : ' disabled'} aria-label="Показать все точки клещей ${gunNo(w.gun)}"><b>${gunNo(w.gun)}</b> ${esc(w.gun_type || '')}<em>${w.points} ${plural(w.points, 'точка', 'точки', 'точек')} ›</em></button>${w.station && bare(w.station) !== bare(p.station) ? `<span>Клещи записаны на станции ${esc(w.station)}</span>` : ''}</div>` : '';
  const full = more ? cycle(w) + `<p>${[w.mode ? 'Режим ' + esc(w.mode) : '', w.turn ? 'К.Тр. ' + num(w.turn) : '', w.since ? 'с ' + day(w.since) : ''].filter(Boolean).join(' · ')}</p>` : '';
  return `<section>${gun}<div class="facts">${main}</div>${full}</section>`;
}
// one — дефект, ради которого открыли карту: он в карточке первым, даже если уже закрыт
function pointCard(p, one){
  // станция и толщина — из Weld Balance; в базе точки ещё нет — с карты УЗК. Расхождение видно словами
  const wbSt = d => d && d.wb && d.wb.station && bare(d.wb.station) !== bare(p.station) ? d.wb.station : '';
  const headOf = d => { const other = wbSt(d); return `<h2>№ ${esc(p.no)}</h2><div class="tags"><span>${esc(p.area)}</span>${other || p.station !== p.area ? `<span>${esc(other || p.station)}</span>` : ''}${p.parts.length ? `<span>парт ${p.parts.join(', ')}</span>` : ''}${p.b ? '<span class="dark">В</span>' : ''}</div>${other ? `<p>На карте УЗК станция ${esc(p.station)}, в Weld Balance ${esc(other)}</p>` : ''}`; };
  const stackOf = d => {
    const base = d && d.wb && d.wb.t, t = base || p.t, sum = a => num(Math.round(a.reduce((x, y) => x + y, 0) * 10) / 10);
    if (!t) return '<p>Толщины листов: нет данных</p>';
    const differs = base && p.t && base.map(num).join() !== p.t.map(num).join();
    return `<div class="stack">${stackSvg(t)}<div><b>${sum(t)} мм</b><span>${t.length} ${plural(t.length, 'лист', 'листа', 'листов')}</span></div></div>`
      + (differs ? `<p>На карте УЗК листы ${p.t.map(num).join(' и ')} мм, показаны данные Weld Balance</p>` : '');
  };
  let choice = false;                               // вместо данных точки — плитки видов дефекта
  const kinds = (d, bad) => {
    card(`<h2>№ ${esc(p.no)}: вид дефекта</h2>${KINDS.length ? `<div class="kinds">${KINDS.map(k => `<button data-k="${esc(k.code)}" aria-pressed="${picked.get(p.i) === k.code}"><b>${esc(k.code)}</b><span>${esc(kindName(k))}</span></button>`).join('')}</div>` : '<p>Виды дефектов не загрузились. Закройте карту и откройте ещё раз</p>'}<div class="row"><button class="b" id="noKind">Назад</button></div>`);
    $('card').classList.add('full');
    $('card').querySelectorAll('[data-k]').forEach(b => { b.onclick = () => { picked.set(p.i, b.dataset.k); choice = false; bar(); show(d, bad); paint(); }; });
    $('noKind').onclick = () => { choice = false; show(d, bad); };
  };
  const mark = () => checking && toCheck(p).length
    ? checked(p) ? '<button class="b" id="mark">Снять отметку</button>' : `<button class="b good2" id="mark">${guided ? 'Проверена, дальше' : 'Проверена'}</button>` : '';
  const re = () => isRe(p) ? `<div class="re"><b>Проверьте после ремонта</b>${RE.get(p.i).map(v => `<span>${esc(v.code)}${v.name ? ' · ' + esc(v.name) : ''}, закрыт ${day(v.day)}${v.did ? '. Что сделали: ' + esc(v.did) : ''}</span>`).join('')}</div>` : '';
  const rec = () => REC ? `<button class="b${picked.has(p.i) || checking ? '' : ' main'}" id="kind">${picked.has(p.i) ? (picked.get(p.i) ? 'Дефект: ' + esc(picked.get(p.i)) : 'Выберите вид дефекта') : 'Записать дефект'}</button>${picked.has(p.i) ? '<button class="b" id="undo">Убрать</button>' : ''}` : '';
  const show = (d, bad) => {
    if (choice){ kinds(d, bad); return; }
    const list = d ? d.defects : one ? [] : BYPT.get(p.i) || [], now = one ? [one, ...list.filter(v => v.id !== one.id)] : list;
    const n = d ? d.closed - (one && one.status === 'closed' ? 1 : 0) : 0;
    const dz = now.length ? `<div class="bads">${now.map(v => defectRow(v, v === one)).join('')}</div>` : d ? '<p class="good">Текущих дефектов нет</p>' : '';
    card(`${headOf(d)}${re()}<div class="body">${stackOf(d)}
      ${dz}${n ? `<p>Закрыто раньше: ${n}</p>` : ''}
      ${bad ? '<p>Данные точки не загрузились</p>' : !PARAMS ? '' : !d ? '<div class="facts wait"><div></div><div></div><div></div></div>' : d.weld.length ? d.weld.map(w => weldHtml(p, w)).join('') : '<p>Клещи и режим: нет данных на сайте</p>'}
      ${p.approx ? '<p>Место на кузове примерное, сверьте номер</p>' : ''}</div><div class="row">${mark()}${rec()}<button class="b" id="more" aria-expanded="${more}">${more ? 'Короче' : 'Подробнее'}</button></div>`);
    $('card').classList.toggle('full', PARAMS && more);
    if ($('kind')) $('kind').onclick = () => { choice = true; show(d, bad); };      // точка с видом уйдёт в форму по «Готово»
    if ($('undo')) $('undo').onclick = () => { picked.delete(p.i); bar(); show(d, bad); paint(); };
    if ($('mark')) $('mark').onclick = () => {
      const on = !checked(p), go = on && guided;
      check(p, on);
      if (go) nextPoint(); else show(d, bad);
    };
    $('card').querySelectorAll('[data-g]').forEach(b => { b.onclick = () => gunOn(+b.dataset.g); });
    $('more').hidden = !(PARAMS && d && d.weld.length);
    $('more').onclick = () => { more = !more; show(d, bad); };
  };
  const c = INFO.get(p.i);
  show(c && c.d);
  if (c && performance.now() - c.at < LIVE) return;
  pointInfo(p).then(d => { if (sel === p.i && !$('card').hidden && !(c && JSON.stringify(c.d) === JSON.stringify(d))) show(d); }, () => { if (sel === p.i && !$('card').hidden) show(null, true); });
}
const defectRow = (d, here) => `<a class="bad"${here ? '' : ` data-d="${d.id}" href="/defects#d${d.id}"`}><b>${esc(d.code)}${d.name ? ' · ' + esc(d.name) : ''}</b><span>${[day(d.day), stage(d), d.serial ? 'повтор' : ''].filter(Boolean).map(esc).join(' · ')}</span></a>`;

let had = 0;                                       // сколько точек пришло из формы
function bar(){
  if (!REC) return;
  const any = picked.size || had;                  // все прежние точки убрали — «Готово» уберёт их и из формы
  $('ok').hidden = checking && !any; $('ok').disabled = !any;
  $('ok').textContent = picked.size ? `Готово · ${picked.size}` : any ? 'Готово' : 'Выберите точку';
}
$('ok').onclick = () => {
  if (host) host.picked([...picked].map(([i, code]) => ({no: P[i].no, station: P[i].station, code, twin: P.some(q => q.no === P[i].no && q.i !== i)})));
};
$('back').addEventListener('click', e => { if (host){ e.preventDefault(); host.close(); } });
// ── кнопки ───────────────────────────────────────────────────────────────────
const plural = (n, a, b, c) => { const x = n % 10, y = n % 100; return x === 1 && y !== 11 ? a : x > 1 && x < 5 && (y < 12 || y > 14) ? b : c; };
$('home').onclick = () => { if (GUN) back = {...back, glass: false}; closeCard(); home(); };
$('glass').onclick = () => setGlass(!glass);
function setGlass(on){
  glass = on;
  $('glass').setAttribute('aria-pressed', glass);
  for (const m of mats){ m.transparent = glass; m.opacity = glass ? .22 : 1; m.depthWrite = !glass; m.alphaTest = m.map ? (glass ? .1 : .5) : 0; m.needsUpdate = true; }
  lineM.opacity = glass ? .2 : .42; lineM.depthWrite = !glass;
  if (glass){ $('glass').textContent = 'Насквозь'; $('glass').title = ''; }
  dirty();
}
// три вида кузова: обычный, толщина деталей, сумма листов в точке
function look(v){
  thick = v === 'thick'; packs = v === 'sum'; thOnly = null; scale();
  $('thick').setAttribute('aria-pressed', thick); $('total').setAttribute('aria-pressed', packs);
  $('scale').hidden = !v;
  for (const k of skins) k.mesh.geometry.setAttribute('color', thick ? hardSkin(k) : packs ? paleSkin(k) : k.soft);
  paint();
}
$('thick').onclick = () => look(thick ? '' : 'thick');
$('total').onclick = () => { if (!packs && FREQ) $('freq').onclick(); look(packs ? '' : 'sum'); };
function scale(){                                                  // шкала: только толщины, которые есть на кузове
  const have = packs ? P.map(p => p.tot).filter(Boolean) : skins.flatMap(k => k.prt.map(p => p[1])), cells = [], rows = packs ? SUMS : SCALE;
  const cell = (i, on, bg, t) => `<button data-b="${i}" aria-pressed="${on}" style="background:${bg}">${t}</button>`;
  for (const b of rows){
    const t = have.filter(v => (packs ? bandSum : band)(v) === b);
    if (!t.length) continue;
    const lo = Math.min(...t), hi = Math.max(...t);
    cells.push(cell(rows.indexOf(b), b === thOnly, `${b[2]}${rows.indexOf(b) > 4 ? ';color:#fff' : ''}`, `${num(lo)}${hi > lo ? '–' + num(hi) : ''}`));
  }
  $('scale').innerHTML = `<b>мм</b>${cells.join('')}${cell('no', thOnly === 'no', NODATA, 'нет данных')}`;
  $('scale').classList.toggle('one', !!thOnly);
  $('thick').hidden = !skins.length; $('total').hidden = !P.some(p => p.tot);
}
// цвет шкалы: первое нажатие оставляет яркими только эти детали, второе возвращает все
$('scale').onclick = e => {
  const b = e.target.closest('button');
  if (!b) return;
  const v = b.dataset.b === 'no' ? 'no' : (packs ? SUMS : SCALE)[+b.dataset.b];
  thOnly = thOnly === v ? null : v;
  scale(); if (packs) paint(); else skins.forEach(hardSkin);
  dirty();
  $('scale').querySelector(`[data-b="${b.dataset.b}"]`).focus();
};
// участки, а после выбора участка — его станции на том же месте; считаем только точки выбранного парта
function stations(){
  const row = $('sta'), n = new Map(), all = [...new Set(P.map(p => p.area))].sort((a, b) => (AREAS.indexOf(a) + 1 || 99) - (AREAS.indexOf(b) + 1 || 99));
  for (const p of P) if (inPart(p)) for (const k of [p.area, '=' + p.station]) n.set(k, (n.get(k) || 0) + 1);
  if (area && !n.get(area)) area = station = '';
  if (station && !n.get('=' + station)) station = '';
  const out = P.filter(p => !p.parts.length).length, chip = (attr, on, text, k, name) =>
    `<button class="chip" ${attr} aria-pressed="${on}"${k ? '' : ' disabled'} aria-label="${esc(name)}: ${k || 0}"><b>${esc(text)}</b><small>${k || 0}</small></button>`;
  row.classList.toggle('in', !!area);
  row.innerHTML = area
    ? `<button class="chip up" data-a="" aria-label="Все участки">‹</button>` + chip('data-s=""', !station, area, n.get(area), 'Весь участок ' + area)
      + [...new Set(P.filter(p => p.area === area).map(p => p.station))].filter(s => n.get('=' + s)).map(s => chip(`data-s="${esc(s)}"`, s === station, s, n.get('=' + s), s)).join('')
    : all.map(a => chip(`data-a="${esc(a)}"`, false, a, n.get(a), 'Участок ' + a)).join('')
      + (out && (!part || part === '0') && P.some(p => p.parts.length) ? chip('data-o', part === '0', 'Вне партов', out, 'Точки вне партов') : '');
}
$('sta').onclick = e => {
  const b = e.target.closest('button');
  if (!b) return;
  if (b.dataset.a !== undefined){ area = b.dataset.a; station = ''; $('sta').scrollLeft = 0; }
  else if (b.dataset.s !== undefined) station = b.dataset.s;
  else { setPart(part === '0' ? '' : '0'); return; }
  if (GUN) gunOff();
  only = ''; stations(); pickUnits(); closeCard();
  if (b.dataset.a !== undefined) home();
  $('sta').querySelector(area ? '[aria-pressed=true]' : 'button').focus({preventScroll: true});
};
function setPart(v){
  part = v;
  if (GUN){ GUN = null; if (back) setGlass(back.glass); back = null; }
  if (FREQ){ const a = pg.attributes.heat; P.forEach((p, i) => a.setX(i, inPart(p) ? FREQ.n.get(i) || 0 : 0)); a.needsUpdate = true; }
  const seg = $('prt'), all = [...seg.querySelectorAll('button')], i = all.findIndex(b => b.dataset.v === v);
  all.forEach((b, k) => b.setAttribute('aria-pressed', k === i));
  seg.style.setProperty('--i', Math.max(0, i)); seg.classList.toggle('none', i < 0);
  stations(); pickUnits(); title(); closeCard();
}
$('prt').onclick = e => { const b = e.target.closest('button'); if (b) setPart(b.dataset.v); };
function partList(){
  const nums = [...new Set(P.flatMap(p => p.parts))].sort((a, b) => a - b);
  if (!nums.length || DEFECT) return;
  MINE = REC ? (OWN.length || !host ? OWN : host.parts()).filter(k => nums.includes(k)) : [];
  const seg = [['', 'Все', 'Все парты'], ...(MINE.length > 1 ? [['m', 'Мои', 'Мои парты: ' + MINE.join(', ')]] : []),
    ...nums.map(k => [String(k), k, MINE.includes(k) ? `Мой парт: ${k}` : `Парт ${k}`])];
  $('prt').style.setProperty('--n', seg.length);
  $('prt').innerHTML = '<i></i>' + seg.map(([v, t, a]) => `<button data-v="${v}" aria-label="${a}" title="${a}"${MINE.includes(+v) && v ? ' class="my"' : ''}>${t}</button>`).join('');
  $('parts').hidden = false;
  $('mine').textContent = MINE.length ? (MINE.length > 1 ? 'Мои парты: ' : 'Мой парт: ') + MINE.join(', ') : 'Парт';
  part = MINE.length > 1 ? 'm' : MINE.length ? String(MINE[0]) : '';
}
function title(){
  const n = DEFECTS.filter(d => d.model === MODEL && d.pts.some(i => inPart(P[i]))).length;
  $('ttl').textContent = REC || VIEW || DEFECT || FREQ ? INDEX[MODEL].title : `${INDEX[MODEL].title}: ${n} ${plural(n, 'дефект', 'дефекта', 'дефектов')}`;
}
function find(){
  const v = $('q').value.trim().replace(/^0+(?=\d)/, ''), hits = v ? P.filter(p => p.no === v) : [];
  $('q').classList.toggle('no', !!v && !hits.length);
  if (!hits.length) return;
  $('q').blur();
  if (GUN) gunOff();
  if (!hits.every(inPart)) setPart('');                          // точка из чужого парта — тоже показываем
  if (area || station){ area = station = ''; stations(); }
  only = ''; pickUnits();
  if (hits.length > 1){ ask(hits); return; }
  choose(hits[0]);
  fly(hits[0]);
}
$('q').addEventListener('keydown', e => { if (e.key === 'Enter') find(); });
$('q').addEventListener('change', find);

// ── загрузка ─────────────────────────────────────────────────────────────────
function size(){ W = innerWidth; H = innerHeight; R.setSize(W, H, false); dirty(); }
addEventListener('resize', () => { const turned = W > H !== innerWidth > innerHeight; size(); if (turned && boomTo){ boomT = null; shift(1); } if (turned && sel < 0) home(true); });
const get = (u, kind) => fetch(u).then(r => { if (!r.ok) throw new Error(u + ' ' + r.status); return r[kind](); });

const takePoints = pts => { P = pts.points.map((p, i) => ({...p, i, area: areaOf(p.station), parts: p.parts || []})); };
function geom(){                                   // точки → видеокарта
  pg.setAttribute('position', new THREE.Float32BufferAttribute(P.flatMap(p => p.pos), 3));
  pg.setAttribute('color', new THREE.Float32BufferAttribute(new Float32Array(P.length * 3), 3));
  pg.setAttribute('idx', new THREE.Float32BufferAttribute(P.map(p => p.i), 1));
  pg.setAttribute('unit', new THREE.Float32BufferAttribute(P.map(p => UNITS.indexOf(p.unit)), 1));
  pg.setAttribute('heat', new THREE.Float32BufferAttribute(new Float32Array(P.length), 1));
  pg.setAttribute('big', new THREE.Float32BufferAttribute(new Float32Array(P.length), 1));
}
function takeDefects(all){
  DEFECTS = all; BYPT = new Map();
  for (const d of all) if (d.model === MODEL) for (const i of d.pts){ if (!BYPT.has(i)) BYPT.set(i, []); BYPT.get(i).push(d); }
}
function missing(){
  const miss = DEFECTS.filter(d => !(d.model === MODEL && d.pts.length));
  $('miss').hidden = !miss.length;
  if (miss.length){                                  // ничего не прячем молча: чего нет на этом кузове
    $('miss').textContent = `Не на кузове: ${miss.length}`;
    $('miss').onclick = () => {
      const by = new Map();
      miss.forEach(d => { const k = d.model === MODEL ? 'Точки нет на 3D' : d.model ? INDEX[d.model].title : `${d.model_code || 'Без модели'}: 3D нет`; by.set(k, [...(by.get(k) || []), d]); });
      card('<h2>Не на этом кузове</h2>' + [...by].map(([k, l]) => `<p>${esc(k)}</p><div class="row">${l.map(d => `<a class="b" data-d="${d.id}" href="/defects#d${d.id}">${esc(d.spot || '—')} · ${esc(d.code)}</a>`).join('')}</div>`).join(''));
    };
  }
}
// карточка открыта: раз в 10 секунд и сразу при возвращении на страницу сверяем её с сервером — поправили Weld Balance, видно и здесь
let asking = false;
async function news(){
  const i = sel, open = () => i === sel && !$('card').hidden && $('more');
  if (REC || DEFECT || document.hidden || asking || i < 0 || !open() || !INFO.has(i)) return;
  asking = true;
  try {
    const was = JSON.stringify(INFO.get(i).d), d = await get(`/defects/3d/point.json?m=${encodeURIComponent(MODEL)}&p=${i}`, 'json');
    if (JSON.stringify(d) !== was){ INFO.set(i, {d, at: performance.now()}); if (open()) pointCard(P[i]); }
  } catch { /* нет связи: возьмём в следующий раз */ } finally { asking = false; }
}

async function start(){
  const all = REC ? [] : (await get('/defects/3d/defects.json' + (DEFECT ? '?d=' + DEFECT : ''), 'json')).defects, codes = Object.keys(INDEX);
  MODEL = DEFECT && all[0].model || INDEX[HASH] ? DEFECT && all[0].model || HASH : codes.find(m => all.some(d => d.model === m)) || codes[0];
  const url = f => `/defects/3d/data/${MODEL}/${f}?v=${INDEX[MODEL].files[f]}`;
  let pts;
  [pts, G, BIN] = await Promise.all([get(url('points.json'), 'json'), get(url('geo.json'), 'json'), get(url('geo.bin'), 'arrayBuffer')]);
  takePoints(pts);
  buildBody(url);
  for (const e of G){ const a = arr(Int16Array, e.pos), s = Math.max(3, Math.floor(a.length / 480) * 3); for (let i = 0; i < a.length; i += s) CLOUD.push([e.u, new THREE.Vector3(a[i] / 8, a[i + 1] / 8, a[i + 2] / 8)]); }
  for (const [u, v] of CLOUD) (BOX[u] ||= new THREE.Box3()).expandByPoint(v);
  $('boom').hidden = Object.keys(BOX).length < 2;
  geom(); takeDefects(all);

  if (codes.length > 1 && !DEFECT){
    $('mdl').hidden = false;
    $('mdl').innerHTML = codes.map(m => `<option value="${esc(m)}">${esc(INDEX[m].title)}</option>`).join('');
    $('mdl').value = MODEL;
    $('mdl').onchange = () => { location.replace('#' + $('mdl').value); location.reload(); };
  }
  if (REC) try { KINDS = (await get('/defects/3d/kinds.json', 'json')).kinds; } catch { /* карточка скажет, что виды не загрузились */ }
  if (REC) try { RE = new Map(Object.entries((await get(`/defects/3d/recheck.json?m=${encodeURIComponent(MODEL)}`, 'json')).points).map(([i, l]) => [+i, l])); } catch { /* без выделения «после ремонта» */ }
  if (REC) try { takeChecks(await get(`/defects/3d/check.json?m=${encodeURIComponent(MODEL)}`, 'json')); } catch { /* без отметок карта работает как раньше */ }
  shadow(); scale(); partList(); $('freq').hidden = REC || !!DEFECT; $('sta').hidden = !(REC || VIEW); setPart(part);
  $('q').hidden = !!DEFECT;
  if (!DEFECT) missing();
  size(); paint();
  cam.position.set(-5000, -5000, 4000); ctl.target.set(1200, 0, 400);
  home(true);
  if (REC){                                          // номера, уже вписанные в форму
    for (const x of host ? host.already() : []){
      const p = P.find(q => q.no === x.no && (!x.station || q.station === x.station));
      if (p){ picked.set(p.i, x.code || ''); had++; }
    }
    bar(); paint();
  }
  if (DEFECT){
    const d = all[0], p = P[d.model === MODEL && d.pts.length ? d.pts[0] : -1];
    if (!p) card(defectHtml(d) + '<p>Этой точки нет на 3D-модели</p>');
    else {
      sel = p.i;
      if (d.pts.length === 1){ pointCard(p, d); fly(p, true); }
      else card(defectHtml(d) + `<p>Номер есть на двух станциях: ${d.pts.map(i => esc(P[i].station)).join(' и ')}. Показаны обе</p>`);
      paint();
    }
  }
  $('load').remove();
  if (!DEFECT) setInterval(news, 10000);
  document.addEventListener('visibilitychange', news); addEventListener('focus', news);
  requestAnimationFrame(loop);
}
start().catch(e => { console.error(e); window.wmFail(); });
R.domElement.addEventListener('webglcontextrestored', () => { paint(); });           // телефон забирал память видеокарты — рисуем кузов снова
window.__wm = {P: () => P, picked, fly, scr, choose, seen, show: () => SHOW, home, setBoom, busy: () => !!(anim || boomT || fading), gun: () => GUN, freq: () => FREQ};      // для проверок (консоль)
