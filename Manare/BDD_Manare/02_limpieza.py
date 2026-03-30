import argparse
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple, Set

import numpy as np
import pandas as pd


@dataclass
class ColumnMap:
    fecha: str = "fecha"
    producto_id: str = "producto_id"
    local_id: str = "local_id"
    ventas: str = "ventas"
    marca: Optional[str] = None
    categoria: Optional[str] = None
    precio: Optional[str] = None
    stock: Optional[str] = None


REQUIRED_COLS = ["fecha", "producto_id", "local_id", "ventas"]
OPTIONAL_COLS = ["marca", "categoria", "precio", "stock"]


def _validate_column_map(colmap: ColumnMap) -> None:
    missing = [c for c in REQUIRED_COLS if getattr(colmap, c) is None]
    if missing:
        raise ValueError(f"ColumnMap missing required fields: {missing}")


def _rename_columns(df: pd.DataFrame, colmap: ColumnMap) -> pd.DataFrame:
    mapping = {
        colmap.fecha: "fecha",
        colmap.producto_id: "producto_id",
        colmap.local_id: "local_id",
        colmap.ventas: "ventas",
    }
    for opt in OPTIONAL_COLS:
        value = getattr(colmap, opt)
        if value is not None:
            mapping[value] = opt
    return df.rename(columns=mapping)


def _parse_dates(df: pd.DataFrame) -> pd.DataFrame:
    df["fecha"] = pd.to_datetime(df["fecha"], errors="coerce")
    return df


