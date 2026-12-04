"""
Informe Sisben: Excel con columnas ID, Número, Fecha, Nombre Solicitante, ...
Tipo de ficha = parte izquierda de "Nombre Solicitante" antes del separador " - " (guión con espacios),
p. ej. "MODIFICACIÓN DE FICHA - LUZ DARI..." → "MODIFICACIÓN DE FICHA".
Las agrupaciones por año y por mes se hacen siempre por tipo de ficha + período (no hay totales globales por mes/año).
"""
from __future__ import annotations

import io
import re
from datetime import date, datetime
from typing import Any

import numpy as np
import pandas as pd

from app.services.excel_importer import normalize_secretaria_key


def _norm_col(name: Any) -> str:
    return normalize_secretaria_key(name) if name is not None else ""


def _tipo_ficha_desde_nombre_solicitante(text: str) -> str:
    """
    Tipo de ficha = primera parte del nombre antes de " - " (como en Excel Sisben).
    Ej.: "MODIFICACIÓN DE FICHA - LUZ DARI BEDOYA AGUDELO" → "MODIFICACIÓN DE FICHA"
    Si no hay guión, se intenta coma/punto y coma; si no, el texto completo (recortado).
    """
    s = (text or "").strip()
    if not s:
        return "(Sin tipo)"
    s = re.sub(r"\s+", " ", s)
    parts = re.split(r"\s+-\s+", s, maxsplit=1)
    if len(parts) >= 2 and parts[0].strip():
        return parts[0].strip()[:300]
    for sep in [",", ";", "\n", "\r"]:
        if sep in s:
            part = s.split(sep)[0].strip()
            if part:
                return part[:300]
    out = s[:300].strip()
    return out if out else "(Sin tipo)"


def _parse_fecha_string(s: str) -> tuple[int | None, int | None]:
    """
    Texto típico de Excel en español/Windows: mes/día/año con AM/PM (locale en-US).
    Con dayfirst=True, "1/5/2026" se lee como 1-may en vez de 5-ene y reparte mal los meses.

    Heurística para a/b/aaaa:
    - Si a > 12 → día/mes (ej. 25/1/2026).
    - Si b > 12 → mes/día (ej. 1/25/2026 o 2/27/2026).
    - Si ambos ≤ 12 → mes/día (comportamiento habitual de Excel exportado en inglés).
    """
    s = s.strip()
    if not s:
        return None, None
    m = re.match(r"^(\d{1,2})[./-](\d{1,2})[./-](\d{4})", s)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if a > 12:
            dayfirst = True
        elif b > 12:
            dayfirst = False
        else:
            dayfirst = False  # M/D/Y (evita inflar meses 3–12 con datos solo de ene/feb)
        dt = pd.to_datetime(s, dayfirst=dayfirst, errors="coerce")
    else:
        dt = pd.to_datetime(s, dayfirst=False, errors="coerce")
    if pd.isna(dt):
        return None, None
    return int(dt.year), int(dt.month)


def _parse_fecha(val: Any) -> tuple[int | None, int | None]:
    """
    Devuelve (año, mes) para agrupar por tipo+año y tipo+mes.

    - Celdas de fecha reales en Excel: Timestamp/datetime → año/mes del calendario.
    - Serial numérico Excel (días desde 1899-12-30) en rango típico.
    - Cadenas: ver `_parse_fecha_string` (M/D/Y por defecto si es ambiguo).
    """
    if val is None:
        return None, None
    if isinstance(val, float) and pd.isna(val):
        return None, None

    try:
        if isinstance(val, pd.Timestamp):
            if pd.isna(val):
                return None, None
            return int(val.year), int(val.month)

        if isinstance(val, datetime):
            return int(val.year), int(val.month)

        if isinstance(val, date):
            return int(val.year), int(val.month)

        if isinstance(val, np.datetime64):
            ts = pd.Timestamp(val)
            if pd.isna(ts):
                return None, None
            return int(ts.year), int(ts.month)

        # Serial numérico de Excel (p. ej. columna numérica con formato fecha)
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            fv = float(val)
            if 35_000 <= fv <= 120_000:
                ts = pd.to_datetime(fv, unit="D", origin="1899-12-30", errors="coerce")
                if not pd.isna(ts):
                    return int(ts.year), int(ts.month)

        if isinstance(val, str):
            return _parse_fecha_string(val)

        dt = pd.to_datetime(val, errors="coerce")
        if pd.isna(dt):
            return None, None
        return int(dt.year), int(dt.month)
    except Exception:
        return None, None


