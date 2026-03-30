# Forecast de Stock Mínimo Semanal — Manare

Pipeline modular en Python para estimar el stock mínimo semanal por producto y local, basado en historial de ventas diarias. Diseñado para portafolios de baja rotación con alta proporción de días sin venta.

---

## Requisitos

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

Si `lightgbm` no está disponible, el pipeline usa `HistGradientBoostingRegressor` de scikit-learn automáticamente.

---

## Estructura de archivos

```
02_limpieza.py              Carga, limpieza y completado de calendario
03_features.py              Features temporales, lags, perfil y clasificación de series
04_train_baselines.py       Modelos de referencia simples (naive, promedio, etc.)
05_train_modelos.py         Modelos por grupo: ETS, Croston SBA, TSB, ADIDA, weekly_quantile
06_backtesting.py           Validación temporal por rolling window
07_forecast_final.py        Orquestador: ejecuta todo el pipeline de un solo comando
merge_forecast_to_master.py Cruce del forecast con maestros de locales y productos

Maestra Locales (1).csv     Maestro de locales (código, cadena, región, etc.)
Maestra Producto (1).csv    Maestro de productos (descripción, categoría, marca, etc.)
Ventas por Artículo (6).csv Historial de ventas diarias (input principal)

output/                     Todos los archivos generados
```

---

## Ejecución

### Paso 1 — Generar el forecast

```bash
python3 07_forecast_final.py \
  --input "Ventas por Artículo (6).csv" \
  --output-forecast output/forecast.csv \
  --output-metrics output/metrics.csv \
  --output-summary output/summary.csv
```

Parámetros opcionales:

| Parámetro | Default | Descripción |
|---|---|---|
| `--horizon` | 7 | Días a forecastear |
| `--n-splits` | 3 | Cortes de backtesting |
| `--min-train` | 60 | Días mínimos de entrenamiento |
| `--closures` | — | CSV con fechas de cierre (ver formato abajo) |
| `--skiprows` | 1 | Filas a omitir al inicio del CSV de ventas |
| `--col-fecha` | `Fecha` | Nombre de la columna de fecha |
| `--col-producto` | `Artículo ID` | Nombre de la columna de producto |
| `--col-local` | `Local ID` | Nombre de la columna de local |
| `--col-ventas` | `Venta Unidades` | Nombre de la columna de ventas |

### Paso 2 — Cruzar con maestros

```bash
python3 merge_forecast_to_master.py
```

No recibe argumentos. Lee los paths desde la clase `Config` al inicio del archivo.

---

## Outputs generados

### Por `07_forecast_final.py`

| Archivo | Contenido |
|---|---|
| `output/forecast.csv` | Forecast diario: 7 filas por combo local-producto, con `forecast` y `stock_minimo_7d` |
| `output/metrics.csv` | Métricas por serie, modelo y corte: MAE, RMSE, WAPE, MASE, Bias, CSL, RECALL_EVENTS |
| `output/summary.csv` | Métricas promedio por grupo de demanda y modelo |
| `output/series_profile.csv` | Perfil estadístico de cada serie (ADI, CV², clase Syntetos-Boylan, etc.) |
| `output/model_decision.csv` | Modelo ganador por combo, criterio de selección y `stock_minimo_7d` |
| `output/group_summary.csv` | Resumen agregado por grupo con métricas del modelo ganador |
| `output/group_winner_distribution.csv` | Cuántas series ganó cada modelo por grupo |

### Por `merge_forecast_to_master.py`

| Archivo | Contenido |
|---|---|
| `output/local_producto_forecast_diario.csv` | **Output principal.** 7 filas por combo con info completa de local y producto |
| `output/local_producto_forecast.csv` | Resumen: 1 fila por combo con `Forecast_7d` y `stock_minimo_7d` |
| `output/local_producto_forecast.xlsx` | Mismo resumen en Excel |
| `output/forecast_resumido_7d.csv` | Resumen del forecast antes del cruce con maestros |
| `output/local_producto.csv` | Cross join completo de todos los locales × productos |
| `output/merge_validation.csv` | Cuántos combos tuvieron forecast vs. cuántos no |

---

## Columna clave para el pedido: `stock_minimo_7d`

Esta columna representa el **stock mínimo recomendado para la semana**, calculado como el cuantil histórico de la demanda semanal acumulada:

- Series `ultra_escasa_o_lumpy`: percentil 90 de las semanas históricas (más conservador)
- Series `intermitente` y resto: percentil 80

Es el número que debe usarse para el pedido, **no** la suma del forecast diario. El forecast diario puede subestimar en series esporádicas porque promedia semanas con y sin demanda.

---

## Grupos de demanda

Cada serie se clasifica automáticamente según ADI (frecuencia) y CV² no-cero (variabilidad del tamaño de venta):

| Grupo | Descripción | Modelos candidatos |
|---|---|---|
| `regular` | Venta continua y estable | LightGBM, ETS, naive, moving_avg, dow_avg |
| `baja_regular` | Venta continua pero bajo volumen | ETS, moving_avg, dow_avg, naive |
| `intermitente` | Muchos días cero, pero tamaño estable | Croston SBA, TSB, weekly_quantile_80, naive |
| `ultra_escasa_o_lumpy` | Muy pocos eventos o demanda muy irregular | weekly_quantile_80, TSB, ADIDA, naive |

La clasificación de Syntetos-Boylan (cuadrantes smooth / intermitente / errática / lumpy) queda registrada en `series_profile.csv`.

---

## Métricas de backtesting

| Métrica | Descripción | Cuándo usarla |
|---|---|---|
| WAPE | Error porcentual ponderado | Series regulares |
| MAE | Error absoluto medio | Comparación de escala |
| MASE | MAE relativo al modelo naive | Comparación entre series |
| Bias | Sesgo sistemático (+ = sobreestima, - = subestima) | Detectar tendencia del modelo |
| CSL | % de períodos donde forecast ≥ demanda real | Evaluar cobertura de stock |
| RECALL_EVENTS | % de días con venta real predichos como positivos | Series intermitentes: detectar quiebres |

El criterio de selección del modelo ganador depende del grupo:
- `regular` / `baja_regular`: menor WAPE
- `intermitente` / `ultra_escasa_o_lumpy`: mayor RECALL_EVENTS; si no hay diferencia, se usa `weekly_quantile_80` por defecto

---

## Feriados y cierres

Archivo CSV opcional con las columnas que apliquen:

| Columnas presentes | Efecto |
|---|---|
| Solo `fecha` | Se aplica a todos los locales y productos |
| `fecha` + `local_id` | Solo para ese local |
| `fecha` + `producto_id` | Solo para ese producto |
| `fecha` + `local_id` + `producto_id` | Solo para esa combinación exacta |

Los días marcados como cerrados se excluyen del entrenamiento y el forecast fuerza 0 en esas fechas.

---

## Notas de implementación

- El CSV de ventas está en codificación UTF-16 y tiene una fila de totales al inicio (`--skiprows 1`).
- El código de local se extrae automáticamente de la columna `Local` de la maestra (regex `[A-Za-z]+\d+`, ej: `J403-Darkstore Maipu` → `J403`).
- El modelo `weekly_quantile` resuelve el problema de amplificación de picos del modelo `naive`: en lugar de repetir el último valor observado, usa el cuantil histórico de semanas completas, lo que produce estimaciones coherentes con la realidad del portafolio.
