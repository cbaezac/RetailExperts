"""Extrae venta de marzo por SKU para cada cliente."""
import pandas as pd
from pathlib import Path

_ROOT        = Path(__file__).resolve().parent
CARPETA_DATA = _ROOT / "data" / "ventas"
MES          = 3
AÑO          = 2026
LOCAL        = "J511"       # None para todos los locales, ej: "J511" para uno solo
FECHA_DESDE  = "2026-03-20" # None para sin límite inferior
FECHA_HASTA  = "2026-03-26" # None para sin límite superior
OUT_CSV      = _ROOT / f"venta_marzo_{AÑO}{f'_{LOCAL}' if LOCAL else ''}.csv"

COLS_NUM = ["Venta Neta ($)", "Venta Unidades"]


def limpiar_numero(valor) -> float:
    if pd.isna(valor) or str(valor).strip() in ("", '""', "-"):
        return 0.0
    s = str(valor).strip().strip('"').replace(",", "")
    try:
        return float(s)
    except ValueError:
        return 0.0


def leer_csv(ruta: Path) -> pd.DataFrame:
    bom = ruta.read_bytes()[:2]
    enc = "utf-16" if bom in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    sep = ","
    try:
        muestra = ruta.read_text(encoding=enc).splitlines()[:3]
        if muestra and muestra[0].count(";") > muestra[0].count(","):
            sep = ";"
    except Exception:
        pass

    df = pd.read_csv(ruta, sep=sep, encoding=enc, dtype=str, keep_default_na=False)
    df.columns = df.columns.str.strip().str.strip('"')

    # Sacar fila de totales
    primera = df.columns[0]
    df = df[df[primera].str.strip().str.lower() != "total"].copy()

    # Filtrar por fecha
    df["_fecha"] = pd.to_datetime(df["Fecha"], dayfirst=True, errors="coerce")
    mask = (df["_fecha"].dt.month == MES) & (df["_fecha"].dt.year == AÑO)
    if FECHA_DESDE:
        mask &= df["_fecha"] >= pd.Timestamp(FECHA_DESDE)
    if FECHA_HASTA:
        mask &= df["_fecha"] <= pd.Timestamp(FECHA_HASTA)
    df = df[mask].copy()
    df = df.drop(columns=["_fecha"])

    # Filtrar local si se especificó
    if LOCAL and "Local ID" in df.columns:
        df = df[df["Local ID"].str.strip() == LOCAL].copy()

    if df.empty:
        return pd.DataFrame()

    for col in COLS_NUM:
        if col in df.columns:
            df[col] = df[col].apply(limpiar_numero)

    df.insert(0, "Cliente", ruta.stem)
    return df


def main():
    csvs = sorted(CARPETA_DATA.glob("*.csv"))
    if not csvs:
        print(f"Sin CSVs en {CARPETA_DATA}")
        return

    partes = []
    for ruta in csvs:
        df = leer_csv(ruta)
        if df.empty:
            print(f"  ⚠ {ruta.stem}: sin datos en marzo {AÑO}")
            continue

        cols_group = ["Cliente", "Artículo ID", "Artículo"]
        cols_group = [c for c in cols_group if c in df.columns]
        cols_num   = [c for c in COLS_NUM if c in df.columns]

        df_sku = df.groupby(cols_group, as_index=False)[cols_num].sum()
        df_sku[cols_num] = df_sku[cols_num].round(0).astype(int)
        partes.append(df_sku)
        print(f"  ✓ {ruta.stem}: {len(df_sku):,} SKUs")

    if not partes:
        print("Sin datos para marzo.")
        return

    resultado = pd.concat(partes, ignore_index=True)
    resultado = resultado.sort_values(["Cliente", "Venta Neta ($)"], ascending=[True, False])
    resultado.to_csv(OUT_CSV, index=False, encoding="utf-8-sig")
    print(f"\nGuardado: {OUT_CSV} ({len(resultado):,} filas)")


if __name__ == "__main__":
    main()
