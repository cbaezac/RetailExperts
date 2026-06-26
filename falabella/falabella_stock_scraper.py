"""
Falabella Business Center / Tottus — Descarga "Ventas e inventario"
=================================================================================
Descarga por requests. Si la sesion Looker no existe o expiro, usa Playwright
para iniciar sesion y refrescar cookies automaticamente.

INSTRUCCIONES (solo la primera vez):
--------------------------------------
1. Instala dependencias:
      pip install requests playwright
      playwright install chromium

2. Configura falabella/.env:
      FALABELLA_USER=...
      FALABELLA_PASS=...
      FALABELLA_LOGIN_URL=https://fbusinesscenter.com/reportes-comerciales/ventas-e-inventario
      FALABELLA_HEADLESS=1

3. Ejecuta:
      python falabella_stock_scraper.py --fecha "last week"

El CSV se guarda en la carpeta "downloads/" con la fecha de hoy.
"""

import argparse
import os
import re
import requests
from datetime import date
from pathlib import Path
from urllib.parse import urlencode

from playwright.sync_api import TimeoutError as PlaywrightTimeoutError
from playwright.sync_api import sync_playwright

# ══════════════════════════════════════════════════════════════════════
#  CONFIGURACIÓN
# ══════════════════════════════════════════════════════════════════════

COOKIE_FILE = Path(__file__).with_name("cookie.txt")
ENV_FILE = Path(__file__).with_name(".env")
DEFAULT_REPORT_URL = "https://fbusinesscenter.com/reportes-comerciales/ventas-e-inventario"

LOOKER_BASE = "https://falabellacorp.cloud.looker.com"
MODEL = "lml_ftc_corp_da_fbc_insights"
VIEW = "vw_ventas_e_inventario_tot_cl"

FIELDS = [
    "cod_ean",
    "cod_sku",
    "desc_sku",
    "desc_marca",
    "cod_localfisico",
    "desc_localfisico",
    "flag_surtido",
    "desc_estado",
    "unidades",
    "venta_promedio",
    "venta_bruta",
    "costo_venta",
    "stock_cont_qty",
    "stock_disp_qty",
    "in_transit",
    "dias_de_inventario",
    "stock_cost_amt_disp",
    "stock_cost_amt_cont",
]

DOWNLOAD_DIR   = Path(__file__).parent / "downloads"
ARCHIVO_SALIDA = DOWNLOAD_DIR / f"ventas_inventario_{date.today()}.csv"

# ══════════════════════════════════════════════════════════════════════


def cargar_env() -> None:
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def cargar_cookie_string() -> str:
    """Lee la cookie desde cookie.txt y limpia comillas externas si las trae."""
    if not COOKIE_FILE.exists():
        raise FileNotFoundError(
            f"No existe {COOKIE_FILE}. Crea ese archivo y pega ahi el resultado completo de document.cookie."
        )
    cookie = COOKIE_FILE.read_text(encoding="utf-8").strip()
    if cookie.startswith(("'", '"')) and cookie.endswith(("'", '"')):
        cookie = cookie[1:-1].strip()
    if not cookie:
        raise ValueError(f"{COOKIE_FILE} esta vacio.")
    if "…" in cookie or "..." in cookie:
        raise ValueError(
            "La cookie esta truncada. Copia el resultado completo desde DevTools, no el texto recortado que muestra la consola."
        )
    return cookie


def cookie_string_valida(cookie: str) -> bool:
    requeridas = ("CSRF-TOKEN=", "AUTH-MECHANISM-COOKIE=", "rack.session=")
    return all(item in cookie for item in requeridas) and "…" not in cookie and "..." not in cookie


def cookie_str_to_dict(cookie_str: str) -> dict:
    """Convierte el string de cookies en un dict para requests."""
    cookies = {}
    for part in cookie_str.split(";"):
        part = part.strip()
        if "=" in part:
            k, v = part.split("=", 1)
            cookies[k.strip()] = v.strip()
    return cookies


def extraer_csrf(cookie_str: str) -> str:
    """Extrae el CSRF-TOKEN de las cookies."""
    m = re.search(r"CSRF-TOKEN=([^;]+)", cookie_str)
    return m.group(1) if m else ""


