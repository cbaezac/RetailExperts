"""Scraper de Maestra Producto — obtiene Artículo ID → Código EAN."""
import asyncio
import json
import io
import httpx
import pandas as pd
from datetime import datetime
from pathlib import Path

_ROOT       = Path(__file__).resolve().parent.parent
CARPETA_OUT = _ROOT / "data"

BASE_URL       = "https://cencosud.cloud.microstrategy.com/MicroStrategyLibrary"
API            = f"{BASE_URL}/api"
DOC_ID         = "D2ACE6BF70423E85CA4A839C7C2A493E"
VIZ_ID         = "W46362A3171484F19A235AA0576DA446E"

COLS_EAN = ["Código EAN", "Codigo EAN", "EAN", "Cod EAN", "Cod. EAN"]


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
    respuestas = []
    for p in prompts:
        pid  = p.get("key") or p.get("id") or ""
        tipo = (p.get("type") or "VALUE").upper()
        if tipo == "ELEMENTS":
            answers = []
        elif tipo == "EXPRESSION":
            answers = {}
        else:
            default = p.get("defaultAnswer")
            if default not in (None, "", [], {}):
                answers = default if isinstance(default, list) else [{"value": str(default)}]
            else:
                answers = [{"value": ""}]
        respuestas.append({"key": pid, "type": tipo, "answers": answers})
    resp2 = await client.put(
        f"{API}/documents/{DOC_ID}/instances/{instance_id}/prompts/answers",
        headers=hdrs, json={"prompts": respuestas})
    if resp2.status_code not in (200, 204):
        raise RuntimeError(f"Prompts ({resp2.status_code}): {resp2.text[:200]}")


async def _descargar_csv(client, token, project_id, instance_id) -> bytes | None:
    hdrs = {"X-MSTR-AuthToken": token, "X-MSTR-ProjectID": project_id,
            "Content-Type": "application/json", "Accept": "application/octet-stream"}
    resp = await client.post(
        f"{API}/documents/{DOC_ID}/instances/{instance_id}/visualizations/{VIZ_ID}/csv",
        headers=hdrs,
        json={"displayAttributeForms": False, "separator": ",", "trimSpace": False},
        timeout=120,
    )
    return resp.content if resp.status_code == 200 else None


async def _logout(client, token):
    try:
        await client.post(f"{API}/auth/logout", headers={"X-MSTR-AuthToken": token})
    except Exception:
        pass


# ── Parseo del CSV ────────────────────────────────────────

def _col_ean(header: str) -> str | None:
    for c in COLS_EAN:
        if c in header:
            return c
    return None


def _csv_a_df(csv_bytes: bytes) -> pd.DataFrame:
    enc = "utf-16" if csv_bytes[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    return pd.read_csv(io.BytesIO(csv_bytes), encoding=enc, dtype=str, keep_default_na=False)


def _procesar_csv(csv_bytes: bytes) -> pd.DataFrame | None:
    enc    = "utf-16" if csv_bytes[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    header = csv_bytes.decode(enc, errors="ignore").splitlines()[0]
    col_ean = _col_ean(header)
    if not col_ean or ("Artículo ID" not in header and "Articulo ID" not in header):
        return None
    df = _csv_a_df(csv_bytes)
    df.columns = df.columns.str.strip().str.strip('"')
    if "Articulo ID" in df.columns and "Artículo ID" not in df.columns:
        df = df.rename(columns={"Articulo ID": "Artículo ID"})
    if col_ean != "Código EAN":
        df = df.rename(columns={col_ean: "Código EAN"})
    primera = df.columns[0]
    df = df[df[primera].str.strip().str.lower() != "total"].copy()
    df = df[["Artículo ID", "Código EAN"]].copy()
    df["Artículo ID"] = df["Artículo ID"].astype(str).str.strip().str.lstrip("0")
    df["Código EAN"]  = df["Código EAN"].astype(str).str.strip()
    return df[df["Artículo ID"] != ""].drop_duplicates(subset=["Artículo ID"])


# ── Orquestador por cliente ───────────────────────────────

async def _obtener_ean(cliente: dict) -> pd.DataFrame | None:
    token  = None
    nombre = cliente["nombre"]
    async with httpx.AsyncClient(verify=True, timeout=60, follow_redirects=True) as client:
        try:
            token      = await _login(client, cliente["usuario"], cliente["clave"])
            project_id = await _project_id(client, token)
            instance_id = await _crear_instancia(client, token, project_id)
            csv_bytes   = await _descargar_csv(client, token, project_id, instance_id)
            if csv_bytes is None:
                raise RuntimeError("Sin respuesta del VIZ_ID configurado")
            df = _procesar_csv(csv_bytes)
            if df is None or df.empty:
                raise RuntimeError("CSV sin columnas Artículo ID / Código EAN")
            print(f"  ✓ {nombre}: {len(df)} artículos con EAN")
            return df
        except Exception as e:
            print(f"  ❌ {nombre}: {e}")
            return None
        finally:
            if token:
                await _logout(client, token)


# ── Función principal ────────────────────────────────────

async def run(clientes: list[dict]) -> bool:
    """Descarga Maestra EAN. Retorna True si tuvo éxito con al menos un cliente."""
    frames: list[pd.DataFrame] = []
    for cliente in clientes:
        df = await _obtener_ean(cliente)
        if df is not None and not df.empty:
            frames.append(df)
    if not frames:
        print("  ❌ Sin datos EAN de ningún cliente")
        return False
    df_final = pd.concat(frames, ignore_index=True).drop_duplicates(subset=["Artículo ID"])
    CARPETA_OUT.mkdir(parents=True, exist_ok=True)
    ruta = CARPETA_OUT / "maestra_ean.csv"
    df_final.to_csv(ruta, index=False, encoding="utf-8-sig")
    print(f"  ✓ {len(df_final)} artículos únicos → {ruta.name}")
    return True


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(_ROOT))
    from clientes import CLIENTES
    asyncio.run(run(CLIENTES))
