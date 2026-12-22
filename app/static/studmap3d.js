import * as THREE from 'three';
import {OrbitControls} from 'three/addons/controls/OrbitControls.js';
import {GLTFLoader} from 'three/addons/loaders/GLTFLoader.js';
import {MeshoptDecoder} from 'three/addons/libs/meshopt_decoder.module.js';
import {mergeGeometries} from 'three/addons/utils/BufferGeometryUtils.js';
import {buildBVH,bvhHit} from './studmap3d-bvh.js?v=2';
import {WORST,worst,layout,hint,hintAt,topKind,inkOn} from './studmap3d-worst.js?v=3';
import {FACES,zones,place,turn} from './studmap3d-cube.js?v=1';
{
if(window.STUDMAP_GO)window.STUDMAP_GO();
const $=s=>document.querySelector(s);
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const f1=v=>v.toFixed(1).replace('-','−');
const hex=h=>[1,3,5].map(i=>parseInt(h.slice(i,i+2),16)/255);
// several car models side by side: <model>/models, <model>/catalog.json, <model>/studs.json; the model comes from the link (#CS55p, #CS55p-FF-30)
const IDX=window.STUDMAP_INDEX||{models:{},order:[]},MODEL=window.STUDMAP_MODEL||IDX.order?.[0]||'CS55p',MI=IDX.models?.[MODEL]||{},BASE=MI.models?(window.STUDMAP_ROOT||'')+MODEL+'/':'';   // STUDMAP_ROOT: data URL on the site (/studs/3d/data/)
const ASM=MI.assemblies||[];
// on the site the same map sits in a frame: ctx 'record' («Шпильки» → «Записать»: tap a stud → the page records it)
// or 'analytics' («Аналитика» → «Шпильки»: studs coloured by defects from the journal); the page talks to window.SM
const CTX=window.STUDMAP_CTX||'',REC=CTX==='record';
let DONE=new Set(),PICK=new Set();const changeCbs=[];const changed=()=>changeCbs.forEach(f=>{try{f()}catch(e){console.warn(e)}});
// neutral body colours (no blue): silver or wet asphalt; studs are gold so they stand out on either
const SHADE={asphalt:['#6a6f75','#71767c','#666b71','#6d7278','#63686e'],silver:['#b4b9bf','#bbc0c6','#aeb3b9','#b8bdc3','#b1b6bc']};
const BODY={asphalt:{c:ASM.map((a,i)=>SHADE.asphalt[i%5]),hw:'#43474c',m:.3,r:.42,sm:.85,sr:.32,e:.8},silver:{c:ASM.map((a,i)=>SHADE.silver[i%5]),hw:'#7e848b',m:.25,r:.5,sm:.8,sr:.34,e:.62}};
let body='silver';try{body=localStorage.getItem('studmap-body2')||'silver'}catch(e){}if(!BODY[body])body='silver';
const asmName=k=>(ASM.find(a=>a.k===k)||{}).n||k;
const KIND={reg:{n:'Шпильки по реестру',o:'Шпилька по реестру',c:'#c9961e',s:0},stud:{n:'Крепёж из CAD (кандидаты)',o:'Крепёж из CAD',c:'#c9b86a',s:8},nut:{n:'Гайки из CAD',o:'Гайка из CAD',c:'#4fc1c6',s:7},weld:{n:'Точки контактной сварки',o:'Точка контактной сварки',c:'#e8452c',s:5},manual:{n:'Свои точки',o:'Своя точка',c:'#9aa8ff',s:10}};
const layers={reg:true,stud:false,nut:false,weld:false,manual:true};
const catName=c=>String(c).split(' / ')[0];
const pl=(n,a,b,c)=>{const m=n%10,h=n%100;return m===1&&h!==11?a:m>=2&&m<=4&&(h<12||h>14)?b:c};
let STUDS={stations:{},studs:[],notes:{}},station='',labelsOn=true,onlyDef=false,occPending=true,moveT=0;const cadUsed=new Set();
const KEY='cs55p-studmap-v1';
let S={assign:{},excluded:{},manual:[]};
try{const t=localStorage.getItem(KEY);if(t){const o=JSON.parse(t);S={assign:o.assign||{},excluded:o.excluded||{},manual:o.manual||[]}}}catch(e){}
const save=()=>{try{localStorage.setItem(KEY,JSON.stringify(S))}catch(e){}};

const stage=$('#stage');
const renderer=new THREE.WebGLRenderer({antialias:true,alpha:true});
const coarse=matchMedia('(pointer:coarse)').matches,TAP2=coarse?28*28:14*14;   // finger: 28 px around a stud counts as a tap on it
// sharp picture at rest; while the body is being turned, phones draw at lower resolution so rotation stays smooth
// one sharpness all the time: switching it at every start/stop of a turn re-allocated the canvas — a hitch each time
const PR_REST=Math.min(devicePixelRatio,coarse?1.5:2),PR_MOVE=PR_REST;let prNow=PR_REST;
renderer.setPixelRatio(PR_REST);
const setPR=v=>{if(v!==prNow){prNow=v;renderer.setPixelRatio(v);ptsMat.uniforms.pr.value=v}};
stage.prepend(renderer.domElement);
const scene=new THREE.Scene();
let dirty=true;const req=()=>{dirty=true};
const camera=new THREE.PerspectiveCamera(35,1,10,60000);camera.up.set(0,0,1);camera.position.set(-4000,-4500,3000);
const controls=new OrbitControls(camera,renderer.domElement);
controls.addEventListener('change',req);controls.enableDamping=true;controls.screenSpacePanning=true;controls.zoomToCursor=true;controls.target.set(1450,0,450);
scene.add(new THREE.HemisphereLight(0xffffff,0x2b2b2b,1.35));
const head=new THREE.DirectionalLight(0xffffff,1.7);scene.add(head,head.target);
const sky=new THREE.DirectionalLight(0xffffff,.5);sky.position.set(-.3,-.2,1);scene.add(sky);
const mats={},hwMat=new THREE.MeshStandardMaterial({color:0x3a3d41,metalness:.35,roughness:.45});
for(const a of ASM)mats[a.k]=new THREE.MeshStandardMaterial({color:0x5b6066,metalness:.3,roughness:.42,side:THREE.DoubleSide,polygonOffset:true,polygonOffsetFactor:1,polygonOffsetUnits:1});
// The body shines (asked 2026-12-22): a small studio of light strips is reflected in the metal, so glints run over the panels
// as the body turns, and now and then a band of light passes over it. Studs stay out of it: their colour must match the legend.
// Not in «Записать»: there the map runs on the operators' phones and has to stay as light as it was.
const SHINE=CTX!=='record',CALM=matchMedia('(prefers-reduced-motion:reduce)'),glint={x:{value:-1e6},w:{value:230},k:{value:.9}};
function studio(){
  const s=new THREE.Scene(),box=(x,y,z,w,d,h,v)=>{const m=new THREE.Mesh(new THREE.BoxGeometry(w,d,h),new THREE.MeshBasicMaterial());m.material.color.setScalar(v);m.position.set(x,y,z);s.add(m)};
  s.add(new THREE.Mesh(new THREE.BoxGeometry(20,20,12),new THREE.MeshBasicMaterial({color:0x4c5157,side:THREE.BackSide})));
  for(const y of [-6,-2,2,6])box(0,y,5.6,15,.55,.2,5);                    // strips on the ceiling, along the car
  box(9.6,0,1.5,.2,9,1.6,3);box(-9.6,0,1.5,.2,9,1.6,3);box(0,9.6,1.6,9,.2,.7,2.6);box(0,-9.6,1.6,9,.2,.7,2.6);   // windows
  box(0,0,-5.8,19,19,.2,.12);                                            // dark floor
  const g=new THREE.PMREMGenerator(renderer),t=g.fromScene(s,.02).texture;g.dispose();s.traverse(o=>{o.geometry?.dispose();o.material?.dispose()});return t}
if(SHINE){const env=studio(),shiny=m=>{m.envMap=env;m.onBeforeCompile=sh=>{Object.assign(sh.uniforms,{glX:glint.x,glW:glint.w,glK:glint.k});
    sh.vertexShader=sh.vertexShader.replace('#include <common>','#include <common>\nvarying float vGl;').replace('#include <begin_vertex>','#include <begin_vertex>\nvGl=position.x+position.y*.35+position.z*.5;');
    sh.fragmentShader=sh.fragmentShader.replace('#include <common>','#include <common>\nvarying float vGl;uniform float glX,glW,glK;')
      // the lamp at the camera must not burn the panels that face it (seen from above the whole floor went white)
      .replace('vec3 totalSpecular = reflectedLight.directSpecular','vec3 totalSpecular = reflectedLight.directSpecular / (1. + 3.2 * reflectedLight.directSpecular)')
      .replace('#include <opaque_fragment>','float gB=(vGl-glX)/glW,gF=1.-abs(dot(normal,normalize(vViewPosition)));outgoingLight+=vec3(1.,.98,.94)*glK*exp(-gB*gB)*(.3+.7*gF);\n#include <opaque_fragment>')}};
  Object.values(mats).forEach(shiny);shiny(hwMat)}
// one pass of the band: from one end of the shown body to the other; again after a pause (on a phone — once, to spare the battery)
let glT0=0,glNext=Infinity;const GL_MS=1500,GL_PAUSE=9000;
function glintStep(now){
  if(!glT0){if(now<glNext||document.hidden)return;glT0=now}
  const k=(now-glT0)/GL_MS;dirty=true;
  if(k>=1){glT0=0;glNext=coarse?Infinity:now+GL_PAUSE;glint.x.value=-1e6;return}
  const [a,b]=glint.span;glint.x.value=a+(b-a)*k}
function glintSoon(ms){if(!SHINE||CALM.matches||!cat)return;let a=Infinity,b=-Infinity;
  for(const q of ASM){const B=cat.assemblies[q.k]?.bounds;if(!B)continue;for(let i=0;i<8;i++){const v=B[i&1][0]+B[i>>1&1][1]*.35+B[i>>2&1][2]*.5;a=Math.min(a,v);b=Math.max(b,v)}}
  if(a<b){glint.span=[a-500,b+500];glNext=performance.now()+ms}}
function applyBody(t){body=t;const B=BODY[t];ASM.forEach((a,i)=>{const m=mats[a.k];m.color.set(B.c[i]);m.metalness=SHINE?B.sm:B.m;m.roughness=SHINE?B.sr:B.r;m.envMapIntensity=B.e});hwMat.color.set(B.hw);
  document.querySelectorAll('[data-body]').forEach(b=>b.setAttribute('aria-pressed',b.dataset.body===t));try{localStorage.setItem('studmap-body2',t)}catch(e){}req()}
const groups={},pickMeshes=[],asmOn={};let tris=0,loaded=0,failed=0;

const ptsMat=new THREE.ShaderMaterial({uniforms:{bias:{value:10},pr:{value:renderer.getPixelRatio()}},
 vertexShader:'attribute vec3 mcol;attribute float msize;varying vec3 vC;uniform float bias;uniform float pr;void main(){vC=mcol;if(msize<.5){gl_Position=vec4(2.,2.,2.,1.);gl_PointSize=0.;return;}vec4 mv=modelViewMatrix*vec4(position,1.);mv.xyz+=normalize(-mv.xyz)*bias;gl_Position=projectionMatrix*mv;gl_PointSize=msize*pr;}',
 fragmentShader:'varying vec3 vC;void main(){vec2 p=gl_PointCoord*2.-1.;float r=dot(p,p);if(r>1.)discard;float e=smoothstep(.5,.64,r);gl_FragColor=vec4(mix(vC,vec3(.03,.06,.17),e*.9),1.);}'});
const pts=new THREE.Points(new THREE.BufferGeometry(),ptsMat);pts.frustumCulled=false;pts.renderOrder=2;scene.add(pts);
let M=[],sel=null,mode='sel',anim=null,cat=null,lastFit=null,fitBox=null,fsRefit=false;
const V=a=>new THREE.Vector3(a[0],a[1],a[2]);
const visible=m=>asmOn[m.asm]!==false&&layers[m.kind]&&!S.excluded[m.id]&&!(m.kind==='stud'&&cadUsed.has(m.id))&&!(m.kind==='reg'&&station&&m.rec.station!==station)&&!(onlyDef&&m.kind==='reg'&&!m.n&&m!==sel);   // onlyDef: «Аналитика», studs without defects are hidden

function buildMarkers(){
  M=[];sidesOf={};
  for(const a of ASM){const A=cat.assemblies[a.k];if(!A)continue;
    for(const s of A.studs){const b=V(s.base),d=V(s.dir);M.push({id:s.id,kind:'stud',asm:a.k,base:b,dir:d,mp:b.clone().addScaledVector(d,s.L*.5),L:s.L,D:s.D})}
    for(const s of A.nuts){const b=V(s.c);M.push({id:s.id,kind:'nut',asm:a.k,base:b,mp:b,dir:V(s.axis),size:s.size})}
    A.spotwelds.forEach((w,i)=>{const b=V(w);M.push({id:`${a.k}-W${String(i+1).padStart(3,'0')}`,kind:'weld',asm:a.k,base:b,mp:b})});
  }
  for(const m of S.manual){const b=new THREE.Vector3(+m.x,+m.y,+m.z);M.push({id:String(m.id),kind:'manual',asm:String(m.asm),base:b,mp:b,dir:Array.isArray(m.n)?V(m.n):null})}
  cadUsed.clear();
  for(const s of STUDS.studs){const b=V(s.pos),d=V(s.dir).normalize();if(s.cad)cadUsed.add(s.cad);
    const asm=s.asm||(s.cad?s.cad.split('-')[0]:null)||((STUDS.stations[s.station]?.asm||[]).length>1?(s.pos[1]<0?'BS_L':'BS_R'):(STUDS.stations[s.station]?.asm||['EC'])[0]);
    M.push({id:s.no,kind:'reg',occ:true,n:DEF.studs?.[s.no]?.total||0,asm,base:b,dir:d,mp:b.clone().addScaledVector(d,8),tip:b.clone().addScaledVector(d,16),rec:s,L:s.L||16,D:s.D||7})}
  buildGlyphs();
}
// Registry studs are drawn as real 3D studs (flange + shank) in gold, never smaller than ~26 px on screen.
// They are depth-tested like the body: a stud behind metal is not shown (and neither is its number).
const STUD_L=17.7,Yax=new THREE.Vector3(0,1,0),qq=new THREE.Quaternion(),mx=new THREE.Matrix4(),sv=new THREE.Vector3();
const studGeo=(()=>{const f=new THREE.CylinderGeometry(4.6,4.6,1.6,20);f.translate(0,.8,0);
  const sh=new THREE.CylinderGeometry(3,3,15.2,14);sh.translate(0,1.6+7.6,0);const t=new THREE.CylinderGeometry(2.3,3,.9,14);t.translate(0,17.25,0);
  return mergeGeometries([f,sh,t])})();
// gold studs shine like metal; studs coloured by defects are matt — the colour must match the legend, not turn brown
// (dark theme: gold is matt too — with nothing bright around it to reflect, shiny gold looks brown on a dark field)
function studFinish(defects,dark){
  return defects?{metalness:.05,roughness:.45}:dark?{metalness:.15,roughness:.4}:{metalness:.7,roughness:.28};
}
const studMat=new THREE.MeshStandardMaterial(MI.defects?{color:0xffffff}:{color:0xffffff,emissive:0x3d2a00,emissiveIntensity:.5});
const paintTheme=()=>{Object.assign(studMat,studFinish(!!MI.defects,document.documentElement.dataset.theme==='dark'));req()};
paintTheme();new MutationObserver(paintTheme).observe(document.documentElement,{attributes:true,attributeFilter:['data-theme']});
const cStud=new THREE.Color('#d4a017'),cSel=new THREE.Color('#ffd34d'),cDone=new THREE.Color('#2ea043');   // done: already recorded for this car
// Defects package (separate from the plain stud map): defects.json per model from the shop register — studs coloured
// by how many defects have their number: none / 1 / 2–3 / 4+. The plain map has no defects.json and stays gold.
const DEFMODE=!!MI.defects;let DEF={studs:{},unnumbered:{},weeks:[]};
const HEAT=[[0,'#b9ad8a','нет'],[1,'#f0b400','1'],[2,'#ff7a1a','2–3'],[4,'#d9301c','4 и больше']];
const heat=n=>{let c=HEAT[0][1];for(const [t,h] of HEAT)if(n>=t)c=h;return c};
const cHeat=HEAT.map(h=>new THREE.Color(h[1])),heatC=n=>{let c=cHeat[0];HEAT.forEach((h,i)=>{if(n>=h[0])c=cHeat[i]});return c};
// «Аналитика», кнопка «по виду дефекта»: цвет — вид, которого на шпильке больше (как плитки под картой), а не сколько дефектов
let byKind=false;const kCol=new Map(),kindC=h=>kCol.get(h)||(kCol.set(h,new THREE.Color(h)),kCol.get(h));
const defHex=m=>byKind&&m.n&&m.kd?m.kd[1]:heat(m.n);
const studColor=m=>m===sel?cSel:DEFMODE?(byKind&&m.n&&m.kd?kindC(m.kd[1]):heatC(m.n)):DONE.has(m.id)?cDone:cStud;
let studIM=null;
function buildGlyphs(){
  if(studIM){scene.remove(studIM);studIM.dispose()}
  const R=M.filter(m=>m.kind==='reg');if(!R.length){studIM=null;return}
  studIM=new THREE.InstancedMesh(studGeo,studMat,R.length);studIM.frustumCulled=false;studIM.userData.list=R;R.forEach((m,i)=>studIM.setColorAt(i,studColor(m)));scene.add(studIM);
  occPending=true;
}
function updateGlyphs(){
  if(!studIM)return;const R=studIM.userData.list,k=2*Math.tan(THREE.MathUtils.degToRad(camera.fov)/2)/(stage.clientHeight||1);
  R.forEach((m,i)=>{let s=0;
    if(visible(m)&&!(m.occ&&m!==sel)){const dist=tmp.copy(m.base).sub(camera.position).length();s=Math.max(1,(m===sel?36:26)*dist*k/STUD_L)}   // hidden / far-side studs are not drawn at all
    // base lifted 2 mm off the sheet so that, seen from the other side, the flange is behind the metal
    qq.setFromUnitVectors(Yax,m.dir);sv.setScalar(s);mx.compose(tmp2.copy(m.base).addScaledVector(m.dir,2),qq,sv);studIM.setMatrixAt(i,mx);
    m.mp.copy(m.base).addScaledVector(m.dir,STUD_L*Math.max(s,1)*.55);m.tip.copy(m.base).addScaledVector(m.dir,STUD_L*Math.max(s,1))});
  studIM.instanceMatrix.needsUpdate=true;
}
function colorGlyphs(){if(!studIM)return;studIM.userData.list.forEach((m,i)=>studIM.setColorAt(i,studColor(m)));studIM.instanceColor.needsUpdate=true}
function refresh(){
  const n=M.length,P=new Float32Array(n*3),C=new Float32Array(n*3),Z=new Float32Array(n);
  M.forEach((m,i)=>{const k=KIND[m.kind],as=S.assign[m.id];P[i*3]=m.mp.x;P[i*3+1]=m.mp.y;P[i*3+2]=m.mp.z;
    if(m.kind==='reg'){Z[i]=0;return}   // drawn as 3D studs instead of dots
    C.set(hex(as||m===sel?'#ffffff':k.c),i*3);Z[i]=visible(m)?k.s+(as?3:0)+(m===sel?7:0):0});
  const g=new THREE.BufferGeometry();g.setAttribute('position',new THREE.BufferAttribute(P,3));g.setAttribute('mcol',new THREE.BufferAttribute(C,3));g.setAttribute('msize',new THREE.BufferAttribute(Z,1));
  pts.geometry.dispose();pts.geometry=g;colorGlyphs();req();
}

const loader=new GLTFLoader();loader.setMeshoptDecoder(MeshoptDecoder);
// Downloads are started by the small loader inline in <head> (before this script arrives) and served
// from the phone's IndexedDB on repeat visits; here we only parse what it hands over.
let fromCache=0;const requested=new Set();
const loadModel=k=>(window.STUDMAP_LOAD?window.STUDMAP_LOAD(k):loader.loadAsync(BASE+'models/'+k+'.glb').then(g=>({g}))).then(r=>{if(r.g)return r.g;if(r.cached)fromCache++;return loader.parseAsync(r.buf,'')});
function ensureModel(k){if(requested.has(k))return;requested.add(k);status();loadModel(k).then(g=>addModel(k,g)).catch(e=>{failed++;status();console.warn(e)})}
// Normals are not stored in the files (half the weight): computed here, split at sharp edges (crease angle).
function creased(g,deg){
  const pos=g.attributes.position,I=g.index?g.index.array:null,nv=pos.count,nc=I?I.length:nv,nf=nc/3;
  const P=new Float32Array(nv*3);for(let i=0;i<nv;i++){P[3*i]=pos.getX(i);P[3*i+1]=pos.getY(i);P[3*i+2]=pos.getZ(i)}
  const vi=I?k=>I[k]:k=>k,FN=new Float32Array(nf*3),UN=new Float32Array(nf*3);
  for(let f=0;f<nf;f++){const a=3*vi(3*f),b=3*vi(3*f+1),c=3*vi(3*f+2);
    const ux=P[b]-P[a],uy=P[b+1]-P[a+1],uz=P[b+2]-P[a+2],wx=P[c]-P[a],wy=P[c+1]-P[a+1],wz=P[c+2]-P[a+2];
    const x=uy*wz-uz*wy,y=uz*wx-ux*wz,z=ux*wy-uy*wx,l=Math.hypot(x,y,z)||1;FN[3*f]=x;FN[3*f+1]=y;FN[3*f+2]=z;UN[3*f]=x/l;UN[3*f+1]=y/l;UN[3*f+2]=z/l}
  const st=new Uint32Array(nv+1);for(let k=0;k<nc;k++)st[vi(k)+1]++;for(let i=0;i<nv;i++)st[i+1]+=st[i];
  const fill=st.slice(0,nv),adj=new Uint32Array(nc);for(let k=0;k<nc;k++)adj[fill[vi(k)]++]=(k/3)|0;
  const cs=Math.cos(deg*Math.PI/180),oP=new Float32Array(nc*3),oN=new Float32Array(nc*3);
  for(let k=0;k<nc;k++){const f=(k/3)|0,v=vi(k),fx=UN[3*f],fy=UN[3*f+1],fz=UN[3*f+2];let x=0,y=0,z=0;
    for(let j=st[v];j<st[v+1];j++){const q=3*adj[j];if(fx*UN[q]+fy*UN[q+1]+fz*UN[q+2]>=cs){x+=FN[q];y+=FN[q+1];z+=FN[q+2]}}
    const l=Math.hypot(x,y,z)||1;oN[3*k]=x/l;oN[3*k+1]=y/l;oN[3*k+2]=z/l;oP[3*k]=P[3*v];oP[3*k+1]=P[3*v+1];oP[3*k+2]=P[3*v+2]}
  const ng=new THREE.BufferGeometry();ng.setAttribute('position',new THREE.BufferAttribute(oP,3));ng.setAttribute('normal',new THREE.BufferAttribute(oN,3));return ng;
}
const prog=$('#prog');
function status(){
  prog.hidden=loaded+failed>=requested.size&&!failed;prog.textContent=failed?`Не загрузилось узлов: ${failed}`:`Узлы: ${loaded} из ${requested.size}`;
}
// A model file is cut into pieces of ~600 mm (each would be a separate draw call, 70–150 per model) with positions
// stored as integers + a per-piece offset/scale. Here the pieces of one assembly are baked to world space and merged:
// metal and fasteners (_hw) — 2 meshes per assembly. Each merged mesh gets a BVH, so rays (is a stud hidden by
// metal? what was tapped?) test only nearby triangles.
let bvhMs=0;
function bvhRaycast(raycaster,out){
  const B=this.userData.bvh;if(!B||(this.parent&&!this.parent.visible))return;
  const r=raycaster.ray,h=bvhHit(B,r.origin.x,r.origin.y,r.origin.z,r.direction.x,r.direction.y,r.direction.z,raycaster.near,raycaster.far);
  if(!h)return;const P=B.P,o=h.tri*9,a=new THREE.Vector3(P[o],P[o+1],P[o+2]),b=new THREE.Vector3(P[o+3],P[o+4],P[o+5]),c=new THREE.Vector3(P[o+6],P[o+7],P[o+8]);
  const n=new THREE.Vector3().subVectors(c,b).cross(new THREE.Vector3().subVectors(a,b)).normalize();
  out.push({distance:h.t,point:r.at(h.t,new THREE.Vector3()),face:{a:h.tri*3,b:h.tri*3+1,c:h.tri*3+2,normal:n,materialIndex:0},faceIndex:h.tri,object:this});
}
// the body is shown first; its BVH is built right after, one mesh per task (the page stays responsive)
const bvhQ=[];let bvhBusy=false;
function queueBVH(mesh){bvhQ.push(mesh);if(!bvhBusy){bvhBusy=true;setTimeout(bvhNext,0)}}
function bvhNext(){const mesh=bvhQ.shift();if(!mesh){bvhBusy=false;return}
  const t0=performance.now();mesh.userData.bvh=buildBVH(mesh.geometry.attributes.position.array);bvhMs+=performance.now()-t0;
  occPending=true;moveT=0;req();setTimeout(bvhNext,0)}
function addModel(k,g){
  g.scene.updateMatrixWorld(true);const parts={metal:[],hw:[]},v=new THREE.Vector3();
  g.scene.traverse(o=>{if(!o.isMesh)return;const hw=/_hw$/.test(o.parent?.name||'')||/_hw$/.test(o.name);
    const pos=o.geometry.attributes.position,n=pos.count,P=new Float32Array(n*3);
    for(let i=0;i<n;i++){v.set(pos.getX(i),pos.getY(i),pos.getZ(i)).applyMatrix4(o.matrixWorld);P[3*i]=v.x;P[3*i+1]=v.y;P[3*i+2]=v.z}
    const ng=new THREE.BufferGeometry();ng.setAttribute('position',new THREE.BufferAttribute(P,3));
    const I=o.geometry.index?o.geometry.index.array:null,ix=new Uint32Array(I?I.length:n);if(I)ix.set(I);else for(let i=0;i<n;i++)ix[i]=i;
    ng.setIndex(new THREE.BufferAttribute(ix,1));(hw?parts.hw:parts.metal).push(ng);o.geometry.dispose()});
  const grp=new THREE.Group();grp.name=k;
  for(const [kind,list] of Object.entries(parts)){if(!list.length)continue;
    const merged=list.length>1?mergeGeometries(list,false):list[0];if(merged!==list[0])list.forEach(x=>x.dispose());
    const hw=kind==='hw',cg=creased(merged,hw?40:35);merged.dispose();cg.computeBoundingSphere();
    const mesh=new THREE.Mesh(cg,hw?hwMat:mats[k]);mesh.matrixAutoUpdate=false;mesh.userData.asm=k;mesh.userData.hw=hw;
    mesh.raycast=bvhRaycast;queueBVH(mesh);
    grp.add(mesh);pickMeshes.push(mesh);tris+=cg.attributes.position.count/3}
  grp.visible=asmOn[k]!==false;groups[k]=grp;scene.add(grp);loaded++;occPending=true;moveT=0;status();req();
}
const getJ=(w,f,opt)=>(window[w]||fetch(f).then(r=>{if(!r.ok)throw new Error(f);return r.json()})).catch(e=>{if(opt)return opt;throw e});
Promise.all([getJ('STUDMAP_CAT',BASE+'catalog.json'),getJ('STUDMAP_STUDS',BASE+'studs.json',{stations:{},studs:[],notes:{}}),
  DEFMODE?getJ('STUDMAP_DEF',BASE+'defects.json',{studs:{},unnumbered:{},weeks:[]}):null]).then(([c,st,df])=>{
  cat=c;STUDS=st;if(df)DEF=df;renderDefects();applyBody(body);buildMarkers();renderLayers();renderList();renderStn();applyStation(hashSt(),true);$('#load').hidden=true;status();window.SM.ready=true;changed();glintSoon(1200);
}).catch(e=>{$('#loadtxt').textContent='Не удалось загрузить данные ('+(e&&e.message||e)+'). Страницу нужно открывать через веб-сервер, а не как файл с диска.'});

function renderAsm(){
  $('#asm').innerHTML=ASM.map((a,i)=>`<label class="opt"><input type="checkbox" data-a="${a.k}" ${asmOn[a.k]!==false?'checked':''}><i class="sw" style="background:${BODY[body].c[i]}"></i>${a.n}<small>${M.filter(m=>m.asm===a.k&&m.kind==='reg').length} шп.</small></label>`).join('');
}
// stations: #EC-10 / #FF-30 / #RF-60 / #WH open only that station's studs and assemblies
const parseHash=()=>{const h=decodeURIComponent(location.hash.slice(1)),i=h.indexOf('-'),m=Object.keys(IDX.models||{}).find(k=>k.toLowerCase()===(i<0?h:h.slice(0,i)).toLowerCase());
  return m?{model:m,st:i<0?'':h.slice(i+1)}:{model:MODEL,st:h}};
const hashSt=()=>{const st=parseHash().st;return STUDS.stations[st]?st:''};
const goHash=st=>{location.hash=MODEL+(st?'-'+st:'')};
function renderModels(){
  const keys=IDX.order||Object.keys(IDX.models||{});$('#mdl').hidden=keys.length<2;
  const narrow=matchMedia('(max-width:600px)').matches,mt=k=>narrow&&IDX.models[k].brand?IDX.models[k].brand+' '+k:IDX.models[k].title||k;   // phone: «Chery A13T»
  $('#mdl').innerHTML=keys.map(k=>`<button type="button" class="chip" data-m="${esc(k)}" aria-pressed="${k===MODEL}" title="${esc(IDX.models[k].title||k)}">${esc(mt(k))}</button>`).join('');
  $('#ttl').textContent=(DEFMODE?'Дефекты шпилек · ':'Шпильки · ')+(MI.title||MODEL);document.title=(DEFMODE?'Дефекты шпилек ':'Карта шпилек ')+(MI.title||MODEL);
}
renderModels();
$('#mdl').addEventListener('click',e=>{const b=e.target.closest('[data-m]');if(b&&b.dataset.m!==MODEL)setTimeout(()=>{location.hash=b.dataset.m},240)});   // капля ползунка доезжает, потом 3D грузится заново
function renderStn(){
  $('#stn').innerHTML=[['',matchMedia('(max-width:600px)').matches?'Всё':'Весь кузов'],...Object.entries(STUDS.stations).map(([k])=>[k,k])].map(([k,t])=>`<button type="button" class="chip" data-st="${esc(k)}" aria-pressed="${k===station}">${esc(t)}</button>`).join('');
}
$('#stn').addEventListener('click',e=>{const b=e.target.closest('[data-st]');if(!b)return;const k=b.dataset.st;
  goHash(k)});
addEventListener('hashchange',()=>{if(parseHash().model!==MODEL){location.reload();return}applyStation(hashSt())});
// how many studs the model has and how many of them are on the chosen station — counted from studs.json
function renderTotal(){
  const all=STUDS.studs.length,n=STUDS.studs.filter(s=>s.station===station).length;
  $('#total').hidden=!all;$('#total').textContent=station?`${station}: ${n} из ${all}`:`Всего шпилек: ${all}`;
}
let side='';
// "Sides" of a station: studs that cannot be seen from one place. Split first by car side (two arches / body sides:
// separate assemblies left and right), then by stud direction (top/bottom of the floor, engine side/cabin side of the dash).
// Each side gets a chip that hides the opposite assembly (if any) and looks along its studs.
function dirSplit(R){
  if(R.length<4)return null;let i0=0,j0=1,mn=2;
  for(let i=0;i<R.length;i++)for(let j=i+1;j<R.length;j++){const d=R[i].dir.dot(R[j].dir);if(d<mn){mn=d;i0=i;j0=j}}
  if(mn>-.3)return null;let c=[R[i0].dir.clone(),R[j0].dir.clone()],g;
  for(let it=0;it<6;it++){g=[[],[]];for(const m of R)g[m.dir.dot(c[0])>=m.dir.dot(c[1])?0:1].push(m);
    if(!g[0].length||!g[1].length)return null;c=g.map(G=>G.reduce((a,m)=>a.add(m.dir),new THREE.Vector3()).normalize())}
  return g[0].length>=2&&g[1].length>=2&&c[0].dot(c[1])<-.3?g.map((G,i)=>({R:G,d:c[i]})):null;
}
function dirName(d,my){const a=[Math.abs(d.x),Math.abs(d.y),Math.abs(d.z)],i=a.indexOf(Math.max(...a));
  if(i===2)return d.z>0?'сверху':'снизу';if(i===0)return d.x<0?'спереди':'сзади';
  return my&&Math.sign(d.y)===-Math.sign(my)?'изнутри':(d.y<0?'слева':'справа')}
const cap=t=>t[0].toUpperCase()+t.slice(1);
let sidesOf={};
const VNAME={top:'сверху',bottom:'снизу',front:'спереди',back:'сзади',left:'слева',right:'справа'};
// precomputed per station (tools/compute_sides.py: the fewest standard views from which the real camera shows every stud)
function dataSides(st,info){
  const R=M.filter(m=>m.kind==='reg'&&m.rec.station===st),lr=info.sides.some(x=>x.asm);
  const my=a=>{const G=R.filter(m=>m.asm===a);return G.reduce((s,m)=>s+m.base.y,0)/(G.length||1)};
  const out=info.sides.map((x,i)=>{const d=V(x.view==='own'?x.dir:VIEWS[x.view]).normalize(),G=x.asm?R.filter(m=>m.asm===x.asm):R;
    let nm=x.view==='own'?dirName(d,x.asm?my(x.asm):0):VNAME[x.view];
    if(x.asm&&(x.view==='left'||x.view==='right'))nm=Math.sign(d.y)===-Math.sign(my(x.asm))?'изнутри':'снаружи';
    return {k:String(i),asm:x.asm||null,R:R.filter(m=>x.studs.includes(m.id)),G,d,view:x.view,name:(lr?asmName(x.asm)+' · '+nm:cap(nm))+` (${x.studs.length})`}});
  return out;
}
function stationSides(st){
  if(!st)return[];if(sidesOf[st])return sidesOf[st];
  const info=STUDS.stations[st]||{};if(Array.isArray(info.sides))return sidesOf[st]=info.sides.length?dataSides(st,info):[];const g={},R=M.filter(m=>m.kind==='reg'&&m.rec.station===st);
  for(const m of R)(g[m.asm]=g[m.asm]||[]).push(m);
  const ks=Object.keys(g),my=k=>g[k].reduce((a,m)=>a+m.base.y,0)/g[k].length;
  const lr=ks.length>=2&&ks.some(a=>ks.some(b=>my(a)*my(b)<0&&Math.min(Math.abs(my(a)),Math.abs(my(b)))>300));
  const groups=lr?ks.map(k=>({asm:k,R:g[k]})):[{asm:null,R}],out=[];
  const mean=R=>R.reduce((a,m)=>a.add(m.dir),new THREE.Vector3()).normalize();
  if(lr){for(const G of groups){const c=-Math.sign(my(G.asm)),inn=G.R.filter(m=>m.dir.y*c>.2&&m.dir.z>-.5),out_=G.R.filter(m=>!inn.includes(m));
      if(inn.length&&out_.length){out.push({asm:G.asm,R:inn,d:mean(inn),name:asmName(G.asm)+' · из салона'});out.push({asm:G.asm,R:out_,d:mean(out_),name:asmName(G.asm)+' · со стороны колеса'})}
      else out.push({asm:G.asm,R:G.R,d:mean(G.R),name:asmName(G.asm)})}
    groups.length=0}
  for(const G of groups){const sp=dirSplit(G.R),y=G.asm?my(G.asm):0;
    if(sp)for(const x of sp)out.push({asm:G.asm,R:x.R,d:x.d,name:(G.asm?asmName(G.asm)+' · ':'')+(G.asm?dirName(x.d,y):cap(dirName(x.d,y)))});
    else if(G.asm)out.push({asm:G.asm,R:G.R,d:G.R.reduce((a,m)=>a.add(m.dir),new THREE.Vector3()).normalize(),name:asmName(G.asm)})}
  if(out.length<2)return sidesOf[st]=[];
  if(!lr)out.sort((a,b)=>b.R.length-a.R.length);out.forEach((x,i)=>{x.k=String(i);x.name+=` (${x.R.length})`});return sidesOf[st]=out;
}
function renderSides(){
  document.querySelectorAll('#views [data-side]').forEach(b=>b.remove());
  const sides=stationSides(station);if(!sides.length)return;
  $('#views').insertAdjacentHTML('afterbegin',sides.map(x=>`<button class="chip sidech" data-side="${x.k}" aria-pressed="${x.k===side}">${esc(x.name)}</button>`).join(''));
}
function showSide(k,instant){
  const x=stationSides(station).find(x=>x.k===k);if(!x)return;side=k;
  for(const a of STUDS.stations[station].asm){asmOn[a]=!x.asm||a===x.asm||!stationSides(station).some(y=>y.asm===a);if(asmOn[a])ensureModel(a);if(groups[a])groups[a].visible=asmOn[a]}
  const box=new THREE.Box3();for(const m of x.G||x.R)box.expandByPoint(m.base);box.expandByScalar(250);
  if(x.view&&x.view!=='own'){fit(box,VIEWS[x.view],instant)}             // standard view, the box of all the station's studs (as computed)
  else{const d=x.d.clone();if(Math.abs(d.z)>.7){fit(box,d.z>0?VIEWS.top:VIEWS.bottom,instant)}   // floors: same orientation as the 2D sheets
  else{if(!x.view)d.add(V([0,0,.35]));d.normalize();fit(box,[d.x,d.y,d.z],instant)}}
  renderAsm();renderSides();sel=null;occPending=true;refresh();renderCard();
}
function applyStation(st,instant){
  station=st;side='';const need=st?STUDS.stations[st].asm:ASM.filter(a=>!a.off).map(a=>a.k);   // 'off' = context parts (roof, doors) hidden by default
  for(const a of ASM){asmOn[a.k]=need.includes(a.k);if(groups[a.k])groups[a.k].visible=asmOn[a.k]}
  need.forEach(ensureModel);
  $('#lbl').checked=labelsOn;$('#xray').checked=!!st;ptsMat.depthTest=!st;
  renderAsm();renderStn();renderTotal();renderSides();sel=null;occPending=true;refresh();renderCard();status();changed();
  if(st&&stationSides(st).length){showSide('0',instant);return}
  const one=st&&STUDS.stations[st].view;                                  // all studs seen from one standard view
  if(one&&VIEWS[one]){const box=new THREE.Box3();for(const m of M)if(m.kind==='reg'&&m.rec.station===st)box.expandByPoint(m.base);box.expandByScalar(250);
    if(M.filter(m=>m.kind==='reg'&&m.rec.station===st).length>1){fit(box,VIEWS[one],instant);return}}
  if(st){const R=M.filter(m=>m.kind==='reg'&&m.rec.station===st);
    if(R.length===1){animTo(R[0].base.clone(),R[0].base.clone().add(V([-600,-600,400])),true);flyTo(R[0],instant)}
    else{const box=new THREE.Box3(),avg=new THREE.Vector3();for(const m of R){box.expandByPoint(m.base);avg.add(m.dir)}box.expandByScalar(250);
      avg.divideScalar(R.length);const d=avg.length()<.3?V([0,-.001,1]):avg.normalize().add(V([0,0,.5])).normalize();
      fit(box,[d.x,d.y,d.z],instant)}}
  else view('iso',instant);
}
function renderLayers(){
  $('#lay').innerHTML=Object.entries(KIND).map(([k,v])=>`<label class="opt"><input type="checkbox" data-l="${k}" ${layers[k]?'checked':''}><i class="dot" style="background:${v.c}"></i>${v.n}<small>${M.filter(m=>m.kind===k).length}</small></label>`).join('');
}
$('#asm').addEventListener('change',e=>{const k=e.target.dataset.a;if(k){asmOn[k]=e.target.checked;if(asmOn[k])ensureModel(k);if(groups[k])groups[k].visible=asmOn[k];refresh()}});
$('#lbl').addEventListener('change',e=>{labelsOn=e.target.checked;req()});
document.querySelectorAll('[data-body]').forEach(b=>b.addEventListener('click',()=>applyBody(b.dataset.body)));
$('#lay').addEventListener('change',e=>{const k=e.target.dataset.l;if(k){layers[k]=e.target.checked;refresh()}});
$('#xray').addEventListener('change',e=>{ptsMat.depthTest=!e.target.checked;req()});
$('#glass').addEventListener('change',e=>{const on=e.target.checked;for(const m of [...Object.values(mats),hwMat]){m.transparent=on;m.opacity=on?.28:1;m.depthWrite=!on;m.needsUpdate=true}req()});

function renderCard(){
  const c=$('#card');
  if(!sel){c.hidden=true;c.innerHTML='';return}c.hidden=false;   // card only for a chosen stud (no hint text)
  if(sel.kind==='reg'){regCard(c);return}
  const k=KIND[sel.kind],a=S.assign[sel.id]||{},b=sel.base;
  const dims=sel.kind==='stud'?`L ${sel.L} × Ø${sel.D} мм`:sel.kind==='nut'?sel.size.map(v=>Math.round(v)).join(' × ')+' мм':'';
  c.innerHTML=`<div class="kind"><i class="dot" style="background:${k.c}"></i>${k.o}${sel.kind==='stud'||sel.kind==='nut'?' · кандидат':''}</div>
  <div class="cid">${esc(sel.id)}</div>
  <dl><dt>Узел</dt><dd>${esc(asmName(sel.asm))}</dd>${dims?`<dt>Размер</dt><dd>${dims}</dd>`:''}
  <dt>${sel.kind==='stud'?'Основание':'Точка'}</dt><dd>X ${f1(b.x)} · Y ${f1(b.y)} · Z ${f1(b.z)}</dd>
  ${sel.dir&&sel.kind==='stud'?`<dt>Ось</dt><dd>${[sel.dir.x,sel.dir.y,sel.dir.z].map(v=>v.toFixed(2).replace('-','−')).join(' · ')}</dd>`:''}</dl>
  <form id="af"><div class="two"><label>Участок<input id="fst" value="${esc(a.station)}" autocomplete="off"></label><label>№ шпильки<input id="fno" value="${esc(a.no)}" autocomplete="off"></label></div>
  <div class="btns"><button class="btn pri" type="submit">Сохранить</button>${sel.kind==='manual'?'<button class="btn" type="button" id="fdel">Удалить точку</button>':(sel.kind!=='weld'&&!a.no&&!a.station?'<button class="btn" type="button" id="fex">Это не шпилька</button>':'')}${a.station||a.no?'<button class="btn" type="button" id="fun">Снять привязку</button>':''}</div></form>`;
  $('#af').addEventListener('submit',e=>{e.preventDefault();const st=$('#fst').value.trim(),no=$('#fno').value.trim();if(st||no)S.assign[sel.id]={station:st,no};else delete S.assign[sel.id];save();refresh();renderList();renderCard()});
  $('#fun')?.addEventListener('click',()=>{delete S.assign[sel.id];save();refresh();renderList();renderCard()});
  $('#fex')?.addEventListener('click',()=>{S.excluded[sel.id]=true;save();select(null);renderList()});
  $('#fdel')?.addEventListener('click',()=>{const id=sel.id;S.manual=S.manual.filter(m=>String(m.id)!==id);delete S.assign[id];save();buildMarkers();select(null);renderList();renderLayers()});
}
function defBlock(s,st){
  const d=DEF.studs?.[s.no],un=st.zone?DEF.unnumbered?.[st.zone]||0:0;
  const cats=d?Object.entries(d.cats).sort((x,y)=>y[1]-x[1]):[],mx=cats.length?cats[0][1]:1;
  return `<div class="defn" style="--h:${heat(d?d.total:0)}"><b>${d?d.total:0}</b> ${d?pl(d.total,'дефект','дефекта','дефектов')+' с этим номером':'дефектов с этим номером нет'}${d&&d.last?` · последний ${esc(d.last.split('-').reverse().join('.'))}`:''}</div>
  ${cats.length?`<div class="bars">${cats.map(([n,v])=>`<div class="bar"><span>${esc(catName(n))}</span><i style="width:${Math.round(v/mx*100)}%;background:${heat(d.total)}"></i><b>${v}</b></div>`).join('')}</div>`:''}
  ${d?`<p class="hint">По неделям: ${Object.entries(d.weeks).map(([w,v])=>`${esc(w.slice(5))} — ${v}`).join(' · ')}</p>`:''}
  ${un?`<p class="hint">На участке ещё ${un} ${pl(un,'дефект','дефекта','дефектов')} , номера которых нет на карте.</p>`:''}`;
}
// side panel in the defects package: colour scale, studs with most defects, defects without a stud number
function renderDefects(){
  if(!DEFMODE)return;
  const lg=document.querySelector('.legend'),has=new Set(M.filter(m=>m.kind==='reg'&&m.n&&m.kd).map(m=>m.kd[0]));
  if(lg&&byKind)lg.innerHTML=(DEF.kinds||[]).filter(k=>has.has(k[0])).map(k=>`<span><i class="dot" style="background:${k[1]}"></i>${esc(k[0])}</span>`).join('')+'<span>вид, которого на шпильке больше</span>';
  else if(lg)lg.innerHTML=HEAT.map(h=>`<span${h[0]?'':' class="h0"'}><i class="dot" style="background:${h[1]}"></i>${h[2]}</span>`).join('')+'<span>дефектов с номером шпильки</span>';
  let box=$('#dtop');if(!box){box=document.createElement('div');box.id='dtop';$('#sf').parentElement.before(box)}
  const top=STUDS.studs.map(s=>[s,DEF.studs?.[s.no]?.total||0]).filter(x=>x[1]).sort((a,b)=>b[1]-a[1]||a[0].no.localeCompare(b[0].no,'ru',{numeric:true}));
  const un=Object.entries(DEF.unnumbered||{}).sort((a,b)=>b[1]-a[1]),tot=top.reduce((a,x)=>a+x[1],0),unt=un.reduce((a,x)=>a+x[1],0);
  box.innerHTML=`<h2>Дефекты · ${tot} с номером, ${unt} без номера</h2>${DEF.weeks?.length?`<p class="hint">${esc(DEF.source||'реестр')} · недели ${esc(DEF.weeks[0].slice(5))}–${esc(DEF.weeks[DEF.weeks.length-1].slice(5))}</p>`:''}
  ${top.length?`<ul class="dtop">${top.slice(0,12).map(([s,n])=>`<li><button type="button" data-no="${esc(s.no)}"><i class="dot" style="background:${heat(n)}"></i><b>${esc(s.no)}</b>${esc(s.station)}<span>${n}</span></button></li>`).join('')}</ul>`:DEF.rows===0?'<p class="hint">За этот период дефектов этой модели нет.</p>':'<p class="hint">Номеров этих дефектов на карте нет — они посчитаны по участкам ниже.</p>'}
  ${un.length?`<p class="hint">Без номера шпильки: ${un.map(([z,n])=>`${esc(z)} — ${n}`).join(' · ')}</p>`:''}`;
}
document.addEventListener('click',e=>{const b=e.target.closest('#dtop [data-no]');if(!b)return;const m=M.find(x=>x.kind==='reg'&&x.id===b.dataset.no);if(!m)return;
  if(station&&m.rec.station!==station){goHash(m.rec.station);setTimeout(()=>{select(m);flyTo(m)},400)}else{select(m);flyTo(m)}});
function regCard(c){
  const s=sel.rec,st=STUDS.stations[s.station]||{},b=sel.base,d=sel.dir;
  c.innerHTML=`<div class="kind"><i class="dot" style="background:${DEFMODE?heat(sel.n):'var(--stud)'}"></i>${esc(s.station)} · ${esc(st.name||'')}</div>
  <div class="cid">Шпилька ${esc(s.no)}</div>${DEFMODE?defBlock(s,st):''}
  <dl><dt>Деталь</dt><dd>${esc(s.part)}</dd><dt>Позиция</dt><dd>${esc(STUDS.notes?.[s.src]||s.src)}${s.cad?` (${esc(s.cad)})`:''}</dd>${s.note?`<dt>Внимание</dt><dd>${esc(s.note)}</dd>`:''}<dt>Схема</dt><dd>${esc(s.view||'')}</dd>
  <dt>Основание</dt><dd>X ${f1(b.x)} · Y ${f1(b.y)} · Z ${f1(b.z)}</dd><dt>Ось</dt><dd>${[d.x,d.y,d.z].map(v=>v.toFixed(2).replace('-','−')).join(' · ')}</dd></dl>`;
}
function renderList(){
  const rows=Object.keys(S.assign).map(id=>({id,...S.assign[id]})).sort((a,b)=>String(a.station).localeCompare(String(b.station),'ru',{numeric:true})||String(a.no).localeCompare(String(b.no),'ru',{numeric:true}));
  $('#cnt').textContent=rows.length;
  $('#list').innerHTML=rows.length?rows.map(r=>`<li><button type="button" data-id="${esc(r.id)}"><b>${esc(r.station||'—')}</b>№ ${esc(r.no||'—')}<span>${esc(r.id)}</span></button></li>`).join(''):'<li class="hint">Пока ничего не размечено.</li>';
  const ex=Object.keys(S.excluded).length;$('#exl').hidden=!ex;$('#exn').textContent=ex;
}
$('#list').addEventListener('click',e=>{const b=e.target.closest('button[data-id]');if(!b)return;const m=M.find(x=>x.id===b.dataset.id);if(m){select(m);flyTo(m)}});
$('#exr').addEventListener('click',()=>{S.excluded={};save();refresh();renderList()});

function select(m,quiet){
  // «Записать»: нажатая шпилька добавляется в выбор страницы (нажали ещё раз — снята); выбранные подсвечены,
  // записывает кнопка «Записать (N)» внизу карты — тогда карта и выходит из «во весь экран»
  if(REC&&m&&m.kind==='reg'){if(!quiet&&typeof window.__smRecordStud==='function')window.__smRecordStud({no:m.id});return}
  sel=m;refresh();renderCard();$('#ro').textContent='';if(m&&m.kind!=='reg')readout(m.base,m.asm);   // stud: coordinates are in its card
  // «Аналитика»: the panel under the map shows the tapped stud's card
  if(CTX==='analytics'&&!quiet&&typeof window.__smPickStud==='function')window.__smPickStud(m&&m.kind==='reg'?{no:m.id}:null)}
function readout(p,asm){$('#ro').textContent=`X ${f1(p.x)} · Y ${f1(p.y)} · Z ${f1(p.z)} мм · ${asmName(asm)}`}

const ray=new THREE.Raycaster(),ndc=new THREE.Vector2(),tmp=new THREE.Vector3(),tmp3=new THREE.Vector3();
// which studs are hidden by metal from the current viewpoint (run once the camera stops moving)
const occMeshes=()=>pickMeshes.filter(o=>asmOn[o.userData.asm]!==false&&!o.userData.hw);
const occReady=()=>occMeshes().every(o=>o.userData.bvh);   // all shown metal has its BVH
const occK=()=>2*Math.tan(THREE.MathUtils.degToRad(camera.fov)/2)/(stage.clientHeight||1);
function occOne(m,vis,k){
  const sc=Math.max(1,26*m.base.distanceTo(camera.position)*k/STUD_L);
  const p=tmp3.copy(m.base).addScaledVector(m.dir,STUD_L*sc*.55),dv=p.clone().sub(camera.position),dist=dv.length();   // middle of the drawn shank
  if(m.dir.dot(dv)>0){m.occ=true;return}                         // stud points away: it is on the other side of the sheet
  ray.set(camera.position,dv.normalize());ray.near=0;ray.far=dist;const h=ray.intersectObjects(vis,false)[0];m.occ=!!(h&&h.distance<dist-2)}
let occMs=0;
function computeOcc(){const t0=performance.now(),vis=occMeshes(),k=occK();for(const m of M)if(m.kind==='reg'&&visible(m))occOne(m,vis,k);occMs=performance.now()-t0;req()}
// While the body is being turned, studs are re-checked continuously (a few per frame, within a time budget), so a
// stud that comes into view shows at once and one that goes behind metal hides at once — not only when the turn stops.
let occI=0;
function occStep(ms){if(!occReady())return;const R=M.filter(m=>m.kind==='reg'&&visible(m));if(!R.length)return;const vis=occMeshes(),k=occK(),t0=performance.now();
  for(let n=0;n<R.length&&performance.now()-t0<ms;n++)occOne(R[occI++%R.length],vis,k)}
const visMeshes=()=>pickMeshes.filter(o=>asmOn[o.userData.asm]!==false);
function surfaceHit(x,y){const r=renderer.domElement.getBoundingClientRect();ndc.set((x-r.left)/r.width*2-1,-(y-r.top)/r.height*2+1);ray.near=0;ray.far=Infinity;ray.setFromCamera(ndc,camera);return ray.intersectObjects(visMeshes(),false)[0]}
function markerAt(x,y){
  const r=renderer.domElement.getBoundingClientRect(),list=[];
  for(const m of M){if(!visible(m))continue;tmp.copy(m.mp).project(camera);if(tmp.z>1||tmp.z<-1)continue;
    const d=((tmp.x+1)/2*r.width+r.left-x)**2+((1-tmp.y)/2*r.height+r.top-y)**2;if(d<TAP2)list.push([d,m])}
  list.sort((a,b)=>a[0]-b[0]);
  const through=!ptsMat.depthTest||$('#glass').checked;
  for(const [,m] of list.slice(0,4)){if(m.kind==='reg'){if(!m.occ)return m;continue}if(through)return m;
    const dir=m.mp.clone().sub(camera.position),dist=dir.length();ray.set(camera.position,dir.normalize());ray.near=0;ray.far=dist;
    const h=ray.intersectObjects(visMeshes(),false)[0];if(!h||h.distance>dist-14)return m}
  return null;
}
// Fingers. OrbitControls captures only the first finger: a second finger lifted over a number (or off the map) never
// "ended" for it — after a pinch it kept a ghost finger, and one finger then zoomed/panned instead of turning the body.
// So every finger is captured by the canvas; a move/lift that still lands elsewhere is handed to the canvas; and when
// no finger is left on the screen, every remembered one is ended. A tap counts only for a single finger (not a pinch).
const cv=renderer.domElement,ptrs=new Set();let down=null,multi=false;
const ptrInit=e=>({pointerId:e.pointerId,pointerType:e.pointerType,isPrimary:e.isPrimary,clientX:e.clientX,clientY:e.clientY,
  screenX:e.screenX,screenY:e.screenY,button:e.button,buttons:e.buttons,width:e.width,height:e.height,pressure:e.pressure,bubbles:true,cancelable:true});
cv.addEventListener('pointerdown',e=>{ptrs.add(e.pointerId);try{cv.setPointerCapture(e.pointerId)}catch(err){}
  if(ptrs.size>1){multi=true;down=null}else{multi=false;down={x:e.clientX,y:e.clientY,t:performance.now()}}});
cv.addEventListener('pointerup',e=>{ptrs.delete(e.pointerId);if(!down||multi)return;
  const ok=Math.hypot(e.clientX-down.x,e.clientY-down.y)<6&&performance.now()-down.t<600;down=null;if(ok)tap(e.clientX,e.clientY)});
cv.addEventListener('pointercancel',e=>{ptrs.delete(e.pointerId);down=null});
for(const t of ['pointermove','pointerup','pointercancel'])
  addEventListener(t,e=>{if(e.target!==cv&&ptrs.has(e.pointerId))cv.dispatchEvent(new PointerEvent(t,ptrInit(e)))},true);
for(const t of ['touchend','touchcancel'])
  addEventListener(t,e=>{if(e.touches.length)return;   // a moment later: the real pointerup (if it comes) goes first
    setTimeout(()=>{for(const id of [...ptrs]){down=null;cv.dispatchEvent(new PointerEvent('pointerup',{pointerId:id,pointerType:'touch',bubbles:true,cancelable:true}))}},80)},true);
renderer.domElement.addEventListener('dblclick',e=>{const h=surfaceHit(e.clientX,e.clientY);if(h)animTo(h.point.clone(),camera.position.clone().add(h.point).sub(controls.target))});
function tap(x,y){
  if(!cat)return;
  if(mode!=='add'){const lb=document.elementsFromPoint(x,y).find(el=>el.matches(LBL));
    const m=lb&&M.find(k=>k.kind==='reg'&&k.id===lb.dataset.id);if(m){select(m);return}}
  if(mode==='add'){const h=surfaceHit(x,y);if(!h)return;
    const n=h.face?h.face.normal.clone().transformDirection(h.object.matrixWorld):null;
    if(n&&n.dot(tmp.copy(camera.position).sub(h.point))<0)n.negate();
    const num=S.manual.reduce((mx,m)=>Math.max(mx,parseInt(String(m.id).slice(2))||0),0)+1;
    const rec={id:'P-'+String(num).padStart(3,'0'),asm:h.object.userData.asm,x:+h.point.x.toFixed(1),y:+h.point.y.toFixed(1),z:+h.point.z.toFixed(1),n:n?[+n.x.toFixed(3),+n.y.toFixed(3),+n.z.toFixed(3)]:null};
    S.manual.push(rec);save();buildMarkers();renderLayers();select(M.find(m=>m.id===rec.id));return}
  const m=markerAt(x,y);if(m){select(m);return}
  const h=surfaceHit(x,y);select(null);if(h)readout(h.point,h.object.userData.asm);
}
const setMode=m=>{mode=m;$('#mSel').setAttribute('aria-pressed',m==='sel');$('#mAdd').setAttribute('aria-pressed',m==='add');stage.classList.toggle('adding',m==='add')};
$('#mSel').addEventListener('click',()=>setMode('sel'));$('#mAdd').addEventListener('click',()=>setMode('add'));
addEventListener('keydown',e=>{if(e.key==='Escape'){select(null);setMode('sel')}});

const reduce=matchMedia('(prefers-reduced-motion: reduce)').matches;
function animTo(t,p,instant){lastFit=null;if(instant||reduce){anim=null;controls.target.copy(t);camera.position.copy(p);return}anim={t0:performance.now(),ft:controls.target.clone(),fp:camera.position.clone(),tt:t,tp:p}}
function flyTo(m,instant){
  if(asmOn[m.asm]===false){asmOn[m.asm]=true;ensureModel(m.asm);if(groups[m.asm])groups[m.asm].visible=true;const cb=document.querySelector(`[data-a="${m.asm}"]`);if(cb)cb.checked=true;refresh()}
  let d=m.dir&&m.kind!=='weld'?m.dir.clone().normalize():camera.position.clone().sub(controls.target).normalize();
  if(m.kind!=='stud'&&m.kind!=='reg'&&d.dot(camera.position.clone().sub(m.base))<0)d.negate();
  const Z=new THREE.Vector3(0,0,1),side=new THREE.Vector3().crossVectors(d,Math.abs(d.z)>.8?new THREE.Vector3(1,0,0):Z).normalize();
  const up=new THREE.Vector3().crossVectors(side,d).normalize();
  const cands=(m.kind==='reg'?[[1,0],[1,.7],[1,-.7],[-1,0],[.55,0],[0,1.2],[0,-1.2],[0,0]]:[[.55,0],[0,0],[.55,.55],[.55,-.55],[-.55,0],[0,.8],[0,-.8],[1.2,0]]).map(([u,s])=>d.clone().addScaledVector(up,u).addScaledVector(side,s).normalize());
  const from=m.mp.clone(),vis=visMeshes();
  let best=cands[0],bd=-1;
  const off=Math.max(12,Math.max(m.L||0,m.D||0)*.6+5);
  for(const c of cands){ray.set(from.clone().addScaledVector(c,off),c);ray.near=0;ray.far=700;const h=ray.intersectObjects(vis,false)[0];const dd=h?h.distance:700;if(dd>bd){bd=dd;best=c}if(!h)break}
  animTo(m.base.clone(),m.base.clone().addScaledVector(best,Math.max(35,Math.min(700,bd-15))),instant);
  $('#qmsg').textContent=bd<200?'Эта точка в закрытой полости: включите «Полупрозрачный кузов», чтобы видеть её с расстояния.':'';
}
const VIEWS={iso:[-1,-1.1,.8],front:[-1,0,0],back:[1,0,0],left:[0,-1,0],right:[0,1,0],top:[0,-.001,1],bottom:[0,.001,-1]}; // as on the register's 2D sheets: front left, right side up
// The body (or a station) is fitted to the map's current size. The map's frame changes size — full screen on a phone
// (narrow and tall instead of wide), turning the phone, the window — so the last fit is remembered and redone on
// resize, until a finger or the mouse moves the camera. Entering or leaving full screen fits it again even then —
// from the same side, so a body turned by hand is not cut off at the edges.
// Every corner of the box stays inside the frame (with a margin), perspective included: seen from the side, a body
// is longer than a ball around it would allow for, and its near end looks bigger.
const FITM=.88;
function fit(box,dir,instant){
  if(box.isEmpty())return;const c=box.getCenter(new THREE.Vector3()),f=V(dir).normalize();
  const ty=Math.tan(THREE.MathUtils.degToRad(camera.fov)/2)*FITM,tx=ty*camera.aspect;
  const r=new THREE.Vector3().crossVectors(camera.up,f);if(r.lengthSq()<1e-9)r.set(1,0,0);r.normalize();const u=new THREE.Vector3().crossVectors(f,r);
  let d=0;for(let i=0;i<8;i++){const q=new THREE.Vector3(i&1?box.max.x:box.min.x,i&2?box.max.y:box.min.y,i&4?box.max.z:box.min.z).sub(c);
    d=Math.max(d,q.dot(f)+Math.max(Math.abs(q.dot(r))/tx,Math.abs(q.dot(u))/ty))}
  animTo(c,c.clone().addScaledVector(f,Math.max(d,50)),instant);lastFit={box:box.clone(),dir};fitBox=lastFit.box;
}
controls.addEventListener('start',()=>{lastFit=null});
function view(k,instant){look(VIEWS[k],instant)}
function look(dir,instant){
  if(!cat)return;const box=new THREE.Box3();for(const a of ASM){const b=cat.assemblies[a.k]?.bounds;if(asmOn[a.k]!==false&&b){box.expandByPoint(V(b[0]));box.expandByPoint(V(b[1]))}}
  fit(box,dir,instant);
}
$('#views').addEventListener('click',e=>{const t=e.target.closest('button');if(!t)return;if(t.dataset.side)showSide(t.dataset.side)});
// The view cube (asked 2026-12-22, instead of the row of view buttons): turns with the body; a face, an edge or a corner
// shows the body from there, dragging the cube turns the body. Not on phones: there the body is turned with a finger.
const cube=$('#cube'),cubeBox=$('#cubeBox'),CUBE=68;let cubeAt='';
cubeBox.innerHTML=FACES.map(f=>`<div class="cf cf-${f.k}" style="transform:${place(f,CUBE/2)}">${zones(f).map((d,i)=>i===4?`<button type="button" data-d="${d}" aria-label="Вид: ${f.name.toLowerCase()}"></button>`:`<i data-d="${d}"></i>`).join('')}<b aria-hidden="true">${f.name}</b></div>`).join('');
function cubeTurn(){if(!cube.offsetWidth)return;const t=turn(camera.matrixWorldInverse.elements);if(t===cubeAt)return;cubeAt=t;cubeBox.style.transform=t;
  const d=camera.position.clone().sub(controls.target).normalize();
  FACES.forEach((f,i)=>{const on=d.dot(V(f.n));cubeBox.children[i].classList.toggle('on',on>.999);cubeBox.children[i].inert=on<.08})}
const cubeHot=d=>cubeBox.querySelectorAll('[data-d]').forEach(e=>e.classList.toggle('hot',e.dataset.d===d));
const cubeGo=s=>{const d=s.split(',').map(Number),f=FACES.find(f=>f.n.join()===s);
  look(f?VIEWS[f.k]:d.every(Boolean)?[d[0],d[1]*1.1,d[2]*.8]:d)};          // corners: the same slant as the usual view
let cubeDrag=null;
cube.addEventListener('pointerover',e=>{if(!cubeDrag)cubeHot(e.pointerType==='mouse'?e.target.dataset.d:null)});cube.addEventListener('pointerleave',()=>cubeHot(null));
cubeBox.addEventListener('pointerdown',e=>{if(e.button)return;cubeDrag={x:e.clientX,y:e.clientY,moved:false,id:e.pointerId}});
addEventListener('pointermove',e=>{const g=cubeDrag;if(!g||e.pointerId!==g.id)return;const dx=e.clientX-g.x,dy=e.clientY-g.y;
  if(!g.moved){if(Math.hypot(dx,dy)<4)return;g.moved=true;cubeHot(null);cube.classList.add('drag')}
  g.x=e.clientX;g.y=e.clientY;anim=null;lastFit=null;
  const o=camera.position.clone().sub(controls.target),R=o.length(),th=Math.atan2(o.y,o.x)-dx*.012,ph=Math.min(3.13,Math.max(.01,Math.acos(o.z/R)-dy*.012));
  camera.position.set(Math.sin(ph)*Math.cos(th),Math.sin(ph)*Math.sin(th),Math.cos(ph)).multiplyScalar(R).add(controls.target);req()});
let cubeEnd=0;const cubeUp=e=>{if(!cubeDrag||e.pointerId!==cubeDrag.id)return;if(cubeDrag.moved)cubeEnd=performance.now();cubeDrag=null;cube.classList.remove('drag')};
addEventListener('pointerup',cubeUp);addEventListener('pointercancel',cubeUp);
cubeBox.addEventListener('click',e=>{const d=e.target.dataset.d;if(d&&performance.now()-cubeEnd>60)cubeGo(d)});
$('#cubeHome').addEventListener('click',()=>view('iso'));

$('#sf').addEventListener('submit',e=>{e.preventDefault();const q=$('#q').value.trim().toLowerCase();if(!q)return;
  const stq=Object.keys(STUDS.stations).find(k=>k.toLowerCase()===q);if(stq){$('#qmsg').textContent='';goHash(stq);return}
  let m=M.find(x=>x.id.toLowerCase()===q)||M.find(x=>x.id.toLowerCase().includes(q));
  if(!m){const id=Object.keys(S.assign).find(id=>{const a=S.assign[id];return [a.no,a.station,`${a.station} ${a.no}`,`${a.station}/${a.no}`].some(s=>String(s).toLowerCase()===q)});m=M.find(x=>x.id===id)}
  if(m){if(m.kind==='reg'&&station&&m.rec.station!==station){history.replaceState(null,'',location.pathname+location.search+'#'+MODEL);applyStation('')}if(!layers[m.kind]){layers[m.kind]=true;renderLayers()}if(S.excluded[m.id]){delete S.excluded[m.id];save();renderList()}select(m);flyTo(m)}else $('#qmsg').textContent='Ничего не найдено.'});

function exportData(){
  return JSON.stringify({model:MI.title||MODEL,units:'mm',frame:'vehicle: X назад, Y вправо, Z вверх',exported:new Date().toISOString(),
    points:Object.entries(S.assign).map(([id,a])=>{const m=M.find(x=>x.id===id);return m?{id,station:a.station,stud_no:a.no,assembly:m.asm,kind:m.kind,x:+m.base.x.toFixed(1),y:+m.base.y.toFixed(1),z:+m.base.z.toFixed(1),dir:m.dir?[m.dir.x,m.dir.y,m.dir.z].map(v=>+v.toFixed(3)):null}:null}).filter(Boolean),
    manual:S.manual,excluded:Object.keys(S.excluded)},null,1);
}
$('#bcopy').addEventListener('click',()=>{const t=exportData();navigator.clipboard.writeText(t).then(()=>{$('#emsg').textContent='Скопировано в буфер.';$('#eta').hidden=true},()=>{$('#emsg').textContent='Буфер недоступен — скопируйте текст ниже.';$('#eta').hidden=false;$('#eta').value=t;$('#eta').select()})});
let framed=true;try{framed=window.self!==window.top}catch(e){}
if(!framed){$('#bdl').hidden=false;$('#bdl').addEventListener('click',()=>{const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([exportData()],{type:'application/json'}));a.download='studmap_CS55p.json';a.click();setTimeout(()=>URL.revokeObjectURL(a.href),2000)})}
$('#fimp').addEventListener('change',async e=>{const file=e.target.files[0];if(!file)return;
  try{const o=JSON.parse(await file.text());let n=0;
    for(const p of o.points||[]){if(p&&p.id){S.assign[String(p.id)]={station:String(p.station??''),no:String(p.stud_no??'')};n++}}
    for(const m of o.manual||[]){if(m&&m.id&&!S.manual.some(x=>String(x.id)===String(m.id))&&isFinite(m.x)&&isFinite(m.y)&&isFinite(m.z))S.manual.push({id:String(m.id),asm:String(m.asm||''),x:+m.x,y:+m.y,z:+m.z,n:Array.isArray(m.n)?m.n.map(Number):null})}
    for(const id of o.excluded||[])S.excluded[String(id)]=true;
    save();buildMarkers();refresh();renderLayers();renderList();$('#emsg').textContent=`Загружено привязок: ${n}.`}
  catch(err){$('#emsg').textContent='Файл не похож на JSON разметки.'}
  e.target.value=''});

