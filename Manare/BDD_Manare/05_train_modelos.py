import argparse
import importlib.util
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

import numpy as np
import pandas as pd


def _load_module(module_name: str, filename: str):
    path = Path(__file__).with_name(filename)
    spec = importlib.util.spec_from_file_location(module_name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"No se pudo cargar el modulo {filename}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_features_mod = _load_module("features_mod", "03_features.py")
make_supervised_dataset = _features_mod.make_supervised_dataset
SegmentThresholds = _features_mod.SegmentThresholds
compute_series_profile = _features_mod.compute_series_profile
classify_profile = _features_mod.classify_profile

try:
    from lightgbm import LGBMRegressor
    HAS_LGBM = True
except Exception:
    HAS_LGBM = False

from sklearn.ensemble import HistGradientBoostingRegressor

try:
    from statsmodels.tsa.holtwinters import ExponentialSmoothing
except Exception:
    ExponentialSmoothing = None


GROUP_REGULAR = "regular"
GROUP_BAJA_REGULAR = "baja_regular"
GROUP_INTERMITENTE = "intermitente"
GROUP_ULTRA = "ultra_escasa_o_lumpy"


@dataclass
class SeriesSegmenter:
    thresholds: SegmentThresholds = field(default_factory=SegmentThresholds)

    def segment(self, df_series: pd.DataFrame) -> Tuple[str, Dict[str, float], str]:
        profile = compute_series_profile(df_series, self.thresholds, exclude_closed=True)
        group, reason = classify_profile(profile, self.thresholds)
        return group, profile, reason


def train_supervised_model(X_train: pd.DataFrame, y_train: pd.Series):
    if HAS_LGBM:
        model = LGBMRegressor(
            n_estimators=300,
            learning_rate=0.05,
            num_leaves=31,
            subsample=0.8,
            colsample_bytree=0.8,
            random_state=42,
        )
        model_name = "lightgbm"
    else:
        model = HistGradientBoostingRegressor(
            max_depth=8,
            learning_rate=0.05,
            max_iter=300,
            random_state=42,
        )
        model_name = "hist_gb"
    model.fit(X_train, y_train)
    return model, model_name


def _build_features_for_future(
    df_hist: pd.DataFrame,
    future_dates: pd.DatetimeIndex,
    lags: List[int],
    windows: List[int],
) -> pd.DataFrame:
    temp = df_hist.copy()
    temp = temp.sort_values("fecha")
    rows = []

    for date in future_dates:
        temp_row = {
            "fecha": date,
            "producto_id": temp["producto_id"].iloc[0],
            "local_id": temp["local_id"].iloc[0],
            "ventas": np.nan,
        }
        temp = pd.concat([temp, pd.DataFrame([temp_row])], ignore_index=True)
        temp_feat = make_supervised_dataset(temp, lags=lags, windows=windows)
        current = temp_feat.iloc[-1]
        rows.append(current)
    return pd.DataFrame(rows)


def forecast_supervised(
    df_series: pd.DataFrame,
    horizon: int,
    lags: Optional[List[int]] = None,
    windows: Optional[List[int]] = None,
    closed_dates: Optional[set] = None,
) -> Tuple[np.ndarray, str]:
    df_series = df_series.sort_values("fecha")
    if lags is None:
        lags = [1, 7, 14]
    if windows is None:
        windows = [7, 14]

    df_feat = make_supervised_dataset(df_series, lags=lags, windows=windows)
    df_feat = df_feat.dropna()
    if "is_closed" in df_feat.columns:
        df_feat = df_feat[df_feat["is_closed"] != 1]
    if df_feat.empty:
        return np.zeros(horizon), "fallback_zero"

    feature_cols = [
        "day_of_week",
        "is_weekend",
        "day_of_month",
        "week_of_year",
    ] + [f"lag_{l}" for l in lags] + [f"rolling_mean_{w}" for w in windows] + [f"rolling_std_{w}" for w in windows]

    X_train = df_feat[feature_cols]
    y_train = df_feat["ventas"]
    model, model_name = train_supervised_model(X_train, y_train)

    future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=horizon, freq="D")
    temp = df_series.copy()
    preds = []

    for date in future_dates:
        if closed_dates and date in closed_dates:
            preds.append(0.0)
            temp = pd.concat(
                [temp, pd.DataFrame({"fecha": [date], "producto_id": [temp["producto_id"].iloc[0]], "local_id": [temp["local_id"].iloc[0]], "ventas": [0.0]})],
                ignore_index=True,
            )
            continue
        feats = _build_features_for_future(temp, pd.DatetimeIndex([date]), lags, windows)
        X_pred = feats[feature_cols].fillna(0)
        y_pred = float(model.predict(X_pred)[0])
        y_pred = max(y_pred, 0.0)
        preds.append(y_pred)
        temp = pd.concat(
            [temp, pd.DataFrame({"fecha": [date], "producto_id": [temp["producto_id"].iloc[0]], "local_id": [temp["local_id"].iloc[0]], "ventas": [y_pred]})],
            ignore_index=True,
        )

    return np.array(preds, dtype=float), model_name


