"""Scraper de stock — Cencosud DataSharing. Lee el pareto consolidado y agrega columnas de stock."""
import asyncio
import json
import httpx
import pandas as pd
from datetime import datetime
from pathlib import Path

_ROOT       = Path(__file__).resolve().parent.parent
CARPETA_RAW = _ROOT / "data" / "stock"

BASE_URL          = "https://cencosud.cloud.microstrategy.com/MicroStrategyLibrary"
API               = f"{BASE_URL}/api"
DOC_ID            = "C86A5F30484EA5D89ACF2285DA6CA8D3"
VIZ_ID            = "W5B421449ED8140B2894A0AB79CFA1CFD"
PAGE_KEY_FALLBACK = "K53--K46"
MAX_ROWS          = 5000


# ── API helpers ───────────────────────────────────────────

async def _login(client: httpx.AsyncClient, usuario: str, clave: str) -> str:
    resp = await client.post(
        f"{API}/auth/login",
        json={"username": usuario, "password": clave,
              "loginMode": 1, "applicationType": 35},
        headers={"Content-Type": "application/json"},
    )
    if resp.status_code != 204:
        raise RuntimeError(f"Login falló ({resp.status_code})")
    token = resp.headers.get("X-MSTR-AuthToken")
    if not token:
        raise RuntimeError("Sin X-MSTR-AuthToken")
    return token


async def _project_id(client: httpx.AsyncClient, token: str) -> str:
    resp = await client.get(f"{API}/projects",
                            headers={"X-MSTR-AuthToken": token})
    if resp.status_code != 200:
        raise RuntimeError(f"Proyectos ({resp.status_code})")
    proyectos = resp.json()
    for p in proyectos:
        if p.get("status", 0) == 0:
            return p["id"]
    return proyectos[0]["id"]


async def _crear_instancia(client, token, project_id) -> str:
    hdrs = {"X-MSTR-AuthToken": token, "X-MSTR-ProjectID": project_id,
            "Content-Type": "application/json"}
    resp = await client.post(f"{API}/dossiers/{DOC_ID}/instances", headers=hdrs, json={})
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Instancia ({resp.status_code})")
    data = resp.json()
    iid  = data.get("mid") or data.get("instanceId") or data.get("id")
    if not iid:
        raise RuntimeError("Sin instanceId")
    await _responder_prompts(client, token, project_id, iid)
    return iid


async def _responder_prompts(client, token, project_id, instance_id):
    hdrs = {"X-MSTR-AuthToken": token, "X-MSTR-ProjectID": project_id,
            "Content-Type": "application/json"}
    resp = await client.get(
        f"{API}/documents/{DOC_ID}/instances/{instance_id}/prompts", headers=hdrs)
    if resp.status_code != 200:
        return
    prompts = resp.json()
    if not prompts:
        return
    hoy_str    = datetime.today().strftime("%d/%m/%Y")
    respuestas = []
    for p in prompts:
        pid     = p.get("key") or p.get("id") or ""
        tipo    = p.get("type") or "VALUE"
        default = p.get("defaultAnswer") or p.get("answers")
        if default not in (None, "", [], {}):
            answers = default if isinstance(default, list) else [{"value": default}]
        else:
            data_type = (p.get("dataType") or "").upper()
            nombre    = (p.get("name") or "").lower()
            es_fecha  = data_type == "DATE" or "fecha" in nombre or "date" in nombre
            answers   = [{"value": hoy_str if es_fecha else ""}]
        respuestas.append({"key": pid, "type": tipo, "answers": answers})
    await client.put(
        f"{API}/documents/{DOC_ID}/instances/{instance_id}/prompts/answers",
        headers=hdrs, json={"prompts": respuestas})


async def _page_key(client, token, project_id, instance_id) -> str:
    hdrs = {"X-MSTR-AuthToken": token, "X-MSTR-ProjectID": project_id,
            "Accept": "application/json"}
    resp = await client.get(
        f"{API}/dossiers/{DOC_ID}/instances/{instance_id}",
        headers=hdrs,
        params={"includeTOC": "true", "resultFlag": "3", "checkPrompted": "true"},
    )
    if resp.status_code != 200:
        return PAGE_KEY_FALLBACK
    chapters = resp.json().get("chapters") or []
    if chapters:
        pages = chapters[0].get("pages") or []
        if pages:
            key = pages[0].get("key") or pages[0].get("k")
            if key:
                return key
    return PAGE_KEY_FALLBACK