const lbls=$('#labels'),lblEl={},tmp2=new THREE.Vector3();
// «Аналитика», «№» выключена: номеров у шпилек нет, пять худших — выносками (updateCallouts), остальные — подсказкой (updateHints)
const LBL='.lb,.co';
const callouts=()=>CTX==='analytics'&&!labelsOn;
function paintLabel(m){const el=lblEl[m.id];if(!el)return;const done=DONE.has(m.id);
  el.textContent=DEFMODE&&m.n?m.id+' · '+m.n:m.id+(done?' ✓':'');el.classList.toggle('done',done);
  el.setAttribute('aria-label','Шпилька '+m.id+(DEFMODE?', дефектов: '+m.n:done?', уже записана':''));if(DEFMODE)el.style.borderColor=defHex(m)}
// a number is a button: tapping it selects the stud (operators tap the number, not the 6 mm pin)
// A finger (or the second finger of a pinch) that lands on a number is handed to the 3D canvas, so turning and
// pinching work over the numbers too; a short tap is then resolved in tap() — the number under the finger first.
lbls.addEventListener('pointerdown',e=>{if(!e.target.closest(LBL))return;e.preventDefault();
  renderer.domElement.dispatchEvent(new PointerEvent('pointerdown',{pointerId:e.pointerId,pointerType:e.pointerType,isPrimary:e.isPrimary,
    clientX:e.clientX,clientY:e.clientY,screenX:e.screenX,screenY:e.screenY,button:e.button,buttons:e.buttons,width:e.width,height:e.height,
    pressure:e.pressure,bubbles:true,cancelable:true}))});