def forecast_ets(
    df_series: pd.DataFrame,
    horizon: int,
    closed_dates: Optional[set] = None,
) -> Tuple[np.ndarray, str]:
    if "is_closed" in df_series.columns:
        df_series = df_series[df_series["is_closed"] != 1]
    series = df_series.set_index("fecha")["ventas"].astype(float)
    if ExponentialSmoothing is None or len(series) < 14:
        preds = np.repeat(series.mean() if len(series) else 0.0, horizon)
        if closed_dates:
            future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=horizon, freq="D")
            for i, d in enumerate(future_dates):
                if d in closed_dates:
                    preds[i] = 0.0
        return preds, "avg_fallback"

    seasonal = 7 if len(series) >= 28 else None
    try:
        model = ExponentialSmoothing(
            series,
            trend="add",
            seasonal="add" if seasonal else None,
            seasonal_periods=seasonal,
        )
        fit = model.fit(optimized=True)
        forecast = fit.forecast(horizon)
        preds = forecast.values.astype(float)
        if closed_dates:
            future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=horizon, freq="D")
            for i, d in enumerate(future_dates):
                if d in closed_dates:
                    preds[i] = 0.0
        return preds, "ets"
    except Exception:
        preds = np.repeat(series.mean(), horizon)
        if closed_dates:
            future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=horizon, freq="D")
            for i, d in enumerate(future_dates):
                if d in closed_dates:
                    preds[i] = 0.0
        return preds, "avg_fallback"


def croston_sba_forecast(y: np.ndarray, horizon: int, alpha: float = 0.1) -> np.ndarray:
    y = np.asarray(y, dtype=float)
    if y.size == 0:
        return np.zeros(horizon)

    demand = y[y > 0]
    if demand.size == 0:
        return np.zeros(horizon)

    intervals = []
    last = 0
    for i, val in enumerate(y):
        if val > 0:
            intervals.append(i - last + 1)
            last = i + 1

    z = demand[0]
    p = intervals[0]
    for j in range(1, len(demand)):
        z = z + alpha * (demand[j] - z)
        p = p + alpha * (intervals[j] - p)

    sba = (1 - alpha / 2) * (z / p)
    return np.repeat(sba, horizon)


def forecast_croston_sba(
    df_series: pd.DataFrame,
    horizon: int,
    closed_dates: Optional[set] = None,
) -> Tuple[np.ndarray, str]:
    if "is_closed" in df_series.columns:
        df_series = df_series[df_series["is_closed"] != 1]
    y = df_series["ventas"].values.astype(float)
    preds = croston_sba_forecast(y, horizon)
    if closed_dates:
        future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=horizon, freq="D")
        for i, d in enumerate(future_dates):
            if d in closed_dates:
                preds[i] = 0.0
    return preds, "croston_sba"


def tsb_forecast(y: np.ndarray, horizon: int, alpha: float = 0.1, beta: float = 0.1) -> np.ndarray:
    y = np.asarray(y, dtype=float)
    if y.size == 0:
        return np.zeros(horizon)
    nonzero = y[y > 0]
    if nonzero.size == 0:
        return np.zeros(horizon)

    z = nonzero[0]
    p = (y > 0).mean()
    for val in y:
        if val > 0:
            z = z + alpha * (val - z)
            p = p + beta * (1 - p)
        else:
            p = p + beta * (0 - p)
    return np.repeat(z * p, horizon)


