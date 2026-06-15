import os
import re
import time
import argparse
from pathlib import Path
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError
import pandas as pd


# ── .env ──────────────────────────────────────────────────────
def _load_env():
    env = Path(__file__).with_name(".env")
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


_load_env()

USER = os.getenv("FALABELLA_USER", "").strip()
PASS = os.getenv("FALABELLA_PASS", "").strip()
LOGIN_URL = os.getenv("FALABELLA_LOGIN_URL", "").strip()
HEADLESS = os.getenv("FALABELLA_HEADLESS", "1").strip() != "0"

PORTAL = "https://fbusinesscenter.com"
DEFAULT_DOWNLOAD_DIR = str(Path(__file__).with_name("downloads"))
DEFAULT_FILTERED_DIR = str(Path(__file__).with_name("downloads_filtered"))


# ── Helpers ───────────────────────────────────────────────────
def click_first(page, selectors, timeout=5000, force=False):
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.wait_for(state="visible", timeout=timeout)
                loc.scroll_into_view_if_needed()
                page.wait_for_timeout(300)
                loc.click(timeout=timeout, force=force)
                print(f"  → Click: {sel}")
                return True
        except Exception:
            pass
    return False


def js_click_text(page, text: str) -> bool:
    try:
        return page.evaluate(
            """(t) => {
              const nodes = Array.from(document.querySelectorAll('a,button,div,span,p'))
                .filter(el => (el.textContent || '').trim().includes(t));
              if (!nodes.length) return false;
              const el = nodes[0];
              const target = el.closest('a,button') || el;
              target.click();
              return true;
            }""",
            text,
        )
    except Exception:
        return False


def get_looker_scope(page):
    # Intenta usar el iframe de Looker si existe
    try:
        for fr in page.frames:
            if "looker" in (fr.url or ""):
                return fr
    except Exception:
        pass
    return page


def wait_for_portal_home(page):
    try:
        page.wait_for_selector("text=Bienvenido", timeout=20000)
    except Exception:
        pass
    page.wait_for_timeout(2000)


def goto_market_insights_flow(page):
    print("  → Navegando a Market Insights...")

    if not page.url.startswith(PORTAL):
        page.goto(f"{PORTAL}/", wait_until="domcontentloaded", timeout=30000)

    wait_for_portal_home(page)

    ok = click_first(page, [
        "a:has-text('Market Insights')",
        "text=Market Insights",
        "div:has-text('Market Insights')",
        "button:has-text('Market Insights')",
        "[role='button']:has-text('Market Insights')",
        "[role='tab']:has-text('Market Insights')",
    ], force=True)

    if not ok:
        ok = js_click_text(page, "Market Insights")

    if not ok:
        page.screenshot(path="debug_market_insights.png", full_page=True)
        raise RuntimeError("No encontré 'Market Insights'. Guardé debug_market_insights.png")

    page.wait_for_timeout(4000)
    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except Exception:
        pass

    print(f"  → URL tras Market Insights: {page.url}")

    # Esperar tabs
    try:
        page.wait_for_selector("text=Descargables", timeout=15000)
    except Exception:
        pass

    ok = False
    for _ in range(3):
        ok = click_first(page, [
            "text=Descargables",
            "button:has-text('Descargables')",
            "div:has-text('Descargables')",
            "a:has-text('Descargables')",
            "[role='tab']:has-text('Descargables')",
            "[role='button']:has-text('Descargables')",
        ], force=True)
        if not ok:
            ok = js_click_text(page, "Descargables")
        if ok:
            break
        page.wait_for_timeout(1000)

    if not ok:
        page.screenshot(path="debug_descargables.png", full_page=True)
        raise RuntimeError("No encontré 'Descargables'. Guardé debug_descargables.png")

    # "Descargables" abre un dropdown con varios reportes.
    # Hay que clickear "Ventas e inventario" dentro de ese dropdown.
    print("  → Esperando dropdown con 'Ventas e inventario'...")
    try:
        page.wait_for_selector("text=Ventas e inventario", timeout=10000)
    except Exception:
        pass

    ok = click_first(page, [
        "a:has-text('Ventas e inventario')",
        "li:has-text('Ventas e inventario')",
        "[role='menuitem']:has-text('Ventas e inventario')",
        "button:has-text('Ventas e inventario')",
        "div:has-text('Ventas e inventario')",
        "text=Ventas e inventario",
    ], timeout=8000, force=True)

    if not ok:
        ok = js_click_text(page, "Ventas e inventario")

    if not ok:
        page.screenshot(path="debug_ventas_inventario.png", full_page=True)
        raise RuntimeError("No encontré 'Ventas e inventario' en el dropdown. Guardé debug_ventas_inventario.png")

    print("  → Click en Ventas e inventario")

    # Esperar que cargue el dashboard
    try:
        page.wait_for_selector("h1:has-text('Ventas e inventario')", timeout=25000)
        print("  → Dashboard cargado")
    except Exception:
        try:
            page.wait_for_load_state("networkidle", timeout=15000)
        except Exception:
            pass

    page.wait_for_timeout(3000)
    print(f"  → URL final flujo reports: {page.url}")


