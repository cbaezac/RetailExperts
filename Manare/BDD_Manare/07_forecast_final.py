import argparse
import importlib.util
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Tuple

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


_limpieza_mod = _load_module("limpieza_mod", "02_limpieza.py")
_modelos_mod = _load_module("modelos_mod", "05_train_modelos.py")
_backtesting_mod = _load_module("backtesting_mod", "06_backtesting.py")
_features_mod = _load_module("features_mod", "03_features.py")

ColumnMap = _limpieza_mod.ColumnMap
clean_sales_data = _limpieza_mod.clean_sales_data

SeriesSegmenter = _modelos_mod.SeriesSegmenter
candidate_models_for_group = _modelos_mod.candidate_models_for_group
forecast_with_model = _modelos_mod.forecast_with_model
GROUP_ULTRA = _modelos_mod.GROUP_ULTRA

backtest_all = _backtesting_mod.backtest_all
build_series_profile = _features_mod.build_series_profile


def _stock_minimo_semanal(df_series: pd.DataFrame, group: str) -> float:
    """Calcula stock minimo semanal como cuantil de la demanda historica semanal.

    Para series ultra_escasa_o_lumpy usa el cuantil 90% (mas conservador).
    Para el resto usa el cuantil 80%.
    Este valor es mas confiable que la suma del forecast puntual diario porque
    se basa en la distribucion real de semanas historicas, no en un solo punto.
    """
    quantile = 0.90 if group == GROUP_ULTRA else 0.80
    if "is_closed" in df_series.columns:
        series = df_series[df_series["is_closed"] != 1].copy()
    else:
        series = df_series.copy()

    ventas = series.set_index("fecha")["ventas"].sort_index().astype(float)
    weekly = ventas.resample("W").sum()

    if len(weekly) < 2:
        return float(ventas.sum())

    return float(np.ceil(weekly.quantile(quantile)))


@dataclass
class PipelineConfig:
    input_csv: str
    output_forecast: str
    output_metrics: str
    output_summary: str
    horizon: int = 14
    n_splits: int = 3
    min_train: int = 60
    colmap: Optional[ColumnMap] = None
    closures_path: Optional[str] = None
    skiprows: Optional[list] = None


