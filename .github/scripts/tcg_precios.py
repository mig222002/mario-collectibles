"""Cartas de One Piece TCG: datos, imágenes y precios.

Lee de index.html el enlace de la pestaña «TCG» publicada como CSV (const TCG = { url: "..." }) y, para cada carta:
  · pide sus datos a optcgapi.com (nombre, rareza, color, precio de TCGplayer en $),
  · guarda una copia de la imagen en tcg/<variante>.webp,
  · busca su precio en € en los archivos públicos diarios de Cardmarket (catálogo + guía de precios).
Escribe tcg.json: {made, cards, hist, rows, debug}. «hist» acumula [fecha, € tendencia, $] por carta.
«debug» cuenta qué ha devuelto Cardmarket, para poder ajustar este script si cambia el formato.

Si el enlace está vacío no hace nada. Para probar en local: MC_TCG_FILE=<ruta a un CSV>.
"""
import csv, datetime, io, json, math, os, re, sys, unicodedata
import requests
from PIL import Image

SALIDA = "tcg.json"
IMG_DIR = "tcg"
OPT = "https://optcgapi.com/api/{}/card/{}/"
OPT_RUTAS = ("sets", "decks", "promos")          # la web usa «sets»; las otras dos son de respaldo (mazos y promos)
OFICIAL = "https://en.onepiece-cardgame.com/images/cardlist/card/{}.png"   # respaldo de imagen si optcgapi no responde
OFICIAL_JP = "https://www.onepiece-cardgame.com/images/cardlist/card/{}.png"   # misma lista, edición japonesa
CM = "https://downloads.s3.cardmarket.com/productCatalog/"
CM_PRODUCTOS = CM + "productList/products_singles_{}.json"
CM_PRECIOS = CM + "priceGuide/price_guide_{}.json"
CM_JUEGOS = [18] + [i for i in range(1, 31) if i != 18]     # se prueba primero el que suele ser One Piece
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
           "Accept": "application/json,image/webp,image/*,*/*;q=0.8"}
HIST_MAX = 730
DEBUG = {}


def norm(s):
    s = unicodedata.normalize("NFD", str(s or ""))
    return "".join(c for c in s if not 0x300 <= ord(c) <= 0x36F).lower()


def num(v):
    try:
        v = float(v)
        return round(v, 2) if v > 0 else None
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- hoja
def leer_filas():
    """Devuelve las filas con el mismo formato que tcgParse() en la web, o None si no hay enlace."""
    local = os.environ.get("MC_TCG_FILE")
    if local:
        texto = open(local, encoding="utf-8").read()
    else:
        src = open("index.html", encoding="utf-8").read()
        m = re.search(r'const TCG\s*=\s*\{\s*url:\s*"([^"]*)"', src)
        url = m.group(1).strip() if m else ""
        if not url:
            return None
        r = requests.get(url, timeout=60)
        r.raise_for_status()
        r.encoding = "utf-8"
        texto = r.text
    tabla = [f for f in csv.reader(io.StringIO(texto)) if len(f) > 1]
    if not tabla:
        return []
    cab = [norm(c).strip() for c in tabla[0]]

    def col(f, n):
        return f[cab.index(n)].strip() if n in cab and len(f) > cab.index(n) else ""

    filas = []
    for i, f in enumerate(tabla[1:]):
        codigo = col(f, "codigo").upper()
        if not codigo:
            continue
        try:
            cantidad = int(float(col(f, "cantidad").replace(",", "."))) or 1
        except ValueError:
            cantidad = 1
        filas.append({"row": i + 2, "codigo": codigo, "variante": col(f, "variante"), "cantidad": cantidad,
                      "idioma": col(f, "idioma"), "estado": col(f, "estado"), "idcm": col(f, "id_cardmarket"),
                      "notas": col(f, "notas"), "fecha": col(f, "fecha_alta"), "img": col(f, "imagen")})
    return filas


