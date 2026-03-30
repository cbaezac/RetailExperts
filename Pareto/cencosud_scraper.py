"""
╔══════════════════════════════════════════════════════════════════════╗
║      CENCOSUD DATASHARING - SCRAPER AUTOMÁTICO                      ║
║      Portal: MicroStrategy Library (cencosud.cloud.microstrategy)   ║
║      Reporte: Ventas por Artículo → Exportar → Datos (CSV)          ║
║      Período: Últimas 8 semanas automático                          ║
╚══════════════════════════════════════════════════════════════════════╝

INSTALACIÓN (solo la primera vez):
    pip install playwright pandas
    playwright install chromium

USO (cada lunes):
    python cencosud_scraper.py

OUTPUT:
    ventas_YYYY-MM-DD.csv  →  tabla consolidada lista para análisis 80/20
"""

import asyncio
import shutil
import tempfile
import pandas as pd
from datetime import datetime, timedelta
from pathlib import Path
from playwright.async_api import async_playwright, TimeoutError as PWTimeout

# ════════════════════════════════════════════════════════
#  CONFIGURACIÓN  ←  edita solo esta sección
# ════════════════════════════════════════════════════════
USUARIO     = "anazaralaa"
CLAVE       = "2A*NaAl.5254"

SEMANAS     = 8          # semanas hacia atrás a consultar
HEADLESS    = False      # False = ver el browser; True = invisible
CARPETA_OUT = Path(".")  # dónde guardar el CSV final

URL_LOGIN   = "https://cencosud.cloud.microstrategy.com/MicroStrategyLibrary/auth/ui/loginPage"
URL_VENTAS  = (
    "https://cencosud.cloud.microstrategy.com/MicroStrategyLibrary/app"
    "/10F444134002FA0D4A736AA51A5DBB2F/D9CB94AF4B843F6B2BBFF8971CA09E6A"
)
# ════════════════════════════════════════════════════════


def calcular_fechas(semanas: int) -> tuple[str, str]:
    """Últimas N semanas completas. Retorna (inicio, fin) en DD/MM/YYYY."""
    hoy          = datetime.today()
    lunes_actual = hoy - timedelta(days=hoy.weekday())
    fecha_fin    = lunes_actual - timedelta(days=1)
    fecha_inicio = lunes_actual - timedelta(weeks=semanas)
    return fecha_inicio.strftime("%d/%m/%Y"), fecha_fin.strftime("%d/%m/%Y")


# ─────────────────────────────────────────────────────────
#  PASO 1: LOGIN
# ─────────────────────────────────────────────────────────
async def hacer_login(page, usuario: str, clave: str):
    print("\n▶ PASO 1: Login")
    await page.goto(URL_LOGIN, wait_until="domcontentloaded", timeout=30_000)
    await page.wait_for_selector("input[name='username']", state="visible", timeout=15_000)
    await page.fill("input[name='username']", usuario)
    await page.fill("input[name='password']", clave)
    btn = page.locator("input#loginButton")
    await btn.wait_for(state="visible", timeout=10_000)
    await btn.click(force=True)
    await page.wait_for_url("**/app**", timeout=30_000)
    print("  ✓ Login exitoso")


# ─────────────────────────────────────────────────────────
#  PASO 2: ABRIR "Ventas por Artículo"
# ─────────────────────────────────────────────────────────
async def abrir_ventas_por_articulo(page):
    print("\n▶ PASO 2: Abriendo Ventas por Artículo (URL directa)")
    await page.goto(URL_VENTAS, wait_until="domcontentloaded", timeout=30_000)
    await page.wait_for_selector("text=Fecha Inicial", state="visible", timeout=60_000)

    # Cancelar la ejecución inicial con filtros por defecto para que el
    # botón "Aplicar" permanezca activo cuando configuremos las fechas
    try:
        cancelar = page.locator("button.mstrd-CancelExecutionButton, button:has-text('Cancelar')")
        await cancelar.wait_for(state="visible", timeout=8_000)
        await cancelar.click()
        print("  ✓ Ejecución inicial cancelada — panel listo para editar")
    except PWTimeout:
        pass

    await asyncio.sleep(1)
    print("  ✓ Reporte abierto — panel de filtros visible")