def _detect_columns(df: pd.DataFrame) -> tuple[int, int, int | None, list[str]]:
    """Índices de Fecha, Nombre Solicitante y Dirección (columna E si existe)."""
    warnings: list[str] = []
    n = len(df.columns)
    norms = [_norm_col(str(df.columns[i]).strip()) for i in range(n)]
    idx_fecha = min(2, max(0, n - 1))
    idx_nombre = min(3, max(0, n - 1))
    idx_direccion: int | None = min(4, max(0, n - 1)) if n > 4 else None
    for i, nk in enumerate(norms):
        if nk == "fecha" or (nk.startswith("fecha") and "solicitante" not in nk):
            idx_fecha = i
        if "nombre" in nk and "solicitante" in nk:
            idx_nombre = i
        if nk == "nombre solicitante":
            idx_nombre = i
        if nk == "direccion" or nk.startswith("direccion"):
            idx_direccion = i
    if n < 4:
        warnings.append("Se esperan al menos 4 columnas (hasta Nombre Solicitante).")
    if n < 5 and idx_direccion is None:
        warnings.append("No hay columna Dirección (columna E); las anomalías por dirección no estarán disponibles.")
    return idx_fecha, idx_nombre, idx_direccion, warnings


def _series_tipos_ficha(nombres: pd.Series) -> pd.Series:
    """Extrae el tipo de ficha (texto antes de ' - ') de forma vectorizada."""
    s = (
        nombres.fillna("")
        .astype(str)
        .str.strip()
        .str.replace(r"\s+", " ", regex=True)
    )
    # Primera parte antes de " - "; si no hay separador, queda el texto completo.
    tipo = s.str.split(r"\s+-\s+", n=1, expand=True)[0].str.strip()
    tipo = tipo.where(tipo != "", "(Sin tipo)")
    return tipo.str.slice(0, 300)


def _series_anio_mes(fechas: pd.Series) -> tuple[pd.Series, pd.Series]:
    """
    Convierte la columna Fecha a (año, mes) de forma mayormente vectorizada.
    Las cadenas ambiguas usan la misma heurística M/D/Y del parser original.
    """
    # Caso rápido: ya vienen como datetime
    if pd.api.types.is_datetime64_any_dtype(fechas):
        ts = pd.to_datetime(fechas, errors="coerce")
        return ts.dt.year.astype("Int64"), ts.dt.month.astype("Int64")

    # Serial numérico Excel
    if pd.api.types.is_numeric_dtype(fechas):
        nums = pd.to_numeric(fechas, errors="coerce")
        mask = nums.between(35_000, 120_000)
        ts = pd.Series(pd.NaT, index=fechas.index, dtype="datetime64[ns]")
        if mask.any():
            ts.loc[mask] = pd.to_datetime(
                nums.loc[mask], unit="D", origin="1899-12-30", errors="coerce"
            )
        return ts.dt.year.astype("Int64"), ts.dt.month.astype("Int64")

    # Cadenas / mixtas: intentar formato US típico del export Sisben, luego fallback
    as_str = fechas.fillna("").astype(str).str.strip()
    ts = pd.to_datetime(as_str, format="%m/%d/%Y %I:%M:%S %p", errors="coerce")
    faltan = ts.isna() & as_str.ne("") & as_str.str.lower().ne("nan")
    if faltan.any():
        # Fallback con heurística fila a fila solo para las que fallaron (pocas en la práctica)
        parsed = as_str.loc[faltan].map(_parse_fecha)
        anios_f = parsed.map(lambda x: x[0])
        meses_f = parsed.map(lambda x: x[1])
        out_anio = ts.dt.year.astype("Int64")
        out_mes = ts.dt.month.astype("Int64")
        out_anio.loc[faltan] = pd.array(anios_f.tolist(), dtype="Int64")
        out_mes.loc[faltan] = pd.array(meses_f.tolist(), dtype="Int64")
        return out_anio, out_mes
    return ts.dt.year.astype("Int64"), ts.dt.month.astype("Int64")


