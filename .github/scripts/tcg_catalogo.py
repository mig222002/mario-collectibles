"""Catálogo completo de One Piece Card Game a partir de la lista oficial de cartas.

optcgapi.com (la fuente principal de la web) no tiene todas las cartas: le faltan muchas promos, cartas de
productos especiales y algunas versiones alternativas. La lista oficial sí las tiene todas, pero no se puede
consultar desde el navegador ni enlazar sus imágenes, así que esta tarea la recorre una vez cada noche y guarda:

  tcg-cat.json          {made, cards: {<id oficial>: [nombre, rareza, tipo, color, coste, poder, atributo, texto, origen, mini]}}
  tcg/cat/<id>.webp     miniatura de las cartas que optcgapi NO tiene (para elegirlas al añadir una carta)

La web lo usa al buscar un código (añade las versiones que falten) y tcg_precios.py para completar datos e imagen.
Si la lista oficial no responde, se conserva el catálogo anterior.
"""
import html, io, json, os, re, sys, datetime, time
from concurrent.futures import ThreadPoolExecutor
import requests
from PIL import Image

LISTA = "https://en.onepiece-cardgame.com/cardlist/"
IMAGEN = "https://en.onepiece-cardgame.com/images/cardlist/card/{}.png"
OPT_TODO = ("https://optcgapi.com/api/allSetCards/", "https://optcgapi.com/api/allSTCards/", "https://optcgapi.com/api/allPromos/")
SALIDA = "tcg-cat.json"
MINI_DIR = "tcg/cat"
MINI_ANCHO = 260
HEADERS = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
           "Accept-Language": "en-US,en;q=0.9"}


def limpio(x):
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x or ""))).strip()


def campo(bloque, clase):
    m = re.search(r'<div class="%s">\s*<h3>.*?</h3>(.*?)</div>' % clase, bloque, re.S)
    v = limpio(m.group(1)) if m else ""
    return "" if v in ("-", "—") else v


def series(sesion):
    r = sesion.get(LISTA, headers=HEADERS, timeout=60)
    r.raise_for_status()
    return re.findall(r'<option value="(\d{5,})"', r.text)


def leer_serie(sesion, serie):
    for intento in range(3):
        try:
            r = sesion.post(LISTA, data={"series": serie}, headers=HEADERS, timeout=90)
            if r.status_code == 200:
                break
        except requests.RequestException:
            pass
        time.sleep(2 + intento * 3)
    else:
        raise RuntimeError(f"serie {serie} sin respuesta")
    cartas = {}
    for ident, b in re.findall(r'<dl class="modalCol" id="([^"]+)">(.*?)</dl>', r.text, re.S):
        info = re.search(r'<div class="infoCol">(.*?)</div>', b, re.S)
        partes = [limpio(x) for x in (info.group(1).split("|") if info else [])] + ["", "", ""]
        nombre = re.search(r'<div class="cardName">(.*?)</div>', b, re.S)
        atr = re.search(r'<div class="attribute">.*?<i>(.*?)</i>', b, re.S)
        origen = re.search(r'<div class="getInfo">\s*<h3>.*?</h3>(.*?)<', b, re.S)
        cartas[ident] = [limpio(nombre.group(1)) if nombre else "", partes[1], partes[2].title(), campo(b, "color"),
                         campo(b, "cost"), campo(b, "power"), limpio(atr.group(1)) if atr else "", campo(b, "text"),
                         limpio(origen.group(1)) if origen else "", 0]
    return cartas


def alnum(x):
    return re.sub(r"[^a-z0-9]+", "", (x or "").lower())