lbls.addEventListener('click',e=>{if(e.detail)return;const b=e.target.closest(LBL);if(!b)return;   // keyboard (Enter on a number)
  const m=M.find(x=>x.kind==='reg'&&x.id===b.dataset.id);if(m)select(m)});
// iPhone: a pinch over the map is the map's zoom, not the page's
document.addEventListener('gesturestart',e=>e.preventDefault());
// numbers move with transform (no page layout every frame) and are touched only when something changed
const lbShow=(el,on,how='block')=>{if(el._on!==on){el._on=on;el.style.display=on?how:'none'}};
const lbMove=(el,x,y)=>{x=Math.round(x);y=Math.round(y);if(el._x!==x||el._y!==y){el._x=x;el._y=y;el.style.transform=`translate(${x}px,${y}px)`}};
function updateLabels(){
  const on=labelsOn&&layers.reg,W=stage.clientWidth,H=stage.clientHeight,cand=[],placed=[],hi=m=>(m===sel&&!callouts())||PICK.has(m.id);
  for(const m of M){if(m.kind!=='reg')continue;const el=lblEl[m.id];
    if((!on&&!hi(m))||!visible(m)||(m.occ&&!hi(m))){if(el)lbShow(el,false);continue}
    tmp.copy(m.tip).project(camera);if(tmp.z>1||tmp.z<-1){if(el)lbShow(el,false);continue}
    cand.push([m,(tmp.x+1)/2*W,(1-tmp.y)/2*H,tmp.z])}
  cand.sort((a,b)=>hi(b[0])-hi(a[0])||a[3]-b[3]);                // selected first, then nearest
  for(const [m,x,y] of cand){let el=lblEl[m.id];
    if(!el){el=lblEl[m.id]=document.createElement('button');el.type='button';el.className='lb';el.dataset.id=m.id;lbls.appendChild(el);paintLabel(m)}
    const w=(hi(m)?50:40)+(DEFMODE&&m.n?18:0),hh=20,hit=b=>placed.some(p=>b[0]<p[2]&&b[2]>p[0]&&b[1]<p[3]&&b[3]>p[1]);
    // try above the stud tip, then below, right, left — numbers never overlap and are hidden only as a last resort
    const opts=[[0,-hh/2-8],[0,hh/2+8],[w/2+8,0],[-w/2-8,0],[w/2+6,-hh/2-6],[-w/2-6,-hh/2-6],[w/2+6,hh/2+6],[-w/2-6,hh/2+6],[0,-hh*1.5-10],[0,hh*1.5+10],[w+10,0],[-w-10,0]];let ok=null;
    for(const [dx,dy] of opts){const b=[x+dx-w/2,y+dy-hh/2,x+dx+w/2,y+dy+hh/2];if(hi(m)||!hit(b)){ok=[dx,dy,b];break}}
    if(!ok){lbShow(el,false);continue}
    placed.push(ok[2]);if(el._sel!==hi(m)){el._sel=hi(m);el.classList.toggle('sel',el._sel)}
    lbShow(el,true);const px=Math.round(x+ok[0]),py=Math.round(y+ok[1]);
    if(el._x!==px||el._y!==py){el._x=px;el._y=py;el.style.transform=`translate(${px}px,${py}px) translate(-50%,-50%)`}}
}
// Пять худших: число дефектов и № — рядом с кузовом, линия — к шпильке. Шпилька за металлом — пустой кружок и пунктир.
const svgEl=n=>document.createElementNS('http://www.w3.org/2000/svg',n),coSvg=svgEl('svg'),coEls=[];coSvg.setAttribute('class','cosvg');coSvg.setAttribute('aria-hidden','true');
if(CTX==='analytics'){lbls.appendChild(coSvg);for(let i=0;i<WORST;i++){const b=document.createElement('button'),g=svgEl('g'),ln=svgEl('path'),dot=svgEl('circle');
  b.type='button';b.className='co';b.innerHTML='<b></b><span></span>';lbls.appendChild(b);ln.setAttribute('stroke-width','1.5');dot.setAttribute('r','4');dot.setAttribute('stroke-width','2');g.append(ln,dot);coSvg.appendChild(g);coEls.push({b,g,ln,dot})}}
