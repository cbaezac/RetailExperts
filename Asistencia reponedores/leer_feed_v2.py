import os
import re
import unicodedata
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

LOGIN_URL = "https://kunafoods.bambub2b.com"
MURO_URL = "https://kunafoods.bambub2b.com/reporte/1113"

FECHA_OBJETIVO = "2026-03-13"
MAX_PAGINAS = 15
MODO_FILTRO = "uno_a_uno"  # "uno_a_uno" o "multiple"

CODIGOS_LOCALES = [
    "91",
    "655",
    "J534",
    "J796",
    "J817",
    "N797",
    "TT501",
    "TT513",
    "98",
    "631",
    "J676",
    "J809",
    "89",
    "J633",
    "J671",
    "TT307",
    "J411",
    "53",
    "937",
    "92",
    "605",
    "684",
    "686",
    "991",
    "J521",
    "J656",
    "N648",
    "TT512",
    "36",
    "426",
    "J695",
    "N761",
    "J748",
    "514",
    "35",
    "38",
    "39",
    "645",
    "695",
    "J504",
    "J825",
    "83",
    "611",
    "55",
    "44",
    "TT134",
    "73",
    "J659",
    "682",
    "85",
    "75",
    "J503",
    "J770",
    "37",
    "32",
    "J513",
    "TT104",
    "139",
    "J988",
    "J992",
    "TT131",
    "41",
    "674",
    "N692",
    "49",
    "182",
    "TT301",
    "607",
    "736",
    "620",
    "J843",
    "TT206",
    "J501",
    "J512",
    "J511",
    "TT123",
    "TT153",
    "J414",
    "J514",
    "J762",
    "J958",
    "TT120",
    "J502",
    "J624",
    "J989",
    "J410",
    "J510",
    "TT121",
    "J403",
    "J775",
    "J519",
    "43",
    "79",
    "143",
    "J591",
    "J957",
    "TT304",
    "TT311",
    "747",
    "J739",
    "518",
    "J520",
    "58",
    "632",
    "J508",
    "J875",
    "TT213",
    "TT219",
    "459",
    "988",
    "J614",
    "78",
    "679",
    "J660",
    "635",
    "J619",
    "608",
    "612",
    "J532",
    "J649",
    "149",
    "993",
    "606",
    "279",
    "653",
    "J592",
    "TT112",
    "54",
    "62",
    "76",
    "276",
    "15",
    "74",
    "978",
    "127",
    "16",
    "97",
    "J780",
    "45",
    "46",
    "61",
    "616",
    "739",
    "3",
    "71",
    "180",
    "525",
    "TT203",
    "2",
    "51",
    "J872",
    "681",
    "963",
    "610",
    "613",
    "643",
    "J613",
    "TT103",
    "99",
    "670",
    "J507",
    "J919",
    "J646",
    "J781",
    "748",
    "TT302",
    "82",
    "798",
    "J754",
    "146",
    "56",
    "627",
    "628",
    "J851",
    "621",
    "TT148",
    "66",
    "96",
    "120",
    "J506",
    "J970",
    "94",
    "J955",
    "457",
    "680",
    "57",
    "J810",
    "650",
    "647",
    "122",
    "696",
    "693",
    "72",
    "48",
    "TT509",
    "N845",
    "N551",
    "N658",
    "TT510",
    "195",
    "929",
    "619",
    "N904",
    "129",
    "N733",
    "658",
    "N906",
    "N734",
    "J760",
    "121",
    "697",
    "95",
    "618",
    "88",
    "983",
    "81",
    "654",
    "626",
    "84",
    "125",
    "952",
    "985",
    "602",
    "456",
    "80",
    "425",
    "33",
    "137",
    "N985",
    "N783",
    "945",
    "TT204",
    "TT305",
    "N674",
    "N654",
    "TT152",
    "TT309",
    "N561",
    "671",
    "N901",
    "TT505",
    "126",
    "86",
    "N908",
    "N651",
    "N744",
    "N758",
    "183",
    "TT207",
    "N801",
    "N612",
    "TT222",
    "625",
    "N918",
    "TT133",
    "N987",
    "O415",
    "O437",
    "O438",
    "O439",
    "O440",
    "TT132",
    "248",
    "244",
    "42",
    "77",
    "87",
    "N587",
    "687",
    "N859",
    "U469",
    "177",
    "253",
    "TT215",
    "N771",
    "TT511",
    "N818",
    "93",
    "J844",
    "910",
    "N635",
]

PATRON_CODIGO_LOCAL = r"\b([A-Z]{1,3}\d{0,4}|\d{1,4})\b"

