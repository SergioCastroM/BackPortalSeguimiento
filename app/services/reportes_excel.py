"""Generación de archivos .xlsx reales para reportes de administración."""
from __future__ import annotations

import io
from openpyxl import Workbook
from openpyxl.styles import Font
from openpyxl.utils import get_column_letter
from sqlalchemy import and_, func
from sqlalchemy.orm import Session, joinedload

from app.models import (
    IndicadorProducto,
    Meta,
    Producto,
    Programa,
    Sector,
    Secretaria,
    SeguimientoMeta,
)
from app.services.dashboard_service import dashboard_global, dashboard_secretaria
from app.services.periodo_config import (
    etiqueta_periodo,
    get_tipo_periodo,
    nombre_periodo,
    numeros_periodo,
)

_VALOR_ESPERADO_BY_ANIO = {
    2024: "valor_esperado_2024",
    2025: "valor_esperado_2025",
    2026: "valor_esperado_2026",
    2027: "valor_esperado_2027",
}


def _valor_esperado_meta_por_anio(meta: Meta, anio: int) -> float:
    attr = _VALOR_ESPERADO_BY_ANIO.get(anio)
    if not attr:
        return 0.0
    v = getattr(meta, attr, None)
    return float(v or 0)


def _seguimientos_por_trimestre(meta: Meta, anio: int, max_n: int = 4) -> dict[int, SeguimientoMeta]:
    out: dict[int, SeguimientoMeta] = {}
    for s in meta.seguimientos or []:
        if s.anio == anio and 1 <= s.trimestre <= max_n:
            out[s.trimestre] = s
    return out


def _cell_seg_num(seg: SeguimientoMeta | None, attr: str) -> float | str:
    if not seg:
        return ""
    v = getattr(seg, attr, None)
    if v is None:
        return ""
    return float(v)


def _cell_seg_text(seg: SeguimientoMeta | None, attr: str) -> str:
    if not seg:
        return ""
    v = getattr(seg, attr, None)
    if v is None:
        return ""
    return str(v).strip()


def _cell_seg_fecha(seg: SeguimientoMeta | None) -> str:
    if not seg or not seg.fecha_registro:
        return ""
    return seg.fecha_registro.isoformat()


def _append_sheet_metas_seguimiento_trimestres(
    wb: Workbook,
    db: Session,
    anio: int,
    bold: Font,
) -> None:
    """Una fila por meta activa; por cada período visible del año: valores de seguimiento."""
    tipo = get_tipo_periodo(db)
    periodos = numeros_periodo(tipo)
    metas = (
        db.query(Meta)
        .filter(Meta.activo == True)
        .options(
            joinedload(Meta.secretaria),
            joinedload(Meta.indicador_producto)
            .joinedload(IndicadorProducto.producto)
            .joinedload(Producto.programa)
            .joinedload(Programa.sector),
            joinedload(Meta.seguimientos),
        )
        .order_by(Meta.secretaria_id, Meta.id)
        .all()
    )

    ws = wb.create_sheet("Metas y seguimiento")
    base_headers = [
        "ID meta",
        "Secretaría",
        "Descripción",
        "Cód. indicador",
        "Nombre indicador",
        "Sector",
        f"Valor esperado {anio}",
    ]
    per_t_headers = [
        "Valor ejecutado",
        "Recursos ejecutados",
        "% cumplimiento",
        "Evidencia",
        "Observaciones",
        "Fecha registro",
    ]
    header_row: list[str] = list(base_headers)
    for t in periodos:
        for h in per_t_headers:
            header_row.append(f"{etiqueta_periodo(tipo, t)} — {h}")
    ws.append(header_row)
    for c in ws[1]:
        c.font = bold
    ws.freeze_panes = "A2"

    for meta in metas:
        ip = meta.indicador_producto
        sector_n = ""
        if ip and ip.producto and ip.producto.programa and ip.producto.programa.sector:
            sector_n = ip.producto.programa.sector.nombre or ""
        sec_nombre = meta.secretaria.nombre if meta.secretaria else ""
        by_t = _seguimientos_por_trimestre(meta, anio, max(periodos))
        row: list = [
            meta.id,
            sec_nombre,
            meta.descripcion or "",
            (ip.codigo if ip else "") or "",
            (ip.nombre if ip else "") or "",
            sector_n,
            _valor_esperado_meta_por_anio(meta, anio),
        ]
        for t in periodos:
            s = by_t.get(t)
            row.extend(
                [
                    _cell_seg_num(s, "valor_ejecutado"),
                    _cell_seg_num(s, "recursos_ejecutados"),
                    _cell_seg_num(s, "porcentaje_cumplimiento"),
                    _cell_seg_text(s, "evidencia"),
                    _cell_seg_text(s, "observaciones"),
                    _cell_seg_fecha(s),
                ]
            )
        ws.append(row)

    # Anchos razonables (muchas columnas; evita autosize pesado)
    widths = [10, 28, 48, 14, 32, 22, 16]
    for _ in periodos:
        widths.extend([16, 16, 12, 36, 36, 22])
    for idx, wch in enumerate(widths, start=1):
        if idx <= ws.max_column:
            ws.column_dimensions[get_column_letter(idx)].width = min(wch, 50)


