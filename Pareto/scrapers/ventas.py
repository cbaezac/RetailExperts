"""Scraper de ventas — Cencosud DataSharing (Ventas por Artículo)."""
import asyncio
import httpx
from datetime import datetime, timedelta
from pathlib import Path

_ROOT       = Path(__file__).resolve().parent.parent
CARPETA_OUT = _ROOT / "data" / "ventas"

BASE_URL             = "https://cencosud.cloud.microstrategy.com/MicroStrategyLibrary"
API                  = f"{BASE_URL}/api"
DOC_ID               = "D9CB94AF4B843F6B2BBFF8971CA09E6A"
VIZ_ID               = "W5B421449ED8140B2894A0AB79CFA1CFD"
SELECTOR_COLUMNAS_ID = "WD9B34C2511D84351A144E47F97EC0403"
SEMANAS_DEFAULT      = 8


# ── Utilidades ────────────────────────────────────────────

def _calcular_fechas(semanas: int) -> tuple[str, str]:
    hoy          = datetime.today()
    lunes_actual = hoy - timedelta(days=hoy.weekday())
    fecha_fin    = lunes_actual - timedelta(days=1)
    fecha_inicio = lunes_actual - timedelta(weeks=semanas)
    return fecha_inicio.strftime("%d/%m/%Y"), fecha_fin.strftime("%d/%m/%Y")


def _normalizar_fecha(fecha_str: str, plantilla) -> str:
    dt = datetime.strptime(fecha_str, "%d/%m/%Y")
    if isinstance(plantilla, str) and "T" in plantilla:
        return f"{dt.strftime('%Y-%m-%d')}T{plantilla.split('T', 1)[1]}"
    return fecha_str


def _construir_answers(prompt: dict, valor: str):
    """Si el campo answers ya es un string, devuelve el valor directo; si no, lista de dicts."""
    if isinstance(prompt.get("answers"), str):
        return valor
    return [{"value": valor}]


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


async def _aplicar_prompts(client, token, project_id, instance_id, fecha_ini, fecha_fin):
    hdrs = {"X-MSTR-AuthToken": token, "X-MSTR-ProjectID": project_id,
            "Content-Type": "application/json"}

    # Intentar primero endpoint /documents/, con fallback a /dossiers/
    prompts = None
    resp = await client.get(
        f"{API}/documents/{DOC_ID}/instances/{instance_id}/prompts", headers=hdrs)
    if resp.status_code == 200:
        prompts = resp.json()
    else:
        resp2 = await client.get(
            f"{API}/dossiers/{DOC_ID}/instances/{instance_id}", headers=hdrs)
        if resp2.status_code == 200:
            prompts = resp2.json().get("promptsInfo", {}).get("prompts", [])

    if not prompts:
        return

    respuestas = []
    for p in prompts:
        nombre    = (p.get("name") or "").lower()
        pid       = p.get("key") or p.get("id") or ""
        tipo      = p.get("type") or "VALUE"
        plantilla = p.get("defaultAnswer") or p.get("answers")
        data_type = (p.get("dataType") or "").upper()
        es_fecha  = data_type == "DATE" or "fecha" in nombre or "date" in nombre
        if es_fecha and any(k in nombre for k in ("inicial", "inicio", "from", "start")):
            valor = _normalizar_fecha(fecha_ini, plantilla)
            respuestas.append({"key": pid, "type": tipo,
                               "answers": _construir_answers(p, valor)})
        elif es_fecha and any(k in nombre for k in ("final", "fin", "to", "end")):
            valor = _normalizar_fecha(fecha_fin, plantilla)
            respuestas.append({"key": pid, "type": tipo,
                               "answers": _construir_answers(p, valor)})
    if respuestas:
        await client.put(
            f"{API}/documents/{DOC_ID}/instances/{instance_id}/prompts/answers",
            headers=hdrs, json={"prompts": respuestas})


async def _crear_instancia(client, token, project_id, fecha_ini, fecha_fin) -> str:
    hdrs = {"X-MSTR-AuthToken": token, "X-MSTR-ProjectID": project_id,
            "Content-Type": "application/json"}
    resp = await client.post(f"{API}/dossiers/{DOC_ID}/instances", headers=hdrs, json={})
    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Instancia ({resp.status_code})")
    data = resp.json()
    iid  = data.get("mid") or data.get("instanceId") or data.get("id")
    if not iid:
        raise RuntimeError("Sin instanceId")
    await _aplicar_prompts(client, token, project_id, iid, fecha_ini, fecha_fin)
    return iid


def _buscar_selector(data: dict):
    selector_meta = selector_elems = None
    stack = [data]
    while stack:
        actual = stack.pop()
        if isinstance(actual, dict):
            if actual.get("k") == SELECTOR_COLUMNAS_ID:
                if isinstance(actual.get("elms"), list):
                    selector_elems = actual
                if actual.get("ck") and actual.get("ckey"):
                    selector_meta = actual
            if actual.get("ckey") == SELECTOR_COLUMNAS_ID and actual.get("ck"):
                selector_meta = actual
            stack.extend(actual.values())
        elif isinstance(actual, list):
            stack.extend(actual)
    return selector_meta, selector_elems


