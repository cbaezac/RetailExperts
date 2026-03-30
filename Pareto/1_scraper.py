"""
╔══════════════════════════════════════════════════════════════════════╗
║      CENCOSUD DATASHARING - SCRAPER VÍA API REST                    ║
║      Sin browser. Sin Playwright. Solo Python + httpx.              ║
╚══════════════════════════════════════════════════════════════════════╝

INSTALACIÓN:
    pip install httpx pandas

USO (cada lunes):
    python 1_scraper.py
"""

import asyncio
import httpx
from datetime import datetime, timedelta
from pathlib import Path

from clientes import CLIENTES

# ════════════════════════════════════════════════════════
#  CONFIGURACIÓN
# ════════════════════════════════════════════════════════
SEMANAS     = 8
CARPETA_OUT = Path("./data")

BASE_URL = "https://cencosud.cloud.microstrategy.com/MicroStrategyLibrary"
API      = f"{BASE_URL}/api"

# IDs fijos del reporte "Ventas por Artículo" — confirmados en el portal
DOC_ID = "D9CB94AF4B843F6B2BBFF8971CA09E6A"
VIZ_ID = "W5B421449ED8140B2894A0AB79CFA1CFD"
SELECTOR_COLUMNAS_ID = "WD9B34C2511D84351A144E47F97EC0403"
# ════════════════════════════════════════════════════════


def calcular_fechas(semanas: int) -> tuple[str, str]:
    hoy          = datetime.today()
    lunes_actual = hoy - timedelta(days=hoy.weekday())
    fecha_fin    = lunes_actual - timedelta(days=1)
    fecha_inicio = lunes_actual - timedelta(weeks=semanas)
    return fecha_inicio.strftime("%d/%m/%Y"), fecha_fin.strftime("%d/%m/%Y")


def obtener_encabezado_csv(csv_bytes: bytes) -> str:
    if csv_bytes.startswith((b"\xff\xfe", b"\xfe\xff")):
        texto = csv_bytes.decode("utf-16", errors="ignore")
    else:
        texto = csv_bytes.decode("utf-8-sig", errors="ignore")
    return texto.splitlines()[0] if texto else ""


def csv_tiene_columnas_requeridas(csv_bytes: bytes) -> bool:
    header = obtener_encabezado_csv(csv_bytes)
    return "Local ID" in header and "Artículo ID" in header


# ─────────────────────────────────────────────────────────
#  PASO 1: LOGIN → authToken
# ─────────────────────────────────────────────────────────
async def login(client: httpx.AsyncClient, usuario: str, clave: str) -> str:
    resp = await client.post(
        f"{API}/auth/login",
        json={
            "username":        usuario,
            "password":        clave,
            "loginMode":       1,   # Standard
            "applicationType": 35,  # MicroStrategy Library
        },
        headers={"Content-Type": "application/json"},
    )
    if resp.status_code != 204:
        raise RuntimeError(f"Login falló ({resp.status_code}): {resp.text[:300]}")

    token = resp.headers.get("X-MSTR-AuthToken")
    if not token:
        raise RuntimeError("Login OK pero sin X-MSTR-AuthToken en headers")
    return token


# ─────────────────────────────────────────────────────────
#  PASO 2: OBTENER PROJECT ID dinámicamente
#  La API /api/projects retorna todos los proyectos del usuario
# ─────────────────────────────────────────────────────────
async def obtener_project_id(client: httpx.AsyncClient, token: str) -> str:
    resp = await client.get(
        f"{API}/projects",
        headers={"X-MSTR-AuthToken": token},
    )
    if resp.status_code != 200:
        raise RuntimeError(f"No se pudo obtener proyectos ({resp.status_code}): {resp.text[:300]}")

    proyectos = resp.json()
    if not proyectos:
        raise RuntimeError("El usuario no tiene proyectos disponibles")

    # Mostrar proyectos encontrados
    print(f"    → Proyectos disponibles: {[p.get('name','?') for p in proyectos]}")

    # Tomar el primer proyecto activo (status=0)
    for p in proyectos:
        if p.get("status", 0) == 0:
            project_id = p.get("id")
            print(f"    → Usando proyecto: {p.get('name')} ({project_id})")
            return project_id

    # Si ninguno tiene status=0, tomar el primero
    project_id = proyectos[0].get("id")
    print(f"    → Usando primer proyecto: {proyectos[0].get('name')} ({project_id})")
    return project_id


