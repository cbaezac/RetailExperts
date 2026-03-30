import argparse
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


def add_time_features(df: pd.DataFrame) -> pd.DataFrame:
    df = df.copy()
    df["day_of_week"] = df["fecha"].dt.dayofweek
    df["is_weekend"] = df["day_of_week"].isin([5, 6]).astype(int)
    df["day_of_month"] = df["fecha"].dt.day
    df["week_of_year"] = df["fecha"].dt.isocalendar().week.astype(int)
    return df


def add_lag_features(
    df: pd.DataFrame,
    lags: List[int],
    group_cols: Optional[List[str]] = None,
) -> pd.DataFrame:
    df = df.copy()
    if group_cols is None:
        group_cols = ["producto_id", "local_id"]
    for lag in lags:
        df[f"lag_{lag}"] = (
            df.groupby(group_cols)["ventas"].shift(lag).astype(float)
        )
    return df


def add_rolling_features(
    df: pd.DataFrame,
    windows: List[int],
    group_cols: Optional[List[str]] = None,
) -> pd.DataFrame:
    df = df.copy()
    if group_cols is None:
        group_cols = ["producto_id", "local_id"]
    for window in windows:
        df[f"rolling_mean_{window}"] = df.groupby(group_cols)["ventas"].transform(
            lambda s: s.shift(1).rolling(window).mean()
        ).astype(float)
        df[f"rolling_std_{window}"] = df.groupby(group_cols)["ventas"].transform(
            lambda s: s.shift(1).rolling(window).std()
        ).astype(float)
    return df


def make_supervised_dataset(
    df: pd.DataFrame,
    lags: Optional[List[int]] = None,
    windows: Optional[List[int]] = None,
) -> pd.DataFrame:
    """
    Create supervised dataset for high rotation series.

    - Adds time features
    - Adds lag and rolling features
    - Avoids leakage by shifting before rolling
    """
    if lags is None:
        lags = [1, 7, 14]
    if windows is None:
        windows = [7, 14]

    out = add_time_features(df)
    out = add_lag_features(out, lags)
    out = add_rolling_features(out, windows)

    return out


@dataclass
class SegmentThresholds:
    # Nivel de venta
    min_avg_daily_regular: float = 1.0
    min_avg_daily_low_regular: float = 0.2
    min_days_with_sales: int = 5

    # Intermitencia
    min_pct_days_with_sales_regular: float = 0.6
    min_pct_days_with_sales_low_regular: float = 0.3
    max_adi_regular: float = 1.5
    max_adi_low_regular: float = 2.5
    max_days_since_last_sale: int = 60

    # Variabilidad
    max_cv2_regular: float = 1.0
    max_cv2_low_regular: float = 4.0
    max_cv2_intermitente: float = 6.0
    max_cv_nonzero_intermitente: float = 2.5

    # Ultra escasa / lumpy
    min_events_ultra: int = 2
    max_pct_days_with_sales_ultra: float = 0.1

    eps: float = 1e-8


def compute_series_profile(
    df_series: pd.DataFrame,
    thresholds: Optional[SegmentThresholds] = None,
    exclude_closed: bool = True,
) -> Dict[str, float]:
    if thresholds is None:
        thresholds = SegmentThresholds()

    if exclude_closed and "is_closed" in df_series.columns:
        df_series = df_series[df_series["is_closed"] != 1]

    sales = df_series["ventas"].astype(float).values
    n = len(sales)
    nonzero = sales > 0
    nonzero_count = int(nonzero.sum())

    total = float(np.nansum(sales)) if n else 0.0
    avg_daily = float(np.nanmean(sales)) if n else 0.0
    avg_weekly = avg_daily * 7.0

    pct_days_with_sales = nonzero_count / n if n else 0.0
    pct_days_zero = 1.0 - pct_days_with_sales if n else 1.0

    adi = (n / nonzero_count) if nonzero_count > 0 else np.inf
    if nonzero_count > 0:
        last_sale_idx = np.where(nonzero)[0][-1]
        days_since_last = n - 1 - last_sale_idx
    else:
        days_since_last = n

    std = float(np.nanstd(sales)) if n else 0.0
    cv = std / max(avg_daily, thresholds.eps)
    cv2 = cv ** 2

    sales_nz = sales[nonzero]
    std_nz = float(np.nanstd(sales_nz)) if nonzero_count > 0 else 0.0
    mean_nz = float(np.nanmean(sales_nz)) if nonzero_count > 0 else 0.0
    cv_nz = std_nz / max(mean_nz, thresholds.eps) if nonzero_count > 0 else np.inf

    # CV² de la demanda no-cero (Syntetos-Boylan usa este, no el cv2 global)
    cv2_nz = float(cv_nz ** 2)

    # Clasificacion Syntetos-Boylan (cuadrante ADI x CV²_nonzero)
    adi_val = float(adi) if not np.isinf(float(adi)) else 9999.0
    if nonzero_count == 0:
        sb_class = "sin_demanda"
    elif adi_val < 1.32 and cv2_nz < 0.49:
        sb_class = "smooth"
    elif adi_val >= 1.32 and cv2_nz < 0.49:
        sb_class = "intermitente"
    elif adi_val < 1.32 and cv2_nz >= 0.49:
        sb_class = "erratica"
    else:
        sb_class = "lumpy"

    # Estacionalidad binaria: ratio max/min de probabilidad de venta por dia de semana
    ratio_prob_dow = 1.0
    if "fecha" in df_series.columns and n >= 14:
        df_dow = df_series.copy()
        df_dow["dow"] = df_dow["fecha"].dt.dayofweek
        df_dow["tiene_venta"] = (df_dow["ventas"] > 0).astype(int)
        prob_dow = df_dow.groupby("dow")["tiene_venta"].mean()
        if len(prob_dow) > 1 and prob_dow.max() > 0:
            ratio_prob_dow = float(prob_dow.max() / max(float(prob_dow.min()), thresholds.eps))

    return {
        "promedio_diario": avg_daily,
        "promedio_semanal": avg_weekly,
        "total_vendido": total,
        "dias_con_venta": nonzero_count,
        "pct_dias_con_venta": pct_days_with_sales,
        "pct_dias_cero": pct_days_zero,
        "ADI": float(adi),
        "dias_desde_ultima_venta": float(days_since_last),
        "std": std,
        "cv": float(cv),
        "cv2": float(cv2),
        "std_no_cero": std_nz,
        "cv_no_cero": float(cv_nz),
        "cv2_no_cero": cv2_nz,
        "clase_syntetos_boylan": sb_class,
        "ratio_prob_dow": float(ratio_prob_dow),
        "n_obs": float(n),
    }