def cookies_looker_a_string(cookies: list[dict]) -> str:
    pares = []
    vistos = set()
    preferidas = (
        "CSRF-TOKEN",
        "AUTH-MECHANISM-COOKIE",
        "rack.session",
        "looker.expires_at",
        "looker.session_renewable",
        "session_timeout_data",
        "last_heartbeat",
        "looker.sameSite",
        "looker.browser",
    )
    por_nombre = {c.get("name"): c.get("value", "") for c in cookies if "looker.com" in c.get("domain", "")}
    for name in preferidas:
        value = por_nombre.get(name)
        if value:
            pares.append(f"{name}={value}")
            vistos.add(name)
    for cookie in cookies:
        name = cookie.get("name")
        value = cookie.get("value", "")
        if "looker.com" in cookie.get("domain", "") and name and name not in vistos:
            pares.append(f"{name}={value}")
            vistos.add(name)
    return "; ".join(pares)


def click_text(page, text: str) -> bool:
    try:
        return page.evaluate(
            """(t) => {
                const nodes = Array.from(document.querySelectorAll('a,button,div,span,p'))
                  .filter(el => (el.textContent || '').trim().includes(t));
                if (!nodes.length) return false;
                const target = nodes[0].closest('a,button') || nodes[0];
                target.click();
                return true;
            }""",
            text,
        )
    except Exception:
        return False