let coSide={};
// thin lines in the darker kind colours (violet, blue) get lost on the dark field — there they are drawn lighter
const lineHex=c=>byKind&&document.documentElement.dataset.theme==='dark'?'#'+new THREE.Color(c).lerp(new THREE.Color('#fff'),.22).getHexString():c;
function bodyBox(W,H){const r={x0:Infinity,x1:-Infinity,y0:Infinity,y1:-Infinity};   // the shown body on the screen
  for(const a of ASM){const b=cat.assemblies[a.k]?.bounds;if(asmOn[a.k]===false||!b)continue;
    for(let i=0;i<8;i++){tmp.set(b[i&1][0],b[i>>1&1][1],b[i>>2&1][2]).project(camera);if(tmp.z>1)continue;const x=(tmp.x+1)/2*W,y=(1-tmp.y)/2*H;
      r.x0=Math.min(r.x0,x);r.x1=Math.max(r.x1,x);r.y0=Math.min(r.y0,y);r.y1=Math.max(r.y1,y)}}
  return r.x0<=r.x1?r:{x0:0,x1:W,y0:0,y1:H}}
const under=el=>el&&el.offsetHeight?el.offsetTop+el.offsetHeight:0;
function updateCallouts(){
  if(CTX!=='analytics')return;const W=stage.clientWidth,H=stage.clientHeight,list=[];
  if(callouts()&&cat&&layers.reg)for(const m of worst(M.filter(m=>m.kind==='reg'&&visible(m)))){
    tmp.copy(m.tip).project(camera);const x=(tmp.x+1)/2*W,y=(1-tmp.y)/2*H;if(tmp.z<1&&x>0&&x<W&&y>0&&y<H)list.push({id:m.id,m,x,y})}
  coEls.forEach((e,i)=>{const it=list[i];lbShow(e.b,!!it,'inline-flex');lbShow(e.g,!!it);if(!it){e.at=null;return}
    const m=it.m,c=defHex(m),lc=lineHex(c),key=m.id+'|'+m.n+'|'+c+lc;if(e.key===key)return;e.key=key;e.lc=lc;const n=e.b.firstChild;
    e.b.dataset.id=m.id;n.textContent=m.n;n.style.background=c;n.style.color=inkOn(c);e.b.lastChild.textContent='№ '+m.id;
    e.b.setAttribute('aria-label',`Шпилька ${m.id}, дефектов: ${m.n}`);e.ln.setAttribute('stroke',lc);e.w=e.b.offsetWidth});
  if(!list.length)return;
  const top=Math.max(under($('#views')),under(cube));list.forEach((it,i)=>{it.w=coEls[i].w});
  const at=new Map(layout(list,{W,...bodyBox(W,H),pitch:coarse?44:34,top:top+24,topR:Math.max(under($('#views')),under($('#kdBtn')))+24,
    low:H-32-($('.bot')?.offsetHeight||0),keep:performance.now()-moveT<140?coSide:null}).map(p=>[p.id,p]));
  coSide={};
  list.forEach(({id,m,x,y},i)=>{const e=coEls[i],p=at.get(id);coSide[id]=p.side;e.b.classList.toggle('sel',m===sel);
    lbMove(e.b,p.x,p.y);e.at={x:p.x,y:p.y,w:e.w};
    e.ln.setAttribute('d',`M${x.toFixed(1)} ${y.toFixed(1)}L${p.lx.toFixed(1)} ${p.ly.toFixed(1)}`);e.ln.setAttribute('stroke-dasharray',m.occ?'3 4':'none');
    e.dot.setAttribute('cx',x.toFixed(1));e.dot.setAttribute('cy',y.toFixed(1));e.dot.setAttribute('fill',m.occ?'#fff':e.lc);e.dot.setAttribute('stroke',m.occ?e.lc:'#fff')});
}
// Подсказка «№ 278 · 16 дефектов»: у выбранной шпильки и у шпильки под мышью (у пальца наведения нет — он выбирает).
let hov=null;
const tips=CTX==='analytics'?[0,1].map(()=>{const d=document.createElement('div');d.className='hintp';d.setAttribute('aria-hidden','true');lbls.appendChild(d);return d}):[];
const setHov=m=>{if(m===hov)return;hov=m;cv.style.cursor=m?'pointer':'';req()};
cv.addEventListener('pointermove',e=>{if(e.pointerType!=='mouse'||e.buttons||CTX!=='analytics'){setHov(null);return}const m=markerAt(e.clientX,e.clientY);setHov(m&&m.kind==='reg'?m:null)});
cv.addEventListener('pointerleave',()=>setHov(null));
function updateHints(){
  const W=stage.clientWidth,H=stage.clientHeight,on=[callouts()&&sel&&sel.kind==='reg'?sel:null,hov&&hov!==sel&&!hov.occ?hov:null];
  tips.forEach((d,i)=>{const m=on[i];if(!m||!visible(m)){lbShow(d,false);return}
    tmp.copy(m.tip).project(camera);const x=(tmp.x+1)/2*W,y=(1-tmp.y)/2*H;if(tmp.z>1||x<0||x>W||y<0||y>H){lbShow(d,false);return}
    lbShow(d,true);const t=hint(m.id,m.n||0,byKind?m.kd:null);if(d._t!==t){d._t=t;d.textContent=t;d._w=d.offsetWidth;d._h=d.offsetHeight}
    const p=hintAt({x,y},[d._w,d._h],[W,H],coEls.map(e=>e.at).filter(Boolean));lbMove(d,p.x,p.y)});
}
const tag=$('#tag');
function updateTag(){
  updateLabels();updateCallouts();updateHints();
  if(!sel||!visible(sel)||sel.kind==='reg'){tag.style.display='none';return}
  tmp.copy(sel.mp).project(camera);if(tmp.z>1){tag.style.display='none';return}
  const a=S.assign[sel.id];tag.textContent=a?`${a.station||'—'} · № ${a.no||'—'}`:sel.id;
  tag.style.display='block';tag.style.left=((tmp.x+1)/2*stage.clientWidth)+'px';tag.style.top=((1-tmp.y)/2*stage.clientHeight)+'px';
}
// full screen: Fullscreen API where the browser allows it; otherwise (iPhone, no tap) the page stretches the map's frame
const FRAME=(()=>{try{return window.frameElement}catch(e){return null}})();
const fsNow=()=>!!(document.fullscreenElement||document.webkitFullscreenElement||(FRAME&&FRAME.classList.contains('sm-fs')));
let fsWas=false;
function fsPaint(){const on=fsNow();if(on!==fsWas){fsWas=on;fsRefit=true}document.documentElement.classList.toggle('fs',on);const b=$('#fsBtn');if(!b)return;b.textContent=on?'✕':'⛶';b.setAttribute('aria-pressed',on);b.setAttribute('aria-label',on?'Выйти из полноэкранного режима':'Во весь экран');b.title=b.getAttribute('aria-label')}
function pseudoFs(on){if(!FRAME)return;FRAME.classList.toggle('sm-fs',on);try{FRAME.ownerDocument.documentElement.classList.toggle('sm-fs-on',on)}catch(e){}fsPaint()}
function fullscreen(on){
  if(on===fsNow())return;
  if(!on){try{if(document.fullscreenElement)document.exitFullscreen();else if(document.webkitFullscreenElement)document.webkitExitFullscreen()}catch(e){}pseudoFs(false);return}
  const de=document.documentElement,rq=de.requestFullscreen||de.webkitRequestFullscreen;
  if(rq&&(document.fullscreenEnabled||document.webkitFullscreenEnabled)){try{const p=rq.call(de);if(p&&p.catch)p.catch(()=>pseudoFs(true))}catch(e){pseudoFs(true)}}else pseudoFs(true);
}
document.addEventListener('fullscreenchange',fsPaint);document.addEventListener('webkitfullscreenchange',fsPaint);
$('#fsBtn')?.addEventListener('click',()=>fullscreen(!fsNow()));fsPaint();
// «Аналитика»: «№» — номера у всех шпилек показать / скрыть (выбор запоминается). По умолчанию скрыты: вместо них пять худших
const LBK='studmap-labels2';
function paintLb(){const b=$('#lbBtn');if(!b)return;const t=labelsOn?'Скрыть номера шпилек':'Показать номера шпилек';
  b.setAttribute('aria-pressed',labelsOn);b.setAttribute('aria-label',t);b.title=t}