def classify_profile(
    profile: Dict[str, float],
    thresholds: Optional[SegmentThresholds] = None,
) -> Tuple[str, str]:
    if thresholds is None:
        thresholds = SegmentThresholds()

    avg_daily = profile["promedio_diario"]
    pct_sales = profile["pct_dias_con_venta"]
    adi = profile["ADI"]
    cv2 = profile["cv2"]
    cv_nz = profile["cv_no_cero"]
    days_since_last = profile["dias_desde_ultima_venta"]
    events = int(profile["dias_con_venta"])

    # Ultra escasa / lumpy: muy pocos eventos o demasiada irregularidad
    if (
        events <= thresholds.min_events_ultra
        or pct_sales <= thresholds.max_pct_days_with_sales_ultra
        or cv2 >= thresholds.max_cv2_intermitente * 2
        or days_since_last > thresholds.max_days_since_last_sale
    ):
        reason = "ultra_escasa_o_lumpy por muy baja frecuencia o alta irregularidad"
        return "ultra_escasa_o_lumpy", reason

    # Regular: alta continuidad e irregularidad baja
    if (
        avg_daily >= thresholds.min_avg_daily_regular
        and pct_sales >= thresholds.min_pct_days_with_sales_regular
        and adi <= thresholds.max_adi_regular
        and cv2 <= thresholds.max_cv2_regular
    ):
        reason = "regular por continuidad alta y baja variabilidad"
        return "regular", reason

    # Baja regular: vende poco pero con continuidad suficiente
    if (
        avg_daily >= thresholds.min_avg_daily_low_regular
        and pct_sales >= thresholds.min_pct_days_with_sales_low_regular
        and adi <= thresholds.max_adi_low_regular
        and cv2 <= thresholds.max_cv2_low_regular
    ):
        reason = "baja_regular por continuidad moderada y nivel bajo"
        return "baja_regular", reason

    # Intermitente: ceros frecuentes, pero magnitud no extremadamente caotica
    if cv2 <= thresholds.max_cv2_intermitente and cv_nz <= thresholds.max_cv_nonzero_intermitente:
        reason = "intermitente por alta intermitencia y variabilidad acotada"
        return "intermitente", reason

    # Caso por defecto
    reason = "ultra_escasa_o_lumpy por variabilidad extrema o señal insuficiente"
    return "ultra_escasa_o_lumpy", reason


def build_series_profile(
    df: pd.DataFrame,
    thresholds: Optional[SegmentThresholds] = None,
    exclude_closed: bool = True,
) -> pd.DataFrame:
    if thresholds is None:
        thresholds = SegmentThresholds()

    rows = []
    for (producto_id, local_id), df_series in df.groupby(["producto_id", "local_id"]):
        profile = compute_series_profile(df_series, thresholds, exclude_closed=exclude_closed)
        group, reason = classify_profile(profile, thresholds)
        row = {
            "producto_id": producto_id,
            "local_id": local_id,
            **profile,
            "grupo_demanda": group,
            "segment_reason": reason,
        }
        rows.append(row)
    return pd.DataFrame(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Generacion de features")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    df = pd.read_csv(args.input, parse_dates=["fecha"])
    df_feat = make_supervised_dataset(df)
    df_feat.to_csv(args.output, index=False)


if __name__ == "__main__":
    main()
