import argparse
import importlib.util
from pathlib import Path
from typing import Dict, List, Tuple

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


_baselines_mod = _load_module("baselines_mod", "04_train_baselines.py")
_modelos_mod = _load_module("modelos_mod", "05_train_modelos.py")

compute_baselines_for_series = _baselines_mod.compute_baselines_for_series
SeriesSegmenter = _modelos_mod.SeriesSegmenter
candidate_models_for_group = _modelos_mod.candidate_models_for_group
forecast_with_model = _modelos_mod.forecast_with_model


def mae(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    return float(np.mean(np.abs(y_true - y_pred)))


def rmse(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    return float(np.sqrt(np.mean((y_true - y_pred) ** 2)))


def wape(y_true: np.ndarray, y_pred: np.ndarray, eps: float = 1e-8) -> float:
    denom = np.sum(np.abs(y_true))
    if denom < eps:
        return np.nan
    return float(np.sum(np.abs(y_true - y_pred)) / denom)


def mase(y_true: np.ndarray, y_pred: np.ndarray, insample: np.ndarray, eps: float = 1e-8) -> float:
    if len(insample) < 2:
        return np.nan
    naive_errors = np.abs(np.diff(insample))
    denom = np.mean(naive_errors)
    if denom < eps:
        return np.nan
    return float(np.mean(np.abs(y_true - y_pred)) / denom)


def bias(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    return float(np.mean(y_pred - y_true))


def csl(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Cycle Service Level: % de periodos donde forecast >= demanda real.
    Un CSL alto significa que el stock estimado cubre la demanda con alta frecuencia.
    """
    if len(y_true) == 0:
        return np.nan
    return float(np.mean(y_pred >= y_true))


def recall_demand_events(y_true: np.ndarray, y_pred: np.ndarray) -> float:
    """Recall de eventos de demanda: de los dias con venta real (>0),
    que porcentaje fue predicho con forecast > 0 (no stockout).
    Un recall bajo significa que el modelo predice 0 cuando hay venta real.
    """
    mask = y_true > 0
    if mask.sum() == 0:
        return np.nan
    return float(np.mean(y_pred[mask] > 0))


def compute_metrics(y_true: np.ndarray, y_pred: np.ndarray, insample: np.ndarray) -> Dict[str, float]:
    if y_true.size == 0:
        return {
            "MAE": np.nan, "RMSE": np.nan, "WAPE": np.nan,
            "MASE": np.nan, "BIAS": np.nan,
            "CSL": np.nan, "RECALL_EVENTS": np.nan,
        }
    return {
        "MAE": mae(y_true, y_pred),
        "RMSE": rmse(y_true, y_pred),
        "WAPE": wape(y_true, y_pred),
        "MASE": mase(y_true, y_pred, insample),
        "BIAS": bias(y_true, y_pred),
        "CSL": csl(y_true, y_pred),
        "RECALL_EVENTS": recall_demand_events(y_true, y_pred),
    }


def rolling_splits(n: int, horizon: int, n_splits: int, min_train: int) -> List[Tuple[int, int]]:
    splits = []
    end = n - horizon
    for i in range(n_splits):
        train_end = end - (n_splits - 1 - i) * horizon
        if train_end < min_train:
            continue
        test_end = train_end + horizon
        splits.append((train_end, test_end))
    return splits


def backtest_series(
    df_series: pd.DataFrame,
    horizon: int,
    n_splits: int,
    min_train: int,
    segmenter: SeriesSegmenter,
) -> List[Dict[str, object]]:
    df_series = df_series.sort_values("fecha")
    n = len(df_series)
    splits = rolling_splits(n, horizon, n_splits, min_train)
    rows = []

    for split_id, (train_end, test_end) in enumerate(splits, start=1):
        train = df_series.iloc[:train_end]
        test = df_series.iloc[train_end:test_end]
        y_true = test["ventas"].values.astype(float)
        if "is_closed" in train.columns:
            insample = train[train["is_closed"] != 1]["ventas"].values.astype(float)
        else:
            insample = train["ventas"].values.astype(float)

        group, _, _ = segmenter.segment(train)
        closed_dates = None
        if "is_closed" in test.columns:
            closed_dates = set(test.loc[test["is_closed"] == 1, "fecha"].tolist())
        candidates = candidate_models_for_group(group)
        candidate_set = set(candidates)

        if "is_closed" in test.columns:
            closed_mask = test["is_closed"].values.astype(int) == 1
            y_true_eval = y_true[~closed_mask]
        else:
            closed_mask = None
            y_true_eval = y_true

        for model_name in candidates:
            y_pred, resolved_name = forecast_with_model(train, horizon, model_name, closed_dates=closed_dates)
            if closed_mask is not None:
                y_pred = y_pred.copy()
                y_pred[closed_mask] = 0.0
                y_pred_eval = y_pred[~closed_mask]
            else:
                y_pred_eval = y_pred

            model_metrics = compute_metrics(y_true_eval, y_pred_eval, insample)
            rows.append(
                {
                    "producto_id": train["producto_id"].iloc[0],
                    "local_id": train["local_id"].iloc[0],
                    "grupo_demanda": group,
                    "modelo": resolved_name,
                    "split": split_id,
                    **model_metrics,
                }
            )

        train_baseline = train.copy()
        train_baseline["day_of_week"] = train_baseline["fecha"].dt.dayofweek
        baselines = compute_baselines_for_series(train_baseline, horizon)
        for bname, bpred in baselines.items():
            if bname in candidate_set:
                continue
            if closed_mask is not None:
                bpred = bpred.copy()
                bpred[closed_mask] = 0.0
                b_metrics = compute_metrics(y_true_eval, bpred[~closed_mask], insample)
            else:
                b_metrics = compute_metrics(y_true_eval, bpred, insample)
            rows.append(
                {
                    "producto_id": train["producto_id"].iloc[0],
                    "local_id": train["local_id"].iloc[0],
                    "grupo_demanda": group,
                    "modelo": bname,
                    "split": split_id,
                    **b_metrics,
                }
            )

    return rows


def backtest_all(
    df: pd.DataFrame,
    horizon: int = 14,
    n_splits: int = 3,
    min_train: int = 60,
) -> Tuple[pd.DataFrame, pd.DataFrame]:
    segmenter = SeriesSegmenter()
    rows = []

    for (_, _), df_series in df.groupby(["producto_id", "local_id"]):
        rows.extend(
            backtest_series(df_series, horizon, n_splits, min_train, segmenter)
        )

    metrics_df = pd.DataFrame(rows)
    if metrics_df.empty:
        return metrics_df, metrics_df

    summary = (
        metrics_df.groupby(["grupo_demanda", "modelo"], as_index=False)
        .agg({
            "MAE": "mean", "RMSE": "mean", "WAPE": "mean",
            "MASE": "mean", "BIAS": "mean",
            "CSL": "mean", "RECALL_EVENTS": "mean",
        })
    )

    return metrics_df, summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Backtesting temporal")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output-metrics", required=True)
    parser.add_argument("--output-summary", required=True)
    parser.add_argument("--horizon", type=int, default=14)
    parser.add_argument("--n-splits", type=int, default=3)
    parser.add_argument("--min-train", type=int, default=60)
    args = parser.parse_args()

    df = pd.read_csv(args.input, parse_dates=["fecha"])
    df = df.sort_values(["producto_id", "local_id", "fecha"])

    metrics_df, summary_df = backtest_all(
        df,
        horizon=args.horizon,
        n_splits=args.n_splits,
        min_train=args.min_train,
    )

    metrics_df.to_csv(args.output_metrics, index=False)
    summary_df.to_csv(args.output_summary, index=False)


if __name__ == "__main__":
    main()