def forecast_tsb(
    df_series: pd.DataFrame,
    horizon: int,
    closed_dates: Optional[set] = None,
) -> Tuple[np.ndarray, str]:
    if "is_closed" in df_series.columns:
        df_series = df_series[df_series["is_closed"] != 1]
    y = df_series["ventas"].values.astype(float)
    preds = tsb_forecast(y, horizon)
    if closed_dates:
        future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=horizon, freq="D")
        for i, d in enumerate(future_dates):
            if d in closed_dates:
                preds[i] = 0.0
    return preds, "tsb"


def adida_forecast(y: np.ndarray, horizon: int, interval: int = 7) -> np.ndarray:
    y = np.asarray(y, dtype=float)
    if y.size == 0:
        return np.zeros(horizon)
    n = len(y)
    k = max(interval, 1)
    n_blocks = int(np.ceil(n / k))
    padded = np.pad(y, (0, n_blocks * k - n), mode="constant", constant_values=0)
    agg = padded.reshape(n_blocks, k).sum(axis=1)
    if agg.size == 0:
        return np.zeros(horizon)
    mean_week = agg.mean()
    daily = mean_week / k
    return np.repeat(daily, horizon)


def forecast_adida(
    df_series: pd.DataFrame,
    horizon: int,
    closed_dates: Optional[set] = None,
) -> Tuple[np.ndarray, str]:
    if "is_closed" in df_series.columns:
        df_series = df_series[df_series["is_closed"] != 1]
    y = df_series["ventas"].values.astype(float)
    preds = adida_forecast(y, horizon, interval=7)
    if closed_dates:
        future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=horizon, freq="D")
        for i, d in enumerate(future_dates):
            if d in closed_dates:
                preds[i] = 0.0
    return preds, "adida"


def weekly_quantile_forecast(y: np.ndarray, horizon: int, quantile: float = 0.8) -> np.ndarray:
    """
    Forecast basado en el cuantil de la demanda semanal historica.

    Evita la amplificacion de picos del modelo naive: en vez de repetir el
    ultimo valor observado (que puede ser un dia de alta demanda), estima
    cuanto vende el producto en una semana tipica al nivel de cobertura
    deseado (80% o 90%) y distribuye ese total entre los 7 dias del horizonte.
    """
    y = np.asarray(y, dtype=float)
    if y.size == 0 or (y > 0).sum() == 0:
        return np.zeros(horizon)

    n_weeks = len(y) // 7
    if n_weeks >= 2:
        weekly_sums = y[: n_weeks * 7].reshape(n_weeks, 7).sum(axis=1)
        weekly_q = float(np.quantile(weekly_sums, quantile))
    else:
        # Menos de 2 semanas completas: usar promedio diario escalado
        weekly_q = float(np.mean(y) * 7)

    return np.repeat(max(weekly_q / 7.0, 0.0), horizon)


def forecast_weekly_quantile(
    df_series: pd.DataFrame,
    horizon: int,
    quantile: float = 0.8,
    closed_dates: Optional[set] = None,
) -> Tuple[np.ndarray, str]:
    if "is_closed" in df_series.columns:
        df_series = df_series[df_series["is_closed"] != 1]
    y = df_series["ventas"].values.astype(float)
    preds = weekly_quantile_forecast(y, horizon, quantile=quantile)
    if closed_dates:
        future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=horizon, freq="D")
        for i, d in enumerate(future_dates):
            if d in closed_dates:
                preds[i] = 0.0
    name = f"weekly_quantile_{int(quantile * 100)}"
    return preds, name


