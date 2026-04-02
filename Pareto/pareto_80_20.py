"""Análisis Pareto 80/20 — consolida ventas por marca y enriquece con Código EAN."""
import pandas as pd
from pathlib import Path
from datetime import datetime

_ROOT         = Path(__file__).resolve().parent
CARPETA_DATA  = _ROOT / "data" / "ventas"
PORCENTAJE    = 0.80
COLUMNA_VENTA = "Venta Neta ($)"


# ── Parseo de números ─────────────────────────────────────

def limpiar_numero(valor) -> float:
    if pd.isna(valor) or str(valor).strip() in ("", '""', "-"):
        return 0.0
    s = str(valor).strip().strip('"')
    negativo = False
    if s.startswith("(") and s.endswith(")"):
        s = s[1:-1]
        negativo = True
    puntos = s.count(".")
    comas  = s.count(",")
    if comas >= 1 and puntos == 0:
        s = s.replace(",", "")
    elif comas == 1 and puntos == 1:
        s = s.replace(".", "").replace(",", ".")
    elif puntos > 1 and comas == 0:
        s = s.replace(".", "")
    elif puntos == 1 and comas == 0:
        if len(s.split(".")[1]) == 3:
            s = s.replace(".", "")
    try:
        resultado = float(s)
        return -resultado if negativo else resultado
    except ValueError:
        return 0.0


# ── Lectura de CSV por marca ──────────────────────────────

def leer_csv(ruta: Path) -> pd.DataFrame:
    bom = ruta.read_bytes()[:2]
    enc = "utf-16" if bom in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
    sep = ","
    try:
        muestra = ruta.read_text(encoding=enc).splitlines()[:3]
        if muestra and muestra[0].count(";") > muestra[0].count(","):
            sep = ";"
    except Exception:
        pass

    df_raw = pd.read_csv(ruta, sep=sep, encoding=enc, dtype=str, keep_default_na=False)
    df_raw.columns = df_raw.columns.str.strip().str.strip('"')

    primera_col = df_raw.columns[0]
    df = df_raw[df_raw[primera_col].str.strip().str.strip('"').str.lower() != "total"].copy()
    df = df.reset_index(drop=True)

    if len(df) == 0:
        raise ValueError(f"{ruta.name} quedó vacío tras filtrar totales")

    for col in ["Venta Neta ($)", "Venta Neta Promo ($)", "Venta Unidades",
                "Venta Unidades Promo", "Costo Venta ($)", "Contribución ($)"]:
        if col in df.columns:
            df[col] = df[col].apply(limpiar_numero)

    if COLUMNA_VENTA not in df.columns:
        candidatas = [c for c in df.columns if "venta neta" in c.lower() and "$" in c.lower()]
        if not candidatas:
            candidatas = [c for c in df.columns if "venta" in c.lower() and "$" in c.lower()]
        if not candidatas:
            raise ValueError(f"'{COLUMNA_VENTA}' no encontrada en {ruta.name}. Cols: {list(df.columns)}")
        df = df.rename(columns={candidatas[0]: COLUMNA_VENTA})

    df.insert(0, "Cliente", ruta.stem)
    return df


# ── Cálculo Pareto ────────────────────────────────────────

def _pareto_un_local(df_local: pd.DataFrame) -> pd.DataFrame:
    df_local = df_local.sort_values(COLUMNA_VENTA, ascending=False).reset_index(drop=True)
    total    = df_local[COLUMNA_VENTA].sum()
    df_local["_acum"] = df_local[COLUMNA_VENTA].cumsum() / total * 100
    idx_cruza = df_local[df_local["_acum"] >= PORCENTAJE * 100].index
    df_80 = df_local.copy() if len(idx_cruza) == 0 else df_local.iloc[:idx_cruza[0] + 1].copy()
    return df_80.drop(columns=["_acum"])


def calcular_pareto(df: pd.DataFrame, marca: str) -> tuple[pd.DataFrame, dict]:
    group_cols = ["Cliente"]
    for col in ["Cadena", "Comuna", "Local ID", "Local", "Sección",
                "Rubro", "Sub Rubro", "Categoría", "Artículo ID", "Artículo"]:
        if col in df.columns:
            group_cols.append(col)

    cols_num = [c for c in [COLUMNA_VENTA, "Venta Neta Promo ($)", "Venta Unidades",
                             "Venta Unidades Promo", "Costo Venta ($)", "Contribución ($)"]
                if c in df.columns]

    df_agg = df.groupby(group_cols, as_index=False)[cols_num].sum()
    df_agg = df_agg[df_agg[COLUMNA_VENTA] > 0].copy().reset_index(drop=True)

    if len(df_agg) == 0:
        raise ValueError(f"Sin venta neta > 0 en {marca}")

    col_local = "Local ID" if "Local ID" in df_agg.columns else None
    if col_local:
        partes = [_pareto_un_local(df_agg[df_agg[col_local] == local].copy())
                  for local in df_agg[col_local].unique()]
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


# ── EAN ───────────────────────────────────────────────────

def cargar_ean() -> pd.DataFrame | None:
    ruta = _ROOT / "data" / "maestra_ean.csv"
    if not ruta.exists():
        return None
    df = pd.read_csv(ruta, dtype=str, encoding="utf-8-sig")
    df.columns = [c.strip() for c in df.columns]
    if "Artículo ID" not in df.columns or "Código EAN" not in df.columns:
        return None
    df["Artículo ID"] = df["Artículo ID"].astype(str).str.strip().str.lstrip("0")
    df["Código EAN"]  = df["Código EAN"].astype(str).str.strip()
    return df[["Artículo ID", "Código EAN"]].drop_duplicates(subset=["Artículo ID"])


