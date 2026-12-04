"""Informe Sisben: parseo del Excel de aprobadas (formato columnas ID/Número/Fecha/Nombre…)."""
import io
import unittest
from datetime import datetime

from openpyxl import Workbook

from app.services.sisben_report import parse_sisben_excel


def _xlsx_bytes(rows: list[list]) -> bytes:
    wb = Workbook()
    ws = wb.active
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


class SisbenParseTest(unittest.TestCase):
    def test_parsea_columnas_y_tipo_ficha_antes_del_guion(self):
        content = _xlsx_bytes(
            [
                ["ID", "Número", "Fecha", "Nombre Solicitante", "Dirección"],
                [1, "100", "11/27/2026 12:00:00 AM", "MODIFICACIÓN DE FICHA - ANA PEREZ", "CALLE 1"],
                [2, "101", "11/26/2026 12:00:00 AM", "NUEVA ENCUESTA - JUAN LOPEZ", "CALLE 1"],
                [3, "102", datetime(2026, 11, 25), "INCONFORMIDAD - MARIA RUIZ", "CRA 2"],
            ]
        )
        res = parse_sisben_excel(content)
        self.assertEqual(res["total_filas"], 3)
        self.assertEqual(res["warnings"], [])
        tipos = {r["tipo_ficha"]: r["cantidad"] for r in res["por_tipo_ficha"]}
        self.assertEqual(tipos["MODIFICACIÓN DE FICHA"], 1)
        self.assertEqual(tipos["NUEVA ENCUESTA"], 1)
        self.assertEqual(tipos["INCONFORMIDAD"], 1)
        self.assertTrue(any(r["mes_label"] == "2026-11" for r in res["por_tipo_mes_anio"]))
        # Dirección repetida
        self.assertEqual(res["direcciones_repetidas"][0]["direccion"], "CALLE 1")
        self.assertEqual(res["direcciones_repetidas"][0]["veces"], 2)

    def test_volumen_moderado_sin_timeout_local(self):
        """~5k filas debe completar en pocos segundos (regresión del 500 por lentitud en Azure)."""
        import time

        header = ["ID", "Número", "Fecha", "Nombre Solicitante", "Dirección"]
        rows = [header]
        for i in range(5000):
            rows.append(
                [
                    i,
                    str(i),
                    "11/15/2026 12:00:00 AM",
                    f"NUEVA ENCUESTA - PERSONA {i}",
                    f"DIR {i % 100}",
                ]
            )
        content = _xlsx_bytes(rows)
        t0 = time.perf_counter()
        res = parse_sisben_excel(content)
        elapsed = time.perf_counter() - t0
        self.assertEqual(res["total_filas"], 5000)
        self.assertLess(elapsed, 8.0, f"Parse demasiado lento: {elapsed:.2f}s")


if __name__ == "__main__":
    unittest.main()
