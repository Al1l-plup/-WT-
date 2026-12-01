(()=>{const X=window.STUDMAP_INDEX,P=!!window.STUDMAP_PACKED;
// link: #<model>[-<station>] (#CS55p, #CS55p-FF-30); old links without a model (#FF-30) open the first model
const h=decodeURIComponent((location.hash||'').slice(1)),i=h.indexOf('-'),keys=X.order||Object.keys(X.models);
const M=keys.find(k=>k.toLowerCase()===(i<0?h:h.slice(0,i)).toLowerCase())||keys[0],st=M&&h.toLowerCase().startsWith(M.toLowerCase())?(i<0?'':h.slice(i+1)):h;
const B=X.models[M],base=(window.STUDMAP_ROOT||'')+M+'/';window.STUDMAP_MODEL=M;
const url=k=>P?base+'models/'+k+'.json':base+'models/'+k+'.glb?v='+B.models[k];
const dec=async r=>{if(!r.ok)throw new Error(r.url);if(!P)return r.arrayBuffer();const o=await r.json(),s=atob(o.glb),u=new Uint8Array(s.length);for(let i=0;i<s.length;i++)u[i]=s.charCodeAt(i);return u.buffer};
const db=new Promise(res=>{try{const q=indexedDB.open('studmap3d',1);q.onupgradeneeded=()=>q.result.createObjectStore('m');q.onsuccess=()=>res(q.result);q.onerror=()=>res(null);setTimeout(()=>res(null),1500)}catch(e){res(null)}});
const get=(d,k)=>new Promise(res=>{try{const q=d.transaction('m').objectStore('m').get(k);q.onsuccess=()=>res(q.result);q.onerror=()=>res(null)}catch(e){res(null)}});
const put=(d,k,v)=>{try{d.transaction('m','readwrite').objectStore('m').put(v,k)}catch(e){}};
const js=(f,v)=>fetch(P?base+f:base+f+'?v='+v).then(r=>{if(!r.ok)throw new Error(f);return r.json()});
window.STUDMAP_CAT=js('catalog.json',B.catalog);
window.STUDMAP_STUDS=js('studs.json',B.studs);
// «Аналитика» → «Шпильки»: defects from the site journal for the chosen period (STUDMAP_DEFQ: &weeks=N)
if(B.defects)window.STUDMAP_DEF=js('defects.json',B.defects+(window.STUDMAP_DEFQ||''));
// on a slow link the viewer code + points go first; network fetches of models start when the code runs
const go=new Promise(r=>{window.STUDMAP_GO=r;setTimeout(r,6000)});
const got={};
window.STUDMAP_LOAD=k=>got[k]||(got[k]=db.then(async d=>{const id=M+'/'+k,c=d&&await get(d,id);
  if(c&&c.h===B.models[k])return{buf:c.buf,cached:true};
  await go;const buf=await fetch(url(k)).then(dec);if(d)put(d,id,{h:B.models[k],buf});return{buf,cached:false}}));
// a station link downloads only that station's assemblies
(B.stations[st]||Object.keys(B.models).filter(k=>!(B.assemblies||[]).some(a=>a.k===k&&a.off))).forEach(k=>window.STUDMAP_LOAD(k));
})();
