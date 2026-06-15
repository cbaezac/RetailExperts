"""
Falabella Business Center — Descarga "Ventas e inventario" (todos los registros)
=================================================================================
Sin Playwright, sin browser. Solo Python + requests.

INSTRUCCIONES (solo la primera vez):
--------------------------------------
1. Instala la dependencia:
      pip install requests

2. Actualiza tus cookies en la sección CONFIGURACIÓN más abajo.
   Las cookies duran ~1 hora. Cuando expiren, repite el paso 3.

3. Cómo obtener tus cookies frescas:
   a. Abre fbusinesscenter.com/reports y navega a "Ventas e inventario"
   b. Abre DevTools (Cmd+Option+I) → pestaña Console
   c. Cambia el contexto de "top" a "lml_ftc_corp_d..."
   d. Escribe:  document.cookie
   e. Copia el resultado y pégalo en COOKIE_STRING abajo

4. Ejecuta:
      python falabella_stock_scraper.py

El CSV se guarda en la carpeta "downloads/" con la fecha de hoy.
"""

import requests
import re
from datetime import date
from pathlib import Path

# ══════════════════════════════════════════════════════════════════════
#  CONFIGURACIÓN — actualiza COOKIE_STRING cuando expire la sesión
# ══════════════════════════════════════════════════════════════════════

COOKIE_STRING = (
    "CSRF-TOKEN=W1Sj80v8AO-oZJWaSSlieGGdMwkpVk5NoQWm0Z9REyE; "
    "AUTH-MECHANISM-COOKIE=embed; "
    "looker.expires_at=2026-04-15T19%3A23%3A26%2B00%3A00; "
    "looker.session_renewable=false; "
    "session_timeout_data={%22sess%22:1776281005%2C%22inac%22:null}; "
    "last_heartbeat=[%22iEUsQqTUU3%22%2C1776279424595]"
)

# URL base de descarga (no tocar)
BASE_URL = (
    "https://falabellacorp.cloud.looker.com/explore/GB4S16bVOpNRZnYlGJr3WG.csv"
    "?apply_formatting=true"
    "&apply_vis=true"
    "&download=yes"
    "&query_timezone=America%2FSantiago"
    "&title=Ventas%20e%20inventario"
    "&filename=Ventas%20e%20inventario.csv"
    "&limit=-1"          # ← -1 = todos los registros (equivale a "All results")
)

DOWNLOAD_DIR   = Path(__file__).parent / "downloads"
ARCHIVO_SALIDA = DOWNLOAD_DIR / f"ventas_inventario_{date.today()}.csv"

# ══════════════════════════════════════════════════════════════════════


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


def descargar():
    DOWNLOAD_DIR.mkdir(exist_ok=True)

    cookies = cookie_str_to_dict(COOKIE_STRING)
    csrf    = extraer_csrf(COOKIE_STRING)

    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
            "AppleWebKit/537.36 (KHTML, like Gecko) "
            "Chrome/124.0.0.0 Safari/537.36"
        ),
        "Referer":    "https://falabellacorp.cloud.looker.com/",
        "Origin":     "https://falabellacorp.cloud.looker.com",
        "X-CSRFToken": csrf,
    }

    print("⬇️  Descargando Ventas e inventario (todos los registros)...")
    print(f"   URL: {BASE_URL[:80]}...")

    resp = requests.get(
        BASE_URL,
        headers=headers,
        cookies=cookies,
        timeout=300,   # 5 minutos — puede tardar con miles de filas
        stream=True,
    )

    if resp.status_code == 401:
        print("\n❌ Sesión expirada. Actualiza COOKIE_STRING con cookies frescas.")
        print("   Sigue el paso 3 de las instrucciones al inicio del script.")
        return

    if resp.status_code == 403:
        print("\n❌ Error 403 — Sin permiso. Verifica que las cookies sean del contexto de Looker")
        print("   (no de fbusinesscenter.com, sino del iframe lml_ftc_corp_d...)")
        return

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
    descargar()