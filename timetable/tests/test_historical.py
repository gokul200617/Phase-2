"""Historical workbook import: reference only, flags uncertain rows, never affects generation."""
import tempfile
from pathlib import Path

from django.test import TestCase

from timetable.historical import import_workbook
from timetable.models import HistoricalReferenceRow

from .factories import World


class HistoricalImport(TestCase):
    def test_import_flags_rows_and_does_not_change_generation_inputs(self):
        from openpyxl import Workbook

        w = World(days="0")
        w.section("A"); w.room("H-CR1"); w.faculty("H1")
        w.req("C1", "THEORY", "A", staff=["H1"])
        before = w.snapshot()["hash"]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "synthetic_history.xlsx"
            wb = Workbook()
            ws = wb.active
            ws.title = "Subject wise"
            ws.append(["SYNTHETIC HEADING"])
            ws.append(["Course", "Section", "Faculty name"])
            ws.append(["C1", "A", "Some Person"])
            ws.append(["C1", "A", "Some Person"])  # duplicate
            ws.append([None, "B", "Other Person"])  # blank first column
            ws.append(["Mon 9-11", "LAB-1", "historical slot"])
            wb.save(path)
            res = import_workbook(path)
        self.assertEqual(res["created"], 6)
        rows = {r.row_number: r for r in HistoricalReferenceRow.objects.all()}
        self.assertEqual(rows[1].status, "UNCERTAIN")
        self.assertTrue(any("duplicate" in f for f in rows[4].flags))
        self.assertTrue(any("blank first column" in f for f in rows[5].flags))
        self.assertEqual(rows[3].status, "UNMAPPED")
        self.assertIsNone(rows[3].mapped_faculty)  # never auto-mapped by name
        rows[3].mapped_faculty = w.fac["H1"]
        rows[3].status = "MAPPED"
        rows[3].save()
        snap = w.snapshot()
        self.assertEqual(snap["hash"], before)  # historical rows (incl. slots) never become inputs
        self.assertEqual(snap["inputs"]["fixed_events"], [])
