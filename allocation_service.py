from pathlib import Path
import json
from datatypes import ObjectiveSpec
from optimizer import optimize_plants_assignment
from input_loader import load_plants_arrays, load_items_arrays, load_Settings


def run_allocation(items_file: Path, plants_file: Path, settings_file: Path, output_file: Path) -> dict:
    """Run the production allocation optimization.

    Args:
        items_file: Path to the items JSON input file.
        plants_file: Path to the plants JSON input file.
        settings_file: Path to the settings JSON file.
        output_file: Path where the results JSON will be written.

    Returns:
        A dictionary with the optimization results.

    Raises:
        FileNotFoundError: If any input file does not exist.
    """
    plant_names, plant_quantity_capacities, allowed_model_names_per_plant = load_plants_arrays(plants_file)
    item_names, model_names, quantities, due_date_boosts, order_ids = load_items_arrays(items_file)
    settings = load_Settings(settings_file)

    fill_weight = settings["fill_weight"]
    due_weight = settings["due_date_boost_weight"]
    quantity_weight = settings["quantity_weight"]

    soft_min_qty = int(settings["soft_min_qty_of_items_same_model_name_in_a_plant"])
    hard_min_qty = int(settings["min_allowed_qty_of_items_same_model_name_in_a_plant"])

    objectives = [
        ObjectiveSpec(name="fill", values=[1] * len(item_names), sense="maximize", weight=fill_weight),
        ObjectiveSpec(name="due_date_boost", values=due_date_boosts[:], sense="maximize", weight=due_weight),
        ObjectiveSpec(name="quantity", values=quantities[:], sense="maximize", weight=quantity_weight),
    ]

    random_seed = settings.get("random_seed")
    if random_seed is not None:
        random_seed = int(random_seed)

    result = optimize_plants_assignment(
        item_names=item_names,
        model_names=model_names,
        item_quantities=quantities,
        order_ids=order_ids,
        plant_names=plant_names,
        plants_quantity_capacities=plant_quantity_capacities,
        allowed_model_names_per_plant=allowed_model_names_per_plant,
        additive_objectives=objectives,
        w_model_name_group=settings["w_model_name_group"],
        w_model_order_id_group=settings["w_model_order_id_group"],
        w_minimize_plants=settings["w_minimize_plants"],
        min_allowed_qty_of_items_same_model_name_in_a_plant=hard_min_qty,
        soft_min_qty_of_items_same_model_name_in_a_plant=soft_min_qty,
        w_soft_min_qty_of_items_same_model_name_in_a_plant=settings["w_soft_min_qty_of_items_same_model_name_in_a_plant"],
        time_limit_s=float(settings["time_limit_s"]),
        log=False,
        random_seed=random_seed,
    )

    output_file.parent.mkdir(parents=True, exist_ok=True)
    with output_file.open("w", encoding="utf-8") as fh:
        json.dump(result, fh, indent=2)

    return result
