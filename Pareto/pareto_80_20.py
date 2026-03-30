"""
╔══════════════════════════════════════════════════════════════════════╗
║           ANÁLISIS PARETO 80/20 — CONSOLIDACIÓN DE MARCAS           ║
║                                                                      ║
║  INPUT:  Carpeta ./data/ con CSVs por marca.                        ║
║          Nombre del archivo = nombre de la marca (Cliente).         ║
║                                                                      ║
║  Formato CSV esperado:                                               ║
║    Fila 1 → nombres de columnas                                     ║
║    Fila 2 → fila de totales (se omite automáticamente)              ║
║    Fila 3+ → datos reales                                           ║
║                                                                      ║
║  OUTPUT: pareto_consolidado_YYYY-MM-DD.xlsx con 2 pestañas:         ║
║          • "Consolidado 80%"  → todos los clientes juntos           ║
║          • "Resumen"          → KPIs por marca                      ║
╚══════════════════════════════════════════════════════════════════════╝

USO:
    pip install pandas openpyxl
    python 2_pareto.py
"""

import pandas as pd
from pathlib import Path
from datetime import datetime
from openpyxl import load_workbook
from openpyxl.styles import PatternFill, Font, Alignment, Border, Side
from openpyxl.utils import get_column_letter

# ════════════════════════════════════════════════════════
#  CONFIGURACIÓN
# ════════════════════════════════════════════════════════
CARPETA_DATA  = Path("./data")
CARPETA_OUT   = Path(".")
PORCENTAJE    = 0.80
COLUMNA_VENTA = "Venta Neta ($)"
# ════════════════════════════════════════════════════════


def limpiar_numero(valor) -> float:
    """
    Convierte strings con formato chileno a float.
    Ej: "16.322.520" → 16322520.0  |  "2.444" → 2444.0  |  "" → 0.0
    Notación contable: "(3.017)" → -3017.0  |  "(8)" → -8.0
    """
    if pd.isna(valor) or str(valor).strip() in ("", '""', "-"):
        return 0.0
    s = str(valor).strip().strip('"')

    # Notación contable de negativos: (8) → -8, (4.193) → -4193
    negativo = False
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1]
        negativo = True

    puntos = s.count(".")
    comas  = s.count(",")
    if puntos > 1 and comas == 0:
        s = s.replace(".", "")
    elif puntos == 1 and comas == 0:
        parte_decimal = s.split(".")[1]
        if len(parte_decimal) == 3:
            s = s.replace(".", "")
    elif comas == 1:
        s = s.replace(".", "").replace(",", ".")
    try:
        resultado = float(s)
        return -resultado if negativo else resultado
    except ValueError:
        return 0.0


