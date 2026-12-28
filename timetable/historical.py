"""Import a historical workbook as *reference rows* only (read-only use of the file).

Nothing imported here is used by preflight, the solver or the validator. Rows are flagged when they
look uncertain (duplicates, merged/blank leading cells, very sparse rows) and must be explicitly
mapped to an official faculty ID by an administrator before they can even be shown as mapped.
"""
from pathlib import Path

from .models import HistoricalReferenceRow


def _norm(v):
    if v is None:
        return ""
    if hasattr(v, "isoformat"):
        return v.isoformat()
    return str(v).strip()


def import_workbook(path, max_rows_per_sheet=5000):
    from openpyxl import load_workbook

    path = Path(path)
    wb = load_workbook(path, read_only=False, data_only=True)  # never saved back
    created = flagged = 0
    for ws in wb.worksheets:
        merged_rows = set()
        for rng in ws.merged_cells.ranges:
            for r in range(rng.min_row + 1, rng.max_row + 1):
                merged_rows.add(r)
        seen = {}
        for idx, row in enumerate(ws.iter_rows(values_only=True), start=1):
            if idx > max_rows_per_sheet:
                break
            cells = [_norm(v) for v in row]
            while cells and cells[-1] == "":
                cells.pop()
            filled = [c for c in cells if c]
            if not filled:
                continue
            flags = []
            key = tuple(cells)
            if key in seen:
                flags.append(f"duplicate of row {seen[key]}")
            else:
                seen[key] = idx
            if idx in merged_rows:
                flags.append("inside a merged cell range (values may belong to the row above)")
            if len(filled) == 1:
                flags.append("single value – possibly a heading")
            if cells and cells[0] == "" and len(filled) > 1:
                flags.append("blank first column")
            obj, was_created = HistoricalReferenceRow.objects.update_or_create(
                source_file=path.name, sheet=ws.title[:100], row_number=idx,
                defaults={"cells": cells, "flags": flags,
                          "status": HistoricalReferenceRow.Status.UNCERTAIN if flags else HistoricalReferenceRow.Status.UNMAPPED},
            )
            created += int(was_created)
            flagged += int(bool(flags))
    wb.close()
    return {"created": created, "flagged": flagged}