# ---------------------------------------------------------------- optcgapi
def optcg(codigo):
    """(versiones, completo): todas las versiones de una carta en optcgapi, con los mismos campos y claves que la web.

    Se juntan los tres listados (sets, mazos y promos, en ese orden) porque una carta de sobre puede tener además
    versiones promocionales en otro listado. «completo» es False si algún listado no ha respondido."""
    salida, completo = [], True
    for ruta in OPT_RUTAS:
        if DEBUG.get("optcg_caida", 0) >= 2:          # no responde desde aquí: no se pierde más tiempo
            return salida, False
        try:
            r = requests.get(OPT.format(ruta, codigo), headers=HEADERS, timeout=20)
            DEBUG["optcg_caida"] = 0
            if r.status_code != 200:
                if r.status_code >= 500 or r.status_code == 429:
                    completo = False
                continue
            j = r.json()
            lista = j if isinstance(j, list) else [j]
            salida += [{"variante": c.get("card_image_id"), "code": c.get("card_set_id"), "name": c.get("card_name"),
                        "set": c.get("set_id"), "set_name": c.get("set_name"), "rarity": c.get("rarity"),
                        "color": c.get("card_color"), "type": c.get("card_type"), "img_src": c.get("card_image"),
                        "usd": num(c.get("market_price")), "cost": c.get("card_cost"), "power": c.get("card_power"),
                        "attr": c.get("attribute"), "text": c.get("card_text"), "src": ruta}
                       for c in lista if isinstance(c, dict) and c.get("card_image_id")]
        except requests.exceptions.ConnectionError as e:
            completo = False
            DEBUG["optcg_caida"] = DEBUG.get("optcg_caida", 0) + 1
            DEBUG.setdefault("optcg_errores", []).append(f"{codigo}: {type(e).__name__}")
        except Exception as e:  # noqa: BLE001
            completo = False
            DEBUG.setdefault("optcg_errores", []).append(f"{codigo}: {type(e).__name__}")
    vistos = {}                      # dos versiones con el mismo identificador (Reprint y SP, carta y su promo): la 2.ª lleva ~2, como en la web
    for c in salida:
        vistos[c["variante"]] = vistos.get(c["variante"], 0) + 1
        if vistos[c["variante"]] > 1:
            c["variante"] += f"~{vistos[c['variante']]}"
    return salida, completo


def origen_limpio(o):
    o = re.sub(r"^[-\s]+", "", o or "")
    o = re.sub(r"-\s*(?=\[)", " ", o)
    return re.sub(r"\s+", " ", re.sub(r"\s*-\s*$", "", o)).strip()


def alnum(x):
    return re.sub(r"[^a-z0-9]+", "", (x or "").lower())


def id_oficial(clave, carta, catalogo):
    """Identificador de esta carta en la lista oficial, para usar su imagen (None si no se sabe con seguridad).

    Las promos de optcgapi traen un escaneo y un identificador propio: se casan con la oficial por código + origen
    («Premium Card Collection -Best Selection Vol. 4-»), y solo si hay exactamente una coincidencia."""
    if clave.endswith("~o"):
        return clave[:-2] if clave[:-2] in catalogo else None
    if carta.get("src") != "promos":
        return None
    m = re.search(r"\(([^)]*)\)\s*$", carta.get("name") or "")
    etiqueta = alnum(m.group(1)) if m else ""
    if not etiqueta:
        return None
    codigo = carta.get("code") or clave.split("_")[0].split("~")[0]
    iguales = [k for k, v in catalogo.items() if k.split("_")[0] == codigo and alnum(v[8]) and
               (alnum(v[8]) == etiqueta or etiqueta in alnum(v[8]) or alnum(v[8]) in etiqueta)]
    exactas = [k for k in iguales if alnum(catalogo[k][8]) == etiqueta]
    if len(exactas) == 1:
        return exactas[0]
    return iguales[0] if len(iguales) == 1 else None


def de_catalogo(clave, catalogo):
    """Carta del catálogo oficial (tcg-cat.json). Sus claves en la hoja acaban en «~o»."""
    ident = clave[:-2]
    a = catalogo.get(ident)
    if not a:
        return None
    mini = f"tcg/cat/{re.sub(r'[^A-Za-z0-9_-]', '_', ident)}.webp"
    codigo, o = ident.split("_")[0], origen_limpio(a[8])
    base, m = catalogo.get(codigo), re.search(r"_([pr])(\d+)$", ident)
    if ident == codigo:
        sub = ""
    elif not o or (base and origen_limpio(base[8]) == o):     # misma colección que la normal: se distingue por número
        sub = (("Reimpresión " if m.group(1) == "r" else "Alternativa ") + m.group(2)) if m else "Versión alternativa"
    else:
        sub = o
    return {"variante": clave, "code": codigo, "name": a[0], "rarity": a[1], "type": a[2], "color": a[3],
            "cost": a[4], "power": a[5], "attr": a[6], "text": a[7], "set_name": o, "sub": sub,
            "img_src": OFICIAL.format(ident), "usd": None, "cat": True, "mini": mini if os.path.exists(mini) else ""}