# ─────────────────────────────────────────────────────────
#  PASO 3: CONFIGURAR FECHAS
# ─────────────────────────────────────────────────────────
async def configurar_fechas(page, fecha_inicio: str, fecha_fin: str):
    print(f"\n▶ PASO 3: Fechas  {fecha_inicio}  →  {fecha_fin}")

    radios_su_seleccion = await page.locator("text='Su selección:'").all()

    if radios_su_seleccion:
        await radios_su_seleccion[0].click()
        await asyncio.sleep(0.4)

    inputs_fecha = await page.locator(
        "input.mstrd-DatePicker__input, "
        "input[class*='DatePicker'], "
        "input[class*='datePicker'], "
        "div[class*='DatePicker'] input[type='text']"
    ).all()

    if not inputs_fecha:
        inputs_fecha = await page.locator("input[type='text']:visible").all()

    if not inputs_fecha:
        raise RuntimeError("No se encontraron inputs de fecha en el panel de filtros.")

    await _escribir_fecha(inputs_fecha[0], fecha_inicio)
    print(f"  ✓ Fecha inicial: {fecha_inicio}")
    await asyncio.sleep(0.3)

    if len(radios_su_seleccion) >= 2:
        await radios_su_seleccion[1].click()
        await asyncio.sleep(0.4)

    if len(inputs_fecha) >= 2:
        await _escribir_fecha(inputs_fecha[1], fecha_fin)
    else:
        inputs_fecha2 = await page.locator(
            "input.mstrd-DatePicker__input, "
            "input[class*='DatePicker'], "
            "input[class*='datePicker'], "
            "div[class*='DatePicker'] input[type='text']"
        ).all()
        if len(inputs_fecha2) >= 2:
            await _escribir_fecha(inputs_fecha2[1], fecha_fin)
        else:
            raise RuntimeError("No se encontró el input de Fecha Final.")

    print(f"  ✓ Fecha final:   {fecha_fin}")


async def _escribir_fecha(input_locator, fecha: str):
    await input_locator.click()
    await input_locator.press("Control+a")
    await input_locator.fill(fecha)
    await input_locator.press("Tab")
    await asyncio.sleep(0.2)


# ─────────────────────────────────────────────────────────
#  PASO 4: CLICK EN "Aplicar"
# ─────────────────────────────────────────────────────────
async def hacer_click_aplicar(page):
    print("\n▶ PASO 4: Aplicar")
    await asyncio.sleep(1)

    await page.evaluate("""
        () => {
            const sel = '[class*="FilterPanel"],[class*="filterPanel"],[class*="SelectionDialog"],[class*="selectionDialog"],[class*="prompt"],[class*="Prompt"]';
            const panel = document.querySelector(sel);
            if (panel) panel.scrollTop = panel.scrollHeight;
        }
    """)
    await asyncio.sleep(0.5)

    # "Aplicar" es un <div role="button"> con clase mstrPromptEditorButtonRun
    btn = page.locator(".mstrPromptEditorButtonRun")
    await btn.wait_for(state="visible", timeout=15_000)
    await btn.click()
    print("  ✓ Click en Aplicar")

    await asyncio.sleep(1)

    try:
        await page.wait_for_selector(
            ".mstrd-LoadingIcon-content--visible",
            state="hidden", timeout=120_000
        )
        print("  ✓ Carga completada")
    except PWTimeout:
        print("  ⚠ Timeout esperando carga — continuando igual")

    await asyncio.sleep(2)
    print("  ✓ Datos cargados")


