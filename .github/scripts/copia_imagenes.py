"""Copia de seguridad de las imágenes de la colección y fichas para compartir.

Lee de index.html la dirección de la hoja publicada (DATA_URL) y los datos del sitio (SITE.name, SITE.url) y:
  1. Descarga cada imagen de la columna «imagen» que aún no esté copiada y guarda dos versiones en WebP
     (nunca más grandes que el original):
       img/s/<huella>.webp  → 640 px, para tarjetas y miniaturas
       img/l/<huella>.webp  → hasta 1600 px, para la ficha y el zoom
  2. Genera para cada pieza una imagen de vista previa og/<huella>.jpg (1200×630) y una ficha estática
     p/<slug>/index.html con las etiquetas og:* (lo que ven WhatsApp, X, Telegram… al compartir), que
     redirige a la web (#p/<slug>). 404.html hace lo mismo con las fichas que aún no existan.
  3. Escribe imagenes.json, que la web usa para mostrar la copia en lugar del enlace original.
Lo que ya no está en la hoja se borra.

Para probar en local sin red: MC_CSV_FILE=<ruta a un CSV>.
"""
import csv, html, io, json, os, re, shutil, sys, datetime, unicodedata
from concurrent.futures import ThreadPoolExecutor
import requests
from PIL import Image, ImageDraw, ImageFont

OUT_DIR = "img"
OG_DIR = "og"
PAGES_DIR = "p"
MANIFEST = "imagenes.json"
TAMANOS = {"s": (640, 82), "l": (1600, 86)}   # carpeta: (lado máximo, calidad)
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
    "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
    "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
}
VOID, GOLD, GOLD_HI, TEXTO, GRIS = (11, 11, 13), (212, 175, 55), (240, 212, 138), (244, 240, 230), (160, 154, 140)
CAT_COLOR = {"Figuras y Réplicas": (55, 208, 196), "Cómics": (242, 167, 59), "Mangas": (255, 111, 163)}


# ---------------------------------------------------------------- configuración (sale de index.html)
def leer_config():
    src = open("index.html", encoding="utf-8").read()

    def busca(patron, defecto=""):
        m = re.search(patron, src, re.S)
        return m.group(1) if m else defecto

    sitio = busca(r"const SITE\s*=\s*\{(.*?)\};")
    url = re.search(r'\burl:\s*"([^"]*)"', sitio)
    nombre = re.search(r'\bname:\s*"([^"]*)"', sitio)
    cfg = {
        "csv": busca(r'const DATA_URL\s*=\s*"([^"]+)"'),
        "name": nombre.group(1) if nombre else "Colección",
        "url": url.group(1) if url else "",
    }
    if cfg["url"] and not cfg["url"].endswith("/"):
        cfg["url"] += "/"
    return cfg


# ---------------------------------------------------------------- mismas funciones que la web
def huella(url: str) -> str:
    """FNV-1a de 32 bits sobre unidades UTF-16, en base 36 (igual que mirHash en la web)."""
    h = 2166136261
    data = url.encode("utf-16-le")
    for i in range(0, len(data), 2):
        h ^= data[i] | (data[i + 1] << 8)
        h = (h * 16777619) & 0xFFFFFFFF
    digits = "0123456789abcdefghijklmnopqrstuvwxyz"
    out = ""
    while True:
        h, r = divmod(h, 36)
        out = digits[r] + out
        if h == 0:
            return out


def norm(s: str) -> str:
    s = unicodedata.normalize("NFD", s or "")
    return "".join(c for c in s if not 0x300 <= ord(c) <= 0x36F).lower()


def slugify(s: str) -> str:
    """Igual que slugify() de la web."""
    s = norm(s).replace("&", " y ")
    s = re.sub(r"[^a-z0-9]+", "-", s)
    s = re.sub(r"^-+|-+$", "", s)[:90]
    return s or "pieza"


def categoria(c: str) -> str:
    k = (c or "").strip().lower()
    if not k:
        return "Figuras y Réplicas"
    if k in ("manga", "mangas"):
        return "Mangas"
    if k in ("comic", "comics", "cómic", "cómics"):
        return "Cómics"
    if k.startswith("figura"):
        return "Figuras y Réplicas"
    return c.strip()


