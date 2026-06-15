"""
Falabella B2B Extractor v5
──────────────────────────
Setup:  pip install requests pandas openpyxl playwright && playwright install chromium
Correr: python falabella_extractor.py

.env (misma carpeta):
  FALABELLA_USER=tu@email.cl
  FALABELLA_PASS=tuPassword
  FALABELLA_LOGIN_URL=https://access-key-corp...   (la URL larga del .env que ya tienes)
  FALABELLA_HEADLESS=1   (pon 0 para ver el browser)

Opciones:
  --fecha "yesterday"   (default)
  --fecha "last 7 days"
  --fecha "2026-01-01 to 2026-03-31"
  --solo ventas | stock | ambos
"""

import os, json, time, argparse, requests, pandas as pd
from pathlib import Path
from datetime import datetime
from playwright.sync_api import sync_playwright

# ── .env ──────────────────────────────────────────────────────
def _load_env():
    env = Path(__file__).with_name(".env")
    if not env.exists(): return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line: continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
_load_env()

USER      = os.getenv("FALABELLA_USER", "").strip()
PASS      = os.getenv("FALABELLA_PASS", "").strip()
LOGIN_URL = os.getenv("FALABELLA_LOGIN_URL", "").strip()
HEADLESS  = os.getenv("FALABELLA_HEADLESS", "1").strip() != "0"

# ── Constantes ────────────────────────────────────────────────
PORTAL       = "https://fbusinesscenter.com"
LOOKER_BASE  = "https://falabellacorp.cloud.looker.com"
DASHBOARD_ID = "lml_ftc_corp_da_fbc_insights::ventas_e_inventario_tot_cl"
VIEW         = "vw_ventas_e_inventario_tot_cl"

VENTAS = {
    "label": "Ventas e Inventario",
    "element_id": "d71002b9f6330be5b72dc79de505da2e",
    "result_maker_id": "1474",
    "sorts": [f"{VIEW}.unidades desc"],
}
STOCK = {
    "label": "Stock",
    "element_id": "stock_placeholder",
    "result_maker_id": "1475",
    "sorts": [],
}

CACHE_FILE = Path(__file__).with_name(".cache") / "looker_auth.json"
CACHE_TTL  = 6 * 3600

# ── Cache ─────────────────────────────────────────────────────
def load_cache():
    try:
        if not CACHE_FILE.exists():
            return None
        d = json.loads(CACHE_FILE.read_text())
        if time.time() - d.get("ts", 0) > CACHE_TTL:
            return None
        print("  ✓ Usando auth en cache (válida 6h)")
        return d
    except:
        return None

def save_cache(auth_data):
    CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
    payload = {"ts": time.time(), **auth_data}
    CACHE_FILE.write_text(json.dumps(payload, ensure_ascii=False, indent=2))

# ── Helpers ───────────────────────────────────────────────────
def js_click_text(page, text: str) -> bool:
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

def click_first(page, selectors, timeout=3000):
    for sel in selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0 and loc.is_visible(timeout=timeout):
                loc.click()
                return True
        except:
            pass
    return False


def goto_market_insights_flow(page):
    print("  → Navegando a Market Insights...")

# Asegura portal home solo si aún no estamos ahí
    if not page.url.startswith(PORTAL):
        page.goto(f"{PORTAL}/", wait_until="domcontentloaded", timeout=30000)
        page.wait_for_timeout(2500)
    else:
        page.wait_for_timeout(3000)

    # Click tile Market Insights
    ok = click_first(page, [
        "text=Market Insights",
        "div:has-text('Market Insights')",
        "a:has-text('Market Insights')",
        "button:has-text('Market Insights')"
    ])

    if not ok:
        ok = js_click_text(page, "Market Insights")

    if not ok:
        raise RuntimeError("No encontré el tile 'Market Insights' en el portal.")

    page.wait_for_timeout(3000)
    print(f"  → URL tras Market Insights: {page.url}")

    try:
        page.wait_for_load_state("networkidle", timeout=15000)
    except:
        pass

    page.wait_for_timeout(2000)

    # Click pestaña Descargables
    ok = click_first(page, [
        "text=Descargables",
        "button:has-text('Descargables')",
        "div:has-text('Descargables')"
    ])

    if not ok:
        ok = js_click_text(page, "Descargables")

    if not ok:
        raise RuntimeError("No encontré la pestaña 'Descargables'.")

    page.wait_for_timeout(2000)

    # Click opción Ventas e inventario
    ok = False

    market_selectors = [
        "text=Market Insights",
        "div:has-text('Market Insights')",
        "a:has-text('Market Insights')",
        "button:has-text('Market Insights')",
        "[role='button']:has-text('Market Insights')"
    ]

    for sel in market_selectors:
        try:
            loc = page.locator(sel).first
            if loc.count() > 0:
                loc.scroll_into_view_if_needed()
                page.wait_for_timeout(500)
                loc.click(timeout=5000, force=True)
                ok = True
                print(f"  → Click Market Insights con selector: {sel}")
                break
        except:
            pass

    if not ok:
        ok = js_click_text(page, "Market Insights")

    if not ok:
        page.screenshot(path="debug_market_insights.png", full_page=True)
        raise RuntimeError("No encontré el tile 'Market Insights' en el portal. Guardé screenshot: debug_market_insights.png")

    page.wait_for_timeout(4000)
    print(f"  → URL final flujo reports: {page.url}")