def refrescar_cookie_con_playwright() -> str:
    cargar_env()
    user = os.getenv("FALABELLA_USER", "").strip()
    password = os.getenv("FALABELLA_PASS", "").strip()
    start_url = os.getenv("FALABELLA_LOGIN_URL", "").strip() or DEFAULT_REPORT_URL
    headless = os.getenv("FALABELLA_HEADLESS", "1").strip() != "0"

    if not user or not password:
        raise RuntimeError("Faltan FALABELLA_USER y FALABELLA_PASS en falabella/.env")

    print("🔐 Refrescando sesion Looker con Playwright...")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless)
        context = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/124.0.0.0 Safari/537.36"
            )
        )
        page = context.new_page()
        page.goto(start_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(1000)

        for sel in ("input[type='email']", "input[name='username']", "input#username"):
            if page.locator(sel).count() > 0:
                page.locator(sel).first.fill(user)
                break
        for sel in ("input[type='password']", "input#password"):
            if page.locator(sel).count() > 0:
                page.locator(sel).first.fill(password)
                break
        for sel in ("button[type='submit']", "button:has-text('Iniciar')", "button:has-text('Ingresar')"):
            if page.locator(sel).count() > 0:
                page.locator(sel).first.click()
                break

        loaded_looker = False
        for _ in range(90):
            url = page.url
            if "falabellacorp.cloud.looker.com" in url:
                loaded_looker = True
                break
            if "/landing" in url:
                click_text(page, "Ir a Falabella Business Center") or click_text(page, "Business Center")
            elif url.rstrip("/") == "https://fbusinesscenter.com" or url.startswith("https://fbusinesscenter.com/?"):
                page.goto(DEFAULT_REPORT_URL, wait_until="domcontentloaded", timeout=60000)
            elif url.rstrip("/") == "https://fbusinesscenter.com/reports":
                click_text(page, "Ventas e inventario") or page.goto(DEFAULT_REPORT_URL, wait_until="domcontentloaded", timeout=60000)

            if any("falabellacorp.cloud.looker.com" in frame.url for frame in page.frames):
                loaded_looker = True
                break
            page.wait_for_timeout(1000)

        if not loaded_looker:
            try:
                page.goto(DEFAULT_REPORT_URL, wait_until="domcontentloaded", timeout=60000)
                page.wait_for_timeout(10000)
            except PlaywrightTimeoutError:
                pass

        cookies = context.cookies()
        browser.close()

    cookie_string = cookies_looker_a_string(cookies)
    if not cookie_string_valida(cookie_string):
        raise RuntimeError("No pude obtener cookies Looker completas. Prueba FALABELLA_HEADLESS=0 para ver donde queda detenido el login.")

    COOKIE_FILE.write_text(cookie_string, encoding="utf-8")
    print(f"✓ Sesion guardada en {COOKIE_FILE.name}")
    return cookie_string


def construir_url(fecha: str, proveedor: str) -> str:
    params = {
        "fields": ",".join(f"{VIEW}.{field}" for field in FIELDS),
        f"f[{VIEW}.fecha_date]": fecha,
        f"f[{VIEW}.Proveedor]": proveedor,
        "sorts": f"{VIEW}.unidades desc",
        "limit": "-1",
        "column_limit": "50",
        "query_timezone": "America/Santiago",
        "apply_formatting": "true",
        "apply_vis": "true",
        "download": "yes",
        "filename": "Ventas e inventario.csv",
    }
    return f"{LOOKER_BASE}/explore/{MODEL}/{VIEW}.csv?{urlencode(params)}"


def descargar(fecha: str, proveedor: str, refresh: bool = False, retried: bool = False):
    DOWNLOAD_DIR.mkdir(exist_ok=True)

    if refresh:
        cookie_string = refrescar_cookie_con_playwright()
    else:
        try:
            cookie_string = cargar_cookie_string()
        except (FileNotFoundError, ValueError):
            cookie_string = refrescar_cookie_con_playwright()
        if not cookie_string_valida(cookie_string):
            cookie_string = refrescar_cookie_con_playwright()

    cookies = cookie_str_to_dict(cookie_string)
    csrf    = extraer_csrf(cookie_string)
    url = construir_url(fecha, proveedor)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Referer":    f"{LOOKER_BASE}/embed/dashboards/{MODEL}::ventas_e_inventario_tot_cl",
        "Origin":     LOOKER_BASE,
        "X-CSRFToken": csrf,
    }

    print("⬇️  Descargando Ventas e inventario (todos los registros)...")
    print(f"   Fecha: {fecha} | Proveedor: {proveedor or 'todos'}")

    resp = requests.get(
        url,
        headers=headers,
        cookies=cookies,
        timeout=300,   # 5 minutos — puede tardar con miles de filas
        stream=True,
    )

    if resp.status_code == 401:
        if retried:
            print("\n❌ Sesion expirada incluso despues de renovar login.")
            return
        print("\nSesion expirada. Refrescando y reintentando...")
        COOKIE_FILE.unlink(missing_ok=True)
        return descargar(fecha, proveedor, refresh=True, retried=True)

    if resp.status_code == 403:
        if retried:
            print("\n❌ Error 403 incluso despues de renovar login.")
            return
        print("\nError 403. Refrescando sesion y reintentando...")
        COOKIE_FILE.unlink(missing_ok=True)
        return descargar(fecha, proveedor, refresh=True, retried=True)

    if resp.status_code != 200:
        print(f"\n❌ Error HTTP {resp.status_code}: {resp.text[:200]}")
        return

    # Guardar el archivo
    with open(ARCHIVO_SALIDA, "wb") as f:
        for chunk in resp.iter_content(chunk_size=8192):
            f.write(chunk)

    # Verificar que es un CSV real (no una página de error)
    size_kb = ARCHIVO_SALIDA.stat().st_size / 1024
    with open(ARCHIVO_SALIDA, "r", encoding="utf-8", errors="ignore") as f:
        primera_linea = f.readline().strip()

    if "<html" in primera_linea.lower() or "<!doctype" in primera_linea.lower():
        print("\n❌ La respuesta es HTML, no CSV — la sesión probablemente expiró.")
        print("   Actualiza COOKIE_STRING con cookies frescas.")
        ARCHIVO_SALIDA.unlink()
        return

    print(f"\n✅ ¡Listo!")
    print(f"   Archivo: {ARCHIVO_SALIDA.resolve()}")
    print(f"   Tamaño:  {size_kb:.1f} KB")
    print(f"   Primera línea: {primera_linea[:80]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fecha", default="last week", help='Filtro Looker, ej: "yesterday", "last week", "2026-06-01 to 2026-06-16"')
    parser.add_argument("--proveedor", default="", help="Filtro Proveedor; vacio trae todos los permitidos")
    parser.add_argument("--refresh-login", action="store_true", help="Fuerza login Playwright y renueva cookies antes de descargar")
    args = parser.parse_args()
    descargar(args.fecha, args.proveedor, refresh=args.refresh_login)
