from __future__ import annotations

"""Utilities to build items JSON from an Excel workbook.

This module exposes a single function `load_items_from_excel` that reads the
sheet named "dati pianif" from an .xlsx/.xlsm file and generates a JSON file
with the same layout used by `inputs/items_to_be_allocated-*.json`.

Expected source columns (case-insensitive, matched after stripping spaces):
- OrdineCli       -> items[].order (string)
- GiornoPrefCons  -> items[].dueDate (YYYY-MM-DD)
- MOD             -> items[].model (string)
- SedutePort      -> items[].quantity (int)
- Posizione       -> items[].submodel (string)
- BloccoConsegna  -> rows with a non-empty value (including only spaces) are ignored

The items[].modelFamily field is not provided by the Excel and will be set to
an empty string "".
"""

from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional
import json
from datetime import date, datetime

from openpyxl import load_workbook
from openpyxl.utils.datetime import from_excel as excel_from_serial


def _normalize_header(value: Any) -> str:
	"""Normalize a header cell value to a canonical comparable key."""
	if value is None:
		return ""
	return str(value).strip().lower()


def _is_non_empty(value: Any) -> bool:
	"""Return True if the value is considered non-empty (including only spaces)."""
	if value is None:
		return False
	if isinstance(value, (int, float)):
		# Numeric non-zero is non-empty; zero is still considered present
		# but here we treat any numeric as non-empty as a conservative default.
		return True
	return str(value).strip() != ""


def _coerce_int(value: Any, *, field: str) -> int:
	"""Coerce a cell value to int, raising ValueError on failure."""
	try:
		if isinstance(value, bool):
			# Explicitly reject bools (subclass of int)
			raise ValueError
		return int(value)
	except Exception as exc:
		raise ValueError(f"Invalid integer for '{field}': {value!r}") from exc


def _coerce_str(value: Any) -> str:
	"""Coerce a cell value to a trimmed string (None -> empty string)."""
	if value is None:
		return ""
	return str(value).strip()


def _coerce_date_string(value: Any) -> str:
	"""Convert Excel cell value to ISO date string YYYY-MM-DD.

	Supports:
	- datetime/date -> converted to .date()
	- Excel serial numbers (float/int) -> converted via openpyxl utils (1900 base)
	- Strings in common formats: YYYY-MM-DD, DD/MM/YYYY, DD-MM-YYYY, YYYY/MM/DD
	"""
	if isinstance(value, datetime):
		return value.date().isoformat()
	if isinstance(value, date):
		return value.isoformat()
	if isinstance(value, (int, float)):
		try:
			dt = excel_from_serial(value)
			return dt.date().isoformat()
		except Exception:
			# Fall through to string parse
			pass
	if value is None:
		raise ValueError("Missing due date value")
	s = str(value).strip()
	# Try known formats
	for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d", "%m/%d/%Y", "%m-%d-%Y"):
		try:
			return datetime.strptime(s, fmt).date().isoformat()
		except Exception:
			continue
	raise ValueError(f"Unrecognized date format: {value!r}")


