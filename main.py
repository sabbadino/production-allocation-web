"""Command line entry point for the production allocation optimizer.

This module preserves the previous CLI behaviour while delegating the core
computation to :func:`allocation_service.run_allocation` so it can be reused by
both the CLI and the REST API.
"""
from pathlib import Path
import argparse
from allocation_service import run_allocation
from inputs_from_excel_loader import (
    load_items_from_excel,
    load_plants_from_excel,
)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Run production allocation example")
    parser.add_argument("--plants-file", required=False, help="Path to plants JSON file")
    parser.add_argument("--items-file", required=False, help="Path to items JSON file")
    parser.add_argument("--settings-file", required=True, help="Path to settings JSON file")
    parser.add_argument(
        "--load-from-excel",
        choices=["true", "false"],
        default="false",
        help="If 'true', read inputs from a single Excel file (see --excel-input) and generate JSONs automatically; otherwise use --plants-file and --items-file.",
    )
    parser.add_argument(
        "--excel-input",
        required=False,
        help="Path to an Excel (.xlsx/.xlsm) file used when --load-from-excel=true.",
    )
    parser.add_argument(
        "--resultsjsonfile",
        required=False,
        default="NP",
        help="Path to write the results JSON (default: a value set from input files)",
    )
    args = parser.parse_args()

    use_excel = (args.load_from_excel or "false").lower() == "true"

    if use_excel:
        if not args.excel_input:
            raise SystemExit("--excel-input is required when --load-from-excel=true")
        excel_path = Path(args.excel_input)
        items_path = load_items_from_excel(excel_path)
        plants_path = load_plants_from_excel(excel_path)
    else:
        if not args.plants_file or not args.items_file:
            raise SystemExit("--plants-file and --items-file are required when --load-from-excel=false")
        plants_path = Path(args.plants_file)
        items_path = Path(args.items_file)

    if args.resultsjsonfile == "NP":
        output_path = Path(
            f"outputs/{plants_path.stem}-{items_path.stem}.json"
        )
    else:
        output_path = Path(args.resultsjsonfile)

    run_allocation(
        items_file=items_path,
        plants_file=plants_path,
        settings_file=Path(args.settings_file),
        output_file=output_path,
    )