async def _logout(client, token):
    try:
        await client.post(f"{API}/auth/logout", headers={"X-MSTR-AuthToken": token})
    except Exception:
        pass


# ── Parseo del widget JSON ────────────────────────────────

def _buscar_viz(obj, viz_id: str):
    if isinstance(obj, dict):
        if obj.get("k") == viz_id and "gts" in obj and "gvs" in obj:
            return obj
        for v in obj.values():
            found = _buscar_viz(v, viz_id)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = _buscar_viz(v, viz_id)
            if found is not None:
                return found
    return None


def _parsear_widget(data: dict, viz_id: str) -> list[dict]:
    viz = _buscar_viz(data, viz_id)
    if viz is None:
        ruta_debug = CARPETA_RAW / "debug_widget.json"
        CARPETA_RAW.mkdir(parents=True, exist_ok=True)
        ruta_debug.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        raise ValueError(f"VIZ_ID {viz_id} no encontrado. Revisa {ruta_debug}")

    gts_row      = viz.get("gts", {}).get("row", [])
    attr_names   = {i: item.get("n", f"attr_{i}") for i, item in enumerate(gts_row)}
    elem_lookup  = {i: [e.get("n", "") for e in item.get("es", [])]
                    for i, item in enumerate(gts_row)}
    metric_names = {i: m.get("n", f"metric_{i}")
                    for i, m in enumerate(viz.get("gsi", {}).get("mx", []))}

    rhs_items = viz.get("ghs", {}).get("rhs", {}).get("items", [])
    gvs_items = viz.get("gvs", {}).get("items", [])
    registros = []

    for rhs_fila, gvs_fila in zip(rhs_items, gvs_items):
        row: dict = {}
        for item in rhs_fila.get("items", []):
            tui, idx = item.get("tui", -1), item.get("idx", -1)
            if tui >= 0 and idx >= 0 and tui in attr_names:
                es = elem_lookup.get(tui, [])
                row[attr_names[tui]] = es[idx] if idx < len(es) else ""
        for mitem in gvs_fila.get("items", []):
            mix = mitem.get("mix", -1)
            v   = mitem.get("v", "")
            if mix >= 0 and v != "" and mix in metric_names:
                row[metric_names[mix]] = v
        if row.get("Local ID") and row.get("Artículo ID"):
            registros.append(row)

    return registros


async def _descargar_widget(client, token, project_id, instance_id, page_key) -> pd.DataFrame:
    hdrs = {"X-MSTR-AuthToken": token, "X-MSTR-ProjectID": project_id,
            "Accept": "application/json"}
    url  = (f"{API}/dossier/{DOC_ID}/instance/{instance_id}"
            f"/page/{page_key}/instance/{instance_id}/widget/{VIZ_ID}")
    todos: list[dict] = []
    row_pos = 1

    while True:
        params = {"rowPosition": row_pos, "maxRows": MAX_ROWS,
                  "colPosition": -1, "maxColumns": -1, "sliceId": 1}
        resp = await client.get(url, headers=hdrs, params=params, timeout=300)
        if resp.status_code != 200:
            raise RuntimeError(f"Widget ({resp.status_code}): {resp.text[:200]}")
        data      = resp.json()
        registros = _parsear_widget(data, VIZ_ID)
        todos.extend(registros)
        if len(registros) < MAX_ROWS:
            break
        row_pos += MAX_ROWS

    if not todos:
        raise RuntimeError("Widget sin filas con Local ID + Artículo ID")
    return pd.DataFrame(todos)


# ── Normalización del DataFrame de stock ─────────────────

def _normalizar_stock(df: pd.DataFrame) -> pd.DataFrame:
    df.columns = [str(c).strip() for c in df.columns]
    for alias in ("Local", "ID Local", "Local Id"):
        if alias in df.columns and "Local ID" not in df.columns:
            df = df.rename(columns={alias: "Local ID"})

    def _resolver(candidates: list[str]) -> str:
        for c in candidates:
            if c in df.columns:
                return c
        for col in df.columns:
            col_n = col.lower().replace("á","a").replace("é","e").replace("í","i").replace("ó","o").replace("ú","u")
            if any(c.lower().replace("á","a").replace("é","e") in col_n for c in candidates):
                return col
        raise ValueError(f"Columna no encontrada entre {candidates}. Columnas: {list(df.columns)}")

    col_lu       = _resolver(["Stock LU", "Stock Lu", "Stock_LU"])
    col_transito = _resolver(["Stock Tránsito", "Stock Transito", "Stock_Transito"])
    col_uncaja   = _resolver(["UnCaja", "Un Caja", "Un_Caja"])

    df_out = df[["Local ID", "Artículo ID", col_lu, col_transito, col_uncaja]].copy()
    df_out = df_out.rename(columns={
        col_lu: "Stock LU",
        col_transito: "Stock Tránsito",
        col_uncaja: "UnCaja",
    })
    for col in ("Stock LU", "Stock Tránsito", "UnCaja"):
        df_out[col] = pd.to_numeric(
            df_out[col].astype(str).str.replace(",", ".", regex=False), errors="coerce"
        ).fillna(0)
    return df_out