# ---------------------------------------------------------------- hoja
def leer_hoja(cfg):
    local = os.environ.get("MC_CSV_FILE")
    if local:
        texto = open(local, encoding="utf-8").read()
    else:
        r = requests.get(cfg["csv"], timeout=60)
        r.raise_for_status()
        r.encoding = "utf-8"
        texto = r.text
    filas = [f for f in csv.reader(io.StringIO(texto)) if len(f) > 1]
    cab = [c.strip().lower() for c in filas[0]]

    def col(f, n):
        return f[cab.index(n)].strip() if n in cab and len(f) > cab.index(n) else ""

    piezas, usados = [], set()
    for f in filas[1:]:
        nombre = col(f, "nombre")
        base = slugify(nombre)
        slug, n = base, 2
        while slug in usados:            # mismo desempate que buildSlugs() en la web
            slug = f"{base}-{n}"
            n += 1
        usados.add(slug)
        img = col(f, "imagen")
        piezas.append({"nombre": nombre, "slug": slug, "categoria": categoria(col(f, "categoria")),
                       "franquicia": col(f, "franquicia"), "marca": col(f, "marca"),
                       "imagen": img if img.startswith("http") else ""})
    return piezas


# ---------------------------------------------------------------- copia de imágenes
def copiar(url: str):
    """Devuelve (url, huella o None, error)."""
    h = huella(url)
    rutas = {k: f"{OUT_DIR}/{k}/{h}.webp" for k in TAMANOS}
    if all(os.path.exists(r) for r in rutas.values()):
        return url, h, None
    ultimo = ""
    for _ in range(2):
        try:
            r = requests.get(url, headers=HEADERS, timeout=30)
            if r.status_code != 200 or len(r.content) < 500:
                ultimo = f"HTTP {r.status_code}"
                continue
            im = Image.open(io.BytesIO(r.content))
            im.load()
            im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
            for k, (lado, calidad) in TAMANOS.items():
                copia = im.copy()
                copia.thumbnail((lado, lado), Image.LANCZOS)   # solo reduce, nunca amplía
                copia.save(rutas[k], "WEBP", quality=calidad, method=6)
            return url, h, None
        except Exception as e:  # noqa: BLE001 - registramos cualquier fallo de red o de imagen
            ultimo = type(e).__name__
    return url, None, ultimo or "error"


# ---------------------------------------------------------------- imágenes de vista previa (og)
def fondo_blanco(h):
    """True si el borde de la miniatura es casi todo blanco (foto de catálogo)."""
    try:
        im = Image.open(f"{OUT_DIR}/s/{h}.webp").convert("RGB")
        im.thumbnail((64, 64))
        w, a = im.size
        px = im.load()
        borde = [px[x, y] for x in range(w) for y in (0, 1, a - 2, a - 1)] + [px[x, y] for y in range(a) for x in (0, 1, w - 2, w - 1)]
        return sum(1 for c in borde if min(c) >= 235) / len(borde) >= 0.6
    except Exception:  # noqa: BLE001
        return False


