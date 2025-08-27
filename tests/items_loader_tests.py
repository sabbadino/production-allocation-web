import json
from datetime import date, timedelta
from os import path
from pathlib import Path
import tempfile
import unittest
from typing import Any, List

from input_loader import load_items_arrays, load_Settings
from inputs_from_excel_loader import load_items_from_excel
from openpyxl import Workbook


class TestItemsLoaderDueDateBoosts(unittest.TestCase):
    def _make_items_file(self, due_dates: list[str]) -> Path:
        # Flattened schema: each item embeds order/dueDate
        items = []
        for i, d in enumerate(due_dates):
            items.append({
                "order": str(i + 1),
                "dueDate": d,
                "modelFamily": "fam",
                "model": "mod",
                "submodel": "sub",
                "quantity": 1,
            })

        tmpdir = tempfile.TemporaryDirectory()
        p = Path(tmpdir.name) / "items.json"
        p.write_text(json.dumps({"items": items}), encoding="utf-8")
        # Keep reference to directory to ensure it's not GC'd early
        self._tmpdir = tmpdir
        return p

    def test_due_date_boost_linear_mapping(self):
        today = date.today()
        fmt = lambda d: d.strftime("%Y-%m-%d")
        d_over_100 = fmt(today - timedelta(days=100))
        d_today = fmt(today)
        d_ahead_100 = fmt(today + timedelta(days=100))
        d_over_150 = fmt(today - timedelta(days=150))
        d_ahead_150 = fmt(today + timedelta(days=150))

        path = self._make_items_file([
            d_over_100,  # expect 100
            d_today,     # expect 50
            d_ahead_100, # expect 0
            d_over_150,  # clamp -> 100
            d_ahead_150, # clamp -> 0
        ])

        _, _, _, boosts, _ = load_items_arrays(path)
        self.assertEqual(boosts, [100, 50, 0, 100, 0])


if __name__ == "__main__":
    unittest.main()


class TestSettingsLoader(unittest.TestCase):
    def _write_settings(self, payload: dict) -> Path:
        tmpdir = tempfile.TemporaryDirectory()
        p = Path(tmpdir.name) / "settings.json"
        p.write_text(json.dumps(payload), encoding="utf-8")
        # stash ref to avoid early cleanup
        self._tmpdir = tmpdir
        return p

    def _valid_payload(self) -> dict:
        return {
            "time_limit_s": 5,
            "fill_weight": 5.0,
            "due_date_boost_weight": 0.8,
            "quantity_weight": 0.2,
            "w_model_name_group": 1.2,
            "w_model_order_id_group": 0.0,
            "w_minimize_plants": 1.0,
            "w_soft_min_qty_of_items_same_model_name_in_a_plant": 0.1,
            "soft_min_qty_of_items_same_model_name_in_a_plant": 20,
            "min_allowed_qty_of_items_same_model_name_in_a_plant": 0,
        }

    def test_valid_settings_load(self) -> None:
        p = self._write_settings(self._valid_payload())
        weights = load_Settings(p)
        self.assertIsInstance(weights, dict)
        self.assertIn("fill_weight", weights)
        self.assertAlmostEqual(weights["w_minimize_plants"], 1.0)

    def test_missing_key_raises(self) -> None:
        payload = self._valid_payload()
        payload.pop("w_minimize_plants")
        p = self._write_settings(payload)
        with self.assertRaises(ValueError):
            load_Settings(p)

    def test_negative_value_raises(self) -> None:
        payload = self._valid_payload()
        payload["quantity_weight"] = -0.5
        p = self._write_settings(payload)
        with self.assertRaises(ValueError):
            load_Settings(p)

    def test_bool_value_raises(self) -> None:
        payload = self._valid_payload()
        payload["fill_weight"] = True  # bools are invalid
        p = self._write_settings(payload)
        with self.assertRaises(ValueError):
            load_Settings(p)

    def test_non_numeric_value_raises(self) -> None:
        payload = self._valid_payload()
        payload["w_minimize_plants"] = "high"
        p = self._write_settings(payload)
        with self.assertRaises(ValueError):
            load_Settings(p)

    def test_non_object_json_raises(self) -> None:
        tmpdir = tempfile.TemporaryDirectory()
        p = Path(tmpdir.name) / "settings.json"
        p.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
        self._tmpdir = tmpdir
        with self.assertRaises(ValueError):
            load_Settings(p)

    def test_file_not_found_raises(self) -> None:
        with self.assertRaises(FileNotFoundError):
            load_Settings(Path("does_not_exist.json"))


