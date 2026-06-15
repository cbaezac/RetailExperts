"""
Consolidador — Cencosud DataSharing

Lee los datos ya descargados (ventas, maestra EAN, stock) y produce:
  • pareto_consolidado.csv  — Pareto 80/20 por local enriquecido con EAN
  • pareto_resumen.csv      — Resumen estadístico del Pareto
  • pareto_con_stock.csv    — Pareto cruzado con stock actual
  • stock_lu_transito.csv   — Stock reducido (local, artículo, LU, tránsito)

Uso:
    python consolidar.py
"""
import re
import sys
import pandas as pd
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT))

import pareto_80_20
from scrapers.stock import normalizar_stock


# ── Helpers ───────────────────────────────────────────────

def _norm_col(s: str) -> str:
    s = s.strip().lower()
    s = s.replace("á","a").replace("é","e").replace("í","i").replace("ó","o").replace("ú","u")
    s = s.replace("°","o")
    s = re.sub(r"\s+", " ", s)
    return s


def _export_stock_minimal(source_csv: Path, out_csv: Path):
    if not source_csv.exists():
        print(f"  ⚠️  No existe {source_csv.name}, omitiendo CSV reducido.")
        return
    df = pd.read_csv(source_csv, dtype=str)
    wanted = ["local id", "articulo id", "stock lu", "stock transito"]
    cols_norm = {c: _norm_col(c) for c in df.columns}
    ordered = []
    for key in wanted:
        for col, norm in cols_norm.items():
            if norm == key:
                ordered.append(col)
                break
    if not ordered:
        print("  ⚠️  No encontré columnas de stock para el CSV reducido.")
        return
    out = df[ordered].copy()
    out.columns = ["local id", "articulo id", "stock lu", "stock transito"][:len(out.columns)]
    out.to_csv(out_csv, index=False, encoding="utf-8-sig")
    print(f"  ✓ stock_lu_transito.csv — {len(out):,} filas")


# ── Cruce con stock ───────────────────────────────────────

def _cruzar_stock(df_pareto: pd.DataFrame) -> pd.DataFrame:
    """Lee data/stock/stock_*.csv y cruza con el pareto."""
    carpeta = _ROOT / "data" / "stock"
    archivos = sorted(carpeta.glob("stock_*.csv"))

    if not archivos:
        print("  ⚠️  Sin CSVs de stock en data/stock/ — corre stock.py primero")
        df_pareto["Stock LU"]       = 0
        df_pareto["Stock Tránsito"] = 0
        df_pareto["UnCaja"]         = 0
        return df_pareto

    frames = []
    for ruta in archivos:
        nombre = ruta.stem.replace("stock_", "")
        try:
            df_raw   = pd.read_csv(ruta, dtype=str)
            df_stock = normalizar_stock(df_raw)

            df_cli = df_pareto[df_pareto["Cliente"].str.lower() == nombre.lower()].copy()
            if df_cli.empty:
                continue

            for col in ("Local ID", "Artículo ID"):
                df_cli[col]   = df_cli[col].apply(
                    lambda x: str(int(float(x))) if str(x).replace(".","").isdigit() else str(x).strip()
                )
                df_stock[col] = df_stock[col].astype(str).str.strip()

            df_merged = df_cli.merge(
                df_stock[["Local ID", "Artículo ID", "Stock LU", "Stock Tránsito", "UnCaja"]],
                on=["Local ID", "Artículo ID"],
                how="left",
            )
            df_merged["Stock LU"]       = df_merged["Stock LU"].fillna(0)
            df_merged["Stock Tránsito"] = df_merged["Stock Tránsito"].fillna(0)
            df_merged["UnCaja"]         = df_merged["UnCaja"].fillna(0)
            frames.append(df_merged)
            print(f"  ✓ {nombre}: {len(df_merged):,} filas cruzadas")

        except Exception as e:
            print(f"  ❌ Stock {nombre}: {e}")

    if not frames:
        print("  ⚠️  Sin cruces de stock generados")
        df_pareto["Stock LU"]       = 0
        df_pareto["Stock Tránsito"] = 0
        df_pareto["UnCaja"]         = 0
        return df_pareto

    return pd.concat(frames, ignore_index=True)


# ── Main ──────────────────────────────────────────────────

def main():
    # 1. Pareto 80/20 (lee ventas + EAN y genera pareto_consolidado.csv)
    print("── PARETO 80/20")
    pareto_80_20.main()

    ruta_pareto = _ROOT / "pareto_consolidado.csv"
    if not ruta_pareto.exists():
        print("  ❌ pareto_consolidado.csv no generado — ¿corriste ventas.py?")
        return

    df_pareto = pd.read_csv(ruta_pareto, dtype=str, encoding="utf-8-sig")
    df_pareto.columns = [str(c).strip() for c in df_pareto.columns]

    faltantes = {"Cliente", "Local ID", "Artículo ID"} - set(df_pareto.columns)
    if faltantes:
        print(f"  ❌ Pareto sin columnas requeridas: {faltantes}")
        return

    # 2. Cruzar con stock
    print("\n── STOCK × PARETO")
    df_final = _cruzar_stock(df_pareto)

    ruta_out = _ROOT / "pareto_con_stock.csv"
    df_final.to_csv(ruta_out, index=False, encoding="utf-8-sig")
    print(f"  ✓ pareto_con_stock.csv — {len(df_final):,} filas")

    # 3. CSV stock reducido
    _export_stock_minimal(ruta_out, _ROOT / "stock_lu_transito.csv")

    print("\n  Archivos generados:")
    print("  • pareto_consolidado.csv")
    print("  • pareto_resumen.csv")
    print("  • pareto_con_stock.csv")
    print("  • stock_lu_transito.csv")


if __name__ == "__main__":
    main()