# ─────────────────────────────────────────────────────────
#  LEER CSV DE UNA MARCA
# ─────────────────────────────────────────────────────────
def leer_csv(ruta: Path) -> pd.DataFrame:
    """
    Lee el CSV saltando la fila 2 (totales) y normaliza números.
    """
    nombre_marca = ruta.stem

    # Detectar encoding: UTF-16 tiene BOM \xff\xfe o \xfe\xff
    bom = ruta.read_bytes()[:2]
    enc = "utf-16" if bom in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"

    # Detectar separador
    sep = ","
    try:
        muestra = ruta.read_text(encoding=enc).splitlines()[:3]
        if muestra and muestra[0].count(";") > muestra[0].count(","):
            sep = ";"
    except Exception:
        pass

    # Leer CSV completo como strings para no perder el formato
    df_raw = pd.read_csv(
        ruta,
        sep=sep,
        encoding=enc,
        dtype=str,          # todo como texto para limpiar manualmente
        keep_default_na=False,
    )

    # Limpiar nombres de columnas (quitar espacios y comillas)
    df_raw.columns = df_raw.columns.str.strip().str.strip('"')

    # ── OMITIR FILA 2 (fila de totales) ──────────────────
    # La identificamos porque la primera columna dice "Total"
    # o porque "Local ID" y "Artículo ID" están vacíos
    primera_col = df_raw.columns[0]
    mascara_total = df_raw[primera_col].str.strip().str.strip('"').str.lower() == "total"
    df = df_raw[~mascara_total].copy().reset_index(drop=True)

    if len(df) == 0:
        raise ValueError(f"El archivo {ruta.name} quedó vacío después de filtrar totales.")

    # ── CONVERTIR COLUMNAS NUMÉRICAS ──────────────────────
    cols_numericas = [
        "Venta Neta ($)",
        "Venta Neta Promo ($)",
        "Venta Unidades",
        "Venta Unidades Promo",
        "Costo Venta ($)",
        "Contribución ($)",
    ]
    for col in cols_numericas:
        if col in df.columns:
            df[col] = df[col].apply(limpiar_numero)

    # ── VERIFICAR COLUMNA DE VENTA ────────────────────────
    if COLUMNA_VENTA not in df.columns:
        candidatas = [c for c in df.columns if "venta neta" in c.lower() and "$" in c.lower()]
        if not candidatas:
            candidatas = [c for c in df.columns if "venta" in c.lower() and "$" in c.lower()]
        if not candidatas:
            raise ValueError(
                f"No se encontró '{COLUMNA_VENTA}' en {ruta.name}.\n"
                f"Columnas: {list(df.columns)}"
            )
        df = df.rename(columns={candidatas[0]: COLUMNA_VENTA})

    # Agregar columna Cliente al inicio
    df.insert(0, "Cliente", nombre_marca)

    return df


# ─────────────────────────────────────────────────────────
#  CALCULAR PARETO 80/20
# ─────────────────────────────────────────────────────────
def _pareto_un_local(df_local: pd.DataFrame) -> pd.DataFrame:
    """Aplica el corte 80/20 a un DataFrame ya filtrado por local."""
    df_local = df_local.sort_values(COLUMNA_VENTA, ascending=False).reset_index(drop=True)
    total = df_local[COLUMNA_VENTA].sum()
    df_local["_acum"] = df_local[COLUMNA_VENTA].cumsum() / total * 100
    idx_cruza = df_local[df_local["_acum"] >= PORCENTAJE * 100].index
    if len(idx_cruza) == 0:
        df_80 = df_local.copy()
    else:
        df_80 = df_local.iloc[: idx_cruza[0] + 1].copy()
    return df_80.drop(columns=["_acum"])


def calcular_pareto(df: pd.DataFrame, marca: str) -> tuple[pd.DataFrame, dict]:
    # Columnas para agrupar
    group_cols = ["Cliente"]
    for col in ["Cadena", "Local ID", "Artículo ID"]:
        if col in df.columns:
            group_cols.append(col)

    # Columnas numéricas a sumar
    cols_num = [c for c in [
        COLUMNA_VENTA,
        "Venta Neta Promo ($)",
        "Venta Unidades",
        "Venta Unidades Promo",
        "Costo Venta ($)",
        "Contribución ($)",
    ] if c in df.columns]

    df_agg = df.groupby(group_cols, as_index=False)[cols_num].sum()

    # Filtrar grupos con venta neta <= 0 (devoluciones que superan las ventas)
    df_agg = df_agg[df_agg[COLUMNA_VENTA] > 0].copy().reset_index(drop=True)

    if len(df_agg) == 0:
        raise ValueError(f"No hay filas con venta neta > 0 en {marca} después de agrupar.")

    # ── PARETO POR LOCAL ──────────────────────────────────
    # Para cada local hacemos el 80/20 independiente y luego consolidamos
    col_local = "Local ID" if "Local ID" in df_agg.columns else None
    if col_local:
        partes = [
            _pareto_un_local(df_agg[df_agg[col_local] == local].copy())
            for local in df_agg[col_local].unique()
        ]
        df_80 = pd.concat(partes, ignore_index=True)
    else:
        df_80 = _pareto_un_local(df_agg.copy())

    total = df_agg[COLUMNA_VENTA].sum()

    resumen = {
        "Cliente":            marca,
        "Total SKU-Local":    len(df_agg),
        "SKU-Local en 80%":   len(df_80),
        "% Filas":            f"{len(df_80)/len(df_agg)*100:.1f}%",
        "Venta Total ($)":    round(total, 0),
        "Venta cubierta ($)": round(df_80[COLUMNA_VENTA].sum(), 0),
        "% Venta cubierta":   f"{df_80[COLUMNA_VENTA].sum()/total*100:.1f}%",
        "Locales únicos":     df_80["Local ID"].nunique() if "Local ID" in df_80.columns else "-",
        "Artículos únicos":   df_80["Artículo ID"].nunique() if "Artículo ID" in df_80.columns else "-",
    }

    return df_80, resumen