def load_items_from_excel(
	excel_path: str | Path,
	*,
	output_json: str | Path | None = None,
	sheet_name: str = "dati pianif",
) -> Path:
	"""Read an Excel file and generate an items JSON file.

	Parameters
	----------
	excel_path : str | Path
		Path to the .xlsx/.xlsm file to read.
	output_json : str | Path | None, optional
		Destination JSON file path to write. If None, a filename will be
		created under the repository's "inputs" folder as
		"items_from_excel.json" (or based on the Excel stem name).
	sheet_name : str, optional
		Name of the worksheet to read; defaults to "dati pianif".

	Returns
	-------
	Path
		The absolute path of the written JSON file.

	Raises
	------
	FileNotFoundError
		If the Excel file path does not exist.
	ValueError
		If required columns are missing or data cannot be parsed.

	Notes
	-----
	- Rows where column "BloccoConsegna" is non-empty (including only spaces)
	  are ignored.
	- The output JSON has shape:
	  {"items": [{"order": str, "dueDate": "YYYY-MM-DD", "modelFamily": "",
				   "model": str, "submodel": str, "quantity": int}, ...]}
	"""
	src = Path(excel_path)
	if not src.exists():
		raise FileNotFoundError(f"Excel file not found: {src}")

	wb = load_workbook(filename=str(src), data_only=True, read_only=True)
	try:
		if sheet_name not in wb.sheetnames:
			# Try case-insensitive match
			target = None
			for name in wb.sheetnames:
				if name.strip().lower() == sheet_name.strip().lower():
					target = name
					break
			if target is None:
				raise ValueError(
					f"Worksheet '{sheet_name}' not found. Available: {', '.join(wb.sheetnames)}"
				)
			sheet_name = target
		ws = wb[sheet_name]

		# Read header row (first non-empty row)
		header_row_idx = None
		headers: List[str] = []
		for row in ws.iter_rows(min_row=1, max_row=1, values_only=True):
			headers = [_normalize_header(c) for c in row]
			header_row_idx = 1
			break
		if header_row_idx is None:
			raise ValueError("Worksheet appears to be empty; no header row found.")

		# Build index mapping for required columns
		required_cols = {
			"ordinecli": "order",
			"giornoprefcons": "dueDate",
			"mod": "model",
			"seduteport": "quantity",
			"posizione": "submodel",
		}
		optional_cols = {
			"blocccoconsegna": "BloccoConsegna",  # handle possible typos
			"blocchoconsegna": "BloccoConsegna",
			"bloccoconsegna": "BloccoConsegna",
		}

		# Map header name to the FIRST occurrence index (prefer the leftmost when duplicates exist)
		name_to_idx: Dict[str, int] = {}
		for i, h in enumerate(headers):
			if h and h not in name_to_idx:
				name_to_idx[h] = i

		missing = [col for col in required_cols if col not in name_to_idx]
		if missing:
			raise ValueError(
				"Missing required columns: " + ", ".join(sorted(missing)) +
				f". Found: {', '.join([h for h in headers if h])}"
			)

		# Find the optional BloccoConsegna column
		block_idx: Optional[int] = None
		for k in optional_cols:
			if k in name_to_idx:
				block_idx = name_to_idx[k]
				break
		if block_idx is None and "bloccoconsegna" in name_to_idx:
			block_idx = name_to_idx["bloccoconsegna"]

		items: List[Dict[str, Any]] = []

		# Iterate data rows
		for row in ws.iter_rows(min_row=header_row_idx + 1, values_only=True):
			# Skip completely empty rows
			if all(cell is None or (isinstance(cell, str) and cell.strip() == "") for cell in row):
				continue

			if block_idx is not None:
				blk_val = row[block_idx] if block_idx < len(row) else None
				if _is_non_empty(blk_val):
					# Ignore rows with any block reason/value
					continue

			def get(col_key: str) -> Any:
				idx = name_to_idx[col_key]
				return row[idx] if idx < len(row) else None

			order_raw = get("ordinecli")
			due_raw = get("giornoprefcons")
			model_raw = get("mod")
			qty_raw = get("seduteport")
			sub_raw = get("posizione")

			# If essential fields are missing, skip the row
			if order_raw is None and model_raw is None and qty_raw is None and sub_raw is None and due_raw is None:
				continue

			order = _coerce_str(order_raw)
			if order == "":
				# Skip rows without an order id
				continue

			try:
				due_date_str = _coerce_date_string(due_raw)
			except ValueError:
				# If due date cannot be parsed, skip the row (or raise). We'll raise for visibility.
				raise

			model = _coerce_str(model_raw)
			submodel = _coerce_str(sub_raw)
			quantity = _coerce_int(qty_raw, field="SedutePort")

			items.append(
				{
					"order": order,
					"dueDate": due_date_str,
					"modelFamily": "",
					"model": model,
					"submodel": submodel,
					"quantity": quantity,
				}
			)

		data = {"items": items}

		# Decide destination path
		if output_json is None:
			outputs_dir = Path(__file__).resolve().parent / "inputs"
			outputs_dir.mkdir(parents=True, exist_ok=True)
			out_name = f"{src.stem}_items.json"
			out_path = outputs_dir / out_name
		else:
			out_path = Path(output_json)
			out_path.parent.mkdir(parents=True, exist_ok=True)

		with out_path.open("w", encoding="utf-8") as f:
			json.dump(data, f, ensure_ascii=False, indent=2)

		return out_path.resolve()
	finally:
		try:
			wb.close()
		except Exception:
			pass