# ─────────────────────────────────────────────────────────
#  PASO 4.5: SELECTOR DE COLUMNAS
# ─────────────────────────────────────────────────────────
async def configurar_columnas(page):
    print("\n▶ PASO 4.5: Configurar columnas (Local ID + Artículo ID)")

    def _trace_req(request):
        url = request.url
        if "/api/dossier" in url or "/api/dossiers" in url or "selectors=" in url:
            body = request.post_data if request.post_data else ""
            print(f"  [TRACE REQ] {request.method} {url}")
            if body:
                print(f"  [TRACE BODY] {body[:800]}")

    page.on("request", _trace_req)

    def _log_api_req(req):
        if "/api/" not in req.url:
            return
        if "visualizations" in req.url or "prompts" in req.url or "instances" in req.url:
            body = req.post_data or ""
            body_preview = body[:300].replace("\n", " ") if isinstance(body, str) else ""
            print(f"    [API REQ] {req.method} {req.url}")
            if body_preview:
                print(f"    [API BODY] {body_preview}")

    page.on("request", _log_api_req)

    await page.locator(".mstrmojo-ui-Pulldown-text").click()
    await asyncio.sleep(0.8)

    resultado = await page.evaluate("""
        () => {
            const targets = ['Local ID', 'Artículo ID'];
            const log = [];
            document.querySelectorAll('[role="checkbox"]').forEach(item => {
                const textEl = item.querySelector('.text, span');
                const text = textEl ? textEl.textContent.trim() : item.textContent.trim();
                if (targets.includes(text)) {
                    const checked = item.getAttribute('aria-checked') === 'true';
                    if (!checked) {
                        item.click();
                        log.push(text + ' (activado)');
                    } else {
                        log.push(text + ' (ya estaba)');
                    }
                }
            });
            return log.join(', ') || 'ninguno encontrado';
        }
    """)
    print(f"  → {resultado}")

    # Aceptar: div[role="button"] con aria-label="Aceptar"
    await page.evaluate(
        """
        () => {
            const btn = document.querySelector("[aria-label='Aceptar'][role='button']");
            if (btn) {
                btn.click();
                return true;
            }
            return false;
        }
        """
    )
    await asyncio.sleep(2.0)
    print("  ✓ Columnas configuradas")

    page.remove_listener("request", _trace_req)

    page.remove_listener("request", _log_api_req)


