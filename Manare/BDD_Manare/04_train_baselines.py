import argparse
from typing import Dict, List, Tuple

import numpy as np
import pandas as pd


def naive_forecast(history: pd.Series, horizon: int) -> np.ndarray:
    if history.empty:
        return np.zeros(horizon)
    return np.repeat(history.iloc[-1], horizon)


def moving_average_forecast(history: pd.Series, horizon: int, window: int = 7) -> np.ndarray:
    if history.empty:
        return np.zeros(horizon)
    window = min(window, len(history))
    return np.repeat(history.iloc[-window:].mean(), horizon)


def dow_average_forecast(history_df: pd.DataFrame, horizon: int) -> np.ndarray:
    if history_df.empty:
        return np.zeros(horizon)
    dow_means = history_df.groupby("day_of_week")["ventas"].mean()
    future_dates = pd.date_range(history_df["fecha"].max() + pd.Timedelta(days=1), periods=horizon, freq="D")
    future_dow = future_dates.dayofweek
    return np.array([dow_means.get(d, history_df["ventas"].mean()) for d in future_dow], dtype=float)


def last_week_forecast(history: pd.Series, horizon: int) -> np.ndarray:
    if len(history) >= 7:
        last_week = history.iloc[-7:]
        reps = int(np.ceil(horizon / 7))
        return np.tile(last_week.values, reps)[:horizon]
    return naive_forecast(history, horizon)


def compute_baselines_for_series(df_series: pd.DataFrame, horizon: int) -> Dict[str, np.ndarray]:
    history = df_series["ventas"]
    out = {
        "naive": naive_forecast(history, horizon),
        "moving_avg_7": moving_average_forecast(history, horizon, window=7),
        "dow_avg": dow_average_forecast(df_series, horizon),
        "last_week": last_week_forecast(history, horizon),
    }
    return out


def main() -> None:
    parser = argparse.ArgumentParser(description="Baselines simples")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--horizon", type=int, default=14)
    args = parser.parse_args()

    df = pd.read_csv(args.input, parse_dates=["fecha"])
    df = df.sort_values(["producto_id", "local_id", "fecha"])

    rows = []
    for (producto_id, local_id), df_series in df.groupby(["producto_id", "local_id"]):
        df_series = df_series.copy()
        df_series["day_of_week"] = df_series["fecha"].dt.dayofweek
        preds = compute_baselines_for_series(df_series, args.horizon)
        for model, values in preds.items():
            for i, y in enumerate(values):
                rows.append(
                    {
                        "producto_id": producto_id,
                        "local_id": local_id,
                        "modelo": model,
                        "t+": i + 1,
                        "forecast": float(y),
                    }
                )
    out = pd.DataFrame(rows)
    out.to_csv(args.output, index=False)


if __name__ == "__main__":
    main()
