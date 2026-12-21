/* Mario Collectibles — service worker (v4)
   - La web (index.html, iconos, fotos propias) : red primero, copia guardada si no hay conexión.
   - El CSV de Google Sheets : red primero, última copia buena si no hay conexión.
   - Copias de las imágenes (img/s, img/l), vistas previas (og/) y cartas (tcg/) : caché primero (nunca cambian: su nombre es su huella).
   - Fuentes de Google : caché primero.
   - Imágenes de otras webs : no se guardan (el navegador no deja medirlas y ocuparían muchísimo). */
const CACHE="mc-v4", IMG="mc-img-v1", FONTS="mc-fonts-v1";
self.addEventListener("install",e=>{e.waitUntil(caches.open(CACHE).then(c=>c.addAll(["./","./manifest.webmanifest","./icon-192.png"])).catch(()=>{}));self.skipWaiting()});
self.addEventListener("activate",e=>{e.waitUntil(caches.keys().then(ks=>Promise.all(ks.filter(k=>![CACHE,IMG,FONTS].includes(k)).map(k=>caches.delete(k)))).then(()=>self.clients.claim()))});
const cacheFirst=(r,name)=>caches.open(name).then(c=>c.match(r).then(m=>m||fetch(r).then(res=>{if(res&&(res.ok||res.type==="opaque"))c.put(r,res.clone());return res})));
self.addEventListener("fetch",e=>{
  const r=e.request;if(r.method!=="GET")return;
  const u=new URL(r.url);
  if(/fonts\.(googleapis|gstatic)\.com$/.test(u.hostname)){e.respondWith(cacheFirst(r,FONTS));return}
  const isCSV=/docs\.google\.com|googleusercontent\.com/.test(u.hostname)&&/output=csv/.test(u.search);
  const same=u.origin===self.location.origin;
  if(!isCSV&&!same)return;
  if(same&&/\/(img\/[sl]|og|tcg)\/[^/]+\.(webp|jpg)$/.test(u.pathname)){e.respondWith(cacheFirst(r,IMG));return}
  if(same&&/\/imagenes\.json$/.test(u.pathname)){e.respondWith(fetch(r).then(res=>{if(res.ok){const cp=res.clone();caches.open(CACHE).then(c=>c.put("imagenes.json",cp))}return res}).catch(()=>caches.match("imagenes.json").then(m=>m||Response.error())));return}
  const key=isCSV?("csv:"+u.pathname+"#"+(u.searchParams.get("gid")||"")):(r.mode==="navigate"?"./":r);
  e.respondWith(fetch(r).then(res=>{if(res&&res.ok){const cp=res.clone();caches.open(CACHE).then(c=>c.put(key,cp))}return res})
    .catch(()=>caches.match(key).then(m=>m||(r.mode==="navigate"?caches.match("./"):Response.error()))));
});