def set_filter_yesterday(page):
    print("  → Ajustando filtro fecha = Yesterday...")
    scope = get_looker_scope(page)

    try:
        scope.wait_for_selector("text=Fecha", timeout=15000)
    except Exception:
        pass

    date_presets = [
        "Previous Week", "Last 7 Days", "Last 14 Days",
        "Last 30 Days", "Last 90 Days", "Year To Date", "Today", "Custom",
    ]

    # PASO 1: Clickear el chip de fecha (está dentro del dashboard/scope)
    clicked_text = scope.evaluate(
        """(presets) => {
            const els = Array.from(document.querySelectorAll('[role="button"]'));
            for (const el of els) {
                const t = (el.textContent || '').trim();
                if (presets.includes(t)) { el.click(); return t; }
            }
            return null;
        }""",
        date_presets,
    )

    if clicked_text:
        print(f"  → Chip de fecha abierto: {clicked_text}")
    else:
        print("  ⚠ JS no encontró el chip, probando Playwright directo...")
        for preset in date_presets:
            loc = scope.locator(f"[role='button']:has-text('{preset}')").first
            if loc.count() > 0:
                try:
                    loc.click(force=True, timeout=2000)
                    clicked_text = preset
                    break
                except Exception:
                    pass

    if not clicked_text:
        print("  ⚠ No se pudo abrir el selector de fecha")

    # PASO 2: Esperar que aparezca el dropdown (es un portal en page, no en scope)
    page.wait_for_timeout(1000)
    try:
        page.wait_for_selector("text=Yesterday", timeout=5000)
    except Exception:
        pass

    # PASO 3: Clickear "Yesterday" — buscar en page (portal) y en scope (por si acaso)
    ok = page.evaluate("""
        () => {
            // Buscar en todo el documento, preferir elementos hoja (sin hijos de texto)
            const all = Array.from(document.querySelectorAll('button, li, div, span'));
            // Primero buscar exacto
            const exact = all.find(e =>
                (e.textContent || '').trim() === 'Yesterday' &&
                !e.querySelector('button, li, a')
            );
            if (exact) { exact.click(); return true; }
            return false;
        }
    """)

    if not ok:
        # Fallback: Playwright locator en page
        ok = click_first(page, [
            "li:has-text('Yesterday')",
            "button:has-text('Yesterday')",
            "div:has-text('Yesterday')",
            "text=Yesterday",
        ], timeout=3000, force=True)

    if not ok:
        # Último intento: scope (por si el dropdown está dentro del iframe)
        ok = click_first(scope, ["text=Yesterday"], timeout=2000, force=True)

    if ok:
        print("  → Seleccionado Yesterday")
    else:
        print("  ⚠ No encontré 'Yesterday' en el dropdown de fecha")

    page.wait_for_timeout(1000)

    # Confirmar con Update/Apply si aparece
    click_first(page, [
        "button:has-text('Update')",
        "button:has-text('Apply')",
    ], timeout=2000, force=True)

    page.wait_for_timeout(2500)