def _autosize_columns(ws, max_width: int = 48) -> None:
    for col in ws.columns:
        letter = col[0].column_letter
        width = min(max(len(str(c.value or "")) for c in col) + 2, max_width)
        ws.column_dimensions[letter].width = width


def build_reporte_consolidado_anual_excel(db: Session, anio: int) -> bytes:
    """
    Excel del año completo (todos los períodos configurados: C1–C3 o T1–T4).
    No filtra por un solo cuatrimestre/trimestre.
    """
    tipo = get_tipo_periodo(db)
    periodos = numeros_periodo(tipo)
    nom_plural = nombre_periodo(tipo, plural=True)
    bold = Font(bold=True)

    total_metas = db.query(func.count(Meta.id)).filter(Meta.activo == True).scalar() or 0
    con_seg_anio = (
        db.query(func.count(func.distinct(SeguimientoMeta.meta_id)))
        .filter(SeguimientoMeta.anio == anio)
        .scalar()
    ) or 0
    pendientes_anio = max(0, int(total_metas) - int(con_seg_anio))
    prom_anio = (
        db.query(func.coalesce(func.avg(SeguimientoMeta.porcentaje_cumplimiento), 0))
        .filter(SeguimientoMeta.anio == anio)
        .scalar()
    )
    porcentaje_prom_anio = float(prom_anio or 0)

    # Promedio % por secretaría y período (+ promedio anual de esa secretaría)
    sec_period_rows = (
        db.query(
            Secretaria.id,
            Secretaria.nombre,
            SeguimientoMeta.trimestre,
            func.avg(SeguimientoMeta.porcentaje_cumplimiento),
            func.count(SeguimientoMeta.id),
        )
        .join(Meta, and_(Meta.secretaria_id == Secretaria.id, Meta.activo == True))
        .join(
            SeguimientoMeta,
            and_(SeguimientoMeta.meta_id == Meta.id, SeguimientoMeta.anio == anio),
        )
        .group_by(Secretaria.id, Secretaria.nombre, SeguimientoMeta.trimestre)
        .all()
    )
    metas_por_sec = dict(
        db.query(Meta.secretaria_id, func.count(Meta.id))
        .filter(Meta.activo == True)
        .group_by(Meta.secretaria_id)
        .all()
    )
    by_sec: dict[int, dict] = {}
    for sid, nombre, trim, avg_pct, _cnt in sec_period_rows:
        if sid not in by_sec:
            by_sec[sid] = {"nombre": nombre, "t": {}}
        by_sec[sid]["t"][int(trim)] = float(avg_pct or 0)

    # Incluir secretarías sin seguimiento en el año
    for sec in db.query(Secretaria).order_by(Secretaria.nombre).all():
        if sec.id not in by_sec:
            by_sec[sec.id] = {"nombre": sec.nombre, "t": {}}

    wb = Workbook()
    ws0 = wb.active
    ws0.title = "Resumen"
    ws0["A1"] = f"Consolidado anual — Año {anio} · {nom_plural}"
    ws0["A1"].font = bold
    resumen_rows = [
        ("Total metas activas", int(total_metas)),
        (f"Con seguimiento en al menos un {nombre_periodo(tipo).lower()} del año", int(con_seg_anio)),
        ("Pendientes (sin ningún seguimiento en el año)", int(pendientes_anio)),
        ("% cumplimiento promedio (todos los períodos del año)", round(porcentaje_prom_anio, 2)),
    ]
    for i, (k, v) in enumerate(resumen_rows, start=3):
        ws0.cell(row=i, column=1, value=k).font = bold
        ws0.cell(row=i, column=2, value=v)
    _autosize_columns(ws0)

    ws1 = wb.create_sheet("Por secretaría")
    header_sec = ["ID", "Secretaría", "Total metas", *[etiqueta_periodo(tipo, n) for n in periodos], "Promedio año"]
    ws1.append(header_sec)
    for c in ws1[1]:
        c.font = bold
    for sid in sorted(by_sec.keys(), key=lambda i: by_sec[i]["nombre"]):
        info = by_sec[sid]
        vals = [info["t"].get(n) for n in periodos]
        con_dato = [v for v in vals if v is not None]
        prom = round(sum(con_dato) / len(con_dato), 2) if con_dato else ""
        ws1.append(
            [
                sid,
                info["nombre"],
                int(metas_por_sec.get(sid, 0)),
                *[round(v, 2) if v is not None else "" for v in vals],
                prom,
            ]
        )
    _autosize_columns(ws1)

    # Cobertura: % de metas con seguimiento por período
    ws2 = wb.create_sheet(f"Cobertura por {nombre_periodo(tipo).lower()}")
    cobertura_header = ["Secretaría", *[etiqueta_periodo(tipo, n) for n in periodos]]
    ws2.append(cobertura_header)
    for c in ws2[1]:
        c.font = bold

    # metas con seguimiento por secretaría/período
    cov_rows = (
        db.query(
            Secretaria.id,
            Secretaria.nombre,
            SeguimientoMeta.trimestre,
            func.count(func.distinct(SeguimientoMeta.meta_id)),
        )
        .join(Meta, and_(Meta.secretaria_id == Secretaria.id, Meta.activo == True))
        .join(
            SeguimientoMeta,
            and_(SeguimientoMeta.meta_id == Meta.id, SeguimientoMeta.anio == anio),
        )
        .group_by(Secretaria.id, Secretaria.nombre, SeguimientoMeta.trimestre)
        .all()
    )
    cov_map: dict[int, dict] = {}
    for sid, nombre, trim, cnt in cov_rows:
        if sid not in cov_map:
            cov_map[sid] = {"nombre": nombre, "t": {}}
        cov_map[sid]["t"][int(trim)] = int(cnt)
    for sec in db.query(Secretaria).order_by(Secretaria.nombre).all():
        if sec.id not in cov_map:
            cov_map[sec.id] = {"nombre": sec.nombre, "t": {}}
    for sid in sorted(cov_map.keys(), key=lambda i: cov_map[i]["nombre"]):
        info = cov_map[sid]
        total_m = int(metas_por_sec.get(sid, 0))
        row = [info["nombre"]]
        for n in periodos:
            c = info["t"].get(n, 0)
            pct = round((c / total_m) * 100, 1) if total_m else ""
            row.append(pct)
        ws2.append(row)
    _autosize_columns(ws2)

    _append_sheet_metas_seguimiento_trimestres(wb, db, anio, bold)
    # Añadir columnas de total año al final de "Metas y seguimiento"
    ws_metas = wb["Metas y seguimiento"]
    # Columnas base = 7; luego 6 por período
    col_total_ej = 7 + len(periodos) * 6 + 1
    col_total_pct = col_total_ej + 1
    ws_metas.cell(row=1, column=col_total_ej, value="Total año — Valor ejecutado").font = bold
    ws_metas.cell(row=1, column=col_total_pct, value="Total año — % cumplimiento (prom.)").font = bold
    for r in range(2, ws_metas.max_row + 1):
        # sumar columnas de valor ejecutado de cada período (primera de cada bloque de 6)
        suma = 0.0
        pcts: list[float] = []
        for i, _t in enumerate(periodos):
            col_ej = 8 + i * 6  # Valor ejecutado del período
            col_pct = col_ej + 2  # % cumplimiento
            v_ej = ws_metas.cell(row=r, column=col_ej).value
            v_pct = ws_metas.cell(row=r, column=col_pct).value
            if isinstance(v_ej, (int, float)):
                suma += float(v_ej)
            if isinstance(v_pct, (int, float)):
                pcts.append(float(v_pct))
        ws_metas.cell(row=r, column=col_total_ej, value=suma if suma or pcts else "")
        ws_metas.cell(
            row=r,
            column=col_total_pct,
            value=round(sum(pcts) / len(pcts), 2) if pcts else "",
        )
    ws_metas.column_dimensions[get_column_letter(col_total_ej)].width = 22
    ws_metas.column_dimensions[get_column_letter(col_total_pct)].width = 28

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def build_reporte_total_excel(db: Session, anio: int, trimestre: int) -> bytes:
    data = dashboard_global(db, anio, trimestre)
    wb = Workbook()

    ws0 = wb.active
    ws0.title = "Resumen"
    bold = Font(bold=True)
    tipo = get_tipo_periodo(db)
    lab = etiqueta_periodo(tipo, trimestre)
    nom = nombre_periodo(tipo)
    ws0["A1"] = f"Consolidado total — Año {anio} · {nom} {lab}"
    ws0["A1"].font = bold
    kpis = data["kpis"]
    rows = [
        ("Total metas activas", kpis["total_metas"]),
        (f"Con seguimiento en el {nom.lower()}", kpis["con_seguimiento"]),
        ("Pendientes", kpis["pendientes"]),
        ("% cumplimiento promedio", kpis["porcentaje_cumplimiento_prom"]),
    ]
    for i, (k, v) in enumerate(rows, start=3):
        ws0.cell(row=i, column=1, value=k).font = bold
        ws0.cell(row=i, column=2, value=v)
    _autosize_columns(ws0)

    ws1 = wb.create_sheet("Por secretaría")
    ws1.append(["ID", "Secretaría", "Total metas", "% cumplimiento (prom.)"])
    for c in ws1[1]:
        c.font = bold
    for row in data["por_secretaria"]:
        ws1.append(
            [
                row["secretaria_id"],
                row["secretaria_nombre"],
                row["total_metas"],
                round(row["porcentaje"], 2),
            ]
        )
    _autosize_columns(ws1)

    ws2 = wb.create_sheet("Por sector")
    ws2.append(["ID", "Sector", "Cantidad metas", "% del total"])
    for c in ws2[1]:
        c.font = bold
    for row in data["por_sector"]:
        ws2.append(
            [
                row["sector_id"],
                row["sector_nombre"],
                row["cantidad"],
                row["porcentaje"],
            ]
        )
    _autosize_columns(ws2)

    # % de metas activas con seguimiento en cada trimestre (filas = secretarías)
    tipo = get_tipo_periodo(db)
    periodos = numeros_periodo(tipo)
    ws3 = wb.create_sheet(f"Cobertura por {nombre_periodo(tipo).lower()}")
    by_sec: dict[int, dict] = {}
    for h in data["heatmap"]:
        sid = h["secretaria_id"]
        if sid not in by_sec:
            by_sec[sid] = {"nombre": h["secretaria_nombre"], "t": {}}
        by_sec[sid]["t"][h["trimestre"]] = h["porcentaje"]
    ws3.append(["Secretaría", *[etiqueta_periodo(tipo, n) for n in periodos]])
    for c in ws3[1]:
        c.font = bold
    for sid in sorted(by_sec.keys()):
        info = by_sec[sid]
        ws3.append(
            [
                info["nombre"],
                *[info["t"].get(n) if info["t"].get(n) is not None else "" for n in periodos],
            ]
        )
    _autosize_columns(ws3)

    _append_sheet_metas_seguimiento_trimestres(wb, db, anio, bold)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def build_reporte_secretaria_excel(
    db: Session, secretaria_id: int, anio: int, trimestre: int
) -> bytes:
    data = dashboard_secretaria(db, secretaria_id, anio, trimestre)
    wb = Workbook()
    ws = wb.active
    ws.title = "Resumen"
    bold = Font(bold=True)
    sec = data["secretaria"]
    tipo = get_tipo_periodo(db)
    lab = etiqueta_periodo(tipo, trimestre)
    nom = nombre_periodo(tipo)
    ws["A1"] = f"Reporte secretaría: {sec.get('nombre', '')} — {anio} {lab}"
    ws["A1"].font = bold
    k = data["kpis"]
    for i, (label, val) in enumerate(
        [
            ("Total metas", k["total_metas"]),
            (f"Registradas en el {nom.lower()}", k["registradas"]),
            ("Pendientes", k["pendientes"]),
            ("% cumplimiento", k["porcentaje_cumplimiento"]),
        ],
        start=3,
    ):
        ws.cell(row=i, column=1, value=label).font = bold
        ws.cell(row=i, column=2, value=val)
    _autosize_columns(ws)

    ws2 = wb.create_sheet("Metas")
    ws2.append(
        [
            "ID meta",
            "Descripción",
            "Indicador",
            "Sector",
            "Valor esperado 2026",
            f"% cumpl. {lab}",
            "Valor ejecutado",
        ]
    )
    for c in ws2[1]:
        c.font = bold
    for m in data["metas"]:
        ip = m.get("indicador_producto") or {}
        sector = ""
        if ip.get("producto") and ip["producto"].get("programa"):
            pr = ip["producto"]["programa"]
            if pr.get("sector"):
                sector = pr["sector"].get("nombre") or ""
        seg_t = next(
            (s for s in m.get("seguimientos", []) if s["anio"] == anio and s["trimestre"] == trimestre),
            None,
        )
        ws2.append(
            [
                m["id"],
                (m.get("descripcion") or "")[:500],
                ip.get("nombre") or ip.get("codigo") or "",
                sector,
                m.get("valor_esperado_2026", 0),
                float(seg_t["porcentaje_cumplimiento"]) if seg_t else "",
                "",
            ]
        )
    # Valor ejecutado: requiere datos de ORM; usar metas_esperado_vs_ejecutado
    ev_by_id = {x["meta_id"]: x for x in data.get("metas_esperado_vs_ejecutado", [])}
    for row_idx in range(2, ws2.max_row + 1):
        mid = ws2.cell(row=row_idx, column=1).value
        if mid in ev_by_id:
            ws2.cell(row=row_idx, column=7, value=ev_by_id[mid]["ejecutado"])
    _autosize_columns(ws2)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def build_reporte_sector_excel(db: Session, sector_id: int, anio: int, trimestre: int) -> bytes:
    sector = db.get(Sector, sector_id)
    nombre_sec = sector.nombre if sector else f"ID {sector_id}"

    q = (
        db.query(Meta, Secretaria.nombre, SeguimientoMeta)
        .join(Secretaria, Meta.secretaria_id == Secretaria.id)
        .join(IndicadorProducto, Meta.indicador_producto_id == IndicadorProducto.id)
        .join(Producto, IndicadorProducto.producto_id == Producto.id)
        .join(Programa, Producto.programa_id == Programa.id)
        .outerjoin(
            SeguimientoMeta,
            and_(
                SeguimientoMeta.meta_id == Meta.id,
                SeguimientoMeta.anio == anio,
                SeguimientoMeta.trimestre == trimestre,
            ),
        )
        .filter(Meta.activo == True, Programa.sector_id == sector_id)
        .order_by(Secretaria.nombre, Meta.id)
    )

    wb = Workbook()
    ws = wb.active
    ws.title = "Metas"
    bold = Font(bold=True)
    tipo = get_tipo_periodo(db)
    ws["A1"] = f"Sector: {nombre_sec} — {anio} {etiqueta_periodo(tipo, trimestre)}"
    ws["A1"].font = bold
    ws.append([])
    ws.append(
        [
            "ID meta",
            "Secretaría",
            "Descripción",
            "Indicador",
            "% cumplimiento",
            "Valor ejecutado",
        ]
    )
    for c in ws[3]:
        c.font = bold
    for meta, sec_nombre, seg in q.all():
        ip = meta.indicador_producto
        ind_label = ""
        if ip:
            ind_label = ip.nombre or ip.codigo or ""
        ws.append(
            [
                meta.id,
                sec_nombre,
                (meta.descripcion or "")[:500],
                ind_label,
                float(seg.porcentaje_cumplimiento or 0) if seg else "",
                float(seg.valor_ejecutado or 0) if seg else "",
            ]
        )
    _autosize_columns(ws)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def build_reporte_pendientes_excel(db: Session, anio: int, trimestre: int) -> bytes:
    con_seg_subq = (
        db.query(SeguimientoMeta.meta_id)
        .filter(
            SeguimientoMeta.anio == anio,
            SeguimientoMeta.trimestre == trimestre,
        )
        .distinct()
    )
    metas = (
        db.query(Meta)
        .filter(Meta.activo == True, ~Meta.id.in_(con_seg_subq))
        .options(
            joinedload(Meta.secretaria),
            joinedload(Meta.indicador_producto)
            .joinedload(IndicadorProducto.producto)
            .joinedload(Producto.programa)
            .joinedload(Programa.sector),
        )
        .order_by(Meta.secretaria_id, Meta.id)
        .all()
    )

    wb = Workbook()
    ws = wb.active
    tipo = get_tipo_periodo(db)
    lab = etiqueta_periodo(tipo, trimestre)
    ws.title = f"Pendientes {lab}"
    bold = Font(bold=True)
    ws["A1"] = f"Metas sin seguimiento — {anio} · {nombre_periodo(tipo)} {lab}"
    ws["A1"].font = bold
    ws.append([])
    ws.append(["ID", "Secretaría", "Descripción", "Indicador", "Sector"])
    for c in ws[3]:
        c.font = bold
    for m in metas:
        sec_n = m.secretaria.nombre if m.secretaria else ""
        ip = m.indicador_producto
        ind = (ip.nombre or ip.codigo or "") if ip else ""
        sector_n = ""
        if ip and ip.producto and ip.producto.programa and ip.producto.programa.sector:
            sector_n = ip.producto.programa.sector.nombre or ""
        ws.append([m.id, sec_n, (m.descripcion or "")[:500], ind, sector_n])
    _autosize_columns(ws)

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)
    return buf.getvalue()