def copiar_imagen(clave, url, rehacer=False):
    """Guarda tcg/<clave>.webp y devuelve la ruta (o None)."""
    ruta = f"{IMG_DIR}/{re.sub(r'[^A-Za-z0-9_-]', '_', clave)}.webp"
    if os.path.exists(ruta) and not rehacer:
        return ruta
    if not url:
        return None
    try:
        r = requests.get(url, headers=HEADERS, timeout=40)
        if r.status_code != 200 or len(r.content) < 500:
            return None
        im = Image.open(io.BytesIO(r.content))
        im.load()
        im = im.convert("RGBA") if im.mode in ("RGBA", "LA", "P") else im.convert("RGB")
        im.thumbnail((900, 900), Image.LANCZOS)
        os.makedirs(IMG_DIR, exist_ok=True)
        im.save(ruta, "WEBP", quality=86, method=6)
        return ruta
    except Exception as e:  # noqa: BLE001
        DEBUG.setdefault("img_errores", []).append(f"{clave}: {type(e).__name__}")
        return None


# ---------------------------------------------------------------- fichas para compartir (tcg/c/<clave>/ + tcg/og/<clave>.jpg)
PAG_DIR, OG_DIR = "tcg/c", "tcg/og"
COLORES = {"Red": (229, 72, 77), "Green": (48, 164, 108), "Blue": (62, 142, 239), "Purple": (142, 78, 198),
           "Black": (111, 110, 119), "Yellow": (245, 217, 10)}


def slug_de(clave):
    return re.sub(r"[^A-Za-z0-9_-]", "_", clave)


def nombre_de(carta, fila):
    """Nombre limpio y versión, igual que tcgNm() en la web."""
    n, sub = (carta.get("name") or fila["codigo"]).strip(), carta.get("sub") or ""
    for _ in range(4):
        m = re.match(r"^(.*?)\s*\(([^)]*)\)\s*$", n)
        if m:
            n = m.group(1).strip()
            if not re.fullmatch(r"\d{1,3}", m.group(2)) and not sub:
                sub = m.group(2).strip()
        elif re.search(r"\s*-\s*[A-Z]{1,4}\d{0,2}-\d{1,3}\s*$", n):
            n = re.sub(r"\s*-\s*[A-Z]{1,4}\d{0,2}-\d{1,3}\s*$", "", n).strip()
        else:
            break
    if not sub and carta.get("own"):
        sub = fila.get("notas") or "Versión alternativa"
    return n or fila["codigo"], sub


def linea_de(carta, fila, sub):
    coleccion = carta.get("set_name") or ""
    return " · ".join(x for x in (fila["codigo"], coleccion if coleccion != sub else "", carta.get("rarity") or "") if x)