function setLabels(on,remember){labelsOn=on;$('#lbl').checked=on;paintLb();req();if(remember){try{localStorage.setItem(LBK,on?'1':'0')}catch(e){}}}
if(CTX==='analytics'){let on=false;try{on=localStorage.getItem(LBK)==='1'}catch(e){}setLabels(on)}
$('#lbBtn')?.addEventListener('click',()=>setLabels(!labelsOn,true));$('#lbl').addEventListener('change',paintLb);paintLb();
// «Аналитика»: только дефектные шпильки — без дефектов в выбранном фильтре (неделя, категория) не рисуются. Так по умолчанию; выбор запоминается
const ODK='studmap-defects-only';
function paintOd(){const b=$('#odBtn');if(!b)return;const t=onlyDef?'Показать все шпильки':'Показать только дефектные шпильки';
  b.classList.toggle('on',onlyDef);b.setAttribute('aria-pressed',onlyDef);b.setAttribute('aria-label',t);b.title=t;document.documentElement.classList.toggle('only-def',onlyDef)}
function setOnlyDef(on,remember){onlyDef=on;paintOd();if(on&&sel&&sel.kind==='reg'&&!sel.n)select(null);
  occPending=true;moveT=0;refresh();if(remember){try{localStorage.setItem(ODK,on?'1':'0')}catch(e){}}}