# ─────────────────────────────────────────────────────────
#  PASO 3: CREAR INSTANCIA DEL REPORTE con filtros de fecha
# ─────────────────────────────────────────────────────────
async def crear_instancia(client: httpx.AsyncClient, token: str,
                           project_id: str,
                           fecha_ini: str, fecha_fin: str) -> str:
    headers = {
        "X-MSTR-AuthToken": token,
        "X-MSTR-ProjectID":  project_id,
        "Content-Type":      "application/json",
    }

    # Crear instancia de dossier (compatible con endpoint /api/dossier/... para selectors)
    resp = await client.post(
        f"{API}/dossiers/{DOC_ID}/instances",
        headers=headers,
        json={},
    )

    if resp.status_code not in (200, 201):
        raise RuntimeError(f"Crear instancia falló ({resp.status_code}): {resp.text[:300]}")

    data = resp.json()
    instance_id = data.get("mid") or data.get("instanceId") or data.get("id")
    if not instance_id:
        raise RuntimeError(f"No se obtuvo instanceId. Respuesta: {data}")

    print(f"    ✓ Instancia creada: {instance_id[:16]}...")

    # Aplicar prompts de fecha
    await aplicar_prompts(
        client,
        token,
        project_id,
        instance_id,
        fecha_ini,
        fecha_fin,
    )

    return instance_id


# ─────────────────────────────────────────────────────────
#  PASO 3b: APLICAR FECHAS a la instancia creada
# ─────────────────────────────────────────────────────────
def normalizar_fecha_para_prompt(fecha_str: str, plantilla: str | None) -> str:
    """Ajusta DD/MM/YYYY al formato que espera cada prompt."""
    dt = datetime.strptime(fecha_str, "%d/%m/%Y")

    if isinstance(plantilla, str) and "T" in plantilla:
        fecha_iso = dt.strftime("%Y-%m-%d")
        return f"{fecha_iso}T{plantilla.split('T', 1)[1]}"

    return fecha_str


def construir_answers(prompt: dict, valor: str) -> str | list[dict]:
    if isinstance(prompt.get("answers"), str):
        return valor
    return [{"value": valor}]


async def aplicar_prompts(client: httpx.AsyncClient, token: str,
                          project_id: str, instance_id: str,
                          fecha_ini: str, fecha_fin: str):
    headers = {
        "X-MSTR-AuthToken": token,
        "X-MSTR-ProjectID":  project_id,
        "Content-Type":      "application/json",
    }

    # Obtener los prompts disponibles en esta instancia
    resp = await client.get(
        f"{API}/documents/{DOC_ID}/instances/{instance_id}/prompts",
        headers=headers,
    )

    prompts = []
    if resp.status_code == 200:
        prompts = resp.json()
    else:
        resp_alt = await client.get(
            f"{API}/dossiers/{DOC_ID}/instances/{instance_id}",
            headers=headers,
        )
        if resp_alt.status_code == 200:
            prompts = resp_alt.json().get("promptsInfo", [])
        else:
            print(f"    ⚠  No se pudieron obtener prompts ({resp.status_code}/{resp_alt.status_code}) — usando fechas por defecto")
            return

    if not prompts:
        print("    ⚠  Sin prompts — usando fechas por defecto del reporte")
        return

    print(f"    → Prompts encontrados: {len(prompts)}")

    # Construir respuestas para prompts de fecha
    respuestas = []
    for p in prompts:
        nombre_raw = p.get("name") or ""
        nombre = nombre_raw.lower()
        pid    = p.get("key") or p.get("id") or ""
        tipo   = p.get("type") or "VALUE"
        plantilla = p.get("defaultAnswer") or p.get("answers")

        data_type = (p.get("dataType") or "").upper()
        es_fecha = data_type == "DATE" or "fecha" in nombre or "date" in nombre

        if es_fecha and ("inicial" in nombre or "inicio" in nombre or "from" in nombre or "start" in nombre):
            valor_ini = normalizar_fecha_para_prompt(fecha_ini, plantilla)
            answers_ini = construir_answers(p, valor_ini)
            respuestas.append({"key": pid, "type": tipo, "answers": answers_ini})
            print(f"    → Fecha inicial ({nombre_raw}): {fecha_ini}")

        elif es_fecha and ("final" in nombre or "fin" in nombre or "to" in nombre or "end" in nombre):
            valor_fin = normalizar_fecha_para_prompt(fecha_fin, plantilla)
            answers_fin = construir_answers(p, valor_fin)
            respuestas.append({"key": pid, "type": tipo, "answers": answers_fin})
            print(f"    → Fecha final ({nombre_raw}): {fecha_fin}")

    if not respuestas:
        print("    ⚠  No se identificaron prompts configurables — usando valores por defecto")
        return

    # Enviar respuestas a los prompts
    resp2 = await client.put(
        f"{API}/documents/{DOC_ID}/instances/{instance_id}/prompts/answers",
        headers=headers,
        json={"prompts": respuestas},
    )

    if resp2.status_code in (200, 204):
        print(f"    ✓ Fechas aplicadas: {fecha_ini} → {fecha_fin}")
    else:
        print(f"    ⚠  No se pudieron aplicar fechas ({resp2.status_code}): {resp2.text[:200]}")


