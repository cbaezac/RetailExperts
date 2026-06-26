"""
Capturador de red para portal Tottus B2B.

Uso:
    python3 falabella/tottus_network_probe.py --url "https://URL_DEL_PORTAL"

Flujo:
  1. Se abre Chromium con Playwright.
  2. Haz login y navega hasta la tabla/reporte que te interesa.
  3. Filtra o descarga como lo haria el scraper lento.
  4. Vuelve a la terminal y presiona Enter.

El script guarda:
  - falabella/network_captures/tottus_network_YYYYMMDD_HHMMSS.jsonl
  - falabella/network_captures/tottus_network_YYYYMMDD_HHMMSS_summary.txt
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path
from urllib.parse import urlparse

from playwright.async_api import async_playwright


ROOT = Path(__file__).resolve().parent
OUT_DIR = ROOT / "network_captures"
MAX_BODY_CHARS = 8000

INTERESTING_RESOURCE_TYPES = {"xhr", "fetch", "document"}
INTERESTING_CONTENT_TYPES = (
    "application/json",
    "text/csv",
    "application/csv",
    "application/vnd.ms-excel",
    "application/octet-stream",
)

SENSITIVE_HEADERS = {
    "authorization",
    "cookie",
    "set-cookie",
    "x-csrf-token",
    "x-xsrf-token",
    "csrf-token",
}

SENSITIVE_URL_PARTS = (
    "/login-actions/authenticate",
    "/protocol/openid-connect/token",
)

SENSITIVE_BODY_KEYS = (
    "access_token",
    "refresh_token",
    "id_token",
    "password=",
)


def clean_headers(headers: dict[str, str]) -> dict[str, str]:
    return {
        key: ("<redacted>" if key.lower() in SENSITIVE_HEADERS else value)
        for key, value in headers.items()
    }


def short_body(text: str) -> str:
    if len(text) <= MAX_BODY_CHARS:
        return text
    return text[:MAX_BODY_CHARS] + "\n<truncated>"


def redact_body(url: str, body: str | None) -> str | None:
    if body is None:
        return None
    lowered_url = url.lower()
    lowered_body = body.lower()
    if any(part in lowered_url for part in SENSITIVE_URL_PARTS):
        return "<redacted>"
    if any(key in lowered_body for key in SENSITIVE_BODY_KEYS):
        return "<redacted>"
    return body


def looks_interesting(url: str, resource_type: str, content_type: str = "") -> bool:
    parsed = urlparse(url)
    path = parsed.path.lower()
    if resource_type in INTERESTING_RESOURCE_TYPES:
        return True
    if any(content_type.startswith(kind) for kind in INTERESTING_CONTENT_TYPES):
        return True
    return any(token in path for token in ("/api/", "graphql", "download", "export", ".csv", ".xlsx"))


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", required=True, help="URL inicial del portal Tottus B2B")
    parser.add_argument("--headless", action="store_true", help="Corre sin ventana visible")
    parser.add_argument("--save-storage", action="store_true", help="Guarda cookies/storage de sesion; contiene secretos")
    args = parser.parse_args()

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    jsonl_path = OUT_DIR / f"tottus_network_{stamp}.jsonl"
    summary_path = OUT_DIR / f"tottus_network_{stamp}_summary.txt"

    records: list[dict] = []
    request_payloads: dict[str, str | None] = {}

    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=args.headless)
        context = await browser.new_context(accept_downloads=True)
        page = await context.new_page()

        def on_request(request):
            try:
                request_payloads[request.url] = request.post_data
            except Exception:
                request_payloads[request.url] = None

        async def on_response(response):
            request = response.request
            content_type = response.headers.get("content-type", "")
            if not looks_interesting(response.url, request.resource_type, content_type):
                return

            body_text = ""
            if any(content_type.startswith(kind) for kind in INTERESTING_CONTENT_TYPES):
                try:
                    body_text = redact_body(response.url, short_body(await response.text())) or ""
                except Exception:
                    body_text = "<binary or unavailable>"

            record = {
                "ts": datetime.now().isoformat(timespec="seconds"),
                "method": request.method,
                "status": response.status,
                "resource_type": request.resource_type,
                "url": response.url,
                "request_headers": clean_headers(await request.all_headers()),
                "response_headers": clean_headers(response.headers),
                "post_data": redact_body(request.url, request_payloads.get(request.url)),
                "response_preview": body_text,
            }
            records.append(record)
            with jsonl_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, ensure_ascii=False) + "\n")

        page.on("request", on_request)
        page.on("response", lambda response: asyncio.create_task(on_response(response)))

        print(f"Abriendo: {args.url}")
        print("Haz login/navega hasta el reporte. Cuando termines, vuelve aqui y presiona Enter.")
        await page.goto(args.url, wait_until="domcontentloaded", timeout=60000)
        await asyncio.to_thread(input, "Presiona Enter para cerrar y generar resumen...")

        if args.save_storage:
            await context.storage_state(path=str(OUT_DIR / f"tottus_storage_{stamp}.json"))
        await browser.close()

    by_host: dict[str, int] = {}
    for record in records:
        host = urlparse(record["url"]).netloc
        by_host[host] = by_host.get(host, 0) + 1

    candidates = [
        r for r in records
        if r["status"] < 400 and (
            "/api/" in urlparse(r["url"]).path.lower()
            or "graphql" in r["url"].lower()
            or "download" in r["url"].lower()
            or "export" in r["url"].lower()
            or r["response_preview"].lstrip().startswith(("{", "["))
        )
    ]

    with summary_path.open("w", encoding="utf-8") as fh:
        fh.write(f"Total llamadas capturadas: {len(records)}\n\n")
        fh.write("Hosts:\n")
        for host, count in sorted(by_host.items(), key=lambda item: item[1], reverse=True):
            fh.write(f"  {count:4d}  {host}\n")
        fh.write("\nCandidatos API/export:\n")
        for r in candidates[:80]:
            fh.write(f"  {r['status']} {r['method']} {r['url']}\n")

    print(f"\nGuardado JSONL: {jsonl_path}")
    print(f"Guardado resumen: {summary_path}")


if __name__ == "__main__":
    asyncio.run(main())
