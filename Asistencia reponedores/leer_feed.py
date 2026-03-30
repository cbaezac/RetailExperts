import os
import re
from datetime import datetime
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

LOGIN_URL = "https://app.retailexperts.cl"
FEED_URL = "https://app.retailexperts.cl/9kr3jb4ye0pucwesqzb16mpoe9dtfyzv/"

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

USUARIO = get_env("USUARIO_OLISUR", "USUARIO", required=True)
CLAVE = get_env("CLAVE_OLISUR", "CLAVE", required=True)
FEED_URL = get_env("FEED_URL_OLISUR", "FEED_URL", default=FEED_URL)

TABLA = "#table_1"
FILAS = "#table_1 tbody tr"
FECHA = ".column-date1"
UBICACION = ".column-select1"
COMENTARIO = ".column-textarea1"
BTN_NEXT = "#table_1_next"
MAX_PAGINAS = 4
SELECTORES_BOTON_LOGIN = [
    'button:has-text("Acceder")',
    'button:has-text("Ingresar")',
    'button:has-text("Iniciar sesión")',
    'button:has-text("Entrar")',
    'input[value="Ingresar"]',
    'input[value="Acceder"]',
    'button[type="submit"]',
    'input[type="submit"]',
]
PATRONES_CODIGO_LOCAL = [
    r"\b([A-Z]{1,3}\d{0,4}|\d{1,4})(?=\s*-)",
    r"\b([A-Z]{1,3}\d{0,4}|\d{1,4})\b",
]

def extraer_codigo_local(texto: str) -> str | None:
    texto = texto.upper().strip()

    for patron in PATRONES_CODIGO_LOCAL:
        m = re.search(patron, texto)
        if m:
            return m.group(1)

    return None

def leer_texto_seguro(fila, selector: str) -> str:
    try:
        return fila.locator(selector).inner_text().strip()
    except PlaywrightTimeoutError:
        return ""

def leer_filas_pagina(page, fecha_objetivo: str) -> set[str]:
    encontrados = set()

    page.wait_for_selector(TABLA, timeout=15000)
    filas = page.locator(FILAS)
    total = filas.count()

    for i in range(total):
        fila = filas.nth(i)

        fecha = leer_texto_seguro(fila, FECHA)
        if not fecha:
            continue

        if fecha == fecha_objetivo:
            ubicacion = leer_texto_seguro(fila, UBICACION)
            comentario = leer_texto_seguro(fila, COMENTARIO)
            texto_busqueda = " | ".join(valor for valor in [ubicacion, comentario] if valor)

            codigo = extraer_codigo_local(texto_busqueda)
            if codigo:
                encontrados.add(codigo)

    return encontrados

def hacer_login(page) -> None:
    page.goto(LOGIN_URL, wait_until="domcontentloaded", timeout=60000)
    page.wait_for_selector('input[type="text"]', timeout=15000)
    page.wait_for_selector('input[type="password"]', timeout=15000)

    page.fill('input[type="text"], input[type="email"]', USUARIO)
    page.fill('input[type="password"]', CLAVE)

    hizo_click = False
    for selector in SELECTORES_BOTON_LOGIN:
        boton = page.locator(selector).first
        try:
            if boton.is_visible(timeout=3000):
                boton.click(timeout=5000)
                hizo_click = True
                break
        except PlaywrightTimeoutError:
            continue

    if not hizo_click:
        try:
            page.locator('input[type="password"]').press("Enter")
            hizo_click = True
        except Exception:
            print("No encontré el botón de acceso. Inicia sesión manualmente en la ventana del navegador...")
            input("Cuando termines de iniciar sesión, presiona Enter aquí para continuar...")

    try:
        page.wait_for_load_state("domcontentloaded", timeout=15000)
    except PlaywrightTimeoutError:
        pass

    try:
        page.wait_for_url("**/retailexperts.cl/**", timeout=15000)
    except PlaywrightTimeoutError:
        print("Esperando a que se complete el acceso o abriendo el feed directo...")

    if FEED_URL not in page.url:
        try:
            page.goto(FEED_URL, wait_until="domcontentloaded", timeout=60000)
        except PlaywrightTimeoutError:
            # fallback: seguir aunque el DOM no termine de cargar
            page.goto(FEED_URL, wait_until="commit", timeout=60000)
        page.wait_for_timeout(2000)

def ir_siguiente_pagina(page) -> bool:
    btn_next = page.locator(BTN_NEXT)

    clases = btn_next.get_attribute("class") or ""
    if "disabled" in clases:
        return False

    btn_next.click()
    page.wait_for_load_state("networkidle")
    page.wait_for_timeout(1500)
    page.wait_for_selector(TABLA, timeout=15000)
    return True

def obtener_locales_hoy(page) -> set[str]:
    hoy = datetime.today().strftime("%d/%m/%Y")
    encontrados = set()
    pagina = 1

    while pagina <= MAX_PAGINAS:
        print(f"Leyendo página {pagina}...")
        encontrados |= leer_filas_pagina(page, hoy)

        if not ir_siguiente_pagina(page):
            break

        pagina += 1

    if pagina > MAX_PAGINAS:
        print(f"Se alcanzó el máximo de {MAX_PAGINAS} páginas revisadas.")

    return encontrados

with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)
    page = browser.new_page()

    hacer_login(page)

    locales = obtener_locales_hoy(page)

    print("\nLocales encontrados hoy:")
    for codigo in sorted(locales):
        print(codigo)

    input("\nPresiona Enter para cerrar...")
    browser.close()
