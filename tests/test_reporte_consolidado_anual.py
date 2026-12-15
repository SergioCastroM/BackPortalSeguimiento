"""Smoke test del consolidado anual."""
import io
import unittest
from unittest.mock import MagicMock, patch

from openpyxl import load_workbook


class ConsolidadoAnualExcelTest(unittest.TestCase):
    @patch("app.services.reportes_excel.get_tipo_periodo", return_value="cuatrimestre")
    @patch("app.services.reportes_excel.numeros_periodo", return_value=[1, 2, 3])
    @patch("app.services.reportes_excel.etiqueta_periodo", side_effect=lambda _t, n: f"C{n}")
    @patch("app.services.reportes_excel.nombre_periodo", side_effect=lambda _t, plural=False: "Cuatrimestres" if plural else "Cuatrimestre")
    def test_genera_libro_con_hojas_y_totales_anuales(self, *_mocks):
        from app.services.reportes_excel import build_reporte_consolidado_anual_excel

        def fake_append(wb, _db, anio, bold):
            ws = wb.create_sheet("Metas y seguimiento")
            header = [
                "ID meta",
                "Secretaría",
                "Descripción",
                "Cód. indicador",
                "Nombre indicador",
                "Sector",
                f"Valor esperado {anio}",
            ]
            for t in (1, 2, 3):
                header.extend(
                    [
                        f"C{t} — Valor ejecutado",
                        f"C{t} — Recursos ejecutados",
                        f"C{t} — % cumplimiento",
                        f"C{t} — Evidencia",
                        f"C{t} — Observaciones",
                        f"C{t} — Fecha registro",
                    ]
                )
            ws.append(header)
            for c in ws[1]:
                c.font = bold
            # C1: 10/10%, C2: 20/20%, C3 vacío
            ws.append(
                [
                    1,
                    "Sec",
                    "Meta demo",
                    "I1",
                    "Ind",
                    "Salud",
                    100,
                    10,
                    10,
                    10,
                    "",
                    "",
                    "",
                    20,
                    20,
                    20,
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            )

        def q_side_effect(*_a, **_k):
            m = MagicMock()
            m.filter.return_value = m
            m.join.return_value = m
            m.outerjoin.return_value = m
            m.group_by.return_value = m
            m.order_by.return_value = m
            m.options.return_value = m
            m.scalar.return_value = 0
            m.all.return_value = []
            return m

        db = MagicMock()
        db.query.side_effect = q_side_effect

        with patch(
            "app.services.reportes_excel._append_sheet_metas_seguimiento_trimestres",
            side_effect=fake_append,
        ):
            data = build_reporte_consolidado_anual_excel(db, 2026)

        wb = load_workbook(io.BytesIO(data))
        self.assertEqual(wb["Resumen"]["A1"].value, "Consolidado anual — Año 2026 · Cuatrimestres")
        self.assertIn("Por secretaría", wb.sheetnames)
        self.assertIn("Cobertura por cuatrimestre", wb.sheetnames)
        ws = wb["Metas y seguimiento"]
        headers = [c.value for c in ws[1]]
        self.assertIn("Total año — Valor ejecutado", headers)
        self.assertIn("Total año — % cumplimiento (prom.)", headers)
        idx_ej = headers.index("Total año — Valor ejecutado") + 1
        idx_pct = headers.index("Total año — % cumplimiento (prom.)") + 1
        self.assertEqual(ws.cell(row=2, column=idx_ej).value, 30)
        self.assertEqual(ws.cell(row=2, column=idx_pct).value, 15.0)


if __name__ == "__main__":
    unittest.main()