def en_optcg():
    """Lo que ya tiene optcgapi: (identificadores de sets y mazos, {código: etiquetas de sus promos}). None si no responde."""
    ids, promos, ok = set(), {}, 0
    for i, url in enumerate(OPT_TODO):
        try:
            r = requests.get(url, headers=HEADERS, timeout=60)
            if r.status_code != 200:
                continue
            for c in r.json():
                if not isinstance(c, dict) or not c.get("card_image_id"):
                    continue
                if i < 2:
                    ids.add(c["card_image_id"])
                else:                                # promos: sus identificadores no coinciden con los oficiales; se comparan por etiqueta
                    m = re.search(r"\(([^)]*)\)\s*$", c.get("card_name") or "")
                    promos.setdefault(c.get("card_set_id"), set()).add(alnum(m.group(1)) if m else "")
            ok += 1
        except Exception:  # noqa: BLE001
            continue
    return (ids, promos) if ok == len(OPT_TODO) and len(ids) > 1000 else None


def cubierta(ident, carta, opt):
    """¿Esta versión oficial ya sale en la web a través de optcgapi?"""
    ids, promos = opt
    codigo = ident.split("_")[0]
    etiquetas = promos.get(codigo)
    origen = alnum(carta[8])
    if etiquetas and any(e and (e == origen or e in origen or origen in e) for e in etiquetas):
        return True
    if ident in ids:
        return True
    return False


def miniatura(ident):
    ruta = f"{MINI_DIR}/{re.sub(r'[^A-Za-z0-9_-]', '_', ident)}.webp"
    if os.path.exists(ruta):
        return True
    try:
        r = requests.get(IMAGEN.format(ident), headers=HEADERS, timeout=40)
        if r.status_code != 200 or len(r.content) < 500:
            return False
        im = Image.open(io.BytesIO(r.content))
        im.load()
        im = im.convert("RGB")
        im.thumbnail((MINI_ANCHO, MINI_ANCHO * 2), Image.LANCZOS)
        im.save(ruta, "WEBP", quality=74, method=6)
        return True
    except Exception:  # noqa: BLE001
        return False


def main():
    try:
        viejo = json.load(open(SALIDA, encoding="utf-8"))
    except Exception:  # noqa: BLE001
        viejo = {}
    sesion = requests.Session()
    try:
        lista = series(sesion)
        if len(lista) < 20:
            raise RuntimeError("no veo las colecciones")
        cartas = {}
        for s in lista:
            for k, v in leer_serie(sesion, s).items():
                cartas.setdefault(k, v)
            time.sleep(0.4)
    except Exception as e:  # noqa: BLE001
        print(f"Catálogo: la lista oficial no responde ({type(e).__name__}: {e}). Se conserva el anterior.")
        return 0
    if len(cartas) < max(1000, int(len(viejo.get("cards") or {}) * 0.8)):
        print(f"Catálogo: solo {len(cartas)} cartas, parece incompleto. Se conserva el anterior.")
        return 0

    opt = en_optcg()
    fiable = opt is not None
    if fiable:
        faltan = [k for k, v in cartas.items() if not cubierta(k, v, opt)]
    else:                                       # optcgapi no responde hoy: se mantiene lo que ya se sabía que faltaba
        faltan = [k for k in (viejo.get("faltan") or []) if k in cartas]
    if len(faltan) > 2500:
        print(f"Catálogo: {len(faltan)} cartas sin cubrir, demasiadas: algo va mal. Se conserva el anterior.")
        return 0
    os.makedirs(MINI_DIR, exist_ok=True)
    with ThreadPoolExecutor(max_workers=6) as ex:
        hechas = list(ex.map(miniatura, faltan))
    for k, ok in zip(faltan, hechas):
        if ok:
            cartas[k][9] = 1
    usadas = {f"{re.sub(r'[^A-Za-z0-9_-]', '_', k)}.webp" for k, ok in zip(faltan, hechas) if ok}
    if fiable:
        for f in os.listdir(MINI_DIR):
            if f not in usadas:
                os.remove(os.path.join(MINI_DIR, f))
    with open(SALIDA, "w", encoding="utf-8") as fh:
        json.dump({"made": datetime.date.today().isoformat(), "cards": cartas, "faltan": sorted(faltan)}, fh, ensure_ascii=False, separators=(",", ":"))
    print(f"Catálogo: {len(cartas)} cartas · {len(faltan)} no están en optcgapi · miniaturas: {sum(hechas)} · optcgapi {'ok' if fiable else 'sin respuesta (lista anterior)'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
