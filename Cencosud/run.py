"""
Pipeline completo — Cencosud DataSharing

Orden de ejecución:
  1. Ventas      → data/ventas/{marca}.csv
  2. Maestra EAN → data/maestra_ean.csv
  3. Stock       → data/stock/stock_{marca}.csv
  4. Consolidar  → pareto_consolidado.csv + pareto_resumen.csv
                   pareto_con_stock.csv + stock_lu_transito.csv

Uso:
    python run.py
"""
import asyncio
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT))

from clientes import CLIENTES
from scrapers import ventas, maestra, stock
import consolidar


def _separador(titulo: str):
    print(f"\n{'─'*50}")
    print(f"  {titulo}")
    print(f"{'─'*50}")


async def main():
    print("=" * 50)
    print("  PIPELINE CENCOSUD DATASHARING")
    print(f"  {__import__('datetime').datetime.now().strftime('%d/%m/%Y %H:%M')}")
    print(f"  Clientes: {len(CLIENTES)}")
    print("=" * 50)

    # 1. Ventas
    _separador("VENTAS (últimas 8 semanas)")
    await ventas.run(CLIENTES)

    # 2. Maestra EAN
    _separador("MAESTRA PRODUCTO (EAN)")
    await maestra.run(CLIENTES)

    # 3. Stock
    _separador("STOCK")
    await stock.run(CLIENTES)

    # 4. Consolidar
    _separador("CONSOLIDAR")
    consolidar.main()

    print(f"\n{'='*50}")
    print("  COMPLETADO")
    print(f"{'='*50}")


if __name__ == "__main__":
    asyncio.run(main())
