/* El Orbe — service worker (v6)
   - La web (index.html, iconos, fotos propias) : red primero; copia guardada si no hay conexión o si la red tarda demasiado.
   - El CSV de Google Sheets : red primero, última copia buena si no hay conexión.
   - Copias de las imágenes (img/s, img/l), vistas previas (og/) y cartas (tcg/) : caché primero (nunca cambian: su nombre es su huella).
   - Fuentes de Google : caché primero.
   - Imágenes de otras webs : no se guardan (el navegador no deja medirlas y ocuparían muchísimo). */
const CACHE="mc-v6", IMG="mc-img-v1", FONTS="mc-fonts-v1";
/* al instalarse guarda lo imprescindible para abrir sin conexión: la web, sus datos de imágenes y las cartas */
const BASICO=["./","./manifest.webmanifest","./icon-192.png","./imagenes.json","./tcg.json","./tcg-cat.json"];
self.addEventListener("install",e=>{e.waitUntil(caches.open(CACHE).then(c=>Promise.all(BASICO.map(u=>c.add(u).catch(()=>{})))));self.skipWaiting()});
self.addEventListener("activate",e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>![CACHE,IMG,FONTS].includes(k)).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
/* red primero, pero sin quedarse colgado: si hay copia guardada y la red no contesta en `ms`, se sirve la copia
   (la respuesta de la red, cuando llegue, se guarda igual para la próxima vez) */
const redOCopia=(e,r,key,ms)=>{const f=fetch(r).then(res=>{if(res&&res.ok){const cp=res.clone();caches.open(CACHE).then(c=>c.put(key,cp))}return res});
  e.waitUntil(f.catch(()=>{}));
  return caches.match(key).then(m=>{if(!m)return f.catch(()=>Response.error());
    return Promise.race([f.catch(()=>m),new Promise(ok=>setTimeout(()=>ok(m),ms))])})};
const cacheFirst=(r,name)=>caches.open(name).then(c=>c.match(r).then(m=>m||fetch(r).then(res=>{if(res&&(res.ok||res.type==="opaque"))c.put(r,res.clone());return res})));
self.addEventListener("fetch",e=>{
  const r=e.request;if(r.method!=="GET")return;
  const u=new URL(r.url);
  if(/fonts\.(googleapis|gstatic)\.com$/.test(u.hostname)){e.respondWith(cacheFirst(r,FONTS));return}
  const isCSV=/docs\.google\.com|googleusercontent\.com/.test(u.hostname)&&/output=csv/.test(u.search);
  const same=u.origin===self.location.origin;
  if(!isCSV&&!same)return;
  if(same&&/\/(img\/[sl]|og|tcg)\/[^/]+\.(webp|jpg)$/.test(u.pathname)){e.respondWith(cacheFirst(r,IMG));return}
  const key=isCSV?("csv:"+u.pathname+"#"+(u.searchParams.get("gid")||"")):(r.mode==="navigate"?"./":/\.json$/.test(u.pathname)?u.origin+u.pathname:r);
  e.respondWith(redOCopia(e,r,key,r.mode==="navigate"?3500:isCSV?6000:4500));
});