def crear_og(carta, fila, destino, cfg, ci):
    from PIL import ImageDraw
    W, H = 1200, 630
    VOID, GOLD, TEXTO, GRIS = ci.VOID, ci.GOLD, ci.TEXTO, ci.GRIS
    color = COLORES.get(re.split(r"[/\s]+", carta.get("color") or "")[0], GOLD)
    lienzo = Image.new("RGB", (W, H), VOID)
    d = ImageDraw.Draw(lienzo)
    for i in range(0, 420, 4):                           # resplandor suave del color de la carta tras la imagen
        a = (i / 420) ** 2 * 0.30
        d.ellipse([930 - 520 + i, H // 2 - 520 + i, 930 + 520 - i, H // 2 + 520 - i],
                  fill=tuple(int(VOID[k] + (color[k] - VOID[k]) * a) for k in range(3)))
    foto = Image.open(carta["img"]).convert("RGBA")
    foto.thumbnail((400, 550), Image.LANCZOS)
    mascara = Image.new("L", foto.size, 0)
    ImageDraw.Draw(mascara).rounded_rectangle([0, 0, foto.width - 1, foto.height - 1], radius=18, fill=255)
    x0, y0 = 930 - foto.width // 2, H // 2 - foto.height // 2
    d.rounded_rectangle([x0 - 6, y0 - 6, x0 + foto.width + 5, y0 + foto.height + 5], radius=23, outline=GOLD, width=2)
    lienzo.paste(foto, (x0, y0), Image.composite(foto.getchannel("A"), mascara, mascara))
    ancho = x0 - 70 - 50
    d.rectangle([0, 0, 10, H], fill=GOLD)
    f_marca = ci.fuente("space-mono", 700, 26)
    d.text((70, 62), (cfg["name"] + " · TCG").upper(), font=f_marca, fill=GOLD)
    nombre, sub = nombre_de(carta, fila)
    for px in (78, 66, 56, 48):
        f_tit = ci.fuente("bricolage-grotesque", 700, px)
        lineas = ci.partir(d, nombre, f_tit, ancho, 3)
        if len(ci.partir(d, nombre, f_tit, ancho, 99)) <= 3:
            break
    y = 160
    for linea in lineas:
        d.text((70, y), linea, font=f_tit, fill=TEXTO)
        y += int(px * 1.12)
    y += 20
    d.rectangle([70, y, 150, y + 5], fill=color)
    y += 30
    f_sub = ci.fuente("instrument-sans", 500, 30)
    for texto, tinta in ((sub, TEXTO), (linea_de(carta, fila, sub), GRIS)):
        for linea in ci.partir(d, texto, f_sub, ancho, 2) if texto else []:
            d.text((70, y), linea, font=f_sub, fill=tinta)
            y += 40
    if re.match(r"dese", fila.get("estado") or "", re.I):
        d.text((70, H - 104), "EN MI LISTA DE DESEOS", font=f_marca, fill=ci.GOLD_HI)
    d.text((70, H - 62), re.sub(r"^https?://|/$", "", cfg["url"]), font=ci.fuente("space-mono", 400, 22), fill=GRIS)
    os.makedirs(os.path.dirname(destino), exist_ok=True)
    lienzo.save(destino, "JPEG", quality=82, optimize=True, progressive=True)


def pagina(carta, fila, og, cfg, slug):
    import html
    e = html.escape
    nombre, sub = nombre_de(carta, fila)
    destino, propia = f'{cfg["url"]}#c/{slug}', f'{cfg["url"]}{PAG_DIR}/{slug}/'
    titulo = nombre + (f" ({sub})" if sub else "")
    desc = linea_de(carta, fila, sub) + f'. Carta de One Piece TCG en {cfg["name"]}.'
    return f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{e(titulo)} — {e(cfg["name"])}</title>
<meta name="description" content="{e(desc)}">
<link rel="canonical" href="{e(propia)}">
<meta property="og:type" content="article">
<meta property="og:site_name" content="{e(cfg["name"])}">
<meta property="og:title" content="{e(titulo)}">
<meta property="og:description" content="{e(desc)}">
<meta property="og:url" content="{e(propia)}">
<meta property="og:image" content="{e(cfg["url"] + og)}">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta name="twitter:card" content="summary_large_image">
<meta name="twitter:title" content="{e(titulo)}">
<meta name="twitter:description" content="{e(desc)}">
<meta name="twitter:image" content="{e(cfg["url"] + og)}">
<meta http-equiv="refresh" content="0;url={e(destino)}">
<script>location.replace({json.dumps(destino)})</script>
<style>body{{background:#0B0B0D;color:#F0D48A;font:16px system-ui,sans-serif;display:grid;place-items:center;min-height:100vh;margin:0}}a{{color:#D4AF37}}</style>
</head><body><p><a href="{e(destino)}">{e(titulo)}</a></p></body></html>
"""


def fichas(cartas, filas, viejas):
    """Una página con vista previa por carta. La imagen solo se rehace si cambian el nombre, la versión o la foto."""
    import hashlib, shutil
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import copia_imagenes as ci
    cfg = ci.leer_config()
    if not cfg["url"]:
        return
    slugs, nuevas = set(), 0
    for f in filas:
        clave = f["variante"] or f["codigo"]
        carta, slug = cartas.get(clave), slug_de(clave)
        if not carta or slug in slugs:
            continue
        slugs.add(slug)
        og = "og-image.jpg"
        if carta.get("img") and os.path.exists(carta["img"]):
            ruta = f"{OG_DIR}/{slug}.jpg"
            firma = hashlib.md5(json.dumps([nombre_de(carta, f), linea_de(carta, f, ""), carta.get("color"), carta["img"], carta.get("img_of"),
                                            os.path.getsize(carta["img"]), bool(re.match(r"dese", f.get("estado") or "", re.I))],
                                           ensure_ascii=False).encode()).hexdigest()[:10]
            try:
                if not os.path.exists(ruta) or (viejas.get(clave) or {}).get("ogs") != firma:
                    crear_og(carta, f, ruta, cfg, ci)
                    nuevas += 1
                carta["ogs"] = firma
                og = f"{ruta}?{firma}"
            except Exception as e:  # noqa: BLE001
                print("  ✗ vista previa", clave, type(e).__name__, e)
        os.makedirs(f"{PAG_DIR}/{slug}", exist_ok=True)
        ci.escribir_si_cambia(f"{PAG_DIR}/{slug}/index.html", pagina(carta, f, og, cfg, slug))
    for carpeta, vale, borra in ((PAG_DIR, lambda n: n in slugs, shutil.rmtree), (OG_DIR, lambda n: n[:-4] in slugs, os.remove)):
        for n in (os.listdir(carpeta) if os.path.isdir(carpeta) else []):
            if not vale(n):
                borra(os.path.join(carpeta, n))
    print(f"TCG: {len(slugs)} fichas para compartir · {nuevas} vistas previas nuevas")


# ---------------------------------------------------------------- Cardmarket
def lista_de(j, *claves):
    """La lista de elementos de un archivo de Cardmarket, se llame como se llame la clave."""
    if isinstance(j, list):
        return j
    if isinstance(j, dict):
        for k in claves:
            if isinstance(j.get(k), list):
                return j[k]
        for v in j.values():
            if isinstance(v, list) and v and isinstance(v[0], dict):
                return v
    return []


def cardmarket(juego_previo):
    """Devuelve (productos, precios por idProduct). Detecta qué juego es One Piece buscando a sus personajes."""
    orden = ([juego_previo] if juego_previo else []) + [g for g in CM_JUEGOS if g != juego_previo]
    probados = {}
    for g in orden:
        try:
            r = requests.get(CM_PRODUCTOS.format(g), headers=HEADERS, timeout=90)
            probados[str(g)] = r.status_code
            if r.status_code != 200:
                continue
            j = r.json()
            productos = lista_de(j, "products", "productList", "data")
            nombres = " | ".join(norm(p.get("name") or p.get("enName") or "") for p in productos[:40000] if isinstance(p, dict))
            if not all(x in nombres for x in ("luffy", "zoro", "nami")):
                continue
            DEBUG.update({"game": g, "productos": len(productos), "productos_claves": sorted(productos[0].keys()) if productos else [],
                          "productos_ejemplo": productos[:2], "productos_version": j.get("createdAt") if isinstance(j, dict) else None})
            precios = {}
            try:
                r2 = requests.get(CM_PRECIOS.format(g), headers=HEADERS, timeout=90)
                DEBUG["precios_http"] = r2.status_code
                j2 = r2.json()
                guia = lista_de(j2, "priceGuides", "priceGuide", "data")
                DEBUG.update({"precios": len(guia), "precios_claves": sorted(guia[0].keys()) if guia else [], "precios_ejemplo": guia[:2],
                              "precios_version": j2.get("createdAt") if isinstance(j2, dict) else None})
                for p in guia:
                    if isinstance(p, dict) and p.get("idProduct") is not None:
                        precios[str(p["idProduct"])] = p
            except Exception as e:  # noqa: BLE001
                DEBUG["precios_error"] = f"{type(e).__name__}: {e}"[:200]
            DEBUG["juegos_probados"] = probados
            return productos, precios
        except Exception as e:  # noqa: BLE001
            probados[str(g)] = type(e).__name__
    DEBUG["juegos_probados"] = probados
    DEBUG["cardmarket"] = "no encuentro el catálogo de One Piece"
    return [], {}


def eur_de(p):
    """Precios en € de una entrada de la guía (normal o, si no hay, foil)."""
    if not p:
        return None

    def campo(*ks):
        for k in ks:
            v = num(p.get(k))
            if v:
                return v
        return None

    e = {"trend": campo("trend", "trend-foil", "trend-holo"), "avg30": campo("avg30", "avg30-foil", "avg30-holo"),
         "avg": campo("avg", "avg-foil", "avg-holo", "avg7", "avg1"), "low": campo("low", "low-foil", "low-holo")}
    e = {k: v for k, v in e.items() if v}
    return e or None


def limpio(nombre):
    """Nombre sin paréntesis, códigos ni signos, para comparar."""
    s = re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", norm(nombre))
    s = re.sub(r"\b[a-z]{1,4}\d{0,2}-\d{1,3}\b", " ", s)
    return re.sub(r"[^a-z0-9]+", "", s)


def indices(productos):
    por_id, por_codigo, por_nombre = {}, {}, {}
    for p in productos:
        if not isinstance(p, dict) or p.get("idProduct") is None:
            continue
        nombre = p.get("name") or p.get("enName") or ""
        por_id[str(p["idProduct"])] = p
        for c in re.findall(r"\b[A-Z]{1,4}\d{0,2}-\d{1,3}\b", nombre.upper()):
            por_codigo.setdefault(c, []).append(p)
        por_nombre.setdefault(limpio(nombre), []).append(p)
    return por_id, por_codigo, por_nombre


def casar(fila, carta, idx, precios):
    """Devuelve (cm, eur, cand) para una carta."""
    por_id, por_codigo, por_nombre = idx
    nombre = lambda p: p.get("name") or p.get("enName") or ""   # noqa: E731

    def cand_de(p):
        e = eur_de(precios.get(str(p["idProduct"]))) or {}
        return {"id": p["idProduct"], "name": nombre(p), "exp": p.get("idExpansion"), "trend": e.get("trend")}

    if fila["idcm"]:
        ident = re.sub(r"\D", "", fila["idcm"].split(".")[0])
        p = por_id.get(ident)
        return ({"id": int(ident) if ident else fila["idcm"], "name": nombre(p) if p else "", "auto": False},
                eur_de(precios.get(ident)), [])
    posibles = por_codigo.get(fila["codigo"]) or por_nombre.get(limpio(carta.get("name") or "")) or []
    if len(posibles) == 1:
        p = posibles[0]
        return {"id": p["idProduct"], "name": nombre(p), "auto": True}, eur_de(precios.get(str(p["idProduct"]))), []
    ref = (carta.get("usd") or 0) * 0.92          # la que más se parece en precio a TCGplayer va la primera

    def lejos(c):
        if not c["trend"]:
            return (2, 0)
        return (0, abs(math.log(c["trend"] / ref))) if ref else (1, c["trend"])

    cand = sorted((cand_de(p) for p in posibles), key=lejos)[:25]
    if cand and ref and cand[0]["trend"] and 0.4 <= cand[0]["trend"] / ref <= 2.5:
        # varias versiones con el mismo código: se propone la de precio más parecido (el dueño puede cambiarla en la ficha)
        c0 = cand[0]
        return {"id": c0["id"], "name": c0["name"], "auto": True, "aprox": True}, eur_de(precios.get(str(c0["id"]))), cand
    clave = fila["variante"] or fila["codigo"]
    if cand and not ref and not re.search(r"_[prm]\d+|~\d+$", clave) and cand[0]["trend"]:
        # sin precio de referencia (cartas del catálogo oficial, p. ej. las de un mazo): la versión normal es la más barata.
        # Va marcada como aproximada y el dueño puede cambiarla en la ficha. Las paralelas y promos se eligen a mano.
        c0 = cand[0]
        return {"id": c0["id"], "name": c0["name"], "auto": True, "aprox": True}, eur_de(precios.get(str(c0["id"]))), cand
    return None, None, cand


# ---------------------------------------------------------------- principal
def main():
    filas = leer_filas()
    if filas is None:
        print("TCG: aún no hay enlace publicado (const TCG.url vacío en index.html). No hago nada.")
        return 0
    try:
        viejo = json.load(open(SALIDA, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        viejo = {}
    viejas = viejo.get("cards") or {}
    hist = viejo.get("hist") or {}
    hoy = datetime.date.today().isoformat()
    print(f"TCG: {len(filas)} filas en la hoja")

    try:
        catalogo = json.load(open("tcg-cat.json", encoding="utf-8")).get("cards") or {}
    except Exception:  # noqa: BLE001
        catalogo = {}
    productos, precios = cardmarket((viejo.get("debug") or {}).get("game")) if filas else ([], {})
    idx = indices(productos)

    cartas, versiones, sin_datos = {}, {}, []
    for f in filas:
        clave = f["variante"] or f["codigo"]
        if clave in cartas:
            continue
        es_oficial, es_propia = clave.endswith("~o"), bool(re.search(r"_m\d+$", clave))
        carta, completo = (de_catalogo(clave, catalogo) if es_oficial else None), True
        if carta is None:
            if f["codigo"] not in versiones:
                versiones[f["codigo"]] = optcg(f["codigo"])
            lista, completo = versiones[f["codigo"]]
            carta = next((v for v in lista if v["variante"] == clave), None)
            if carta is None and lista and es_propia:      # versión que no está en ninguna base de datos (lata, premio…)
                carta = dict(lista[0], variante=clave, usd=None, own=True, name=re.sub(r"\s*\([^)]*\)\s*$", "", lista[0].get("name") or ""))
        if carta is None:                             # optcgapi no ha respondido
            sin_datos.append(clave)
            if clave in viejas and not viejas[clave].get("parcial"):
                carta = {k: v for k, v in viejas[clave].items() if k not in ("eur", "cm", "cand")}   # datos de ayer, precios de hoy
            else:                                     # solo Cardmarket: la web completa nombre e imagen por su cuenta
                prods = idx[1].get(f["codigo"]) or []
                nombre = re.sub(r"\s*\([^)]*\)", "", (prods[0].get("name") or "") if prods else "").strip()
                propia_v = es_propia
                carta = {"variante": clave, "code": f["codigo"], "name": nombre or f["codigo"], "parcial": True,
                         "img_src": "" if propia_v else OFICIAL.format(clave.split("~")[0])}
                if propia_v:
                    carta["own"] = True
        carta = dict(carta)
        propia = f["img"] if f["img"].lower().startswith("https://") else ""
        if propia:
            carta["img_src"] = propia
        elif carta.get("own"):
            carta["img_src"] = ""                      # sin imagen propia no se enseña la de otra versión
        vieja = viejas.get(clave) or {}
        oficial = None if (propia or carta.get("own")) else id_oficial(clave, carta, catalogo)
        ruta = None
        if oficial:                                    # imagen de la lista oficial (también para las promos)
            ruta = copiar_imagen(clave, OFICIAL.format(oficial), rehacer=vieja.get("img_of") != oficial)
            if ruta:
                carta["img_of"] = oficial
        if not ruta:
            src = carta.get("img_src") or ""
            if not src.startswith("https://en.onepiece-cardgame.com"):
                ruta = copiar_imagen(clave, src, rehacer=bool(vieja.get("img_of")) or vieja.get("img_src") != src)
        carta.pop("src", None)
        if ruta:
            carta["img"] = ruta
        if (carta.get("img_src") or "").startswith("https://en.onepiece-cardgame.com"):
            carta["img_src"] = ""                      # la imagen oficial no se puede enlazar: solo vale la copia
        mini = carta.pop("mini", "")
        if not carta.get("img") and mini:
            carta["img"] = mini
        cm, eur, cand = casar(f, carta, idx, precios)
        if cm:
            carta["cm"] = cm
        if eur:
            carta["eur"] = eur
        elif not productos and (viejas.get(clave) or {}).get("eur"):   # Cardmarket no ha respondido hoy
            carta["eur"] = viejas[clave]["eur"]
        if cand:
            carta["cand"] = cand
        cartas[clave] = carta
        punto = [hoy, (carta.get("eur") or {}).get("trend"), carta.get("usd")]
        if punto[1] or punto[2]:
            h = [x for x in hist.get(clave, []) if x and x[0] != hoy]
            hist[clave] = (h + [punto])[-HIST_MAX:]

    # Productos completos (mazos, cajas): todas sus cartas salen en la misma expansión de Cardmarket. Se deduce cuál es
    # (la que aparece entre las candidatas de casi todas) y se toma esa versión, también para reimpresiones y paralelas.
    manual = {(f["variante"] or f["codigo"]) for f in filas if f["idcm"]}
    grupos = {}
    for clave, carta in cartas.items():
        if clave.endswith("~o") and carta.get("set_name") and carta.get("cand") and clave not in manual:
            grupos.setdefault(carta["set_name"], []).append(clave)
    for claves in grupos.values():
        if len(claves) < 5:
            continue
        cuenta, con_precio = {}, {}
        for clave in claves:
            for e in {c.get("exp") for c in cartas[clave]["cand"] if c.get("exp")}:
                cuenta[e] = cuenta.get(e, 0) + 1
            for e in {c.get("exp") for c in cartas[clave]["cand"] if c.get("exp") and c.get("trend")}:
                con_precio[e] = con_precio.get(e, 0) + 1
        # a igualdad de apariciones, la expansión que sí tiene precios (suele haber dos por mazo)
        exp, veces = max(cuenta.items(), key=lambda kv: (kv[1], con_precio.get(kv[0], 0))) if cuenta else (None, 0)
        if not exp or veces < 0.6 * len(claves):
            continue
        for clave in claves:
            suyas = sorted((c for c in cartas[clave]["cand"] if c.get("exp") == exp and c.get("trend")), key=lambda c: c["trend"])
            eur = eur_de(precios.get(str(suyas[0]["id"]))) if suyas else None
            if not eur:
                continue
            cartas[clave]["cm"] = {"id": suyas[0]["id"], "name": suyas[0]["name"], "auto": True, "aprox": len(suyas) > 1}
            cartas[clave]["eur"] = eur
            if eur.get("trend"):
                h = [x for x in hist.get(clave, []) if x and x[0] != hoy]
                hist[clave] = (h + [[hoy, eur["trend"], cartas[clave].get("usd")]])[-HIST_MAX:]

    # Lo que quede sin precio en un producto: Cardmarket da de alta las cartas de un mismo producto seguidas, con
    # identificadores casi consecutivos. Se toma la candidata pegada a las ya casadas del producto o, si no hay ninguna
    # (cajas de dos o tres cartas), el juego de candidatas más apretado. Va marcada como aproximada.
    def poner(clave, c):
        eur = eur_de(precios.get(str(c["id"])))
        if not eur:
            return
        cartas[clave]["cm"] = {"id": c["id"], "name": c["name"], "auto": True, "aprox": True}
        cartas[clave]["eur"] = eur
        if eur.get("trend"):
            h = [x for x in hist.get(clave, []) if x and x[0] != hoy]
            hist[clave] = (h + [[hoy, eur["trend"], cartas[clave].get("usd")]])[-HIST_MAX:]
    todos = {}
    for clave, carta in cartas.items():
        if clave.endswith("~o") and carta.get("set_name"):
            todos.setdefault(carta["set_name"], []).append(clave)
    for claves in todos.values():
        faltan = [k for k in claves if not cartas[k].get("eur") and k not in manual
                  and any(c.get("trend") for c in cartas[k].get("cand") or [])]
        if not faltan:
            continue
        cands = {k: [c for c in cartas[k]["cand"] if c.get("trend")] for k in faltan}
        anclas = [cartas[k]["cm"]["id"] for k in claves if cartas[k].get("eur") and (cartas[k].get("cm") or {}).get("id")]
        if anclas:
            lo, hi = min(anclas), max(anclas)
            for k in faltan:
                c = min(cands[k], key=lambda c: max(lo - c["id"], c["id"] - hi, 0))
                if max(lo - c["id"], c["id"] - hi, 0) <= 40 and c["id"] not in anclas:
                    poner(k, c)
        elif len(faltan) >= 2 and len(faltan) == len(claves):
            mejor = None
            for piv in cands[faltan[0]]:
                juego = {k: min(cands[k], key=lambda c: abs(c["id"] - piv["id"])) for k in faltan}
                ids = [c["id"] for c in juego.values()]
                ancho = max(ids) - min(ids)
                # a igual de apretados, el juego más reciente: el producto sale después que la colección original
                if len(set(ids)) == len(ids) and (mejor is None or (ancho, -min(ids)) < (mejor[0], -mejor[2])):
                    mejor = (ancho, juego, min(ids))
            if mejor and mejor[0] <= 4 * len(faltan):
                for k, c in mejor[1].items():
                    poner(k, c)

    # Cartas apuntadas en japonés: además de la imagen normal se guarda la de la edición japonesa (tcg/<clave>_jp.webp).
    # Solo si la lista japonesa tiene esa misma versión; si no, la web sigue enseñando la inglesa.
    for clave in {(f["variante"] or f["codigo"]) for f in filas if norm(f["idioma"]).startswith("jap")}:
        carta = cartas.get(clave)
        if not carta or carta.get("own") or any(f["img"].lower().startswith("https://") for f in filas
                                                if (f["variante"] or f["codigo"]) == clave):   # foto propia: manda esa
            continue
        ident = carta.get("img_of") or (clave[:-2] if clave.endswith("~o") else clave.split("~")[0])
        if not re.fullmatch(r"[A-Z0-9]+-\d+(_[pr]\d+)?", ident):
            continue
        ruta = copiar_imagen(clave + "_jp", OFICIAL_JP.format(ident))
        if ruta:
            carta["img_jp"] = ruta

    hist = {k: v for k, v in hist.items() if k in cartas}
    usadas = {os.path.basename(c[k]) for c in cartas.values() for k in ("img", "img_jp") if c.get(k)}
    if os.path.isdir(IMG_DIR):
        for fichero in os.listdir(IMG_DIR):
            if fichero not in usadas and os.path.isfile(os.path.join(IMG_DIR, fichero)):
                os.remove(os.path.join(IMG_DIR, fichero))

    try:
        fichas(cartas, filas, viejas)
    except Exception as e:  # noqa: BLE001
        print("TCG: las fichas para compartir han fallado:", type(e).__name__, e)

    DEBUG.update({"filas": len(filas), "cartas": len(cartas), "sin_datos": sin_datos,
                  "con_eur": sum(1 for c in cartas.values() if c.get("eur")),
                  "con_candidatos": sum(1 for c in cartas.values() if c.get("cand")),
                  "sin_cardmarket": [k for k, c in cartas.items() if not c.get("cm") and not c.get("cand")]})
    with open(SALIDA, "w", encoding="utf-8") as fh:
        json.dump({"made": hoy, "cards": cartas, "hist": hist, "rows": filas, "debug": DEBUG}, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"TCG: {len(cartas)} cartas · con precio €: {DEBUG['con_eur']} · por elegir en Cardmarket: {DEBUG['con_candidatos']} · sin datos: {len(sin_datos)}")
    print("TCG debug:", json.dumps({k: v for k, v in DEBUG.items() if "ejemplo" not in k}, ensure_ascii=False)[:1500])
    return 0


if __name__ == "__main__":
    sys.exit(main())