async def _aplicar_selector(client, token, project_id, instance_id):
    hdrs = {"X-MSTR-AuthToken": token, "X-MSTR-ProjectID": project_id,
            "Content-Type": "application/json", "Accept": "application/json"}
    endpoint = (f"{API}/dossier/{DOC_ID}/instance/{instance_id}"
                f"/page/K53--K46/instance/{instance_id}?selectors={SELECTOR_COLUMNAS_ID}")
    resp = await client.get(endpoint, headers=hdrs)
    if resp.status_code == 202:
        for _ in range(30):
            await asyncio.sleep(0.5)
            resp = await client.get(endpoint, headers=hdrs)
            if resp.status_code != 202:
                break
    if resp.status_code != 200:
        raise RuntimeError(f"Selector GET ({resp.status_code})")
    data = resp.json()
    selector_meta, selector_elems = _buscar_selector(data)
    if not selector_meta or not selector_elems:
        raise RuntimeError("Selector de columnas no encontrado")
    COLS = ["Fecha", "Local ID", "Artículo ID", "Comuna", "Local",
            "Sección", "Rubro", "Sub Rubro", "Categoría", "Artículo"]
    sep    = "\u001e"
    valores = {elm["n"]: elm["v"] for elm in selector_elems.get("elms", [])
               if elm.get("n") in COLS and elm.get("v")}
    for req in ("Fecha", "Local ID", "Artículo ID"):
        if req not in valores:
            raise RuntimeError(f"Columna requerida '{req}' no encontrada en selector")
    cols_activas = [c for c in COLS if c in valores]
    payload = {
        "pageState": {"siblingsPageKeys": [], "widgetState": {"actions": [{
            "act":            "setSelectorElements",
            "keyContext":     selector_meta.get("ck"),
            "ctlKey":         selector_meta.get("ckey", SELECTOR_COLUMNAS_ID),
            "elemList":       sep.join(valores[c] for c in cols_activas),
            "isVisualization": False,
            "include":        bool(selector_meta.get("include", True)),
            "tks":            selector_meta.get("tks", VIZ_ID),
        }]}},
        "manipulationFlags": 0,
    }
    resp2 = await client.put(endpoint, headers=hdrs, json=payload)
    if resp2.status_code not in (200, 204):
        raise RuntimeError(f"Selector PUT ({resp2.status_code})")
    await client.get(endpoint, headers=hdrs)


async def _descargar_csv(client, token, project_id, instance_id) -> bytes:
    hdrs = {"X-MSTR-AuthToken": token, "X-MSTR-ProjectID": project_id,
            "Content-Type": "application/json", "Accept": "application/octet-stream"}
    resp = await client.post(
        f"{API}/documents/{DOC_ID}/instances/{instance_id}/visualizations/{VIZ_ID}/csv",
        headers=hdrs,
        json={"displayAttributeForms": False, "separator": ",", "trimSpace": False},
        timeout=120,
    )
    if resp.status_code != 200:
        raise RuntimeError(f"CSV ({resp.status_code})")
    return resp.content


async def _logout(client, token):
    try:
        await client.post(f"{API}/auth/logout", headers={"X-MSTR-AuthToken": token})
    except Exception:
        pass


# ── Orquestador por cliente ───────────────────────────────

async def _procesar(cliente: dict, fecha_ini: str, fecha_fin: str) -> bool:
    token  = None
    nombre = cliente["nombre"]
    async with httpx.AsyncClient(verify=True, timeout=60, follow_redirects=True) as client:
        try:
            token      = await _login(client, cliente["usuario"], cliente["clave"])
            project_id = await _project_id(client, token)
            instance_id = await _crear_instancia(client, token, project_id, fecha_ini, fecha_fin)
            await _aplicar_selector(client, token, project_id, instance_id)
            csv_bytes = await _descargar_csv(client, token, project_id, instance_id)
            enc    = "utf-16" if csv_bytes[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
            header = csv_bytes.decode(enc, errors="ignore").splitlines()[0]
            if "Local ID" not in header or "Artículo ID" not in header:
                raise RuntimeError("CSV sin columnas requeridas")
            CARPETA_OUT.mkdir(parents=True, exist_ok=True)
            (CARPETA_OUT / f"{nombre}.csv").write_bytes(csv_bytes)
            print(f"  ✓ {nombre}")
            return True
        except Exception as e:
            print(f"  ❌ {nombre}: {e}")
            return False
        finally:
            if token:
                await _logout(client, token)


# ── Función principal ────────────────────────────────────

async def run(clientes: list[dict], semanas: int = SEMANAS_DEFAULT) -> list[str]:
    """Descarga CSVs de ventas. Retorna lista de marcas exitosas."""
    fecha_ini, fecha_fin = _calcular_fechas(semanas)
    print(f"  Período: {fecha_ini} → {fecha_fin} ({semanas} semanas)")
    exitosos = []
    for cliente in clientes:
        ok = await _procesar(cliente, fecha_ini, fecha_fin)
        if ok:
            exitosos.append(cliente["nombre"])
    return exitosos


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(_ROOT))
    from clientes import CLIENTES
    asyncio.run(run(CLIENTES))
