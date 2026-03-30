import os
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


@dataclass
class Config:
    # Entradas
    path_master_locales: str = "Maestra Locales (1).csv"
    path_master_productos: str = "Maestra Producto (1).csv"
    path_forecast: str = "output/forecast.csv"
    output_dir: str = "output"

    # Columnas clave en maestros (configurable)
    master_local_col: str = "Cod Local"
    master_product_col: str = "Cod Producto"
    master_product_raw_col: str = "Artículo ID"
    master_product_strip_leading_zeros: bool = True
    master_local_raw_col: str = "Local"
    master_local_regex: str = r"^\s*([A-Za-z]+\d+)"

    # Columnas en forecast
    forecast_local_col: str = "local_id"
    forecast_product_col: str = "producto_id"
    forecast_value_col: str = "forecast"
    forecast_date_col: str = "fecha_forecast"

    # Lectura CSV
    csv_delimiter: str = ","

    # Rellenos
    fill_missing_forecast_with_zero: bool = True
    fill_missing_group: str = "sin_forecast"
    fill_missing_model: str = "sin_modelo"

    add_avg_daily: bool = True
    horizon_days: int = 7

    # Prefijos para evitar colisiones
    prefix_local: str = "local_"
    prefix_prod: str = "prod_"


def _read_file(path: str, delimiter: str = ";") -> pd.DataFrame:
    path_obj = Path(path)
    if not path_obj.exists():
        raise FileNotFoundError(f"No existe el archivo: {path}")

    if path_obj.suffix.lower() in {".xlsx", ".xls"}:
        df = pd.read_excel(path_obj)
    else:
        encodings = ["utf-8-sig", "utf-16", "latin-1"]
        last_error = None
        for enc in encodings:
            try:
                df = pd.read_csv(path_obj, sep=delimiter, low_memory=False, encoding=enc)
                if df.shape[1] == 1 and df.columns[0].count(",") > 2:
                    df = pd.read_csv(path_obj, sep=",", low_memory=False, encoding=enc)
                if df.shape[1] == 1 and df.columns[0].count(";") > 2:
                    df = pd.read_csv(path_obj, sep=";", low_memory=False, encoding=enc)
                return df
            except Exception as e:
                last_error = e
        if last_error:
            raise last_error
        df = pd.read_csv(path_obj, sep=delimiter, low_memory=False)
    return df