# ─────────────────────────────────────────────────────────
#  GUARDAR EXCEL FORMATEADO
# ─────────────────────────────────────────────────────────
def guardar_excel(df_consol: pd.DataFrame,
                  resumenes: list[dict],
                  carpeta: Path) -> Path:
    fecha_str = datetime.today().strftime("%Y-%m-%d")
    ruta      = carpeta / f"pareto_consolidado_{fecha_str}.xlsx"
    df_res    = pd.DataFrame(resumenes)

    with pd.ExcelWriter(str(ruta), engine="openpyxl") as writer:
        df_consol.to_excel(writer, sheet_name="Consolidado 80%", index=False)
        df_res.to_excel(writer, sheet_name="Resumen", index=False)

    wb = load_workbook(str(ruta))
    _formato_hoja(wb["Consolidado 80%"])
    _formato_hoja(wb["Resumen"], es_resumen=True)
    wb.save(str(ruta))
    return ruta


def _formato_hoja(ws, es_resumen: bool = False):
    AZUL_OSCURO = "1A3A5C"
    AZUL_CLARO  = "EBF2FA"
    AZUL_TOTAL  = "D4E6F1"
    VERDE       = "1E6B3C"

    thin  = Side(style="thin", color="C0C0C0")
    borde = Border(left=thin, right=thin, top=thin, bottom=thin)

    # Header
    for cell in ws[1]:
        es_cliente = str(cell.value or "").lower() == "cliente"
        cell.fill      = PatternFill("solid", fgColor=VERDE if es_cliente else AZUL_OSCURO)
        cell.font      = Font(name="Arial", bold=True, color="FFFFFF", size=10)
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border    = borde
    ws.row_dimensions[1].height = 30

    # Filas de datos
    for i, row in enumerate(ws.iter_rows(min_row=2, max_row=ws.max_row), start=2):
        fill = PatternFill("solid", fgColor=AZUL_CLARO if i % 2 == 0 else "FFFFFF")
        for cell in row:
            header = str(ws.cell(row=1, column=cell.column).value or "")
            cell.fill   = fill
            cell.font   = Font(name="Arial", size=9)
            cell.border = borde
            if "$" in header and not es_resumen:
                cell.number_format = '#,##0'
                cell.alignment     = Alignment(horizontal="right", vertical="center")
            elif header in ["Local ID", "Artículo ID", "Fecha"]:
                cell.alignment = Alignment(horizontal="center", vertical="center")
            elif header == "Cliente":
                cell.font      = Font(name="Arial", size=9, bold=True, color="1E6B3C")
                cell.alignment = Alignment(horizontal="left", vertical="center")
            else:
                cell.alignment = Alignment(horizontal="left", vertical="center")
        ws.row_dimensions[i].height = 15

    # Fila de totales (solo consolidado)
    if not es_resumen:
        fila_t = ws.max_row + 1
        fill_t = PatternFill("solid", fgColor=AZUL_TOTAL)
        for col_idx, hdr_cell in enumerate(ws[1], start=1):
            header = str(hdr_cell.value or "")
            celda  = ws.cell(row=fila_t, column=col_idx)
            celda.fill   = fill_t
            celda.font   = Font(name="Arial", bold=True, size=9)
            celda.border = borde
            if col_idx == 1:
                celda.value     = "TOTAL"
                celda.alignment = Alignment(horizontal="left", vertical="center")
            elif "$" in header:
                col_l               = get_column_letter(col_idx)
                celda.value         = f"=SUM({col_l}2:{col_l}{fila_t-1})"
                celda.number_format = '#,##0'
                celda.alignment     = Alignment(horizontal="right", vertical="center")
        ws.row_dimensions[fila_t].height = 18

    # Anchos automáticos
    for col_cells in ws.columns:
        col_l   = get_column_letter(col_cells[0].column)
        max_len = max(
            (len(str(c.value)) for c in col_cells if c.value is not None),
            default=8
        )
        ws.column_dimensions[col_l].width = min(max(max_len + 2, 10), 35)

    ws.freeze_panes = "B2"


