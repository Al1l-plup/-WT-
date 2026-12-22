// «Пять худших» на 3D в «Аналитике»: кого подписать и где стоит подпись. Чистые функции — без three.js и DOM
// (tests/test_stud_map_worst.py); рисует studmap3d.js: updateCallouts.
export const WORST=5,CO_H=28;
const GAP=14,EDGE=8,BTNS=64,NARROW=560;   // px: до кузова, до края кадра, справа кнопки ⛶ / №, узкий кадр
const byNo=(a,b)=>String(a.id).localeCompare(String(b.id),'en',{numeric:true});
// Больше дефектов — выше, поровну — меньший номер. Дефектных больше пяти — шпилька с одним дефектом не «худшая».
export function worst(list){
  const d=list.filter(s=>s.n>0).sort((a,b)=>b.n-a.n||byNo(a,b));
  return d.length<=WORST?d:d.slice(0,WORST).filter(s=>s.n>1);
}
// Ряд выносок вдоль оси k: каждая — напротив своей шпильки, но не ближе pitch к соседней и внутри lo…hi.
function spread(a,k,pitch,lo,hi){
  a.sort((p,q)=>p[k]-q[k]);const n=a.length,step=n>1?Math.min(pitch,Math.max(0,hi-lo)/(n-1)):0;
  const c=a.map(s=>Math.max(lo,Math.min(s[k],hi)));
  for(let i=1;i<n;i++)c[i]=Math.max(c[i],c[i-1]+step);
  for(let i=n-1,top=hi;i>=0;i--){c[i]=Math.min(c[i],top);top=c[i]-step}
  return c;
}
// Где стоят выноски. Широкий кадр — столбиками слева и справа от кузова, телефон (кузов во всю ширину) — рядами над
// кузовом и под ним. items: {id,x,y,w} — конец шпильки на экране и ширина выноски. b: W — ширина кадра, x0…x1, y0…y1 —
// кузов на экране, top / topR — выше нельзя (слева виды, справа кнопки), low — ниже нельзя, pitch — шаг столбика,
// keep — на какой стороне выноска была (пока кузов крутят, сторона не меняется).
// Ответ: {id,side,x,y,lx,ly}: side −1 — слева / сверху, x,y — левый верхний угол, lx,ly — конец линии.
export function layout(items,b){
  const rows=b.W<NARROW,k=rows?'y':'x',n=items.length,most=rows?2:3,half=CO_H/2;
  const s=items.slice().sort((p,q)=>p[k]-q[k]||byNo(p,q)),mid=(b[k+0]+b[k+1])/2;
  const cut=Math.min(Math.max(s.filter(i=>i[k]<mid).length,n-3),most);
  const side=new Map(s.map((i,j)=>[i.id,b.keep?.[i.id]||(j<cut?-1:1)])),out=[];
  for(const sd of [-1,1]){
    const a=s.filter(i=>side.get(i.id)===sd);if(!a.length)continue;const w=Math.max(...a.map(i=>i.w));
    if(!rows){const x=sd<0?Math.max(EDGE+w,b.x0-GAP):Math.min(b.W-EDGE-w,b.x1+GAP);
      spread(a,'y',b.pitch,sd<0?b.top:b.topR,b.low).forEach((y,j)=>out.push({id:a[j].id,side:sd,x:sd<0?x-a[j].w:x,y:y-half,lx:x,ly:y}));continue}
    const y=sd<0?Math.max(b.top,b.y0-GAP-half):Math.max(b.top+CO_H,Math.min(b.low,b.y1+GAP+half));
    spread(a,'x',w+6,EDGE+w/2,b.W-(sd<0&&y-half<b.topR?BTNS:EDGE)-w/2)
      .forEach((x,j)=>out.push({id:a[j].id,side:sd,x:x-a[j].w/2,y:y-half,lx:x,ly:y-sd*half}))}
  return out;
}
const pl=(n,a,b,c)=>{const m=n%10,h=n%100;return m===1&&h!==11?a:m>=2&&m<=4&&(h<12||h>14)?b:c};
// Место подсказки у шпильки p: над ней, а если там край кадра или выноска (busy: x,y,w) — под ней, справа, слева.
export function hintAt(p,[w,h],[W,H],busy){
  const x=Math.min(Math.max(p.x-w/2,EDGE),W-EDGE-w),mid=Math.min(Math.max(p.y-h/2,4),H-4-h);
  const spots=[{x,y:p.y-12-h},{x,y:p.y+14},{x:p.x+16,y:mid},{x:p.x-16-w,y:mid}].filter(s=>s.x>=EDGE&&s.x+w<=W-EDGE&&s.y>=4&&s.y+h<=H-4);
  return spots.find(s=>!busy.some(b=>s.x<b.x+b.w&&b.x<s.x+w&&s.y<b.y+CO_H&&b.y<s.y+h))||spots[0]||{x,y:p.y+14};
}
export const hint=(id,n,kd)=>`№ ${id} · ${n?n+' '+pl(n,'дефект','дефекта','дефектов'):'нет дефектов'}`+(n&&kd?` · ${kd[2]<n?'чаще ':''}${kd[0].toLowerCase()}`:'');
// Вид, которого на шпильке больше: cats — {вид: сколько}, kinds — [[вид, цвет], …] в порядке плиток (поровну — тот, что раньше).
export function topKind(cats,kinds){
  let top=null;for(const [name,colour] of kinds||[]){const n=cats?.[name]||0;if(n>(top?top[2]:0))top=[name,colour,n]}
  return top;
}
// Цифра на цветном кружке: чёрная или белая — какая контрастнее.
export function inkOn(hex){
  const [r,g,b]=[1,3,5].map(i=>parseInt(hex.slice(i,i+2),16)/255).map(v=>v<=.03928?v/12.92:((v+.055)/1.055)**2.4);
  return .2126*r+.7152*g+.0722*b>.2?'#1a1206':'#fff';
}