def parse_sisben_excel(content: bytes) -> dict[str, Any]:
    """
    Lee el Excel y devuelve filas normalizadas + agregaciones.
    Implementación vectorizada (evita iterrows) para no saturar el worker en Azure
    con archivos grandes (~20k+ filas).
    """
    df = pd.read_excel(io.BytesIO(content), header=0, engine="openpyxl")
    warnings: list[str] = []
    if df.empty:
        return {
            "total_filas": 0,
            "filas_muestra": [],
            "por_tipo_ficha": [],
            "por_tipo_anio": [],
            "por_tipo_mes_anio": [],
            "nombres_repetidos": [],
            "direcciones_repetidas": [],
            "warnings": ["El archivo no tiene filas de datos."],
        }

    idx_fecha, idx_nombre, idx_direccion, det_warnings = _detect_columns(df)
    warnings.extend(det_warnings)

    nombres = df.iloc[:, idx_nombre]
    fechas = df.iloc[:, idx_fecha]
    nombre_txt = nombres.fillna("").astype(str).str.strip()
    # Evitar literales "nan" de celdas vacías convertidas
    nombre_txt = nombre_txt.where(~nombre_txt.str.lower().isin(["nan", "none"]), "")

    if idx_direccion is not None:
        dir_txt = df.iloc[:, idx_direccion].fillna("").astype(str).str.strip()
        dir_txt = dir_txt.where(~dir_txt.str.lower().isin(["nan", "none"]), "")
    else:
        dir_txt = pd.Series("", index=df.index, dtype=str)

    tipo_ficha = _series_tipos_ficha(nombre_txt)
    anio, mes = _series_anio_mes(fechas)

    work = pd.DataFrame(
        {
            "tipo_ficha": tipo_ficha,
            "nombre_solicitante": nombre_txt.str.slice(0, 500),
            "direccion": dir_txt,
            "anio": anio,
            "mes": mes,
        }
    )

    sin_fecha = int(work["anio"].isna().sum())
    if sin_fecha:
        warnings.append(
            f"{sin_fecha} fila(s) sin fecha válida en la columna Fecha "
            "(no entran en agregados por tipo+año ni por tipo+mes)."
        )

    por_tipo = (
        work.groupby("tipo_ficha", dropna=False)
        .size()
        .sort_values(ascending=False)
        .reset_index(name="cantidad")
    )
    por_tipo_list = [
        {"tipo_ficha": str(r.tipo_ficha), "cantidad": int(r.cantidad)}
        for r in por_tipo.itertuples(index=False)
    ]

    con_anio = work.dropna(subset=["anio"])
    por_tipo_anio = (
        con_anio.groupby(["tipo_ficha", "anio"], dropna=False)
        .size()
        .reset_index(name="cantidad")
        .sort_values(["anio", "tipo_ficha"])
    )
    por_tipo_anio_list = [
        {"tipo_ficha": str(r.tipo_ficha), "anio": int(r.anio), "cantidad": int(r.cantidad)}
        for r in por_tipo_anio.itertuples(index=False)
    ]

    con_mes = work.dropna(subset=["anio", "mes"])
    por_tipo_mes = (
        con_mes.groupby(["tipo_ficha", "anio", "mes"], dropna=False)
        .size()
        .reset_index(name="cantidad")
        .sort_values(["anio", "mes", "tipo_ficha"])
    )
    por_tipo_mes_list = [
        {
            "tipo_ficha": str(r.tipo_ficha),
            "anio": int(r.anio),
            "mes": int(r.mes),
            "mes_label": f"{int(r.anio)}-{int(r.mes):02d}",
            "cantidad": int(r.cantidad),
        }
        for r in por_tipo_mes.itertuples(index=False)
    ]

    # Muestra (máx. 50) — mismo orden del archivo
    muestra_df = work.head(50)
    muestra = [
        {
            "tipo_ficha": str(r.tipo_ficha),
            "nombre_solicitante": str(r.nombre_solicitante),
            "anio": int(r.anio) if pd.notna(r.anio) else None,
            "mes": int(r.mes) if pd.notna(r.mes) else None,
            "mes_label": (
                f"{int(r.anio)}-{int(r.mes):02d}"
                if pd.notna(r.anio) and pd.notna(r.mes)
                else None
            ),
        }
        for r in muestra_df.itertuples(index=False)
    ]

    nombres_rep = (
        work.loc[work["nombre_solicitante"] != "", "nombre_solicitante"]
        .value_counts()
        .loc[lambda s: s >= 2]
    )
    nombres_rep_list = [
        {"nombre_solicitante": str(k), "veces": int(v)}
        for k, v in nombres_rep.items()
    ]

    dirs_rep = (
        work.loc[work["direccion"] != "", "direccion"]
        .value_counts()
        .loc[lambda s: s >= 2]
    )
    dirs_rep_list = [{"direccion": str(k), "veces": int(v)} for k, v in dirs_rep.items()]

    return {
        "total_filas": int(len(work)),
        "filas_muestra": muestra,
        "por_tipo_ficha": por_tipo_list,
        "por_tipo_anio": por_tipo_anio_list,
        "por_tipo_mes_anio": por_tipo_mes_list,
        "nombres_repetidos": nombres_rep_list,
        "direcciones_repetidas": dirs_rep_list,
        "warnings": warnings,
    }
