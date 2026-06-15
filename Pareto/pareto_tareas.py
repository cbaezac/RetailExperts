"""Pareto 80/20 por Cliente y Local desde Tareas.xlsx.

Agrega la venta por combinacion (cliente, local, producto) ignorando la fecha,
luego filtra las combinaciones que acumulan el 80% de la venta en cada local.
"""
from pathlib import Path
import pandas as pd

ROOT = Path(__file__).resolve().parent
EXCEL_IN = ROOT / "Tareas4.xlsx"
EXCEL_OUT = ROOT / "pareto_tareas_80202.xlsx"

COL_CLIENTE = "cliente"
COL_LOCAL = "codigo_local_llave"
COL_PRODUCTO = "codigo_producto"
COL_VENTA = "venta_pesos"
# Columnas extra que se conservan en el output (si existen)
COLS_EXTRA = ["cadena", "lo_gestionamos"]


def calcular_pareto(df: pd.DataFrame) -> pd.DataFrame:
    """Devuelve las combinaciones local-producto que hacen el 80% de venta por cliente+local."""

    def _pareto_grupo(g: pd.DataFrame) -> pd.DataFrame:
        g = g.sort_values(COL_VENTA, ascending=False).reset_index(drop=True)
        total = g[COL_VENTA].sum()
        if total == 0:
            return g.iloc[0:0]  # grupo sin venta: se descarta
        acum = g[COL_VENTA].cumsum() / total
        corte = acum[acum >= 0.80].index[0]
        return g.iloc[: corte + 1]

    partes = []
    grupos = df.groupby([COL_CLIENTE, COL_LOCAL], sort=False, dropna=False)
    total_grupos = len(grupos)
    for i, ((cliente, local), g) in enumerate(grupos, 1):
        partes.append(_pareto_grupo(g))
        if i % 100 == 0 or i == total_grupos:
            print(f"  {i}/{total_grupos} grupos procesados...", end="\r")
    print()
    return pd.concat(partes, ignore_index=True)


def main():
    if not EXCEL_IN.exists():
        raise FileNotFoundError(f"No se encontro el archivo: {EXCEL_IN}")

    print(f"Leyendo {EXCEL_IN.name}...")
    df = pd.read_excel(EXCEL_IN, sheet_name=0)

    # Validar columnas requeridas
    faltantes = [c for c in [COL_CLIENTE, COL_LOCAL, COL_PRODUCTO, COL_VENTA] if c not in df.columns]
    if faltantes:
        raise ValueError(f"Faltan columnas: {faltantes}\nColumnas disponibles: {list(df.columns)}")

    # Columnas extra que existan en el archivo
    extras_presentes = [c for c in COLS_EXTRA if c in df.columns]

    print(f"  {len(df):,} filas | {df[COL_CLIENTE].nunique()} clientes | {df[COL_LOCAL].nunique()} locales")

    # Agregar por (cliente, local, producto) sumando la venta — se ignora la fecha
    agg_cols = {COL_VENTA: "sum"}
    # Para las columnas extra tomamos el primer valor (son iguales dentro del grupo)
    for c in extras_presentes:
        agg_cols[c] = "first"

    df_agg = (
        df.groupby([COL_CLIENTE, COL_LOCAL, COL_PRODUCTO], sort=False, dropna=False)
        .agg(agg_cols)
        .reset_index()
    )

    # Solo ventas positivas
    df_agg = df_agg[df_agg[COL_VENTA] > 0].copy()

    print(f"  {len(df_agg):,} combinaciones unicas con venta > 0")
    print("Calculando Pareto 80/20...")

    df_80 = calcular_pareto(df_agg)

    # Ordenar: cliente > local > venta desc
    df_80 = df_80.sort_values([COL_CLIENTE, COL_LOCAL, COL_VENTA], ascending=[True, True, False])

    # Columnas finales en orden legible
    cols_out = [COL_CLIENTE, COL_LOCAL, COL_PRODUCTO, COL_VENTA] + extras_presentes
    df_80 = df_80[cols_out]

    # Escribir Excel
    print(f"Escribiendo {EXCEL_OUT.name}...")
    with pd.ExcelWriter(EXCEL_OUT, engine="openpyxl") as writer:
        df_80.to_excel(writer, index=False, sheet_name="pareto_8020")

        # Formato: ancho de columnas automatico
        ws = writer.sheets["pareto_8020"]
        for col_cells in ws.columns:
            max_len = max(len(str(c.value)) if c.value is not None else 0 for c in col_cells)
            ws.column_dimensions[col_cells[0].column_letter].width = min(max_len + 2, 40)

    cobertura = len(df_80) / len(df_agg) * 100
    print(f"\nListo: {EXCEL_OUT.name}")
    print(f"  Combinaciones en Pareto 80%: {len(df_80):,} de {len(df_agg):,} ({cobertura:.1f}% del catalogo)")


if __name__ == "__main__":
    main()