def _buscar_selector_columnas(data: dict) -> tuple[dict | None, dict | None]:
    selector_meta = None
    selector_elementos = None

    stack = [data]
    while stack:
        actual = stack.pop()
        if isinstance(actual, dict):
            if actual.get("k") == SELECTOR_COLUMNAS_ID:
                if isinstance(actual.get("elms"), list):
                    selector_elementos = actual
                if actual.get("ck") and actual.get("ckey"):
                    selector_meta = actual
            if actual.get("ckey") == SELECTOR_COLUMNAS_ID and actual.get("ck"):
                selector_meta = actual
            stack.extend(actual.values())
        elif isinstance(actual, list):
            stack.extend(actual)
    return selector_meta, selector_elementos


def _valor_elemento(selector: dict, nombre: str) -> str | None:
    for elm in selector.get("elms", []):
        if elm.get("n") == nombre:
            return elm.get("v")
    return None


async def aplicar_selector_columnas(client: httpx.AsyncClient, token: str,
                                    project_id: str, instance_id: str):
    headers = {
        "X-MSTR-AuthToken": token,
        "X-MSTR-ProjectID": project_id,
        "Content-Type": "application/json",
        "Accept": "application/json",
    }

    endpoint = (
        f"{API}/dossier/{DOC_ID}/instance/{instance_id}"
        f"/page/K53--K46/instance/{instance_id}?selectors={SELECTOR_COLUMNAS_ID}"
    )

    resp = await client.get(endpoint, headers=headers)
    if resp.status_code != 200:
        raise RuntimeError(f"No se pudo obtener selector de columnas ({resp.status_code}): {resp.text[:200]}")

    data = resp.json()
    selector_meta, selector_elementos = _buscar_selector_columnas(data)
    if not selector_meta or not selector_elementos:
        raise RuntimeError("No se encontró metadata/elementos del selector de columnas en la respuesta del dossier")

    valor_fecha = _valor_elemento(selector_elementos, "Fecha")
    valor_local = _valor_elemento(selector_elementos, "Local ID")
    valor_articulo = _valor_elemento(selector_elementos, "Artículo ID")
    if not (valor_fecha and valor_local and valor_articulo):
        raise RuntimeError("No se encontraron elementos Fecha/Local ID/Artículo ID en el selector")

    separador = "\u001e"
    elem_list = separador.join([valor_fecha, valor_local, valor_articulo])

    payload = {
        "pageState": {
            "siblingsPageKeys": [],
            "widgetState": {
                "actions": [
                    {
                        "act": "setSelectorElements",
                        "keyContext": selector_meta.get("ck"),
                        "ctlKey": selector_meta.get("ckey", SELECTOR_COLUMNAS_ID),
                        "elemList": elem_list,
                        "isVisualization": False,
                        "include": bool(selector_meta.get("include", True)),
                        "tks": selector_meta.get("tks", VIZ_ID),
                    }
                ]
            },
        },
        "manipulationFlags": 0,
    }

    resp2 = await client.put(endpoint, headers=headers, json=payload)
    if resp2.status_code not in (200, 204):
        raise RuntimeError(f"No se pudo aplicar selector de columnas ({resp2.status_code}): {resp2.text[:200]}")

    # Sync de estado (mismo patrón observado en navegador: PUT seguido de GET)
    resp3 = await client.get(endpoint, headers=headers)
    if resp3.status_code != 200:
        raise RuntimeError(f"Selector aplicado pero no se pudo sincronizar estado ({resp3.status_code}): {resp3.text[:200]}")

    print("    ✓ Selector aplicado: Fecha + Local ID + Artículo ID")