if(CTX==='analytics'){onlyDef=true;try{onlyDef=localStorage.getItem(ODK)!=='0'}catch(e){}}
$('#odBtn')?.addEventListener('click',()=>setOnlyDef(!onlyDef,true));paintOd();
// «Аналитика»: цвет шпилек — по числу дефектов (так по умолчанию) или по виду дефекта; выбор запоминается
const KDK='studmap-kinds';
function setByKind(on,remember){byKind=on;const b=$('#kdBtn'),t=on?'Красить шпильки по числу дефектов':'Красить шпильки по виду дефекта';
  if(b){b.setAttribute('aria-pressed',on);b.setAttribute('aria-label',t);b.title=t}
  for(const m of M)if(m.kind==='reg')paintLabel(m);colorGlyphs();renderDefects();req();if(remember){try{localStorage.setItem(KDK,on?'1':'0')}catch(e){}}}
if(CTX==='analytics'){let on=false;try{on=localStorage.getItem(KDK)==='1'}catch(e){}setByKind(on)}
$('#kdBtn')?.addEventListener('click',()=>setByKind(!byKind,true));
// «Записать»: выбранные шпильки (их держит страница) и кнопка «Записать (N)» внизу карты
function paintPick(){const box=$('#pick');if(!box)return;const n=PICK.size;box.hidden=!REC||!n;if(!n)return;
  $('#pickTxt').textContent=[...PICK].join(', ');$('#pickGo').textContent=n>1?`Записать (${n})`:'Записать'}