# ─────────────────────────────────────────────────────────
#  PASO 5: EXPORTAR → DATOS (CSV)
# ─────────────────────────────────────────────────────────
async def exportar_csv(page, ctx, carpeta_descarga: Path) -> Path:
    print("    → Exportando CSV...")

    # Interceptar el POST al API antes de hacer click
    csv_url = None
    csv_body = None
    csv_headers = None

    async def on_request(request):
        nonlocal csv_url, csv_body, csv_headers
        if '/csv' in request.url and request.method == 'POST':
            csv_url = request.url
            csv_body = request.post_data
            csv_headers = request.headers

    page.on('request', on_request)

    # Ejecutar flujo completo en una sola llamada JS con delays internos
    result = await page.evaluate("""
        async () => {
            const sleep = ms => new Promise(r => setTimeout(r, ms));

            // Forzar visibilidad de todos los botones
            document.querySelectorAll('div.hover-btn.hover-menu-btn').forEach(b => {
                b.style.setProperty('opacity','1','important');
                b.style.setProperty('visibility','visible','important');
                b.style.setProperty('pointer-events','auto','important');
            });

            // Buscar botón por clase "visible" en zona de la tabla (y entre 150 y 300)
            const btns = Array.from(document.querySelectorAll('div.hover-btn.hover-menu-btn'));
            let btn = btns.find(b => {
                const r = b.getBoundingClientRect();
                return b.classList.contains('visible') && r.y > 150 && r.y < 300;
            });
            if (!btn) btn = btns.find(b => {
                const r = b.getBoundingClientRect();
                return r.y > 150 && r.y < 300 && r.x > 500;
            });
            if (!btn) throw new Error('btn no encontrado: ' + btns.length + ' disponibles');

            btn.click();
            await sleep(700);

            const exp = document.querySelector('a.item.pop.export');
            if (!exp || exp.offsetParent === null) throw new Error('Exportar no visible');
            ['mouseover','mouseenter','mousemove'].forEach(ev =>
                exp.dispatchEvent(new MouseEvent(ev, {bubbles:true, cancelable:true}))
            );
            await sleep(700);

            const csv = document.querySelector('a.item.exportToCSV');
            if (!csv || csv.offsetParent === null) throw new Error('Datos no visible, expClass: ' + exp.className);
            csv.click();
            return 'ok';
        }
    """)

    if result != 'ok':
        raise RuntimeError(f'Error en JS: {result}')

    # Esperar que se dispare el POST
    await asyncio.sleep(3)
    page.remove_listener('request', on_request)

    if not csv_url:
        raise RuntimeError('No se capturó la URL del API CSV')

    print(f"    ✓ URL capturada: {csv_url}")
    if csv_body is not None:
        print(f"    ✓ CSV body capturado: {csv_body}")
    if csv_headers:
        headers_clave = {
            k: v for k, v in csv_headers.items()
            if k.lower().startswith("x-mstr") or k.lower() in {"content-type", "accept"}
        }
        if "x-mstr-authtoken" in headers_clave:
            token = headers_clave["x-mstr-authtoken"]
            headers_clave["x-mstr-authtoken"] = f"{token[:6]}...{token[-4:]}"
        print(f"    ✓ CSV headers capturados: {headers_clave}")

    # Descargar el CSV con las cookies de sesión
    cookies = await ctx.cookies()
    cookie_str = '; '.join(f"{c['name']}={c['value']}" for c in cookies)
    auth_token = (csv_headers or {}).get('x-mstr-authtoken', '')
    project_id = (csv_headers or {}).get('x-mstr-projectid', '')
    accept = (csv_headers or {}).get('accept', 'application/octet-stream')

    import httpx
    async with httpx.AsyncClient(verify=True) as client:
        resp = await client.post(
            csv_url,
            headers={
                'Cookie': cookie_str,
                'X-MSTR-AuthToken': auth_token,
                'X-MSTR-ProjectID': project_id,
                'Accept': accept,
                'Content-Type': 'application/json',
            },
            json={"displayAttributeForms": False, "separator": ",", "trimSpace": False},
            timeout=60
        )
    if resp.status_code != 200:
        raise RuntimeError(f'API retornó {resp.status_code}: {resp.text[:200]}')

    ruta_csv = carpeta_descarga / 'ventas.csv'
    ruta_csv.write_bytes(resp.content)
    print(f"    ✓ CSV descargado ({len(resp.content):,} bytes)")
    return ruta_csv