# ── Playwright: login + cookies Looker ────────────────────────
def get_looker_auth():
    print(f"  → Playwright login (headless={HEADLESS})...")

    looker_cookies = {}
    csrf = ""
    access_token = ""
    refresh_token = ""
    session_id = ""
    captured = []
    last_query_payload = None

    storage_file = Path(__file__).with_name(".cache") / "playwright_state.json"
    storage_file.parent.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=HEADLESS)
        ctx = browser.new_context(
            user_agent=(
                "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36"
            )
        )
        page = ctx.new_page()

        def on_request(req):
            nonlocal last_query_payload, session_id
            url = req.url

            if "/api/internal/querymanager/queries" in url and req.method == "POST":
                try:
                    body = req.post_data
                    if body:
                        last_query_payload = json.loads(body)
                        ctx_data = last_query_payload.get("context", {})
                        if ctx_data.get("session_id"):
                            session_id = ctx_data["session_id"]
                        print("  → ✓ Capturé payload real de querymanager")
                except Exception as e:
                    print(f"  → ⚠️ No pude parsear payload querymanager: {e}")

        def on_response(resp):
            nonlocal access_token, refresh_token, csrf
            url = resp.url
            if "cloud.looker.com" in url:
                captured.append(url)

            # Captura endpoint token si aparece
            if "/token" in url:
                try:
                    data = resp.json()
                    if isinstance(data, dict):
                        access_token = data.get("access_token", access_token)
                        refresh_token = data.get("refresh_token", refresh_token)
                        print("  → ✓ Capturé tokens desde /token")
                except Exception:
                    pass

        page.on("request", on_request)
        page.on("response", on_response)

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
        except:
            pass
        page.wait_for_timeout(2000)

        for attempt in range(6):
            url = page.url
            print(f"  → [{attempt}] URL: {url}")

            if "/landing" in url:
                print("  → En landing, buscando botón...")
                clicked = js_click_text(page, "Ir a Falabella Business Center") or js_click_text(page, "Business Center")
                print(f"  → Click landing: {'ok' if clicked else 'no'}")
                try:
                    page.wait_for_url(lambda u: "/landing" not in u, timeout=15000)
                except:
                    pass
                page.wait_for_timeout(2000)

            elif url == f"{PORTAL}/" or url.startswith(f"{PORTAL}/?"):
                print("  → En portal home")
                goto_market_insights_flow(page)
                print("  → Esperando requests de Looker...")
                deadline = time.time() + 30
                while time.time() < deadline:
                    if any("cloud.looker.com" in u for u in captured):
                        print("  → ✓ Ya hubo tráfico hacia Looker")
                        break
                    page.wait_for_timeout(1000)
                else:
                    raise RuntimeError("No se detectaron requests a cloud.looker.com después de abrir Ventas e inventario.")
                break

            else:
                page.wait_for_timeout(2000)

        print("  → Esperando Market Insights...")
        page.wait_for_timeout(4000)

        # Intenta dejar filtro en yesterday
        js_click_text(page, "Yesterday")
        page.wait_for_timeout(2500)

        # Esperar alguna request real del dashboard
        deadline = time.time() + 30
        while time.time() < deadline:
            if last_query_payload:
                break
            page.wait_for_timeout(1000)

        all_cookies = ctx.cookies()

        looker_cookies = {
            c["name"]: c["value"]
            for c in all_cookies
            if "looker" in c.get("domain", "").lower()
            or c["name"] in ("rack.session", "CSRF-TOKEN", "XSRF-TOKEN", "AUTH-MECHANISM-COOKIE")
        }

        csrf = (
            next((c["value"] for c in all_cookies if c["name"] == "CSRF-TOKEN"), "") or
            next((c["value"] for c in all_cookies if c["name"] == "XSRF-TOKEN"), "") or
            csrf
        )

        ctx.storage_state(path=str(storage_file))
        print(f"  → ✓ storage_state guardado en {storage_file}")
        print(f"  → URL final: {page.url}")

        browser.close()

    print(
        f"  ✓ Cookies: {len(looker_cookies)} | "
        f"CSRF: {'✓' if csrf else '✗'} | "
        f"session_id: {session_id or 'no capturado'} | "
        f"access_token: {'✓' if access_token else '✗'}"
    )

    return {
        "cookies": looker_cookies,
        "csrf": csrf,
        "access_token": access_token,
        "refresh_token": refresh_token,
        "session_id": session_id,
        "last_query_payload": last_query_payload,
    }