def click_refresh_tile(page):
    print("  → Click refresh del dashboard...")
    scope = get_looker_scope(page)

    # JS en el scope correcto (puede ser iframe)
    clicked = scope.evaluate("""
        () => {
            const btn = document.querySelector('button[aria-labelledby="page-freshness-indicator"]');
            if (btn) { btn.click(); return 'freshness'; }
            const btns = Array.from(document.querySelectorAll('button'));
            const reload = btns.find(b => (b.textContent || '').trim() === 'Reload');
            if (reload) { reload.click(); return 'text'; }
            return null;
        }
    """)

    if clicked:
        print(f"  → Reload clickeado ({clicked}), esperando que actualice...")
        page.wait_for_timeout(5000)
        return True

    ok = click_first(scope, [
        "button[aria-labelledby='page-freshness-indicator']",
        "button[aria-label*='Reload']",
    ], timeout=3000, force=True)
    if ok:
        page.wait_for_timeout(5000)
        return True

    print("  → No encontré botón reload, continuando igual.")
    return False


def _click_tile_actions_btn(page, scope):
    """Hace hover + click en el botón Tile Actions. No verifica si el menú apareció."""
    # Hover físico sobre la esquina superior-derecha del tile para activar el botón
    try:
        card = scope.locator("section[aria-labelledby]").first
        if card.count() == 0:
            card = scope.locator(".Element__ElementCard-sc-ieit60-1").first
        box = card.bounding_box()
        if box:
            page.mouse.move(box["x"] + box["width"] - 40, box["y"] + 15)
            page.wait_for_timeout(600)
    except Exception:
        pass

    # Click con force (el botón puede tener data-isvisible="false")
    try:
        scope.locator("button[aria-label*='Tile actions']").first.click(force=True, timeout=3000)
        return
    except Exception:
        pass

    # Fallback JS: forzar visibilidad y disparar click
    scope.evaluate("""
        () => {
            const btn = document.querySelector('button[aria-label*="Tile actions"]');
            if (!btn) return;
            btn.removeAttribute('data-isvisible');
            btn.style.cssText += ';visibility:visible!important;opacity:1!important;display:flex!important;';
            btn.dispatchEvent(new MouseEvent('click', {bubbles: true, cancelable: true}));
        }
    """)


def _wait_and_click(ctx, selector, timeout=5000, force=True):
    """wait_for_selector + click en el contexto dado. Más robusto que count()."""
    try:
        ctx.wait_for_selector(selector, timeout=timeout)
        ctx.locator(selector).first.click(force=force)
        return True
    except Exception:
        return False


