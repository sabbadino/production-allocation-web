from __future__ import annotations

import json
import unittest
from pathlib import Path
import tempfile
from typing import Any, List

from openpyxl import Workbook

from inputs_from_excel_loader import load_plants_from_excel


class TestPlantsExcelLoading(unittest.TestCase):
    def _make_excel_for_plants_loading(
        self,
        rows: List[dict],
        *,
        sheet_name: str = "preferenze",
        include_model_col: bool = True,
    ) -> tuple[Path, tempfile.TemporaryDirectory]:
        """Create a temporary Excel file with required headers and provided rows.

        Each row is a dict with keys matching human headers:
        - Caratteri iniziali (str) -> plant
        - modello (str) -> model
        Returns the file path and the temp directory context for the caller to manage.
        """
        wb = Workbook()
        ws: Any = wb.active
        ws.title = sheet_name

        headers = ["Caratteri iniziali"]
        if include_model_col:
            headers.append("modello")
        ws.append(headers)

        for r in rows:
            row_vals = [r.get("Caratteri iniziali", "")]
            if include_model_col:
                row_vals.append(r.get("modello", ""))
            ws.append(row_vals)

        # Add the mandatory plant_capacity sheet expected by the loader
        wsc = wb.create_sheet(title="plant_capacity")
        wsc.append(["Caratteri iniziali", "plant_quantity_capacity"])
        # Add one capacity row per distinct, non-empty plant in provided rows
        seen_plants: set[str] = set()
        for r in rows:
            p = str(r.get("Caratteri iniziali", "")).strip()
            if p and p not in seen_plants:
                wsc.append([p, 50])
                seen_plants.add(p)

        tmpdir = tempfile.TemporaryDirectory()
        p = Path(tmpdir.name) / "plants.xlsx"
        wb.save(p)
        # Explicit close to avoid Windows file locks during cleanup
        wb.close()
        return p, tmpdir

    def test_basic_aggregation_and_uniqueness(self) -> None:
        # Only valid rows; empties are validated in dedicated tests below
        rows = [
            {"Caratteri iniziali": "AB", "modello": "M1"},
            {"Caratteri iniziali": "AB", "modello": "M2"},
            {"Caratteri iniziali": "AB", "modello": "M1"},  # duplicate
            {"Caratteri iniziali": "CD", "modello": "X"},
        ]
        xlsx, tmp = self._make_excel_for_plants_loading(rows)
        try:
            out_json = Path(tmp.name) / "out_plants.json"
            out_path = load_plants_from_excel(xlsx, output_json=out_json)
            data = json.loads(out_path.read_text(encoding="utf-8"))
            # Expect a list of plant objects
            self.assertIsInstance(data, list)
            self.assertEqual(len(data), 2)
            # Order preserved: AB then CD
            self.assertEqual(data[0]["plant_name"], "AB")
            self.assertEqual(data[0]["plant_quantity_capacity"], 50)
            self.assertEqual(data[0]["allowedModels"], ["M1", "M2"])  # unique, insertion order
            self.assertEqual(data[1]["plant_name"], "CD")
            self.assertEqual(data[1]["allowedModels"], ["X"])
        finally:
            tmp.cleanup()

    def test_missing_required_column_raises(self) -> None:
        # Create a sheet missing 'modello'
        rows = [
            {"Caratteri iniziali": "PL1"},
        ]
        xlsx, tmp = self._make_excel_for_plants_loading(rows, include_model_col=False)
        try:
            with self.assertRaises(ValueError):
                load_plants_from_excel(xlsx)
        finally:
            tmp.cleanup()

    def test_sheet_name_case_insensitive(self) -> None:
        rows = [
            {"Caratteri iniziali": "ZX", "modello": "A"},
            {"Caratteri iniziali": "ZX", "modello": "B"},
        ]
        xlsx, tmp = self._make_excel_for_plants_loading(rows, sheet_name="PREFERENZE")
        try:
            out_path = load_plants_from_excel(xlsx, output_json=Path(tmp.name) / "out.json")
            data = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["plant_name"], "ZX")
            self.assertEqual(data[0]["allowedModels"], ["A", "B"])
        finally:
            tmp.cleanup()

    def test_empty_model_raises(self) -> None:
        rows = [
            {"Caratteri iniziali": "PL1", "modello": ""},
        ]
        xlsx, tmp = self._make_excel_for_plants_loading(rows)
        try:
            with self.assertRaises(ValueError):
                load_plants_from_excel(xlsx)
        finally:
            tmp.cleanup()

    def test_empty_plant_raises(self) -> None:
        rows = [
            {"Caratteri iniziali": "", "modello": "IGN"},
        ]
        xlsx, tmp = self._make_excel_for_plants_loading(rows)
        try:
            with self.assertRaises(ValueError):
                load_plants_from_excel(xlsx)
        finally:
            tmp.cleanup()

    def test_duplicate_modello_header_uses_leftmost(self) -> None:
        """When two columns have header 'modello', the leftmost should be used.

        Create a sheet with headers [Caratteri iniziali, modello, modello].
        Populate the left modello with 'LEFT' and the right with 'RIGHT'.
        Expect the loader to pick 'LEFT'.
        """
        wb = Workbook()
        ws: Any = wb.active
        ws.title = "preferenze"
        # Duplicate 'modello' headers
        ws.append(["Caratteri iniziali", "modello", "modello"])
        # Row values: plant 'PL', left model 'LEFT', right model 'RIGHT'
        ws.append(["PL", "LEFT", "RIGHT"])
        # Add the required capacity sheet
        wsc = wb.create_sheet(title="plant_capacity")
        wsc.append(["Caratteri iniziali", "plant_quantity_capacity"])
        wsc.append(["PL", 50])

        tmpdir = tempfile.TemporaryDirectory()
        try:
            p = Path(tmpdir.name) / "plants_dupe.xlsx"
            wb.save(p)
            wb.close()
            out_path = load_plants_from_excel(p, output_json=Path(tmpdir.name) / "out.json")
            data = json.loads(out_path.read_text(encoding="utf-8"))
            self.assertEqual(len(data), 1)
            self.assertEqual(data[0]["plant_name"], "PL")
            # Leftmost 'modello' should be used
            self.assertEqual(data[0]["allowedModels"], ["LEFT"])
        finally:
            tmpdir.cleanup()


if __name__ == "__main__":
    unittest.main(verbosity=2)