$('#pickGo')?.addEventListener('click',()=>{fullscreen(false);if(typeof window.__smRecordGo==='function')window.__smRecordGo()});
$('#pickClr')?.addEventListener('click',()=>{if(typeof window.__smRecordClear==='function')window.__smRecordClear()});
// what the page («Шпильки», «Аналитика») may ask of the map in its frame
window.SM={ready:false,
  info:()=>({model:MODEL,station,nums:M.filter(m=>m.kind==='reg').map(m=>m.id),
    stations:Object.entries(STUDS.stations).map(([k,v])=>({k,name:v.name||k,nums:(v.studs||[]).map(String)}))}),
  onChange:f=>{changeCbs.push(f);if(window.SM.ready)f()},
  setDone:nums=>{DONE=new Set((nums||[]).map(String));for(const m of M)if(m.kind==='reg')paintLabel(m);colorGlyphs();req()},
  setPicked:nums=>{PICK=new Set((nums||[]).map(String));paintPick();req()},
  select:no=>{const m=M.find(x=>x.kind==='reg'&&x.id===String(no));if(m){select(m,true);flyTo(m)}},
  station:k=>goHash(k||''),
  fullscreen:on=>fullscreen(on!==false),
  // «Аналитика»: defects for the panel's filters (week, category) — studs recoloured, numbers with counts
  setDefects:def=>{DEF=def||{studs:{},unnumbered:{},weeks:[]};for(const m of M)if(m.kind==='reg'){const d=DEF.studs?.[m.id];m.n=d?.total||0;m.kd=topKind(d?.cats,DEF.kinds);paintLabel(m)}
    if(onlyDef){occPending=true;moveT=0}   // other studs are shown now: check again which of them are behind metal
    colorGlyphs();renderDefects();status();req()},
};
// how much of the scene the narrower side of the map shows (tan of its half-angle)
const halfSpan=a=>{const vf=THREE.MathUtils.degToRad(camera.fov);return Math.tan(Math.min(vf,2*Math.atan(Math.tan(vf/2)*a))/2)};
let roSized=false;
const ro=new ResizeObserver(()=>{const w=stage.clientWidth,h=stage.clientHeight;if(!w||!h)return;const a0=camera.aspect;
  renderer.setSize(w,h,false);camera.aspect=w/h;camera.updateProjectionMatrix();
  // not moved by hand since the last fit, or full screen switched: fit again to the new size
  const cd=camera.position.clone().sub(controls.target),f=lastFit||(fsRefit&&fitBox?{box:fitBox,dir:[cd.x,cd.y,cd.z]}:null);fsRefit=false;
  if(f)fit(f.box,f.dir,!anim)
  // turned or zoomed by hand: keep what was seen across the narrower side — full screen on a phone (narrow and
  // tall) moves the camera back instead of cutting the body off left and right
  else if(roSized&&!anim){const k=halfSpan(a0)/halfSpan(camera.aspect);if(Math.abs(k-1)>.01)camera.position.sub(controls.target).multiplyScalar(k).add(controls.target)}
  roSized=true;occPending=true;req()});ro.observe(stage);