# ════════════════════════════════════════════════════════
#  AUDITORÍA DE NÚMEROS
# ════════════════════════════════════════════════════════
def auditar():
    """
    Para cada CSV muestra:
      - Encoding detectado
      - Columnas encontradas
      - Ejemplos de valores raw → parseados en cada columna numérica
      - Filas descartadas (venta <= 0 o fila de totales)
    """
    print("=" * 70)
    print("  AUDITORÍA DE LECTURA DE CSVs")
    print("=" * 70)

    cols_numericas = [
        "Venta Neta ($)",
        "Venta Neta Promo ($)",
        "Venta Unidades",
        "Venta Unidades Promo",
        "Costo Venta ($)",
        "Contribución ($)",
    ]

    csvs = sorted(CARPETA_DATA.glob("*.csv"))
    if not csvs:
        print(f"\n❌  No hay CSVs en {CARPETA_DATA}")
        return

    for ruta in csvs:
        print(f"\n{'─'*70}")
        print(f"  ARCHIVO: {ruta.name}")
        print(f"{'─'*70}")

        # Encoding
        bom = ruta.read_bytes()[:2]
        enc = "utf-16" if bom in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        print(f"  Encoding detectado : {enc}  (BOM: {bom.hex()})")

        # Leer raw
        sep = ","
        try:
            muestra = ruta.read_text(encoding=enc).splitlines()[:3]
            if muestra and muestra[0].count(";") > muestra[0].count(","):
                sep = ";"
        except Exception:
            pass
        print(f"  Separador          : '{sep}'")

        df_raw = pd.read_csv(ruta, sep=sep, encoding=enc,
                             dtype=str, keep_default_na=False)
        df_raw.columns = df_raw.columns.str.strip().str.strip('"')
        print(f"  Columnas leídas    : {list(df_raw.columns)}")
        print(f"  Filas totales raw  : {len(df_raw):,}")

        # Fila de totales
        primera_col = df_raw.columns[0]
        mask_total = df_raw[primera_col].str.strip().str.strip('"').str.lower() == "total"
        n_total = mask_total.sum()
        print(f"  Filas 'Total' omit.: {n_total}")
        df_work = df_raw[~mask_total].copy().reset_index(drop=True)

        # Por cada columna numérica: muestra raw → parseado
        print()
        for col in cols_numericas:
            if col not in df_work.columns:
                print(f"  [{col}]  ← NO EXISTE en este CSV")
                continue

            valores_raw = df_work[col].unique()
            print(f"  [{col}]  —  {len(valores_raw)} valores únicos raw")

            # Categorizar
            ejemplos = {}
            for v in valores_raw:
                parsed = limpiar_numero(v)
                categoria = _categorizar(str(v).strip(), parsed)
                ejemplos.setdefault(categoria, []).append((v, parsed))

            for cat, items in sorted(ejemplos.items()):
                muestra_items = items[:4]
                resto = len(items) - len(muestra_items)
                partes = [f'"{r}" → {p:,.0f}' for r, p in muestra_items]
                if resto > 0:
                    partes.append(f"... +{resto} más")
                print(f"    {cat:20s}: {' | '.join(partes)}")

        # Cuántas filas quedan después del filtro venta > 0
        if COLUMNA_VENTA in df_work.columns:
            df_work[COLUMNA_VENTA] = df_work[COLUMNA_VENTA].apply(limpiar_numero)
            n_cero    = (df_work[COLUMNA_VENTA] == 0).sum()
            n_neg     = (df_work[COLUMNA_VENTA] < 0).sum()
            n_validas = (df_work[COLUMNA_VENTA] > 0).sum()
            venta_tot = df_work.loc[df_work[COLUMNA_VENTA] > 0, COLUMNA_VENTA].sum()
            print(f"\n  Resumen '{COLUMNA_VENTA}':")
            print(f"    Filas venta > 0  : {n_validas:,}  →  venta total ${venta_tot:,.0f}")
            print(f"    Filas venta = 0  : {n_cero:,}  (descartadas)")
            print(f"    Filas venta < 0  : {n_neg:,}   (descartadas)")

    print(f"\n{'='*70}")
    print("  FIN AUDITORÍA")
    print(f"{'='*70}\n")