# ─────────────────────────────────────────────────────────
#  PASO 4: DESCARGAR CSV
# ─────────────────────────────────────────────────────────
async def descargar_csv(client: httpx.AsyncClient, token: str,
                         project_id: str, instance_id: str) -> bytes:
    headers = {
        "X-MSTR-AuthToken": token,
        "X-MSTR-ProjectID":  project_id,
        "Content-Type":      "application/json",
        "Accept":            "application/octet-stream",
    }

    url  = f"{API}/documents/{DOC_ID}/instances/{instance_id}/visualizations/{VIZ_ID}/csv"
    resp = await client.post(
        url,
        headers=headers,
        json={
            "displayAttributeForms": False,
            "separator": ",",
            "trimSpace": False,
        },
        timeout=120,
    )

    if resp.status_code != 200:
        raise RuntimeError(f"Descarga CSV falló ({resp.status_code}): {resp.text[:300]}")
    return resp.content


# ─────────────────────────────────────────────────────────
#  PASO 5: LOGOUT
# ─────────────────────────────────────────────────────────
async def logout(client: httpx.AsyncClient, token: str):
    try:
        await client.post(f"{API}/auth/logout",
                          headers={"X-MSTR-AuthToken": token})
    except Exception:
        pass


# ─────────────────────────────────────────────────────────
#  PROCESAR UN CLIENTE COMPLETO
# ─────────────────────────────────────────────────────────
async def procesar_cliente(cliente: dict, fecha_ini: str, fecha_fin: str) -> bool:
    nombre  = cliente["nombre"]
    usuario = cliente["usuario"]
    clave   = cliente["clave"]
    token   = None

    async with httpx.AsyncClient(verify=True, timeout=60,
                                  follow_redirects=True) as client:
        try:
            token      = await login(client, usuario, clave)
            print(f"    ✓ Login OK")

            project_id = await obtener_project_id(client, token)

            instance_id = await crear_instancia(client, token, project_id,
                                                 fecha_ini, fecha_fin)

            await aplicar_selector_columnas(client, token, project_id, instance_id)

            csv_bytes = await descargar_csv(client, token, project_id, instance_id)

            if not csv_tiene_columnas_requeridas(csv_bytes):
                raise RuntimeError("CSV API sin columnas 'Local ID' y 'Artículo ID' tras aplicar selector")

            print(f"    ✓ CSV descargado ({len(csv_bytes):,} bytes)")

            CARPETA_OUT.mkdir(parents=True, exist_ok=True)
            ruta = CARPETA_OUT / f"{nombre}.csv"
            ruta.write_bytes(csv_bytes)
            print(f"    ✓ Guardado: {ruta}")
            return True

        except Exception as e:
            print(f"    ❌ Error: {e}")
            return False

        finally:
            if token:
                await logout(client, token)


# ════════════════════════════════════════════════════════
#  MAIN
# ════════════════════════════════════════════════════════
async def main():
    print("=" * 60)
    print("  CENCOSUD DATASHARING — SCRAPER VÍA API REST")
    print(f"  {datetime.now().strftime('%A %d/%m/%Y %H:%M')}")
    print("=" * 60)

    if not CLIENTES:
        print("\n❌  Agrega clientes en clientes.py")
        return

    fecha_ini, fecha_fin = calcular_fechas(SEMANAS)
    print(f"\n📅  Período: {fecha_ini} → {fecha_fin} ({SEMANAS} semanas)")
    print(f"🏢  Marcas: {len(CLIENTES)}\n")

    exitosos = []
    fallidos = []

    for cliente in CLIENTES:
        nombre = cliente["nombre"]
        print(f"{'─'*50}")
        print(f"▶ {nombre}")
        ok = await procesar_cliente(cliente, fecha_ini, fecha_fin)
        (exitosos if ok else fallidos).append(nombre)

    print(f"\n{'='*60}")
    print(f"  ✅ Exitosos: {', '.join(exitosos) if exitosos else '—'}")
    if fallidos:
        print(f"  ❌ Fallidos: {', '.join(fallidos)}")
    print(f"  →  Siguiente paso: python 2_pareto.py")
    print(f"{'='*60}")


if __name__ == "__main__":
    asyncio.run(main())