def fuente(paquete, peso, px):
    base = f".fonts/node_modules/@fontsource/{paquete}/files/{paquete}-latin-{peso}-normal"
    for ruta in (base + ".woff2", base + ".woff", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        try:
            return ImageFont.truetype(ruta, px)
        except Exception:  # noqa: BLE001
            continue
    return ImageFont.load_default()


def partir(d, texto, f, ancho, max_lineas):
    lineas, actual = [], ""
    for palabra in texto.split():
        prueba = (actual + " " + palabra).strip()
        if d.textlength(prueba, font=f) <= ancho or not actual:
            actual = prueba
        else:
            lineas.append(actual)
            actual = palabra
    if actual:
        lineas.append(actual)
    if len(lineas) > max_lineas:
        lineas = lineas[:max_lineas]
        while lineas[-1] and d.textlength(lineas[-1] + "…", font=f) > ancho:
            lineas[-1] = lineas[-1][:-1].rstrip()
        lineas[-1] += "…"
    return lineas


def subtitulo(p):
    """Categoría · franquicia · marca (sin repetir «Mangas · Manga»)."""
    fr = p["franquicia"] if norm(p["franquicia"]) not in norm(p["categoria"]) else ""
    return " · ".join(x for x in (p["categoria"], fr, p["marca"]) if x)


def crear_og(p, origen, destino, cfg):
    W, H = 1200, 630
    lienzo = Image.new("RGB", (W, H), VOID)
    d = ImageDraw.Draw(lienzo)
    color = CAT_COLOR.get(p["categoria"], GOLD)
    # foto de la pieza a la derecha
    foto = Image.open(origen).convert("RGBA")
    foto.thumbnail((470, 540), Image.LANCZOS)
    cx, cy = W - 60 - 470 // 2, H // 2
    x0, y0 = cx - foto.width // 2, cy - foto.height // 2
    d.rectangle([x0 - 7, y0 - 7, x0 + foto.width + 6, y0 + foto.height + 6], outline=GOLD, width=2)
    lienzo.paste(foto, (x0, y0), foto)
    # texto a la izquierda
    ancho = W - 60 - 470 - 60 - 70
    d.rectangle([0, 0, 10, H], fill=GOLD)
    f_marca = fuente("space-mono", 700, 26)
    d.text((70, 62), cfg["name"].upper(), font=f_marca, fill=GOLD, spacing=4)
    titulo = re.sub(r"\s*\((?:firmad[oa]s?|autografiad[oa]s?|signed)[^)]*\)", "", p["nombre"], flags=re.I).strip() or p["nombre"]
    for px in (66, 58, 50, 44):
        f_tit = fuente("bricolage-grotesque", 700, px)
        lineas = partir(d, titulo, f_tit, ancho, 4)
        if len(partir(d, titulo, f_tit, ancho, 99)) <= 4:
            break
    y = 150
    for linea in lineas:
        d.text((70, y), linea, font=f_tit, fill=TEXTO)
        y += int(px * 1.12)
    y += 22
    d.rectangle([70, y, 150, y + 4], fill=color)
    y += 28
    f_sub = fuente("instrument-sans", 500, 30)
    sub = subtitulo(p)
    for linea in partir(d, sub, f_sub, ancho, 2):
        d.text((70, y), linea, font=f_sub, fill=GRIS)
        y += 40
    if titulo != p["nombre"]:
        d.text((70, H - 104), "FIRMADO", font=f_marca, fill=GOLD_HI)
    dominio = re.sub(r"^https?://|/$", "", cfg["url"])
    d.text((70, H - 62), dominio, font=fuente("space-mono", 400, 22), fill=GRIS)
    lienzo.save(destino, "JPEG", quality=80, optimize=True, progressive=True)


# ---------------------------------------------------------------- fichas para compartir
def pagina(p, og, cfg):
    e = html.escape
    destino = f'{cfg["url"]}#p/{p["slug"]}'
    propia = f'{cfg["url"]}{PAGES_DIR}/{p["slug"]}/'
    titulo = f'{p["nombre"]} — {cfg["name"]}'
    desc = subtitulo(p) + f'. Mira la pieza en {cfg["name"]}.'
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(titulo)}</title>
<meta name="description" content="{e(desc)}">
<link rel="canonical" href="{e(propia)}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="{e(cfg["name"])}">
<meta property="og:title" content="{e(p["nombre"])}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:url" content="{e(propia)}">
<meta property="og:image" content="{e(cfg["url"] + og)}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{e(p["nombre"])}">
<meta name="twitter:description" content="{e(desc)}">
<meta name="twitter:image" content="{e(cfg["url"] + og)}">
<meta http-equiv="refresh" content="0;url={e(destino)}">
<script>location.replace({json.dumps(destino)})</script>
<style>body{{background:#0B0B0D;color:#F0D48A;font:16px system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0}}a{{color:#D4AF37}}</style>
</head><body><p><a href="{e(destino)}">{e(p["nombre"])}</a></p></body></html>
"""


def pagina_404(cfg):
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="robots" content="noindex">
<title>{html.escape(cfg["name"])}</title>
<script>
(function(){{var base={json.dumps(cfg["url"])},m=location.pathname.match(/\\/p\\/([a-z0-9-]+)\\/?$/),c=location.pathname.match(/\\/tcg\\/c\\/([A-Za-z0-9_-]+)\\/?$/);
location.replace(m?base+"#p/"+m[1]:c?base+"#c/"+c[1]:base)}})();
</script>
<style>body{{background:#0B0B0D;color:#F0D48A;font:16px system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0}}a{{color:#D4AF37}}</style>
</head><body><p><a href="{html.escape(cfg["url"])}">{html.escape(cfg["name"])}</a></p></body></html>
"""


def escribir_si_cambia(ruta, texto):
    try:
        if open(ruta, encoding="utf-8").read() == texto:
            return
    except OSError:
        pass
    with open(ruta, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(texto)


# ---------------------------------------------------------------- principal
def main():
    cfg = leer_config()
    for k in TAMANOS:
        os.makedirs(f"{OUT_DIR}/{k}", exist_ok=True)
    os.makedirs(OG_DIR, exist_ok=True)
    os.makedirs(PAGES_DIR, exist_ok=True)

    piezas = leer_hoja(cfg)
    urls = {}
    for p in piezas:
        if p["imagen"]:
            urls.setdefault(p["imagen"], p["nombre"])
    print(f"{len(piezas)} piezas · {len(urls)} imágenes en la hoja")
    if len(piezas) < 20 and not os.environ.get("MC_CSV_FILE"):
        print("La hoja ha llegado casi vacía: no toco nada por si es un fallo de Google.")
        return 1

    # 1 · copias
    with ThreadPoolExecutor(max_workers=8) as ex:
        res = list(ex.map(copiar, urls))
    items, fallos = {}, []
    for url, h, err in res:
        if h:
            items[h] = 2 if fondo_blanco(h) else 1     # 2 = foto de catálogo sobre blanco: la web no la usa de portada
        else:
            fallos.append({"nombre": urls[url], "url": url, "error": err})
    usados = {f"{h}.webp" for h in items}
    total = 0
    for k in TAMANOS:
        carpeta = f"{OUT_DIR}/{k}"
        for f in os.listdir(carpeta):
            if f not in usados:
                os.remove(os.path.join(carpeta, f))
            else:
                total += os.path.getsize(os.path.join(carpeta, f))

    # 2 · vistas previas y fichas (solo si sabemos la dirección pública de la web)
    paginas = bool(cfg["url"])
    og_usadas, slugs, nuevas = set(), set(), 0
    if paginas:
        for p in piezas:
            if not p["nombre"]:
                continue
            og = "og-image.jpg"                       # imagen general si la pieza no tiene copia
            h = huella(p["imagen"]) if p["imagen"] else ""
            if h in items:
                clave = huella("|".join((p["imagen"], p["nombre"], p["categoria"], p["franquicia"], p["marca"])))
                ruta = f"{OG_DIR}/{clave}.jpg"
                try:
                    if not os.path.exists(ruta):
                        crear_og(p, f"{OUT_DIR}/l/{h}.webp", ruta, cfg)
                        nuevas += 1
                    og = ruta
                    og_usadas.add(f"{clave}.jpg")
                except Exception as e:  # noqa: BLE001
                    print("  ✗ vista previa", p["nombre"], type(e).__name__, e)
            os.makedirs(f'{PAGES_DIR}/{p["slug"]}', exist_ok=True)
            escribir_si_cambia(f'{PAGES_DIR}/{p["slug"]}/index.html', pagina(p, og, cfg))
            slugs.add(p["slug"])
        for f in os.listdir(OG_DIR):
            if f not in og_usadas:
                os.remove(os.path.join(OG_DIR, f))
        for dname in os.listdir(PAGES_DIR):
            if dname not in slugs and os.path.isdir(os.path.join(PAGES_DIR, dname)):
                shutil.rmtree(os.path.join(PAGES_DIR, dname))
        escribir_si_cambia("404.html", pagina_404(cfg))

    # 3 · índice
    nuevo = {"v": 4, "dir": OUT_DIR, "made": datetime.date.today().isoformat(), "items": items, "fails": fallos, "pages": paginas}
    with open(MANIFEST, "w", encoding="utf-8") as fh:
        json.dump(nuevo, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"Copiadas: {len(items)} · fallidas: {len(fallos)} · {total / 1048576:.1f} MB · fichas: {len(slugs)} · vistas previas nuevas: {nuevas}")
    for f in fallos:
        print("  ✗", f["nombre"], f["url"], f["error"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