def download_all_results_csv(page, download_dir: str):
    print("  → Iniciando descarga CSV all results...")
    scope = get_looker_scope(page)

    # ── Paso 1: Abrir el menú del tile y clickear "Download data" ────────────
    download_data_clicked = False
    for attempt in range(4):
        print(f"  → Abriendo menú del tile (intento {attempt + 1})...")
        _click_tile_actions_btn(page, scope)
        page.wait_for_timeout(1500)

        for ctx in [page, scope]:
            if _wait_and_click(ctx, "text=Download data", timeout=3000):
                print("  → Click en Download data")
                download_data_clicked = True
                break

        if download_data_clicked:
            break
        print(f"  → 'Download data' no encontrado en intento {attempt + 1}")

    if not download_data_clicked:
        page.screenshot(path="debug_download_data.png", full_page=True)
        raise RuntimeError("No encontré 'Download data' en el menú del tile")

    # ── Paso 2: Esperar que abra el dialog ───────────────────────────────────
    # Usamos "button:has-text('Cancel')" como ancla: es único del dialog.
    # NO usamos "text=All results" porque Playwright text= es case-insensitive
    # y coincide con la nota del dashboard "seleccionar 'all results'".
    dialog_ctx = None
    for ctx in [page, scope]:
        try:
            ctx.wait_for_selector("button:has-text('Cancel')", timeout=8000)
            dialog_ctx = ctx
            print("  → Dialog de descarga detectado")
            break
        except Exception:
            pass

    if dialog_ctx is None:
        dialog_ctx = page
        print("  ⚠ No detecté Cancel, asumiendo dialog en page")

    page.wait_for_timeout(600)

    # ── Paso 3: Expandir "Advanced data options" ─────────────────────────────
    # El dialog comienza con la sección colapsada; hay que abrirla para ver
    # los radio buttons "All results" / "Results in table".
    print("  → Expandiendo Advanced data options...")
    expanded = False
    for ctx in [dialog_ctx, page, scope]:
        try:
            result = ctx.evaluate("""
                () => {
                    // TreeWalker busca el nodo de texto EXACTO (case-sensitive).
                    // Luego sube MÁXIMO 3 niveles buscando button/role=button.
                    // Con 3 niveles evitamos saltar al contenedor del format dropdown.
                    const walker = document.createTreeWalker(
                        document.body, NodeFilter.SHOW_TEXT, null
                    );
                    let node;
                    while ((node = walker.nextNode())) {
                        if (node.textContent.trim() === 'Advanced data options') {
                            let el = node.parentElement;
                            for (let i = 0; i < 3; i++) {
                                if (!el) break;
                                const tag = el.tagName.toLowerCase();
                                const role = (el.getAttribute('role') || '').toLowerCase();
                                if (tag === 'button' || role === 'button') {
                                    el.click();
                                    return 'button:' + el.tagName + ':' + el.textContent.trim().substring(0, 30);
                                }
                                el = el.parentElement;
                            }
                            // Sin button en 3 niveles: clickear padre directo
                            node.parentElement.click();
                            return 'parent:' + node.parentElement.tagName;
                        }
                    }
                    return null;
                }
            """)
            if result:
                print(f"  → Advanced data options expandido ({result})")
                page.wait_for_timeout(1000)
                expanded = True
                break
        except Exception:
            pass

    if not expanded:
        print("  ⚠ No se encontró 'Advanced data options' para expandir")

    # ── Paso 4: Seleccionar "All results" ────────────────────────────────────
    # TreeWalker con comparación exacta (case-sensitive): no coincide con la
    # nota del dashboard que usa minúsculas "all results".
    print("  → Seleccionando All results...")
    ok = False
    for ctx in [dialog_ctx, page, scope]:
        try:
            result = ctx.evaluate("""
                () => {
                    const walker = document.createTreeWalker(
                        document.body, NodeFilter.SHOW_TEXT, null
                    );
                    let node;
                    while ((node = walker.nextNode())) {
                        if (node.textContent.trim() === 'All results') {
                            let el = node.parentElement;
                            for (let i = 0; i < 5; i++) {
                                if (!el) break;
                                const tag = el.tagName.toLowerCase();
                                if (tag === 'label' || tag === 'button' || tag === 'li') {
                                    el.click();
                                    return 'clicked:' + tag;
                                }
                                el = el.parentElement;
                            }
                            node.parentElement.click();
                            return 'clicked_parent:' + node.parentElement.tagName;
                        }
                    }
                    return null;
                }
            """)
            if result:
                ok = True
                print(f"  → All results seleccionado ({result})")
                break
        except Exception:
            pass

    if not ok:
        page.screenshot(path="debug_all_results.png", full_page=True)
        raise RuntimeError("No pude marcar 'All results'. Guardé debug_all_results.png")

    page.wait_for_timeout(800)

    # ── Paso 5: Botón Download final ─────────────────────────────────────────
    Path(download_dir).mkdir(parents=True, exist_ok=True)

    with page.expect_download(timeout=120000) as download_info:
        clicked = False
        for ctx in [dialog_ctx, page, scope]:
            try:
                ctx.wait_for_selector("button:has-text('Download')", timeout=5000)
                ctx.locator("button:has-text('Download')").first.click(force=True)
                clicked = True
                break
            except Exception:
                pass
        if not clicked:
            raise RuntimeError("No encontré el botón final 'Download'")

    download = download_info.value

    suggested = download.suggested_filename
    if not suggested.lower().endswith(".csv"):
        suggested = f"{suggested}.csv"

    safe_name = re.sub(r'[\\/*?:"<>|]', "_", suggested)
    target = str(Path(download_dir) / safe_name)
    download.save_as(target)

    print(f"  ✓ Archivo descargado: {target}")
    return target


def _norm_col(s: str) -> str:
    s = s.strip().lower()
    s = s.replace("á", "a").replace("é", "e").replace("í", "i").replace("ó", "o").replace("ú", "u")
    s = s.replace("°", "o")
    s = re.sub(r"\s+", " ", s)
    return s