class TestExcelLoading(unittest.TestCase):
    def _make_excel(
        self,
        rows: List[dict],
        *,
        sheet_name: str = "dati pianif",
        include_block_col: bool = True,
    ) -> tuple[Path, tempfile.TemporaryDirectory]:
        """Create a temporary Excel file with required headers and provided rows.

        Each row is a dict with keys matching human headers:
        - OrdineCli (str)
        - GiornoPrefCons (date/datetime/str)
        - MOD (str)
        - SedutePort (int)
        - Posizione (str)
        - BloccoConsegna (any), optional and only written if include_block_col is True
        Returns the file path and the temp directory context for the caller to manage.
        """
        wb = Workbook()
        ws: Any = wb.active
        ws.title = sheet_name

        headers = [
            "OrdineCli",
            "GiornoPrefCons",
            "MOD",
            "SedutePort",
            "Posizione",
        ]
        if include_block_col:
            headers.append("BloccoConsegna")
        ws.append(headers)

        for r in rows:
            row_vals = [
                r.get("OrdineCli", ""),
                r.get("GiornoPrefCons", ""),
                r.get("MOD", ""),
                r.get("SedutePort", 0),
                r.get("Posizione", ""),
            ]
            if include_block_col:
                row_vals.append(r.get("BloccoConsegna", None))
            ws.append(row_vals)

        tmpdir = tempfile.TemporaryDirectory()
        p = Path(tmpdir.name) / "items.xlsx"
        wb.save(p)
        wb.close()  # avoid Windows file locks on cleanup
        return p, tmpdir

    def test_excel_to_json_basic_mapping_and_skip_blocked(self) -> None:
        """Happy path: one valid row is kept; a blocked row is skipped."""
        rows = [
            {
                "OrdineCli": "10",
                "GiornoPrefCons": date(2025, 1, 15),
                "MOD": "M1",
                "SedutePort": 3,
                "Posizione": "S1",
                "BloccoConsegna": "",  # included
            },
            {
                "OrdineCli": "11",
                "GiornoPrefCons": date(2025, 1, 20),
                "MOD": "M2",
                "SedutePort": 2,
                "Posizione": "S2",
                "BloccoConsegna": "HOLD",  # skipped
            },
        ]
        xlsx, tmp = self._make_excel(rows)
        try:
            out_json = Path(tmp.name) / "out.json"
            out_path = load_items_from_excel(xlsx, output_json=out_json)
            data = json.loads(out_path.read_text(encoding="utf-8"))
            items = data["items"]
            self.assertEqual(len(items), 1)
            it = items[0]
            self.assertEqual(it["order"], "10")
            self.assertEqual(it["dueDate"], "2025-01-15")
            self.assertEqual(it["modelFamily"], "")
            self.assertEqual(it["model"], "M1")
            self.assertEqual(it["submodel"], "S1")
            self.assertEqual(it["quantity"], 3)
        finally:
            tmp.cleanup()

    def test_excel_date_parsing_various_formats(self) -> None:
        """Dates as DD/MM/YYYY string and as Python date should both parse to ISO."""
        rows = [
            {
                "OrdineCli": "21",
                "GiornoPrefCons": "15/04/2025",  # DD/MM/YYYY
                "MOD": "M3",
                "SedutePort": 1,
                "Posizione": "S3",
                "BloccoConsegna": None,
            },
            {
                "OrdineCli": "22",
                "GiornoPrefCons": date(2025, 5, 1),  # Python date
                "MOD": "M4",
                "SedutePort": 4,
                "Posizione": "S4",
                "BloccoConsegna": "",  # empty -> included
            },
        ]
        xlsx, tmp = self._make_excel(rows)
        try:
            out_path = load_items_from_excel(xlsx, output_json=Path(tmp.name) / "out.json")
            items = json.loads(out_path.read_text(encoding="utf-8"))["items"]
            self.assertEqual([it["order"] for it in items], ["21", "22"])
            self.assertEqual([it["dueDate"] for it in items], ["2025-04-15", "2025-05-01"])
        finally:
            tmp.cleanup()

    def test_missing_required_column_raises(self) -> None:
        """Missing a required header (e.g., MOD) should raise ValueError."""
        # Build without MOD header by disabling it and passing rows accordingly
        wb = Workbook()
        ws: Any = wb.active
        ws.title = "dati pianif"
        ws.append(["OrdineCli", "GiornoPrefCons", "SedutePort", "Posizione"])  # no MOD, no BloccoConsegna
        ws.append(["1", date(2025, 1, 2), 1, "S"])  # data row
        tmp = tempfile.TemporaryDirectory()
        try:
            xlsx = Path(tmp.name) / "bad.xlsx"
            wb.save(xlsx)
            wb.close()
            with self.assertRaises(ValueError):
                load_items_from_excel(xlsx)
        finally:
            tmp.cleanup()

    def test_sheet_name_case_insensitive(self) -> None:
        """Loader should find the sheet even if the case differs."""
        rows = [
            {
                "OrdineCli": "31",
                "GiornoPrefCons": date(2025, 6, 30),
                "MOD": "X",
                "SedutePort": 2,
                "Posizione": "P",
                "BloccoConsegna": "",
            }
        ]
        xlsx, tmp = self._make_excel(rows, sheet_name="DATI PIANIF")
        try:
            out_path = load_items_from_excel(xlsx, output_json=Path(tmp.name) / "out.json")
            items = json.loads(out_path.read_text(encoding="utf-8"))["items"]
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["order"], "31")
        finally:
            tmp.cleanup()

    def test_block_whitespace_considered_empty_included(self) -> None:
        """Whitespace in BloccoConsegna is treated as empty by current implementation -> row included."""
        rows = [
            {
                "OrdineCli": "41",
                "GiornoPrefCons": date(2025, 7, 1),
                "MOD": "Z",
                "SedutePort": 5,
                "Posizione": "Q",
                "BloccoConsegna": "   ",  # spaces -> included per _is_non_empty
            }
        ]
        xlsx, tmp = self._make_excel(rows)
        try:
            out_path = load_items_from_excel(xlsx, output_json=Path(tmp.name) / "out.json")
            items = json.loads(out_path.read_text(encoding="utf-8"))["items"]
            self.assertEqual(len(items), 1)
            self.assertEqual(items[0]["order"], "41")
        finally:
            tmp.cleanup()
