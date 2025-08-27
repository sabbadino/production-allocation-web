import unittest
from typing import Iterable, List, Sequence, Tuple

from inputvalidations import validate_input
from datatypes import ObjectiveSpec


def _baseline_valid_inputs() -> Tuple[
    List[str],
    List[str],
    List[int],
    List[str],
    List[str],
    List[int],
    Sequence[Iterable[str]],
    List[ObjectiveSpec],
    int,
    int,
]:
    """Construct a minimal, valid argument set for validate_input.

    Returns
    -------
    Tuple of all positional inputs expected by validate_input except time_limit_s.
    """
    item_names = ["i1", "i2"]
    model_names = ["mA", "mB"]
    item_quantities = [1, 2]
    order_ids = ["O1", "O2"]

    plant_names = ["P1", "P2"]
    plant_quantity_capacities = [10, 5]
    allowed_model_names_per_plant: Sequence[Iterable[str]] = [
        {"mA", "mB"},
        {"mB"},
    ]

    additive_objectives = [
        ObjectiveSpec(name="fill", values=[1, 1], sense="maximize", weight=1.0),
    ]

    min_allowed = 0
    soft_min = 0

    return (
        item_names,
        model_names,
        item_quantities,
        order_ids,
        plant_names,
        plant_quantity_capacities,
        allowed_model_names_per_plant,
        additive_objectives,
        min_allowed,
        soft_min,
    )


class TestTimeLimitValidation(unittest.TestCase):
    def test_time_limit_positive_ok(self) -> None:
        (
            item_names,
            model_names,
            item_quantities,
            order_ids,
            plant_names,
            plant_caps,
            allowed,
            objectives,
            min_allowed,
            soft_min,
        ) = _baseline_valid_inputs()

        # Should not raise
        validate_input(
            item_names=item_names,
            model_names=model_names,
            item_quantities=item_quantities,
            order_ids=order_ids,
            plant_names=plant_names,
            plant_quantity_capacities=plant_caps,
            allowed_model_names_per_plant=allowed,
            additive_objectives=objectives,
            min_allowed_qty_of_items_same_model_name_in_a_plant=min_allowed,
            soft_min_qty_of_items_same_model_name_in_a_plant=soft_min,
            time_limit_s=1,
        )

        validate_input(
            item_names=item_names,
            model_names=model_names,
            item_quantities=item_quantities,
            order_ids=order_ids,
            plant_names=plant_names,
            plant_quantity_capacities=plant_caps,
            allowed_model_names_per_plant=allowed,
            additive_objectives=objectives,
            min_allowed_qty_of_items_same_model_name_in_a_plant=min_allowed,
            soft_min_qty_of_items_same_model_name_in_a_plant=soft_min,
            time_limit_s=30.0,
        )

    def test_time_limit_zero_raises(self) -> None:
        (
            item_names,
            model_names,
            item_quantities,
            order_ids,
            plant_names,
            plant_caps,
            allowed,
            objectives,
            min_allowed,
            soft_min,
        ) = _baseline_valid_inputs()

        with self.assertRaises(AssertionError):
            validate_input(
                item_names=item_names,
                model_names=model_names,
                item_quantities=item_quantities,
                order_ids=order_ids,
                plant_names=plant_names,
                plant_quantity_capacities=plant_caps,
                allowed_model_names_per_plant=allowed,
                additive_objectives=objectives,
                min_allowed_qty_of_items_same_model_name_in_a_plant=min_allowed,
                soft_min_qty_of_items_same_model_name_in_a_plant=soft_min,
                time_limit_s=0,
            )

    def test_time_limit_negative_raises(self) -> None:
        (
            item_names,
            model_names,
            item_quantities,
            order_ids,
            plant_names,
            plant_caps,
            allowed,
            objectives,
            min_allowed,
            soft_min,
        ) = _baseline_valid_inputs()

        with self.assertRaises(AssertionError):
            validate_input(
                item_names=item_names,
                model_names=model_names,
                item_quantities=item_quantities,
                order_ids=order_ids,
                plant_names=plant_names,
                plant_quantity_capacities=plant_caps,
                allowed_model_names_per_plant=allowed,
                additive_objectives=objectives,
                min_allowed_qty_of_items_same_model_name_in_a_plant=min_allowed,
                soft_min_qty_of_items_same_model_name_in_a_plant=soft_min,
                time_limit_s=-5,
            )

    def test_time_limit_non_numeric_raises(self) -> None:
        (
            item_names,
            model_names,
            item_quantities,
            order_ids,
            plant_names,
            plant_caps,
            allowed,
            objectives,
            min_allowed,
            soft_min,
        ) = _baseline_valid_inputs()

        class _Bad:  # not convertible to float
            pass

        with self.assertRaises(AssertionError):
            validate_input(
                item_names=item_names,
                model_names=model_names,
                item_quantities=item_quantities,
                order_ids=order_ids,
                plant_names=plant_names,
                plant_quantity_capacities=plant_caps,
                allowed_model_names_per_plant=allowed,
                additive_objectives=objectives,
                min_allowed_qty_of_items_same_model_name_in_a_plant=min_allowed,
                soft_min_qty_of_items_same_model_name_in_a_plant=soft_min,
                time_limit_s=_Bad(),  # type: ignore[arg-type]
            )


if __name__ == "__main__":
    unittest.main()