def _categorizar(raw: str, parsed: float) -> str:
    """Clasifica el formato del valor raw para mostrar en auditoría."""
    s = raw.strip().strip('"')
    if s in ("", "-"):
        return "vacío / guión"
    if parsed == 0.0 and s not in ("0", "0.0", "0,0"):
        return "→ 0 (no parseable)"
    if parsed < 0:
        return "negativo"
    if s.count(".") > 1:
        return "miles con puntos"
    if "," in s and "." in s:
        return "formato europeo"
    if s.count(".") == 1 and len(s.split(".")[1]) == 3:
        return "miles (un punto)"
    if s.count(".") == 1:
        return "decimal"
    return "entero"


# ════════════════════════════════════════════════════════
#  MAIN
# ════════════════════════════════════════════════════════
def main():
    print("=" * 60)
    print("  ANÁLISIS PARETO 80/20 — CONSOLIDACIÓN DE MARCAS")
    print(f"  {datetime.now().strftime('%A %d/%m/%Y %H:%M')}")
    print("=" * 60)

    if not CARPETA_DATA.exists():
        print(f"\n❌  No existe la carpeta: {CARPETA_DATA}")
        return

    csvs = sorted(CARPETA_DATA.glob("*.csv"))
    if not csvs:
        print(f"\n❌  No hay CSVs en {CARPETA_DATA}")
        return

    print(f"\n📂  {len(csvs)} marca(s) encontrada(s):")
    for f in csvs:
        print(f"    • {f.stem}")

    dfs_80    = []
    resumenes = []

    for ruta in csvs:
        marca = ruta.stem
        print(f"\n{'─'*50}")
        print(f"▶ {marca}")
        try:
            df = leer_csv(ruta)
            print(f"  Filas leídas:  {len(df):,}")
            print(f"  Venta total:   ${df[COLUMNA_VENTA].sum():,.0f}")

            df_80, resumen = calcular_pareto(df, marca)

            print(f"  Filas 80%:     {len(df_80):,}  ({resumen['% Filas']} del total)")
            print(f"  Venta cub.:    {resumen['% Venta cubierta']}")

            dfs_80.append(df_80)
            resumenes.append(resumen)

        except Exception as e:
            print(f"  ❌ Error: {e}")
            continue

    if not dfs_80:
        print("\n❌  No se procesó ninguna marca.")
        return

    print(f"\n{'─'*50}")
    print("▶ Consolidando y generando Excel...")

    df_final = pd.concat(dfs_80, ignore_index=True)

    sort_cols = ["Cliente"]
    if "Local ID" in df_final.columns:
        sort_cols.append("Local ID")
    sort_cols.append(COLUMNA_VENTA)
    asc = [True] * (len(sort_cols) - 1) + [False]
    df_final = df_final.sort_values(sort_cols, ascending=asc)

    CARPETA_OUT.mkdir(parents=True, exist_ok=True)
    excel = guardar_excel(df_final, resumenes, CARPETA_OUT)

    print(f"\n{'='*60}")
    print("  ✅  COMPLETADO")
    print(f"  →  {excel.name}")
    print(f"  •  Consolidado 80%:  {len(df_final):,} filas")
    print(f"  •  Resumen:          {len(resumenes)} marca(s)")
    print(f"{'='*60}")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "auditar":
        auditar()
    else:
        main()