# ── Looker API ────────────────────────────────────────────────
class LookerClient:
    def __init__(self, cookies, csrf, session_id=""):
        self.session_id = session_id
        self.s = requests.Session()
        for k, v in cookies.items():
            self.s.cookies.set(k, v, domain="falabellacorp.cloud.looker.com")
        self.s.headers.update({
            "Accept": "*/*",
            "Accept-Encoding": "gzip, deflate, br",
            "Accept-Language": "es-419,es;q=0.9",
            "Content-Type": "application/json",
            "Origin": LOOKER_BASE,
            "Referer": f"{LOOKER_BASE}/embed/dashboards/{DASHBOARD_ID}",
            "Sec-Fetch-Dest": "empty",
            "Sec-Fetch-Mode": "cors",
            "Sec-Fetch-Site": "same-origin",
            "Sec-Fetch-Storage-Access": "active",
            "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/146.0.0.0 Safari/537.36",
            "x-csrf-token": csrf,
        })

    def _payload(self, cfg, fecha, proveedor):
        return {
            "plain_queries": [],
            "saved_queries": [{
                "element_id": cfg["element_id"],
                "filters": [{f"{VIEW}.fecha_date": fecha, f"{VIEW}.Proveedor": proveedor}],
                "generate_links": True, "path_prefix": "/explore",
                "server_table_calcs": False, "source": "dashboard",
                "sorts": cfg["sorts"], "query_timezone": "America/Santiago",
                "result_maker_id": cfg["result_maker_id"],
            }],
            "context": {
                "id": DASHBOARD_ID,
                "type": "dashboard",
                "session_id": self.session_id or f"py_{int(time.time())}"
            },
            "options": {"force_run": True, "streaming": True, "eager_poll": False, "enable_phases": False},
        }

    def _submit(self, payload):
        r = self.s.post(f"{LOOKER_BASE}/api/internal/querymanager/queries", json=payload, timeout=30)
        if r.status_code not in (200, 201, 202):
            print(f"  ✗ Error {r.status_code}: {r.text[:300]}"); return None
        d = r.json()
        if isinstance(d, list): return [i["id"] for i in d if i.get("id")]
        if isinstance(d, dict) and d.get("id"): return [d["id"]]
        return None

    def _poll(self, ids, label, max_wait=180):
        param = "&".join(f"ids%5B%5D={i}" for i in ids)
        url = f"{LOOKER_BASE}/api/internal/querymanager/queries?{param}&streaming=true"
        t0 = time.time()
        while time.time() - t0 < max_wait:
            r = self.s.get(url, timeout=30)
            if r.status_code != 200: time.sleep(3); continue
            d = r.json()
            if isinstance(d, list):
                if all(i.get("status") in ("complete", "error") for i in d):
                    print(f"\n  ✓ {label} listo en {time.time()-t0:.1f}s"); return d
                print(f"\r  ⏳ {label}... {time.time()-t0:.0f}s", end="", flush=True)
            elif isinstance(d, dict): return d
            time.sleep(2)
        print(f"\n  ✗ Timeout"); return None

    def _to_df(self, raw):
        rows = []
        for item in (raw if isinstance(raw, list) else [raw]):
            r = item.get("result") or item.get("data") or item
            if isinstance(r, dict): rows.extend(r.get("data") or r.get("rows") or [])
            elif isinstance(r, list): rows.extend(r)
        if not rows: return None
        flat = lambda row: {
            k: (v.get("rendered") if v.get("rendered") is not None else v.get("value"))
               if isinstance(v, dict) else v
            for k, v in row.items()
        }
        df = pd.DataFrame([flat(r) for r in rows])
        df.columns = [c.replace(f"{VIEW}.", "").replace(".", "_") for c in df.columns]
        return df

    def fetch(self, cfg, fecha, proveedor):
        print(f"\n{'─'*54}\n  📊 {cfg['label']}  |  📅 {fecha}  |  🏢 {proveedor or 'Todos'}\n{'─'*54}")
        ids = self._submit(self._payload(cfg, fecha, proveedor))
        if not ids: return None
        print(f"  ✓ Query enviada: {ids}")
        raw = self._poll(ids, cfg["label"])
        if not raw: return None
        df = self._to_df(raw)
        if df is None or df.empty: print("  ⚠️  Sin filas"); return None
        print(f"  ✓ {len(df)} filas × {len(df.columns)} columnas")
        return df

    @staticmethod
    def save(df, nombre, out="."):
        ts = datetime.now().strftime("%Y%m%d_%H%M")
        base = Path(out) / f"{nombre}_{ts}"
        df.to_csv(str(base) + ".csv", index=False, encoding="utf-8-sig")
        df.to_excel(str(base) + ".xlsx", index=False)
        print(f"  💾 {base}.csv + .xlsx  ({len(df)} filas)")
        print(f"  🔑 Cols: {list(df.columns)[:8]}{'...' if len(df.columns)>8 else ''}")