def filter_columns_csv(input_path: str, output_dir: str) -> str:
    df = pd.read_csv(input_path, dtype=str)
    wanted = {
        "sku": "sku",
        "nro local": "nro local",
        "inventario contable unidades": "inventario contable unidades",
        "en transito": "en transito",
    }
    cols_norm = {c: _norm_col(c) for c in df.columns}
    selected = []
    for col, norm in cols_norm.items():
        if norm in wanted:
            selected.append(col)
    # Mantener orden definido
    ordered = []
    for key in ["sku", "nro local", "inventario contable unidades", "en transito"]:
        for col in selected:
            if cols_norm[col] == key:
                ordered.append(col)
                break
    out = df[ordered].copy()
    Path(output_dir).mkdir(parents=True, exist_ok=True)
    out_path = str(Path(output_dir) / "ventas_inventario_filtrado.csv")
    out.to_csv(out_path, index=False, encoding="utf-8-sig")
    print(f"  ✓ CSV filtrado: {out_path}")
    return out_path


# ── Flujo principal ───────────────────────────────────────────
def run_download(fecha: str, output_dir: str):
    if not USER or not PASS:
        raise RuntimeError("Faltan FALABELLA_USER y FALABELLA_PASS en .env")

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS)
        context = browser.new_context(
            accept_downloads=True,
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
            ),
        )
        page = context.new_page()

        print(f"  → Playwright login (headless={HEADLESS})...")
        print("  → Login en Keycloak...")

        start = LOGIN_URL or f"{PORTAL}/reportes-comerciales/ventas-e-inventario"
        page.goto(start, wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(1500)

        for sel in ["input[type='email']", "input[name='username']", "input#username"]:
            if page.locator(sel).count() > 0:
                page.locator(sel).first.fill(USER)
                break

        for sel in ["input[type='password']", "input#password"]:
            if page.locator(sel).count() > 0:
                page.locator(sel).first.fill(PASS)
                break

        for sel in ["button[type='submit']", "button:has-text('Iniciar')", "button:has-text('Ingresar')"]:
            if page.locator(sel).count() > 0:
                page.locator(sel).first.click()
                break

        print("  → Esperando redirect post-login...")
        try:
            page.wait_for_url(lambda u: "access-key-corp" not in u, timeout=25000)
        except PlaywrightTimeoutError:
            pass

        page.wait_for_timeout(2000)

        for attempt in range(8):
            url = page.url
            print(f"  → [{attempt}] URL: {url}")

            if "/landing" in url:
                print("  → En landing, buscando botón...")
                clicked = js_click_text(page, "Ir a Falabella Business Center") or js_click_text(page, "Business Center")
                print(f"  → Click landing: {'ok' if clicked else 'no'}")
                try:
                    page.wait_for_url(lambda u: "/landing" not in u, timeout=15000)
                except PlaywrightTimeoutError:
                    pass
                page.wait_for_timeout(2500)

            elif url.startswith(f"{PORTAL}/") or url == PORTAL:
                print("  → En portal home")
                break

            else:
                page.wait_for_timeout(1500)

        goto_market_insights_flow(page)

        if fecha.lower() == "yesterday":
            set_filter_yesterday(page)
            click_refresh_tile(page)
        else:
            print(f"  → Aviso: el script de descarga UI quedó preparado fijo para yesterday. Recibido: {fecha}")

        file_path = download_all_results_csv(page, output_dir)

        context.storage_state(path=str(Path(__file__).with_name(".cache_playwright_state.json")))
        browser.close()
        return file_path


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fecha", default="yesterday")
    ap.add_argument("--output", default=DEFAULT_DOWNLOAD_DIR)
    args = ap.parse_args()

    print("""
╔══════════════════════════════════════════════════╗
║   Falabella B2B Downloader UI                   ║
╚══════════════════════════════════════════════════╝
""")

    try:
        file_path = run_download(args.fecha, args.output)
        filter_columns_csv(file_path, DEFAULT_FILTERED_DIR)
        print("\n╔══════════════════════════════════════════════════╗")
        print("║  ✅ Descarga completada                          ║")
        print(f"║  {Path(file_path).name[:44]:<44}  ║")
        print("╚══════════════════════════════════════════════════╝\n")
    except Exception as e:
        print(f"\n❌ Error: {e}")
        raise


if __name__ == "__main__":
    main()