def _unir_ean(df: pd.DataFrame, df_ean: pd.DataFrame) -> pd.DataFrame:
    df["Artículo ID"] = df["Artículo ID"].astype(str).str.strip()
    df = df.merge(df_ean, on="Artículo ID", how="left")
    cols = list(df.columns)
    if "Código EAN" in cols and "Artículo ID" in cols:
        cols.remove("Código EAN")
        cols.insert(cols.index("Artículo ID") + 1, "Código EAN")
        df = df[cols]
    return df


# ── Guardar resultados ────────────────────────────────────

def _limpiar_salidas_antiguas():
    """Borra archivos de salida con fecha en el nombre (runs anteriores)."""
    for patron in ["pareto_consolidado_*.csv", "pareto_resumen_*.csv",
                   "pareto_con_stock_*.csv", "pareto_*.xlsx"]:
        for f in _ROOT.glob(patron):
            f.unlink()


def guardar(df_consol: pd.DataFrame, resumenes: list[dict]):
    _limpiar_salidas_antiguas()
    df_consol.to_csv(_ROOT / "pareto_consolidado.csv", index=False, encoding="utf-8-sig")
    pd.DataFrame(resumenes).to_csv(_ROOT / "pareto_resumen.csv", index=False, encoding="utf-8-sig")


# ── Main ──────────────────────────────────────────────────

def main():
    csvs = sorted(CARPETA_DATA.glob("*.csv"))
    if not csvs:
        print(f"  ❌ Sin CSVs en {CARPETA_DATA}")
        return

    dfs_80: list[pd.DataFrame] = []
    resumenes: list[dict]      = []

    for ruta in csvs:
        marca = ruta.stem
        try:
            df = leer_csv(ruta)
            df_80, resumen = calcular_pareto(df, marca)
            print(f"  ✓ {marca}: {len(df_80):,} filas ({resumen['% Venta cubierta']} venta)")
            dfs_80.append(df_80)
            resumenes.append(resumen)
        except Exception as e:
            print(f"  ❌ {marca}: {e}")

    if not dfs_80:
        print("  ❌ Sin marcas procesadas")
        return

    df_final = pd.concat(dfs_80, ignore_index=True)

    df_ean = cargar_ean()
    if df_ean is not None:
        antes = len(df_final)
        df_final = _unir_ean(df_final, df_ean)
        n_ean = df_final["Código EAN"].notna().sum()
        print(f"  ✓ EAN: {n_ean:,}/{antes:,} artículos con código")
    else:
        print("  ℹ  Sin EAN (corre scrapers/maestra.py)")

    sort_cols = ["Cliente"]
    if "Local ID" in df_final.columns:
        sort_cols.append("Local ID")
    sort_cols.append(COLUMNA_VENTA)
    df_final = df_final.sort_values(sort_cols, ascending=[True] * (len(sort_cols) - 1) + [False])

    guardar(df_final, resumenes)
    print(f"  ✓ pareto_consolidado.csv — {len(df_final):,} filas, {len(resumenes)} marca(s)")


# ── Auditoría (diagnóstico) ───────────────────────────────

def _categorizar(raw: str, parsed: float) -> str:
    s = raw.strip().strip('"')
    if s in ("", "-"):                              return "vacío / guión"
    if parsed == 0.0 and s not in ("0","0.0","0,0"): return "→ 0 (no parseable)"
    if parsed < 0:                                  return "negativo"
    if s.count(".") > 1:                            return "miles con puntos"
    if "," in s and "." in s:                       return "formato europeo"
    if s.count(".") == 1 and len(s.split(".")[1]) == 3: return "miles (un punto)"
    if s.count(".") == 1:                           return "decimal"
    return "entero"


def auditar():
    csvs = sorted(CARPETA_DATA.glob("*.csv"))
    if not csvs:
        print(f"❌ Sin CSVs en {CARPETA_DATA}")
        return
    cols_num = ["Venta Neta ($)", "Venta Neta Promo ($)", "Venta Unidades",
                "Venta Unidades Promo", "Costo Venta ($)", "Contribución ($)"]
    for ruta in csvs:
        print(f"\n── {ruta.name} " + "─" * 40)
        bom = ruta.read_bytes()[:2]
        enc = "utf-16" if bom in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig"
        df_raw = pd.read_csv(ruta, encoding=enc, dtype=str, keep_default_na=False)
        df_raw.columns = df_raw.columns.str.strip().str.strip('"')
        print(f"  Cols: {list(df_raw.columns)}")
        primera = df_raw.columns[0]
        df = df_raw[df_raw[primera].str.strip().str.lower() != "total"].copy()
        for col in cols_num:
            if col not in df.columns:
                continue
            vals = df[col].unique()
            ejemplos: dict[str, list] = {}
            for v in vals:
                p = limpiar_numero(v)
                ejemplos.setdefault(_categorizar(str(v).strip(), p), []).append((v, p))
            print(f"  [{col}]")
            for cat, items in sorted(ejemplos.items()):
                muestra = " | ".join(f'"{r}"→{p:,.0f}' for r, p in items[:3])
                extra   = f" +{len(items)-3} más" if len(items) > 3 else ""
                print(f"    {cat:22s}: {muestra}{extra}")


if __name__ == "__main__":
    import sys
    if len(sys.argv) > 1 and sys.argv[1] == "auditar":
        auditar()
    else:
        main()