def _clean_columns(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df.columns = [str(c).strip().strip('"').strip("'") for c in df.columns]
    return df


def _make_unique_columns(cols: List[str]) -> List[str]:
    seen: Dict[str, int] = {}
    new_cols: List[str] = []
    for c in cols:
        if c not in seen:
            seen[c] = 0
            new_cols.append(c)
        else:
            seen[c] += 1
            new_cols.append(f"{c}__dup{seen[c]}")
    return new_cols


def _normalize_key_series(s: pd.Series, upper: bool = False) -> pd.Series:
    s = s.astype(str).str.strip()
    s = s.str.replace(r"\.0$", "", regex=True)
    s = s.replace({"nan": np.nan, "None": np.nan})
    if upper:
        s = s.str.upper()
    return s


def _build_key(df: pd.DataFrame, local_col: str, prod_col: str, upper_local: bool = False) -> pd.Series:
    local = _normalize_key_series(df[local_col], upper=upper_local)
    prod = _normalize_key_series(df[prod_col], upper=False)
    return local.fillna("") + "/" + prod.fillna("")


def _validate_duplicates(df: pd.DataFrame, key_col: str, label: str) -> None:
    dup_count = df.duplicated(subset=[key_col]).sum()
    if dup_count > 0:
        print(f"[WARN] {label}: {dup_count} llaves duplicadas en {key_col}")


def _summarize_forecast(
    df_forecast: pd.DataFrame,
    cfg: Config,
) -> pd.DataFrame:
    df = df_forecast.copy()
    df[cfg.forecast_value_col] = pd.to_numeric(df[cfg.forecast_value_col], errors="coerce").fillna(0.0)
    df[cfg.forecast_date_col] = pd.to_datetime(df[cfg.forecast_date_col], errors="coerce")

    df["Llave"] = _build_key(df, cfg.forecast_local_col, cfg.forecast_product_col, upper_local=True)

    agg_dict = {
        cfg.forecast_value_col: "sum",
        cfg.forecast_date_col: "count",
    }
    if "grupo_demanda" in df.columns:
        agg_dict["grupo_demanda"] = "first"
    if "modelo_usado" in df.columns:
        agg_dict["modelo_usado"] = "first"
    if "stock_minimo_7d" in df.columns:
        agg_dict["stock_minimo_7d"] = "first"

    resumen = (
        df.groupby([cfg.forecast_local_col, cfg.forecast_product_col, "Llave"], as_index=False)
        .agg(agg_dict)
        .rename(
            columns={
                cfg.forecast_value_col: "Forecast_7d",
                cfg.forecast_date_col: "Dias_forecasteados",
            }
        )
    )

    if cfg.add_avg_daily:
        resumen["Forecast_promedio_dia"] = resumen["Forecast_7d"] / resumen["Dias_forecasteados"].replace(0, np.nan)
        resumen["Forecast_promedio_dia"] = resumen["Forecast_promedio_dia"].fillna(0.0)

    return resumen


def _prepare_daily_forecast(
    df_forecast: pd.DataFrame,
    cfg: Config,
) -> pd.DataFrame:
    """Retorna el forecast a nivel diario (7 filas por combo) con columna Llave."""
    df = df_forecast.copy()
    df[cfg.forecast_value_col] = pd.to_numeric(df[cfg.forecast_value_col], errors="coerce").fillna(0.0)
    df[cfg.forecast_date_col] = pd.to_datetime(df[cfg.forecast_date_col], errors="coerce")
    df["Llave"] = _build_key(df, cfg.forecast_local_col, cfg.forecast_product_col, upper_local=True)
    return df


def build_local_producto_master(
    master_locales: pd.DataFrame,
    master_productos: pd.DataFrame,
    cfg: Config,
) -> pd.DataFrame:
    local = master_locales.copy()
    prod = master_productos.copy()

    local = _clean_columns(local)
    prod = _clean_columns(prod)

    local.columns = _make_unique_columns(list(local.columns))
    prod.columns = _make_unique_columns(list(prod.columns))

    # Derivar codigo local desde columna cruda si corresponde
    if cfg.master_local_col not in local.columns:
        if cfg.master_local_raw_col in local.columns:
            local[cfg.master_local_col] = (
                local[cfg.master_local_raw_col]
                .astype(str)
                .str.extract(cfg.master_local_regex, expand=False)
            )
        else:
            raise ValueError(
                f"No existe la columna local en maestro locales: {cfg.master_local_col}. "
                f"Columnas disponibles: {list(local.columns)}"
            )
    if cfg.master_product_col not in prod.columns:
        if cfg.master_product_raw_col in prod.columns:
            prod[cfg.master_product_col] = prod[cfg.master_product_raw_col].astype(str).str.strip()
            if cfg.master_product_strip_leading_zeros:
                prod[cfg.master_product_col] = prod[cfg.master_product_col].str.lstrip("0")
                prod[cfg.master_product_col] = prod[cfg.master_product_col].replace({"": np.nan})
        else:
            raise ValueError(f"No existe la columna producto en maestro productos: {cfg.master_product_col}")

    local = local.add_prefix(cfg.prefix_local)
    prod = prod.add_prefix(cfg.prefix_prod)

    local["__key"] = 1
    prod["__key"] = 1
    cross = local.merge(prod, on="__key", how="outer").drop(columns=["__key"])

    local_key_col = f"{cfg.prefix_local}{cfg.master_local_col}"
    prod_key_col = f"{cfg.prefix_prod}{cfg.master_product_col}"
    cross["Llave"] = _build_key(cross, local_key_col, prod_key_col, upper_local=True)

    return cross


def main() -> None:
    cfg = Config()

    # Leer maestros
    master_locales = _read_file(cfg.path_master_locales, delimiter=cfg.csv_delimiter)
    master_productos = _read_file(cfg.path_master_productos, delimiter=cfg.csv_delimiter)
    forecast = _read_file(cfg.path_forecast, delimiter=",")

    # Construir local_producto (cross join de todos los locales x productos)
    master = build_local_producto_master(master_locales, master_productos, cfg)
    _validate_duplicates(master, "Llave", "LOCAL_PRODUCTO")

    # ── Resumen 7d (1 fila por combo) ────────────────────────────────────────
    resumen = _summarize_forecast(forecast, cfg)
    _validate_duplicates(resumen, "Llave", "FORECAST_RESUMEN")

    final_resumen = master.merge(resumen, on="Llave", how="left")
    if cfg.fill_missing_forecast_with_zero:
        final_resumen["Forecast_7d"] = final_resumen["Forecast_7d"].fillna(0.0)
        if cfg.add_avg_daily:
            final_resumen["Forecast_promedio_dia"] = final_resumen["Forecast_promedio_dia"].fillna(0.0)
    if "grupo_demanda" in final_resumen.columns:
        final_resumen["grupo_demanda"] = final_resumen["grupo_demanda"].fillna(cfg.fill_missing_group)
    if "modelo_usado" in final_resumen.columns:
        final_resumen["modelo_usado"] = final_resumen["modelo_usado"].fillna(cfg.fill_missing_model)

    # ── Forecast diario (7 filas por combo con historial) ────────────────────
    daily = _prepare_daily_forecast(forecast, cfg)
    # Excluir local_id/producto_id del daily para no colisionar con columnas del master
    daily_cols = [c for c in daily.columns if c not in [cfg.forecast_local_col, cfg.forecast_product_col]]
    final_diario = master.merge(daily[daily_cols], on="Llave", how="left")
    if cfg.fill_missing_forecast_with_zero:
        final_diario[cfg.forecast_value_col] = final_diario[cfg.forecast_value_col].fillna(0.0)
    if "grupo_demanda" in final_diario.columns:
        final_diario["grupo_demanda"] = final_diario["grupo_demanda"].fillna(cfg.fill_missing_group)
    if "modelo_usado" in final_diario.columns:
        final_diario["modelo_usado"] = final_diario["modelo_usado"].fillna(cfg.fill_missing_model)

    # Agregar columnas local_id y producto_id limpias desde el master
    local_key_col = f"{cfg.prefix_local}{cfg.master_local_col}"
    prod_key_col = f"{cfg.prefix_prod}{cfg.master_product_col}"
    if local_key_col in final_diario.columns:
        final_diario["local_id"] = final_diario[local_key_col]
    if prod_key_col in final_diario.columns:
        final_diario["producto_id"] = final_diario[prod_key_col]

    # Outputs
    out_dir = Path(cfg.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    master.to_csv(out_dir / "local_producto.csv", index=False)
    resumen.to_csv(out_dir / "forecast_resumido_7d.csv", index=False)
    final_resumen.to_excel(out_dir / "local_producto_forecast.xlsx", index=False)
    final_resumen.to_csv(out_dir / "local_producto_forecast.csv", index=False)
    final_diario.to_csv(out_dir / "local_producto_forecast_diario.csv", index=False)

    # Validacion simple
    total_master = len(master)
    with_forecast = (final_resumen["Forecast_7d"] > 0).sum() if "Forecast_7d" in final_resumen.columns else 0
    no_match = total_master - with_forecast
    match_pct = (with_forecast / total_master * 100) if total_master else 0.0

    validation = pd.DataFrame(
        {
            "total_master": [total_master],
            "con_forecast": [with_forecast],
            "sin_forecast": [no_match],
            "match_pct": [match_pct],
        }
    )
    validation.to_csv(out_dir / "merge_validation.csv", index=False)

    print("[OK] local_producto.csv")
    print("[OK] forecast_resumido_7d.csv")
    print("[OK] local_producto_forecast.xlsx         (resumen 1 fila/combo)")
    print("[OK] local_producto_forecast_diario.csv   (diario 7 filas/combo)")
    print("[OK] merge_validation.csv")


if __name__ == "__main__":
    main()