def cargar_env(path: Path) -> None:
    if not path.exists():
        return

    for linea in path.read_text(encoding="utf-8").splitlines():
        linea = linea.strip()
        if not linea or linea.startswith("#"):
            continue
        if "=" not in linea:
            continue
        clave, valor = linea.split("=", 1)
        clave = clave.strip()
        valor = valor.strip().strip('"').strip("'")
        os.environ.setdefault(clave, valor)

def get_env(*keys: str, required: bool = False, default: str | None = None) -> str | None:
    for key in keys:
        valor = os.getenv(key)
        if valor:
            return valor
    if required:
        raise RuntimeError(
            "Faltan credenciales en .env. Define una de estas variables: "
            + ", ".join(keys)
        )
    return default

cargar_env(Path(__file__).with_name(".env"))

USUARIO = get_env("USUARIO_KUNA", "KUNA_USUARIO", "USUARIO", required=True)
CLAVE = get_env("CLAVE_KUNA", "KUNA_CLAVE", "CLAVE", required=True)

BTN_FILTROS = get_env("BTN_FILTROS", default="button:has-text('Filtros Avanzados')")
BTN_APLICAR = get_env("BTN_APLICAR", default="#aplicarfiltros")
BTN_ACTUALIZAR = get_env("BTN_ACTUALIZAR", default="button:has-text('Actualizar')")
INPUT_BUSQUEDA_LOCAL = get_env(
    "INPUT_BUSQUEDA_LOCAL",
    default="input.select2-search__field[aria-controls='select2-f_local_galeria-results']",
)
LISTA_RESULTADOS_LOCAL = get_env("LISTA_RESULTADOS_LOCAL", default="ul#select2-f_local_galeria-results")
OPCIONES_LOCAL = get_env(
    "OPCIONES_LOCAL",
    default="ul#select2-f_local_galeria-results li.select2-results__option",
)
TRIGGER_LOCAL = get_env(
    "TRIGGER_LOCAL",
    default="span.select2-selection[aria-controls='select2-f_local_galeria-results']",
)
CONTAINER_LOCAL = get_env("CONTAINER_LOCAL", default="span#select2-f_local_galeria-container")
SELECT_LOCAL_ID = get_env("SELECT_LOCAL_ID", default="f_local_galeria")