# ── Main ──────────────────────────────────────────────────────
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--fecha",     default="yesterday")
    ap.add_argument("--proveedor", default="")
    ap.add_argument("--solo",      choices=["ventas", "stock", "ambos"], default="ventas")
    ap.add_argument("--output",    default=".")
    ap.add_argument("--no-cache",  action="store_true", help="Ignorar cache y re-autenticar")
    args = ap.parse_args()

    print("""
╔══════════════════════════════════════════════════╗
║   Falabella B2B Extractor v5                     ║
╚══════════════════════════════════════════════════╝""")

    if not USER or not PASS:
        print("❌ Faltan FALABELLA_USER y FALABELLA_PASS en .env"); return

    print("\n🔐 Autenticando...")
    cached = None if args.no_cache else load_cache()
    if cached:
        cookies = cached.get("cookies", {})
        csrf = cached.get("csrf", "")
        session_id = cached.get("session_id", "")
    else:
        auth_data = get_looker_auth()
        cookies = auth_data.get("cookies", {})
        csrf = auth_data.get("csrf", "")
        session_id = auth_data.get("session_id", "")
        if cookies and csrf:
            save_cache(auth_data)

    if not cookies:
        print("\n❌ No se obtuvieron cookies de Looker.")
        print("   Prueba con FALABELLA_HEADLESS=0 para ver el browser en vivo.")
        return

    print("  ✅ Auth OK\n")
    client = LookerClient(cookies, csrf, session_id=session_id)
    res = {}

    if args.solo in ("ventas", "ambos"):
        df = client.fetch(VENTAS, args.fecha, args.proveedor)
        if df is not None:
            client.save(df, "ventas_falabella", args.output)
            res["ventas"] = df

    if args.solo in ("stock", "ambos"):
        df = client.fetch(STOCK, args.fecha, args.proveedor)
        if df is not None:
            client.save(df, "stock_falabella", args.output)
            res["stock"] = df
        else:
            print("\n  ℹ️  Para stock: actualiza STOCK_CONFIG con el element_id correcto\n")

    print("\n╔══════════════════════════════════════════════════╗")
    print("║  ✅ Listo                                         ║")
    for n, d in res.items():
        print(f"║  {n:<10} {len(d):>6} filas                         ║")
    print("╚══════════════════════════════════════════════════╝\n")

if __name__ == "__main__":
    main()