# ─────────────────────────────────────────────────────────
#  PASO 6: PROCESAR CSV
# ─────────────────────────────────────────────────────────
def procesar_csv(ruta_csv: Path) -> pd.DataFrame:
    print(f"\n▶ PASO 6: Procesando CSV")

    df = None
    for enc in ["utf-8-sig", "utf-16", "latin-1"]:
        for sep in [",", ";", "\t"]:
            try:
                tmp = pd.read_csv(
                    ruta_csv,
                    sep=sep,
                    encoding=enc,
                    thousands=".",
                    decimal=",",
                )
                if len(tmp.columns) > 2:
                    df = tmp
                    print(f"  → CSV leído con encoding={enc}, sep='{sep}'")
                    break
            except Exception:
                continue
        if df is not None:
            break

    if df is None:
        raise RuntimeError(f"No se pudo leer: {ruta_csv}")

    print(f"  Columnas: {list(df.columns)}")
    print(f"  Filas raw: {len(df):,}")

    df.columns = (
        df.columns.str.strip().str.lower()
        .str.replace(r"[áÁ]", "a", regex=True)
        .str.replace(r"[éÉ]", "e", regex=True)
        .str.replace(r"[íÍ]", "i", regex=True)
        .str.replace(r"[óÓ]", "o", regex=True)
        .str.replace(r"[úÚ]", "u", regex=True)
        .str.replace(r"[\s\(\)\$\%]", "_", regex=True)
        .str.replace(r"_+", "_", regex=True)
        .str.strip("_")
    )

    posibles_venta = [
        "venta_neta___", "venta_neta__", "venta_neta",
        "venta___", "ventas", "monto", "sell_out", "total"
    ]
    for col in posibles_venta:
        if col in df.columns:
            df = df.rename(columns={col: "venta_pesos"})
            print(f"  → Columna de venta detectada: '{col}'")
            break

    if "venta_pesos" not in df.columns:
        for col in df.columns:
            try:
                serie = pd.to_numeric(
                    df[col].astype(str)
                    .str.replace(r"[^\d\.,]", "", regex=True)
                    .str.replace(",", ".", regex=False),
                    errors="coerce"
                )
                if serie.median() > 1000:
                    df["venta_pesos"] = serie
                    print(f"  → Columna de venta detectada por heurística: '{col}'")
                    break
            except Exception:
                continue

    if "venta_pesos" in df.columns:
        df["venta_pesos"] = (
            pd.to_numeric(
                df["venta_pesos"].astype(str)
                .str.replace(r"[^\d\.,]", "", regex=True)
                .str.replace(",", ".", regex=False),
                errors="coerce"
            ).fillna(0)
        )
        df = df[df["venta_pesos"] > 0].copy()

    print(f"  ✓ {len(df):,} filas con venta > 0")
    return df


# ─────────────────────────────────────────────────────────
#  PASO 7: GUARDAR CSV FINAL
# ─────────────────────────────────────────────────────────
def guardar_resultado(df: pd.DataFrame, carpeta_out: Path) -> Path:
    print("\n▶ PASO 7: Guardando resultado")
    fecha_str  = datetime.today().strftime("%Y-%m-%d")
    ruta_final = carpeta_out / f"ventas_{fecha_str}.csv"
    df.to_csv(str(ruta_final), index=False, encoding="utf-8-sig")
    print(f"  ✓ Guardado: {ruta_final.name}")
    if "venta_pesos" in df.columns:
        print(f"  • Venta total período: ${df['venta_pesos'].sum():,.0f}")
    return ruta_final


# ════════════════════════════════════════════════════════
#  MAIN
# ════════════════════════════════════════════════════════
async def main():
    print("=" * 60)
    print("  CENCOSUD DATASHARING SCRAPER")
    print(f"  {datetime.now().strftime('%A %d/%m/%Y %H:%M')}")
    print("=" * 60)

    fecha_ini, fecha_fin = calcular_fechas(SEMANAS)
    print(f"\n📅  Período: {fecha_ini}  →  {fecha_fin}  ({SEMANAS} semanas)")

    carpeta_tmp = Path(tempfile.mkdtemp())

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(
                headless=HEADLESS,
                downloads_path=str(carpeta_tmp),
                args=["--start-maximized"],
            )
            ctx  = await browser.new_context(
                accept_downloads=True,
                viewport={"width": 1440, "height": 900},
            )
            page = await ctx.new_page()

            await hacer_login(page, USUARIO, CLAVE)
            await abrir_ventas_por_articulo(page)
            await configurar_fechas(page, fecha_ini, fecha_fin)
            await hacer_click_aplicar(page)
            await configurar_columnas(page)
            ruta_csv = await exportar_csv(page, ctx, carpeta_tmp)
            await browser.close()

        df        = procesar_csv(ruta_csv)
        resultado = guardar_resultado(df, CARPETA_OUT)

        print("\n" + "=" * 60)
        print("  ✅  PROCESO COMPLETADO")
        print(f"  →   {resultado.name}")
        print("=" * 60)

    except Exception as e:
        print(f"\n❌  Error: {e}")
        raise
    finally:
        shutil.rmtree(carpeta_tmp, ignore_errors=True)


if __name__ == "__main__":
    asyncio.run(main())