def limpiar(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()

def normalizar(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    s = s.upper()
    s = re.sub(r"[^A-Z0-9]+", " ", s)
    return limpiar(s)

def extraer_codigo(texto: str) -> str | None:
    m = re.search(PATRON_CODIGO_LOCAL, texto.upper())
    if m:
        return m.group(1)
    return None

def extraer_codigos(texto: str) -> set[str]:
    return {c.upper() for c in re.findall(PATRON_CODIGO_LOCAL, texto.upper())}

def parse_codigo_objetivo(codigo: str) -> dict:
    raw = codigo.strip()
    codigo_up = raw.upper()
    must_include = None
    must_exclude = None

    if "|" in codigo_up:
        base, tag = [p.strip() for p in codigo_up.split("|", 1)]
        codigo_up = base
        if tag.startswith("!"):
            must_exclude = tag[1:]
        else:
            must_include = tag

    if codigo_up.startswith("TT"):
        codigo_up = codigo_up[2:]
        must_include = must_include or "TOTT"
    elif codigo_up.startswith("LI") or codigo_up.startswith("L"):
        codigo_up = codigo_up.lstrip("L")
        must_exclude = must_exclude or "TOTT"

    return {
        "raw": raw,
        "codigo": codigo_up,
        "must_include": must_include,
        "must_exclude": must_exclude,
    }

def seleccionar_locales_por_codigo(page, codigos_locales: list[str]) -> list[tuple[str, str]]:
    objetivos = [parse_codigo_objetivo(c) for c in codigos_locales]
    codigos = [o["codigo"] for o in objetivos]
    reglas = [
        {
            "codigo": o["codigo"],
            "must_include": o["must_include"],
            "must_exclude": o["must_exclude"],
        }
        for o in objetivos
    ]
    try:
        seleccionados = page.evaluate(
            """(selectId, codigos, reglas) => {
                const select = document.getElementById(selectId);
                if (!select) return [];

                const patron = /\\b([A-Z]{1,3}\\d{0,4}|\\d{1,4})\\b/;
                const encontrados = [];

                for (const opt of select.options) {
                    opt.selected = false;
                }

                for (const opt of select.options) {
                    const texto = (opt.textContent || "").trim();
                    const m = texto.toUpperCase().match(patron);
                    if (!m) continue;
                    const codigo = m[1];
                    if (!codigos.includes(codigo)) continue;

                    const regla = reglas.find((r) => r.codigo === codigo);
                    if (regla) {
                        if (regla.must_include && !texto.toUpperCase().includes(regla.must_include)) {
                            continue;
                        }
                        if (regla.must_exclude && texto.toUpperCase().includes(regla.must_exclude)) {
                            continue;
                        }
                    }

                    opt.selected = true;
                    encontrados.push([codigo, texto]);
                }

                if (window.jQuery) {
                    window.jQuery(select).trigger("change");
                } else {
                    select.dispatchEvent(new Event("change", { bubbles: true }));
                }

                return encontrados;
            }""",
            SELECT_LOCAL_ID,
            codigos,
            reglas,
        )
        return [(c, t) for c, t in seleccionados]
    except Exception:
        return []

def seleccionar_local_por_codigo(page, codigo_local: str) -> str | None:
    seleccionados = seleccionar_locales_por_codigo(page, [codigo_local])
    if not seleccionados:
        codigo_up = codigo_local.strip().upper()
        if codigo_up.startswith("TT") and len(codigo_up) > 2:
            seleccionados = seleccionar_locales_por_codigo(page, [codigo_up[2:]])
        if not seleccionados:
            return None
    return seleccionados[0][1]

def limpiar_seleccion_local(page) -> None:
    try:
        page.evaluate(
            """(selectId) => {
                const select = document.getElementById(selectId);
                if (!select) return;
                for (const opt of select.options) {
                    opt.selected = false;
                }
                if (window.jQuery) {
                    window.jQuery(select).trigger("change");
                } else {
                    select.dispatchEvent(new Event("change", { bubbles: true }));
                }
            }""",
            SELECT_LOCAL_ID,
        )
    except Exception:
        pass

def abrir_filtros(page):
    page.click(BTN_FILTROS)
    page.wait_for_timeout(1000)

def abrir_dropdown_local(page):
    # 0) intento forzado por select2 (si hay jQuery/Select2)
    try:
        abierto = page.evaluate(
            """(selectId) => {
                const el = document.getElementById(selectId);
                if (!el) return false;
                if (window.jQuery && window.jQuery(el).select2) {
                    window.jQuery(el).select2('open');
                    return true;
                }
                return false;
            }""",
            SELECT_LOCAL_ID,
        )
        if abierto:
            page.wait_for_timeout(300)
    except Exception:
        pass

    # 1) intento directo por container conocido de Local (más confiable)
    try:
        if page.locator(INPUT_BUSQUEDA_LOCAL).is_visible():
            return
        container = page.locator(CONTAINER_LOCAL).first
        container.wait_for(timeout=2000)
        trigger = container.locator("xpath=ancestor::span[contains(@class,'select2-selection')][1]")
        trigger.scroll_into_view_if_needed()
        trigger.click()
        page.wait_for_timeout(300)
    except Exception:
        pass

    # 2) intento por selector configurable
    if not page.locator(INPUT_BUSQUEDA_LOCAL).is_visible():
        trigger = page.locator(TRIGGER_LOCAL).first
        try:
            trigger.wait_for(timeout=2000)
            trigger.scroll_into_view_if_needed()
            trigger.click()
            page.wait_for_timeout(300)
        except Exception:
            pass

    # 3) si no abrió, buscar el select2 asociado al label "Local"
    if not page.locator(INPUT_BUSQUEDA_LOCAL).is_visible():
        # busca el contenedor del filtro "Local" y su select2
        candidatos = [
            "xpath=//label[normalize-space()='Local']/following-sibling::*//span[contains(@class,'select2-selection')]",
            "xpath=//label[normalize-space()='Local']/ancestor::*[contains(@class,'form-group') or contains(@class,'col')][1]//span[contains(@class,'select2-selection')]",
        ]
        for sel in candidatos:
            op = page.locator(sel).first
            try:
                if op.is_visible(timeout=1000):
                    op.scroll_into_view_if_needed()
                    op.click()
                    page.wait_for_timeout(300)
                    if page.locator(INPUT_BUSQUEDA_LOCAL).is_visible():
                        break
            except Exception:
                continue

    # 4) fallback final: probar combos visibles
    if not page.locator(INPUT_BUSQUEDA_LOCAL).is_visible():
        combos = page.locator("span.select2-selection")
        total = combos.count()
        for i in range(total):
            op = combos.nth(i)
            try:
                if op.is_visible(timeout=500):
                    op.scroll_into_view_if_needed()
                    op.click()
                    page.wait_for_timeout(300)
                    if page.locator(INPUT_BUSQUEDA_LOCAL).is_visible():
                        break
            except Exception:
                continue

    page.locator(INPUT_BUSQUEDA_LOCAL).wait_for(timeout=3000)

def buscar_y_seleccionar_local(page, codigo_local):
    abrir_dropdown_local(page)

    search = page.locator(INPUT_BUSQUEDA_LOCAL)
    search.fill("")
    search.type(codigo_local, delay=20)
    page.wait_for_timeout(1000)

    opciones = page.locator(OPCIONES_LOCAL)
    total = opciones.count()

    for i in range(total):
        op = opciones.nth(i)
        txt = limpiar(op.inner_text())
        codigo = extraer_codigo(txt)
        if codigo and codigo.upper() == codigo_local.upper():
            op.click()
            page.wait_for_timeout(500)
            return txt

    return None

def click_primero_visible(page, selectores: list[str]) -> bool:
    for sel in selectores:
        try:
            btn = page.locator(sel).first
            if btn.is_visible(timeout=1000):
                btn.click()
                return True
        except Exception:
            continue
    return False

def aplicar_filtros(page):
    ok = click_primero_visible(
        page,
        [
            BTN_APLICAR,
            "button:has-text('Aplicar')",
            "button:has-text('Aplicar filtros')",
            "a:has-text('Aplicar')",
            "input[value='Aplicar']",
            "#aplicarfiltros",
        ],
    )
    if not ok:
        print("No encontré el botón Aplicar. Revisa selector BTN_APLICAR.")
    page.wait_for_timeout(1500)

    # según tu flujo, luego actualizar
    ok = click_primero_visible(
        page,
        [
            BTN_ACTUALIZAR,
            "button:has-text('Actualizar')",
            "button.actualizar",
        ],
    )
    if not ok:
        print("No encontré el botón Actualizar. Revisa selector BTN_ACTUALIZAR.")
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(2500)

def hay_post_fecha_objetivo(page, fecha_objetivo):
    cards = page.locator("div.card.shadow-sm.rounded-lg")
    total = cards.count()

    for i in range(total):
        txt = limpiar(cards.nth(i).inner_text())
        if fecha_objetivo in txt:
            return True

    return False

def tokens_desde_nombre(nombre: str) -> list[str]:
    # quitar el código al inicio si existe
    nombre = re.sub(rf"^{PATRON_CODIGO_LOCAL}\s*-\s*", "", nombre.strip(), flags=re.IGNORECASE)
    norm = normalizar(nombre)
    return [t for t in norm.split(" ") if len(t) >= 3]

def cumple_regla(texto: str, regla: dict) -> bool:
    t = texto.upper()
    if regla["must_include"] and regla["must_include"] not in t:
        return False
    if regla["must_exclude"] and regla["must_exclude"] in t:
        return False
    return True

def coincide_por_nombre(txt_norm: str, tokens: list[str]) -> bool:
    if not tokens:
        return False
    return all(tok in txt_norm for tok in tokens)

def obtener_presentes_pagina(page, fecha_objetivo: str, objetivos: list[dict]) -> set[str]:
    presentes = set()
    cards = page.locator("div.card.shadow-sm.rounded-lg")
    total = cards.count()

    for i in range(total):
        txt = limpiar(cards.nth(i).inner_text())
        if fecha_objetivo not in txt:
            continue
        codigos = extraer_codigos(txt)
        txt_norm = normalizar(txt)
        for obj in objetivos:
            if not cumple_regla(txt, obj):
                continue
            if obj["codigo"] in codigos:
                presentes.add(obj["raw"])
                continue
            if coincide_por_nombre(txt_norm, obj.get("tokens", [])):
                presentes.add(obj["raw"])

    return presentes

def siguiente_pagina(page) -> bool:
    candidatos = [
        "a:has-text('Siguiente')",
        "button:has-text('Siguiente')",
        "a:has-text('Next')",
        "button:has-text('Next')",
        "a.page-link[rel='next']",
        "li.page-item.next:not(.disabled) a",
    ]

    for sel in candidatos:
        btn = page.locator(sel).first
        try:
            if btn.is_visible(timeout=1000):
                aria_disabled = (btn.get_attribute("aria-disabled") or "").lower()
                clases = (btn.get_attribute("class") or "").lower()
                if "disabled" in clases or aria_disabled == "true":
                    return False
                btn.click()
                page.wait_for_load_state("networkidle")
                page.wait_for_timeout(1500)
                return True
        except PlaywrightTimeoutError:
            continue
        except Exception:
            continue

    return False

def limpiar_filtros(page):
    try:
        page.click("button:has-text('Limpiar Filtros')")
        page.wait_for_timeout(1500)
    except:
        pass

def revisar_local(page, codigo_local):
    limpiar_filtros(page)
    abrir_filtros(page)
    limpiar_seleccion_local(page)

    local_encontrado = seleccionar_local_por_codigo(page, codigo_local)
    if not local_encontrado:
        local_encontrado = buscar_y_seleccionar_local(page, codigo_local)
    if not local_encontrado:
        print(f"{codigo_local} -> no encontrado en filtro")
        return False

    aplicar_filtros(page)
    presente = hay_post_fecha_objetivo(page, FECHA_OBJETIVO)

    print(f"{codigo_local} ({local_encontrado}) -> {'PRESENTE' if presente else 'AUSENTE'}")
    return presente

def revisar_locales_multiples(page, codigos_locales: list[str]) -> set[str]:
    limpiar_filtros(page)
    abrir_filtros(page)

    objetivos = [parse_codigo_objetivo(c) for c in codigos_locales]
    codigos_sin_prefijo = [o["codigo"] for o in objetivos]
    tt_codigos = {o["codigo"] for o in objetivos if o["raw"].upper().startswith("TT")}
    for o in objetivos:
        if o["codigo"] in tt_codigos and not o["raw"].upper().startswith("TT"):
            o["must_exclude"] = o["must_exclude"] or "TOTT"

    seleccionados = seleccionar_locales_por_codigo(page, codigos_locales)

    if not seleccionados:
        seleccionados = []
        for codigo in codigos_sin_prefijo:
            local_encontrado = buscar_y_seleccionar_local(page, codigo)
            if not local_encontrado:
                print(f"{codigo} -> no encontrado en filtro")
                continue
            seleccionados.append((codigo, local_encontrado))

    if not seleccionados:
        return set()

    aplicar_filtros(page)

    seleccionados_dict = {c: n for c, n in seleccionados}
    objetivos_validos = []
    for o in objetivos:
        if o["codigo"] in seleccionados_dict:
            tokens = tokens_desde_nombre(seleccionados_dict[o["codigo"]])
            o = {**o, "tokens": tokens}
            objetivos_validos.append(o)
    presentes = set()
    pagina = 1

    while pagina <= MAX_PAGINAS:
        presentes |= obtener_presentes_pagina(page, FECHA_OBJETIVO, objetivos_validos)

        if not siguiente_pagina(page):
            break
        pagina += 1

    if pagina > MAX_PAGINAS:
        print(f"Se alcanzó el máximo de {MAX_PAGINAS} páginas revisadas.")

    for codigo, nombre in seleccionados:
        raw = None
        for o in objetivos_validos:
            if o["codigo"] == codigo:
                raw = o["raw"]
                break
        clave = raw or codigo
        estado = "PRESENTE" if clave in presentes else "AUSENTE"
        print(f"{clave} ({nombre}) -> {estado}")

    return presentes

def main():
    presentes = []

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page()

        page.goto(LOGIN_URL, wait_until="networkidle")
        page.wait_for_timeout(2000)

        # ajusta si los inputs son distintos
        page.fill('input[type="text"], input[type="email"]', USUARIO)
        page.fill('input[type="password"]', CLAVE)
        page.click('button:has-text("Ingresar"), button:has-text("Acceder"), button[type="submit"]')

        page.wait_for_load_state("networkidle")
        page.wait_for_timeout(3000)

        page.goto(MURO_URL, wait_until="networkidle")
        page.wait_for_timeout(3000)

        if MODO_FILTRO == "multiple":
            try:
                presentes_set = revisar_locales_multiples(page, CODIGOS_LOCALES)
                presentes = sorted(presentes_set)
            except Exception as e:
                print(f"Error en filtro múltiple: {e}")
                print("Fallback: revisando locales de a uno...")
                for codigo in CODIGOS_LOCALES:
                    try:
                        if revisar_local(page, codigo):
                            presentes.append(codigo)
                    except Exception as e2:
                        print(f"{codigo} -> error: {e2}")
        else:
            for codigo in CODIGOS_LOCALES:
                try:
                    if revisar_local(page, codigo):
                        presentes.append(codigo)
                except Exception as e:
                    print(f"{codigo} -> error: {e}")

        print("\nPresentes:")
        for x in presentes:
            print(x)

        input("\nPresiona Enter para cerrar...")
        browser.close()

if __name__ == "__main__":
    main()