def load_plants_from_excel(
	excel_path: str | Path,
	*,
	output_json: str | Path | None = None,
	sheet_name: str = "preferenze",
) -> Path:
	"""Read an Excel file and generate a plants JSON file aggregated by plant.

	Parameters
	----------
	excel_path : str | Path
		Path to the .xlsx/.xlsm file to read.
	output_json : str | Path | None, optional
		Destination JSON file path to write. If None, a filename will be created
		under the repository's "inputs" folder as "<excel_stem>_plants.json".
	sheet_name : str, optional
		Name of the worksheet to read; defaults to "preferenze".

	Returns
	-------
	Path
		The absolute path of the written JSON file.

	Raises
	------
	FileNotFoundError
		If the Excel file path does not exist.
	ValueError
		If required columns are missing or data cannot be parsed.

	Notes
	-----
	- Expected headers (case-insensitive, spaces trimmed):
		- In sheet "preferenze":
			- "Caratteri iniziali" -> plant name (mapped to "plant_name")
			- "modello" -> model name (accumulated into "allowedModels")
		- In sheet "plant_capacity":
			- "Caratteri iniziali" -> plant name
			- "plant_quantity_capacity" -> non-negative integer capacity per plant
	- Rows are aggregated by plant name; duplicates are removed per plant.
	- Capacity must be provided for every plant via sheet "plant_capacity". No default is used.
	"""
	src = Path(excel_path)
	if not src.exists():
		raise FileNotFoundError(f"Excel file not found: {src}")

	wb = load_workbook(filename=str(src), data_only=True, read_only=True)
	try:
		# --- Load capacities from the dedicated sheet upfront ---
		cap_sheet_name = "plant_capacity"
		if cap_sheet_name not in wb.sheetnames:
			# case-insensitive resolution
			target_cap = None
			for name in wb.sheetnames:
				if name.strip().lower() == cap_sheet_name:
					target_cap = name
					break
			if target_cap is None:
				raise ValueError(
					f"Worksheet '{cap_sheet_name}' not found. Available: {', '.join(wb.sheetnames)}"
				)
			cap_sheet_name = target_cap
		wsc = wb[cap_sheet_name]

		# Read header row (assume at row 1)
		cap_headers: list[str] = []
		for row in wsc.iter_rows(min_row=1, max_row=1, values_only=True):
			cap_headers = [_normalize_header(c) for c in row]
			break
		if not cap_headers:
			raise ValueError("Worksheet 'plant_capacity' appears to be empty; no header row found.")

		cap_required = {
			"caratteri iniziali": "plant_name",
			"plant_quantity_capacity": "capacity",
		}
		cap_name_to_idx: dict[str, int] = {}
		for i, h in enumerate(cap_headers):
			if h and h not in cap_name_to_idx:
				cap_name_to_idx[h] = i
		cap_missing = [c for c in cap_required if c not in cap_name_to_idx]
		if cap_missing:
			raise ValueError(
				"Missing required columns in 'plant_capacity': "
				+ ", ".join(sorted(cap_missing))
				+ f". Found: {', '.join([h for h in cap_headers if h])}"
			)

		pidx_c = cap_name_to_idx["caratteri iniziali"]
		cidx_c = cap_name_to_idx["plant_quantity_capacity"]
		capacity_by_plant: dict[str, int] = {}
		for ridx, row in enumerate(wsc.iter_rows(min_row=2, values_only=True), start=2):
			if row is None or all(v is None or (isinstance(v, str) and v.strip() == "") for v in row):
				continue
			praw = row[pidx_c] if pidx_c < len(row) else None
			craw = row[cidx_c] if cidx_c < len(row) else None
			plant = _coerce_str(praw)
			if plant == "":
				raise ValueError(f"Missing plant name in 'plant_capacity' at Excel row {ridx}")
			try:
				capacity = _coerce_int(craw, field="plant_quantity_capacity")
			except ValueError as exc:
				raise ValueError(
					f"Invalid integer for 'plant_quantity_capacity' at Excel row {ridx}: {craw!r}"
				) from exc
			if capacity < 0:
				raise ValueError(
					f"Invalid capacity for plant {plant!r} at Excel row {ridx}: must be >= 0, got {capacity}"
				)
			capacity_by_plant[plant] = capacity

		# Resolve worksheet name case-insensitively
		if sheet_name not in wb.sheetnames:
			target = None
			for name in wb.sheetnames:
				if name.strip().lower() == sheet_name.strip().lower():
					target = name
					break
			if target is None:
				raise ValueError(
					f"Worksheet '{sheet_name}' not found. Available: {', '.join(wb.sheetnames)}"
				)
			sheet_name = target
		ws = wb[sheet_name]

		# Read header row (first non-empty row assumed at row 1)
		headers: list[str] = []
		for row in ws.iter_rows(min_row=1, max_row=1, values_only=True):
			headers = [_normalize_header(c) for c in row]
			break
		if not headers:
			raise ValueError("Worksheet appears to be empty; no header row found.")

		# Required columns mapping
		required = {
			"caratteri iniziali": "plant_name",
			"modello": "model",
		}
		# Map header name to the FIRST occurrence index (prefer the leftmost when duplicates exist)
		name_to_idx: dict[str, int] = {}
		for i, h in enumerate(headers):
			if h and h not in name_to_idx:
				name_to_idx[h] = i
		missing = [c for c in required if c not in name_to_idx]
		if missing:
			raise ValueError(
				"Missing required columns: " + ", ".join(sorted(missing)) +
				f". Found: {', '.join([h for h in headers if h])}"
			)

		# Aggregate models per plant (preserve insertion order for plants and models)
		plants_order: list[str] = []
		models_per_plant: dict[str, list[str]] = {}
		seen_model_sets: dict[str, set[str]] = {}
		pidx = name_to_idx["caratteri iniziali"]
		midx = name_to_idx["modello"]
		# Iterate rows with an explicit worksheet row index for clearer errors
		for ridx, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
			# Skip empty rows
			if row is None or all(v is None or (isinstance(v, str) and v.strip() == "") for v in row):
				continue
			praw = row[pidx] if pidx < len(row) else None
			mraw = row[midx] if midx < len(row) else None
			plant = _coerce_str(praw)
			model = _coerce_str(mraw)
			# Enforce presence of plant and model values
			if plant == "":
				raise ValueError(f"Missing plant name at Excel row {ridx}")
			if model == "":
				raise ValueError(f"Missing model name at Excel row {ridx}")    
			if plant not in models_per_plant:
				plants_order.append(plant)
				models_per_plant[plant] = []
				seen_model_sets[plant] = set()
			if model != "" and model not in seen_model_sets[plant]:
				models_per_plant[plant].append(model)
				seen_model_sets[plant].add(model)

		# Build output structure
		out_list = []
		for plant in plants_order:
			if plant not in capacity_by_plant:
				raise ValueError(
					f"Missing 'plant_quantity_capacity' for plant {plant!r} in sheet 'plant_capacity'"
				)
			plant_capacity = capacity_by_plant[plant]
			out_list.append(
				{
					"plant_name": plant,
					"plant_quantity_capacity": plant_capacity,
					"allowedModels": models_per_plant.get(plant, []),
				}
			)

		# Decide destination path
		if output_json is None:
			outputs_dir = Path(__file__).resolve().parent / "inputs"
			outputs_dir.mkdir(parents=True, exist_ok=True)
			out_name = f"{src.stem}_plants.json"
			out_path = outputs_dir / out_name
		else:
			out_path = Path(output_json)
			out_path.parent.mkdir(parents=True, exist_ok=True)

		with out_path.open("w", encoding="utf-8") as f:
			json.dump(out_list, f, ensure_ascii=False, indent=2)

		return out_path.resolve()
	finally:
		try:
			wb.close()
		except Exception:
			pass