def run_pipeline(cfg: PipelineConfig) -> None:
    colmap = cfg.colmap or ColumnMap()
    df = clean_sales_data(
        cfg.input_csv,
        colmap,
        closures_path=cfg.closures_path,
        skiprows=cfg.skiprows,
    )

    metrics_df, summary_df = backtest_all(
        df,
        horizon=cfg.horizon,
        n_splits=cfg.n_splits,
        min_train=cfg.min_train,
    )

    metrics_df.to_csv(cfg.output_metrics, index=False)
    summary_df.to_csv(cfg.output_summary, index=False)

    out_dir = Path(cfg.output_forecast).parent
    series_profile = build_series_profile(df)
    series_profile.to_csv(out_dir / "series_profile.csv", index=False)

    segmenter = SeriesSegmenter()
    closures_df = None
    if cfg.closures_path:
        closures_df = pd.read_csv(cfg.closures_path)
        if "fecha" not in closures_df.columns:
            raise ValueError("El archivo de cierres debe tener columna 'fecha'")
        closures_df["fecha"] = pd.to_datetime(closures_df["fecha"], errors="coerce")
        closures_df = closures_df.dropna(subset=["fecha"])

    def _build_closure_sets(closures: Optional[pd.DataFrame]):
        if closures is None:
            return None
        if "local_id" not in closures.columns:
            closures["local_id"] = pd.NA
        if "producto_id" not in closures.columns:
            closures["producto_id"] = pd.NA

        date_only_df = closures[closures["local_id"].isna() & closures["producto_id"].isna()]
        date_local_df = closures[closures["local_id"].notna() & closures["producto_id"].isna()]
        date_product_df = closures[closures["producto_id"].notna() & closures["local_id"].isna()]
        date_product_local_df = closures[closures["local_id"].notna() & closures["producto_id"].notna()]

        date_only = set(date_only_df["fecha"].unique())
        date_local = set(zip(date_local_df["fecha"], date_local_df["local_id"]))
        date_product = set(zip(date_product_df["fecha"], date_product_df["producto_id"]))
        date_product_local = set(
            zip(
                date_product_local_df["fecha"],
                date_product_local_df["producto_id"],
                date_product_local_df["local_id"],
            )
        )
        return (date_only, date_local, date_product, date_product_local)

    closure_sets = _build_closure_sets(closures_df)

    GROUPS_STOCK_PLANNING = {_modelos_mod.GROUP_INTERMITENTE, _modelos_mod.GROUP_ULTRA}

    def _select_best_model(metrics_sub: pd.DataFrame, candidates: list, group: str) -> Tuple[str, str, float]:
        if metrics_sub.empty:
            return candidates[0], "fallback", np.nan

        agg_cols = {"WAPE": "mean", "MAE": "mean", "RMSE": "mean"}
        if "CSL" in metrics_sub.columns:
            agg_cols["CSL"] = "mean"
        agg = metrics_sub.groupby("modelo", as_index=False).agg(agg_cols)
        agg = agg[agg["modelo"].isin(candidates)]
        if agg.empty:
            return candidates[0], "fallback", np.nan

        # Series intermitentes y ultra-escasas: para planificacion de stock
        # WAPE y MAE no sirven porque ambas favorecen predecir 0 siempre.
        # El criterio correcto es RECALL_EVENTS (cuantos dias de venta detecta).
        # Si no hay diferencia (test period todo-cero), usar el orden de candidatos
        # que ya esta priorizado por diseno (weekly_quantile_80 primero para ultra).
        if group in GROUPS_STOCK_PLANNING:
            if "RECALL_EVENTS" in agg.columns:
                recall_valid = agg["RECALL_EVENTS"].dropna()
                if len(recall_valid) > 0 and recall_valid.nunique() > 1:
                    # Hay diferencia real entre modelos: elegir mayor recall
                    best = agg.sort_values("RECALL_EVENTS", ascending=False).iloc[0]
                    return best["modelo"], "RECALL_EVENTS", float(best["RECALL_EVENTS"])
            # Sin diferencia discernible: respetar orden de candidatos
            for candidate in candidates:
                if candidate in agg["modelo"].values:
                    return candidate, "fallback_ordered", np.nan

        # Series regulares y baja_regular: WAPE es el criterio correcto
        if agg["WAPE"].notna().any():
            best = agg.sort_values("WAPE").iloc[0]
            return best["modelo"], "WAPE", float(best["WAPE"])

        # Ultimo recurso: menor MAE, respetando orden si hay empate
        if agg["MAE"].nunique() == 1:
            for candidate in candidates:
                if candidate in agg["modelo"].values:
                    return candidate, "fallback_ordered", float(agg["MAE"].iloc[0])
        best = agg.sort_values("MAE").iloc[0]
        return best["modelo"], "MAE", float(best["MAE"])

    decision_rows = []
    rows = []
    for (producto_id, local_id), df_series in df.groupby(["producto_id", "local_id"]):
        group, profile, reason = segmenter.segment(df_series)
        candidates = candidate_models_for_group(group)
        metrics_sub = metrics_df[
            (metrics_df["producto_id"] == producto_id)
            & (metrics_df["local_id"] == local_id)
            & (metrics_df["modelo"].isin(candidates))
        ]
        winner_model, metric_used, metric_value = _select_best_model(metrics_sub, candidates, group)
        closed_dates = None
        if closure_sets is not None:
            date_only, date_local, date_product, date_product_local = closure_sets
            closed_dates = set()
            future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=cfg.horizon, freq="D")
            for d in future_dates:
                if date_only and d in date_only:
                    closed_dates.add(d)
                if date_local and (d, local_id) in date_local:
                    closed_dates.add(d)
                if date_product and (d, producto_id) in date_product:
                    closed_dates.add(d)
                if date_product_local and (d, producto_id, local_id) in date_product_local:
                    closed_dates.add(d)

        preds, model_name = forecast_with_model(df_series, cfg.horizon, winner_model, closed_dates=closed_dates)

        # Stock minimo semanal basado en cuantil historico (no en la suma del forecast puntual)
        stock_min = _stock_minimo_semanal(df_series, group)

        future_dates = pd.date_range(df_series["fecha"].max() + pd.Timedelta(days=1), periods=cfg.horizon, freq="D")
        for date, yhat in zip(future_dates, preds):
            is_closed = int(closed_dates is not None and date in closed_dates)
            rows.append(
                {
                    "fecha_forecast": date,
                    "producto_id": producto_id,
                    "local_id": local_id,
                    "grupo_demanda": group,
                    "modelo_usado": model_name,
                    "is_closed": is_closed,
                    "forecast": float(yhat),
                    "stock_minimo_7d": stock_min,
                }
            )

        decision_rows.append(
            {
                "producto_id": producto_id,
                "local_id": local_id,
                "grupo_demanda": group,
                "modelo_ganador": winner_model,
                "criterio": metric_used,
                "valor_metric": metric_value,
                "segment_reason": reason,
                "stock_minimo_7d": stock_min,
            }
        )

    forecast_df = pd.DataFrame(rows)
    forecast_df.to_csv(cfg.output_forecast, index=False)

    decision_df = pd.DataFrame(decision_rows)
    decision_df.to_csv(out_dir / "model_decision.csv", index=False)

    if not decision_df.empty:
        group_counts = decision_df.groupby("grupo_demanda", as_index=False).size().rename(columns={"size": "n_series"})
        winner_dist = decision_df.groupby(["grupo_demanda", "modelo_ganador"], as_index=False).size().rename(columns={"size": "n_series"})
        winner_dist.to_csv(out_dir / "group_winner_distribution.csv", index=False)

        if not metrics_df.empty:
            merged = metrics_df.merge(
                decision_df[["producto_id", "local_id", "modelo_ganador", "grupo_demanda"]],
                on=["producto_id", "local_id", "grupo_demanda"],
                how="left",
            )
            merged = merged[merged["modelo"] == merged["modelo_ganador"]]
            group_metrics = (
                merged.groupby("grupo_demanda", as_index=False)
                .agg({"MAE": "mean", "RMSE": "mean", "WAPE": "mean", "MASE": "mean", "BIAS": "mean"})
            )
            group_summary = group_counts.merge(group_metrics, on="grupo_demanda", how="left")
            group_summary.to_csv(out_dir / "group_summary.csv", index=False)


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
    parser = argparse.ArgumentParser(description="Pipeline completo de forecast")
    parser.add_argument("--input", required=True)
    parser.add_argument("--output-forecast", required=True)
    parser.add_argument("--output-metrics", required=True)
    parser.add_argument("--output-summary", required=True)
    parser.add_argument("--horizon", type=int, default=7)
    parser.add_argument("--n-splits", type=int, default=3)
    parser.add_argument("--min-train", type=int, default=60)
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
    cfg = PipelineConfig(
        input_csv=args.input,
        output_forecast=args.output_forecast,
        output_metrics=args.output_metrics,
        output_summary=args.output_summary,
        horizon=args.horizon,
        n_splits=args.n_splits,
        min_train=args.min_train,
        colmap=colmap,
        closures_path=args.closures,
        skiprows=skiprows,
    )
    run_pipeline(cfg)


if __name__ == "__main__":
    main()