# ── Orquestador por cliente ───────────────────────────────

async def _obtener_stock(cliente: dict) -> pd.DataFrame | None:
    token  = None
    nombre = cliente["nombre"]
    async with httpx.AsyncClient(verify=True, timeout=60, follow_redirects=True) as client:
        try:
            token       = await _login(client, cliente["usuario"], cliente["clave"])
            project_id  = await _project_id(client, token)
            instance_id = await _crear_instancia(client, token, project_id)
            page_key    = await _page_key(client, token, project_id, instance_id)
            df_raw      = await _descargar_widget(client, token, project_id, instance_id, page_key)
            CARPETA_RAW.mkdir(parents=True, exist_ok=True)
            df_raw.to_csv(CARPETA_RAW / f"stock_{nombre}.csv", index=False)
            df_stock = _normalizar_stock(df_raw)
            print(f"  ✓ {nombre}: {len(df_stock):,} filas de stock")
            return df_stock
        except Exception as e:
            print(f"  ❌ {nombre}: {e}")
            return None
        finally:
            if token:
                await _logout(client, token)


# ── Función principal ────────────────────────────────────

async def run(clientes: list[dict], ruta_pareto: Path) -> bool:
    """
    Lee el pareto consolidado, agrega stock y escribe pareto_con_stock.csv.
    Retorna True si generó el archivo.
    """
    if not ruta_pareto.exists():
        print(f"  ❌ Pareto no encontrado: {ruta_pareto}")
        return False

    df_pareto = pd.read_csv(ruta_pareto, dtype=str, encoding="utf-8-sig")
    df_pareto.columns = [str(c).strip() for c in df_pareto.columns]
    faltantes = {"Cliente", "Local ID", "Artículo ID"} - set(df_pareto.columns)
    if faltantes:
        print(f"  ❌ Pareto sin columnas: {faltantes}")
        return False

    frames: list[pd.DataFrame] = []

    for cliente in clientes:
        nombre = cliente["nombre"]
        df_stock = await _obtener_stock(cliente)

        df_cli = df_pareto[df_pareto["Cliente"].str.lower() == nombre.lower()].copy()
        if df_cli.empty:
            continue

        if df_stock is None:
            df_cli["Stock LU"]       = 0
            df_cli["Stock Tránsito"] = 0
            df_cli["UnCaja"]         = 0
            frames.append(df_cli)
            continue

        # Normalizar tipos antes del merge
        for col in ("Local ID", "Artículo ID"):
            df_cli[col]   = df_cli[col].apply(
                lambda x: str(int(x)) if isinstance(x, float) and not pd.isna(x) else str(x).strip())
            df_stock[col] = df_stock[col].astype(str).str.strip()

        df_merged = df_cli.merge(
            df_stock[["Local ID", "Artículo ID", "Stock LU", "Stock Tránsito", "UnCaja"]],
            on=["Local ID", "Artículo ID"], how="left")
        df_merged["Stock LU"]       = df_merged["Stock LU"].fillna(0)
        df_merged["Stock Tránsito"] = df_merged["Stock Tránsito"].fillna(0)
        df_merged["UnCaja"]         = df_merged["UnCaja"].fillna(0)
        frames.append(df_merged)

    if not frames:
        print("  ❌ Sin datos para generar pareto_con_stock.csv")
        return False

    df_final = pd.concat(frames, ignore_index=True)
    ruta_out = _ROOT / "pareto_con_stock.csv"
    df_final.to_csv(ruta_out, index=False, encoding="utf-8-sig")
    print(f"  ✓ {len(df_final):,} filas → {ruta_out.name}")
    return True


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(_ROOT))
    from clientes import CLIENTES
    asyncio.run(run(CLIENTES, _ROOT / "pareto_consolidado.csv"))