def candidate_models_for_group(group: str) -> List[str]:
    supervised_name = "lightgbm" if HAS_LGBM else "hist_gb"
    if group == GROUP_REGULAR:
        return [supervised_name, "ets", "naive", "moving_avg_7", "dow_avg", "last_week"]
    if group == GROUP_BAJA_REGULAR:
        return ["ets", "moving_avg_7", "dow_avg", "naive", "last_week"]
    if group == GROUP_INTERMITENTE:
        # weekly_quantile_80 como alternativa a naive para evitar amplificar picos
        return ["croston_sba", "tsb", "weekly_quantile_80", "naive"]
    # ultra_escasa_o_lumpy: weekly_quantile primero, naive solo como fallback de ultimo recurso
    return ["weekly_quantile_80", "tsb", "adida", "naive"]


def forecast_with_model(
    df_series: pd.DataFrame,
    horizon: int,
    model_name: str,
    closed_dates: Optional[set] = None,
) -> Tuple[np.ndarray, str]:
    if model_name in {"supervised", "lightgbm", "hist_gb"}:
        return forecast_supervised(df_series, horizon, closed_dates=closed_dates)
    if model_name == "ets":
        return forecast_ets(df_series, horizon, closed_dates=closed_dates)
    if model_name == "croston_sba":
        return forecast_croston_sba(df_series, horizon, closed_dates=closed_dates)
    if model_name == "tsb":
        return forecast_tsb(df_series, horizon, closed_dates=closed_dates)
    if model_name == "adida":
        return forecast_adida(df_series, horizon, closed_dates=closed_dates)
    if model_name.startswith("weekly_quantile"):
        try:
            q = float(model_name.split("_")[-1]) / 100.0
        except (ValueError, IndexError):
            q = 0.80
        return forecast_weekly_quantile(df_series, horizon, quantile=q, closed_dates=closed_dates)
    if model_name == "naive":
        history = df_series["ventas"].astype(float)
        preds = np.repeat(history.iloc[-1] if len(history) else 0.0, horizon)
        return preds, "naive"
    if model_name == "moving_avg_7":
        history = df_series["ventas"].astype(float)
        window = min(7, len(history)) if len(history) else 1
        preds = np.repeat(history.iloc[-window:].mean() if len(history) else 0.0, horizon)
        return preds, "moving_avg_7"
    if model_name == "dow_avg":
        df_tmp = df_series.copy()
        df_tmp["day_of_week"] = df_tmp["fecha"].dt.dayofweek
        dow_means = df_tmp.groupby("day_of_week")["ventas"].mean()
        future_dates = pd.date_range(df_tmp["fecha"].max() + pd.Timedelta(days=1), periods=horizon, freq="D")
        preds = np.array([dow_means.get(d, df_tmp["ventas"].mean()) for d in future_dates.dayofweek], dtype=float)
        return preds, "dow_avg"
    if model_name == "last_week":
        history = df_series["ventas"].astype(float)
        if len(history) >= 7:
            last_week = history.iloc[-7:]
            reps = int(np.ceil(horizon / 7))
            preds = np.tile(last_week.values, reps)[:horizon]
        else:
            preds = np.repeat(history.iloc[-1] if len(history) else 0.0, horizon)
        return preds, "last_week"
    return np.zeros(horizon), "fallback_zero"


def main() -> None:
    parser = argparse.ArgumentParser(description="Entrenamiento de modelos")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--horizon", type=int, default=14)
    args = parser.parse_args()

    df = pd.read_csv(args.input, parse_dates=["fecha"])
    df = df.sort_values(["producto_id", "local_id", "fecha"])

    segmenter = SeriesSegmenter()
    rows = []
    for (producto_id, local_id), df_series in df.groupby(["producto_id", "local_id"]):
        group, _, _ = segmenter.segment(df_series)
        candidates = candidate_models_for_group(group)
        preds, model_name = forecast_with_model(df_series, args.horizon, candidates[0])

        future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=args.horizon, freq="D")
        for date, yhat in zip(future_dates, preds):
            rows.append(
                {
                    "fecha_forecast": date,
                    "producto_id": producto_id,
                    "local_id": local_id,
                    "grupo_demanda": group,
                    "modelo_usado": model_name,
                    "forecast": float(yhat),
                }
            )

    out = pd.DataFrame(rows)
    out.to_csv(args.output, index=False)


if __name__ == "__main__":
    main()