def _coerce_sales_to_numeric(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    sales = df["ventas"].astype(str).str.strip()
    sales = sales.str.replace(".", "", regex=False)
    sales = sales.str.replace(",", ".", regex=False)
    sales = sales.str.replace("(", "-", regex=False).str.replace(")", "", regex=False)
    sales = sales.replace({"": np.nan, "nan": np.nan, "None": np.nan})
    df["ventas"] = pd.to_numeric(sales, errors="coerce")
    return df


def _aggregate_duplicates(df: pd.DataFrame) -> pd.DataFrame:
    agg_dict = {"ventas": "sum"}
    for opt in OPTIONAL_COLS:
        if opt in df.columns:
            agg_dict[opt] = "first"
    return (
        df.groupby(["fecha", "producto_id", "local_id"], as_index=False)
        .agg(agg_dict)
    )


def _complete_calendar(df: pd.DataFrame) -> pd.DataFrame:
    all_series = df[["producto_id", "local_id"]].drop_duplicates()
    min_date = df["fecha"].min()
    max_date = df["fecha"].max()
    calendar = pd.date_range(min_date, max_date, freq="D")

    all_series["key"] = 1
    cal_df = pd.DataFrame({"fecha": calendar})
    cal_df["key"] = 1
    full = all_series.merge(cal_df, on="key").drop(columns=["key"])

    merged = full.merge(
        df,
        on=["producto_id", "local_id", "fecha"],
        how="left",
        validate="one_to_one",
    )
    merged["ventas"] = merged["ventas"].fillna(0).astype(float)

    return merged


def _load_closures(path: str) -> pd.DataFrame:
    closures = pd.read_csv(path)
    if "fecha" not in closures.columns:
        raise ValueError("El archivo de cierres debe tener columna 'fecha'")
    closures["fecha"] = pd.to_datetime(closures["fecha"], errors="coerce")
    closures = closures.dropna(subset=["fecha"])
    return closures


def apply_closures(df: pd.DataFrame, closures_path: Optional[str]) -> pd.DataFrame:
    df = df.copy()
    df["is_closed"] = 0
    if not closures_path:
        return df

    closures = _load_closures(closures_path)
    if "local_id" not in closures.columns:
        closures["local_id"] = np.nan
    if "producto_id" not in closures.columns:
        closures["producto_id"] = np.nan

    date_only = closures[closures["local_id"].isna() & closures["producto_id"].isna()]
    date_local = closures[closures["local_id"].notna() & closures["producto_id"].isna()]
    date_product = closures[closures["producto_id"].notna() & closures["local_id"].isna()]
    date_product_local = closures[closures["local_id"].notna() & closures["producto_id"].notna()]

    if not date_only.empty:
        date_set: Set[pd.Timestamp] = set(date_only["fecha"].unique())
        df.loc[df["fecha"].isin(date_set), "is_closed"] = 1

    if not date_local.empty:
        closure_set = set(zip(date_local["fecha"], date_local["local_id"]))
        mask = list(zip(df["fecha"], df["local_id"]))
        df.loc[pd.Series(mask).isin(closure_set).values, "is_closed"] = 1

    if not date_product.empty:
        closure_set = set(zip(date_product["fecha"], date_product["producto_id"]))
        mask = list(zip(df["fecha"], df["producto_id"]))
        df.loc[pd.Series(mask).isin(closure_set).values, "is_closed"] = 1

    if not date_product_local.empty:
        closure_set = set(
            zip(
                date_product_local["fecha"],
                date_product_local["producto_id"],
                date_product_local["local_id"],
            )
        )
        mask = list(zip(df["fecha"], df["producto_id"], df["local_id"]))
        df.loc[pd.Series(mask).isin(closure_set).values, "is_closed"] = 1
    return df


def _read_csv_robust(path_csv: str, skiprows: Optional[List[int]] = None) -> pd.DataFrame:
    encodings = ["utf-8-sig", "utf-16", "latin-1"]
    last_error = None
    for enc in encodings:
        try:
            return pd.read_csv(path_csv, encoding=enc, low_memory=False, skiprows=skiprows)
        except Exception as e:
            last_error = e
    if last_error:
        raise last_error
    return pd.read_csv(path_csv, skiprows=skiprows)


def clean_sales_data(
    path_csv: str,
    colmap: ColumnMap,
    drop_invalid_dates: bool = True,
    closures_path: Optional[str] = None,
    skiprows: Optional[List[int]] = None,
) -> pd.DataFrame:
    """
    Read, clean and standardize daily sales data.

    - Rename columns based on ColumnMap
    - Parse dates
    - Aggregate duplicates by date-product-local
    - Complete calendar and fill missing sales with 0
    - Mark closed days with is_closed = 1 (if closures_path provided)
    """
    _validate_column_map(colmap)
    df = _read_csv_robust(path_csv, skiprows=skiprows)
    df = _rename_columns(df, colmap)

    missing_cols = [c for c in REQUIRED_COLS if c not in df.columns]
    if missing_cols:
        raise ValueError(f"Missing required columns after mapping: {missing_cols}")

    df = _parse_dates(df)
    df = _coerce_sales_to_numeric(df)
    if drop_invalid_dates:
        df = df.dropna(subset=["fecha"])

    df = _aggregate_duplicates(df)
    df = _complete_calendar(df)
    df = apply_closures(df, closures_path)

    df = df.sort_values(["producto_id", "local_id", "fecha"])
    df.reset_index(drop=True, inplace=True)
    return df


def _build_colmap_from_args(args: argparse.Namespace) -> ColumnMap:
    return ColumnMap(
        fecha=args.col_fecha,
        producto_id=args.col_producto,
        local_id=args.col_local,
        ventas=args.col_ventas,
        marca=args.col_marca,
        categoria=args.col_categoria,
        precio=args.col_precio,
        stock=args.col_stock,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Limpieza de ventas retail")
    parser.add_argument("--input", required=True, help="Ruta al CSV de ventas")
    parser.add_argument("--output", required=True, help="Ruta de salida CSV")
    parser.add_argument("--closures", default=None, help="CSV con fechas de cierre")
    parser.add_argument("--col-fecha", default="Fecha")
    parser.add_argument("--col-producto", default="Artículo ID")
    parser.add_argument("--col-local", default="Local ID")
    parser.add_argument("--col-ventas", default="Venta Unidades")
    parser.add_argument("--col-marca", default=None)
    parser.add_argument("--col-categoria", default=None)
    parser.add_argument("--col-precio", default=None)
    parser.add_argument("--col-stock", default=None)
    parser.add_argument("--skiprows", default="1", help="Filas a omitir (ej: 1 o 1,2)")
    args = parser.parse_args()

    colmap = _build_colmap_from_args(args)
    if args.skiprows:
        skiprows = [int(x) for x in str(args.skiprows).split(",") if x.strip() != ""]
    else:
        skiprows = None
    df = clean_sales_data(args.input, colmap, closures_path=args.closures, skiprows=skiprows)
    df.to_csv(args.output, index=False)


if __name__ == "__main__":
    main()
