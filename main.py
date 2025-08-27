# --------------------------- Example usage ---------------------------
from datatypes import ObjectiveSpec
from optimizer import optimize_plants_assignment  # Add this import if the function is defined in optimize.py
from pathlib import Path
import argparse
import json
from input_loader import load_plants_arrays, load_items_arrays, load_Settings
from inputs_from_excel_loader import (
    load_items_from_excel,
    load_plants_from_excel,
)

if __name__ == "__main__":
    # Require plants and items file paths as input parameters
    parser = argparse.ArgumentParser(description="Run production allocation example")
    # Note: plants/items become conditionally required based on --load-from-excel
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

    # Resolve inputs based on the --load-from-excel flag
    use_excel = (args.load_from_excel or "false").lower() == "true"

    effective_plants_file: Path
    effective_items_file: Path

    if use_excel:
        if not args.excel_input:
            raise SystemExit("--excel-input is required when --load-from-excel=true")
        excel_path = Path(args.excel_input)
        # Generate JSONs from Excel, then feed them into existing JSON loaders
        items_json_path = load_items_from_excel(excel_path)
        plants_json_path = load_plants_from_excel(excel_path)
        effective_items_file = items_json_path
        effective_plants_file = plants_json_path
        # Note: any provided --plants-file/--items-file are ignored in this mode
    else:
        # Validate presence of JSON inputs when not using Excel
        if not args.plants_file or not args.items_file:
            raise SystemExit("--plants-file and --items-file are required when --load-from-excel=false")
        effective_plants_file = Path(args.plants_file)
        effective_items_file = Path(args.items_file)

    plant_names, plant_quantity_capacities, allowed_model_names_per_plant = load_plants_arrays(effective_plants_file)
    item_names, model_names, quantities, due_date_boosts, order_ids = load_items_arrays(effective_items_file)

    # Load required weights/settings (will raise if missing)
    settings = load_Settings(args.settings_file)
    fill_w = settings["fill_weight"]
    due_w = settings["due_date_boost_weight"]
    qty_w = settings["quantity_weight"]
    # Required thresholds (validated by looad_Settings)
    soft_min_qty = int(settings["soft_min_qty_of_items_same_model_name_in_a_plant"])
    hard_min_qty = int(settings["min_allowed_qty_of_items_same_model_name_in_a_plant"])

    # Per-item additive objectives (family of sums)
    specs = [
        ObjectiveSpec(name="fill",            values=[1]*len(item_names), sense="maximize", weight=fill_w),
        ObjectiveSpec(name="due_date_boost",  values=due_date_boosts[:],  sense="maximize", weight=due_w),
        ObjectiveSpec(name="quantity",        values=quantities[:],        sense="maximize", weight=qty_w),
    ]

    random_seed = settings.get("random_seed", None)
    if random_seed is not None:
        random_seed = int(random_seed)

    print("calling optimizer")
    res_soft = optimize_plants_assignment(
        item_names=item_names,
        model_names=model_names,
        item_quantities=quantities,
        order_ids=order_ids,
        plant_names=plant_names,
        plants_quantity_capacities=plant_quantity_capacities,
        allowed_model_names_per_plant=allowed_model_names_per_plant,
        additive_objectives=specs,
        w_model_name_group=settings["w_model_name_group"],   # grouping penalty on
        w_model_order_id_group=settings["w_model_order_id_group"],
        w_minimize_plants=settings["w_minimize_plants"],  # prefer fewer plants
        min_allowed_qty_of_items_same_model_name_in_a_plant=hard_min_qty,  # from settings (0 disables)
        soft_min_qty_of_items_same_model_name_in_a_plant=soft_min_qty,     # from settings (0 disables)
        w_soft_min_qty_of_items_same_model_name_in_a_plant=settings["w_soft_min_qty_of_items_same_model_name_in_a_plant"], # give the penalty meaningful weight
        time_limit_s=float(settings["time_limit_s"]),
        log=False,
        random_seed=random_seed,
    )
    print(res_soft["markdown_all_tables"])
    print(f"solver status: {res_soft['status']}")
    # Persist results JSON to the requested path (create parent directory, overwrite if exists)
    if args.resultsjsonfile == "NP":
        out_path = Path(
            f"outputs/{Path(effective_plants_file).stem}-{Path(effective_items_file).stem}.json"
        )
    else:
        out_path = Path(args.resultsjsonfile)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with out_path.open("w", encoding="utf-8") as f:
        json.dump(res_soft, f, indent=2)

    