// ?fps=1 (also passed through by «Шпильки» and «Аналитика»): frames per second, JS time of a frame, the visibility
// pass and the BVH build, draw calls and triangles — to measure on the phone itself
const FPS=/[?&]fps=1\b/.test(location.search);let fpsEl=null,fpsN=0,fpsT=performance.now(),fpsJs=0,fpsMax=0;
if(FPS){fpsEl=document.createElement('div');fpsEl.className='fpsm';stage.appendChild(fpsEl)}
renderer.setAnimationLoop(()=>{const F0=performance.now();
  if(anim){const k=Math.min(1,(performance.now()-anim.t0)/450),e=1-(1-k)**3;controls.target.lerpVectors(anim.ft,anim.tt,e);camera.position.lerpVectors(anim.fp,anim.tp,e);if(k===1)anim=null}
  let moved=!!anim;if(controls.update())moved=true;
  const now=performance.now();
  if(moved){setPR(PR_MOVE);dirty=true;moveT=now;occPending=true;
    for(const m of M)if(m.kind==='reg'&&m.dir.dot(tmp3.copy(m.base).sub(camera.position))>0)m.occ=true;   // turned away: hide at once
    occStep(coarse?3:4)}
  else if(occPending&&now-moveT>140&&occReady()){occPending=false;setPR(PR_REST);dirty=true;computeOcc()}
  if(SHINE)glintStep(now);
  if(!dirty)return;dirty=false;
  head.position.copy(camera.position);head.target.position.copy(controls.target);
  updateGlyphs();renderer.render(scene,camera);updateTag();cubeTurn();
  if(FPS){const js=performance.now()-F0;fpsN++;fpsJs+=js;if(js>fpsMax)fpsMax=js;
    if(F0-fpsT>1000){fpsEl.textContent=`${Math.round(fpsN*1000/(F0-fpsT))} кадр/с · кадр ${(fpsJs/fpsN).toFixed(1)} мс (макс ${fpsMax.toFixed(0)}) · видимость ${occMs.toFixed(0)} мс · BVH ${bvhMs.toFixed(0)} мс · ${renderer.info.render.calls} вызов. · ${Math.round(tris/1000)} тыс. треуг.`;
      fpsN=0;fpsJs=0;fpsMax=0;fpsT=F0}}
});
}
