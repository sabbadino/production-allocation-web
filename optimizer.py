"""
CP-SAT plant assignment with:
  • Per-plant capacity (by quantity)
  • Model-name compatibility per plant
  • Items can be skipped (optional)
  • Zero-quantity items allowed
    • Weighted + normalized multi-objective scoring:
      - Additive per-item terms (e.g., fill, due_date_boost, quantity)
      - Grouping penalty: discourage splitting a model_name across many plants
            - Order grouping penalty: discourage splitting an order_id across many plants
      - Plants-used penalty: discourage opening many plants
  • SOFT shortfall-only minimum total quantity per (model_name, plant)
      - Penalty if below threshold; zero penalty once threshold is met
  • HARD minimum total quantity per (model_name, plant) (optional)

    Updates vs prior version
------------------------
1) Output naming: replaced output keys "skipped_items" → **"unsupported_items"** and
   "skipped_items_by_model_name" → **"unsupported_items_by_model_name"**.
   Also return **"unallocated_items"** for items that were eligible but not assigned.
2) Diagnostics: use CpSolver.Value() on linear expressions (supported by OR-Tools) for
   totals like extra_plants and the soft shortfall sum. Keep per-pair shortfalls for tuning.
3) Added 'denom_soft' to objective_breakdown for the soft shortfall term.
"""

from ortools.sat.python import cp_model
from collections import defaultdict
from datatypes import ObjectiveSpec
from utilities import _fractional_knapsack_ub, _group_names_by_model_name, decode_solution
from typing import List, Dict, Iterable, Tuple, Optional, Sequence
from inputvalidations import ObjectiveSpecValidation, validate_input




# --------------------------- Main solver ---------------------------

def optimize_plants_assignment(
    *,
    # --- Items ---
    item_names: List[str],
    model_names: List[str],
    item_quantities: List[int],                     # >= 0 (zero allowed)
    order_ids: List[str],                           # required, per-item order identifier
    # --- Plants ---
    plant_names: List[str],
    plants_quantity_capacities: List[int],           # > 0 per plant
    allowed_model_names_per_plant: Sequence[Iterable[str]],
    # --- Additive objectives (per-item sums) ---
    additive_objectives: List[ObjectiveSpec],
    # --- Structural weights (linear counts) ---
    w_model_name_group: float,                           # minimize model_names splitting: Σ z - Σ u
    w_model_order_id_group: float,                       # minimize (model,order) splitting across plants
    w_minimize_plants: float,                          # minimize plants used: Σ y
    # --- HARD minimum total quantity per (name, plant) ---
    min_allowed_qty_of_items_same_model_name_in_a_plant: int = 0,  # 0 disables hard min
    # --- SOFT shortfall-only minimum total quantity per (name, plant) ---
    soft_min_qty_of_items_same_model_name_in_a_plant: int = 0,     # 0 disables soft min
    w_soft_min_qty_of_items_same_model_name_in_a_plant: float,  # penalty weight; 0 disables
    # --- Solver controls ---
    time_limit_s: float,
    log: bool = False,
    random_seed: Optional[int] = None,
) -> Dict:
    """
    Solve a single CP-SAT model that assigns items to plants.

    Hard Constraints
    ----------------
    - Each item assigned to at most one plant.
    - For each plant p: Σ (quantity_i * x[i,p]) ≤ plant_capacity[p].
    - item i can go to plant p only if item's model_name ∈ allowed_model_names[p].
        - Items with model_names unsupported by all plants are filtered "up front". If every
            item is filtered out (i.e., no eligible items remain), the function raises a
            ValueError.

        Optional Hard Minimum (global)
        ------------------------------
        If min_allowed_qty_of_items_same_model_name_in_a_plant > 0:
            Σ_{i in model name f} quantity_i * x[i,p] ≥ min_allowed * z[f,p]
        This forbids running a model_name at a plant in tiny lots.

        Optional Soft Minimum (global, shortfall-only)
        ----------------------------------------------
        If soft_min_qty_of_items_same_model_name_in_a_plant > 0 and its weight > 0:
            shortfall[f,p] ≥ soft_min * z[f,p] - Σ_{i in f} quantity_i * x[i,p]
            shortfall[f,p] ≥ 0
            Objective adds a penalty term: - coef_soft * Σ shortfall[f,p]
        Penalty applies only when below the threshold; no reward above it.

    Objective (single scalarized maximize)
        --------------------------------------
        Maximize:
            + Σ_k  sgn_k * (K * w_k / UB_k) * Σ_i v_k[i] * x[i,·]
            - (K * w_model_name_group  / extra_plants_max) * (Σ z - Σ u)
            - (K * w_model_order_id_group / extra_orders_max) * (Σ z_order - Σ u_order)
            - (K * w_minimize_plants / plants_used_max) * (Σ y)
            - (K * w_soft   / denom_soft)      * Σ shortfall[f,p]      (if enabled)

    Notes
    -----
    All weight parameters are required and must be passed explicitly by callers. To
    preserve previous defaults, use: w_model_name_group=1.0, w_model_order_id_group=0.0,
    w_minimize_plants=0.0, w_soft_min_qty_of_items_same_model_name_in_a_plant=0.0 when appropriate.

    Solver controls
    ---------------
    - time_limit_s (float): Required time limit in seconds; no default provided.
        - random_seed (Optional[int]): If provided, sets CpSolverParameters.random_seed to make
            the search pseudo-deterministic and reproducible for tests. See CP-SAT parameters
            reference: https://developers.google.com/optimization/reference/python/sat/python/cp_model#cpsolverparameters
        

        Returns
        -------
        dict
                - items: List of per-item records in the form
                        {"name": str, "status": "allocated"|"unallocated"|"unsupported model_name", "plant": Optional[str], "model_name": str}
                    Note: previously this was a dict keyed by item name; now it is an ordered array (same order as input items).
                - per-plant and per-model_name summaries
                - Markdown tables for quick display
                - diagnostics: achieved additive sums, coefficients, normalizers (incl. extra_orders_max), solver status
                - naming note: 'unsupported_items' = items with model_names unsupported by all plants;
                        'unallocated_items' = eligible items not assigned to any plant.

    Raises
    ------
    AssertionError
        If structural validations fail (shapes, duplicates, capacities).
    ValueError
        If objective specs are invalid (e.g., non-integer values or negative additive values),
        or if senses are not one of {"maximize","minimize"}. Also raised when no eligible
        items remain after filtering unsupported model_names across all plants.
    """

    # ---------- validations start  ----------
    validate_input(
        item_names=item_names,
        model_names=model_names,
        item_quantities=item_quantities,
        order_ids=order_ids,
        plant_names=plant_names,
        plant_quantity_capacities=plants_quantity_capacities,
        allowed_model_names_per_plant=allowed_model_names_per_plant,
        additive_objectives=additive_objectives,
        min_allowed_qty_of_items_same_model_name_in_a_plant=min_allowed_qty_of_items_same_model_name_in_a_plant,
        soft_min_qty_of_items_same_model_name_in_a_plant=soft_min_qty_of_items_same_model_name_in_a_plant,
    w_soft_min_qty_of_items_same_model_name_in_a_plant=w_soft_min_qty_of_items_same_model_name_in_a_plant,
        time_limit_s=time_limit_s,
    )
    # ---------- validations end  ----------

    len_model_names = len(model_names)
    len_plants_quantity_capacities = len(plants_quantity_capacities)
    
    # Handy mappers for human-readable output
    def plant_label(p: int) -> str: return plant_names[p]
    name_to_index = {name: i for i, name in enumerate(item_names)}

    # ---------- Allowed model_names per plant ----------
    allowed_sets = [set(s) for s in allowed_model_names_per_plant]
    allowed_any = set().union(*allowed_sets) if allowed_sets else set()

    # ---------- Upfront filter: items whose model_name is unsupported everywhere ----------
    unsupported_idx = [i for i, model_name in enumerate(model_names) if model_name not in allowed_any]
    unsupported_set = set(unsupported_idx)
    kept_items = [i for i in range(len_model_names) if i not in unsupported_set]

    # If nothing is eligible, raise for clearer early failure
    if not kept_items:
        unsupported_list = [item_names[i] for i in unsupported_idx]
        raise ValueError(
            "No eligible items remain after filtering: all items have model_names unsupported by all plants. "
            f"Total items: {len_model_names}. Unsupported item names: {unsupported_list}"
        )

    # ---------- Model-name bookkeeping (kept items only) ----------
    items_of_name: Dict[str, List[int]] = defaultdict(list)
    unique_model_names, seen = [], set()
    for i in kept_items:
        unique_model_name = model_names[i]
        items_of_name[unique_model_name].append(i)
        if unique_model_name not in seen:
            unique_model_names.append(unique_model_name); 
            seen.add(unique_model_name)
    len_unique_model_names = len(unique_model_names)
    model_name_index = {unique_model_name: ci for ci, unique_model_name in enumerate(unique_model_names)}

 # ---------- Order-id bookkeeping (kept items only) ----------
    items_of_order: Dict[str, List[int]] = defaultdict(list)
    unique_orders: List[str] = []
    seen_orders: set[str] = set()
    for i in kept_items:
        oid = order_ids[i]
        items_of_order[oid].append(i)
        if oid not in seen_orders:
            unique_orders.append(oid)
            seen_orders.add(oid)
    len_unique_orders = len(unique_orders)
    order_index = {oid: oi for oi, oid in enumerate(unique_orders)}



    # Maps between original indices and compact local indices
    orig_to_local = {i: li for li, i in enumerate(kept_items)}
    local_to_orig = {li: i for i, li in orig_to_local.items()}

    # For normalization UBs
    quantities_kept = [item_quantities[i] for i in kept_items]
    total_capacity = sum(plants_quantity_capacities)

    # For plants used: at most #plants or #items
    plants_used_max = min(len_plants_quantity_capacities, len(kept_items))


    # ---------- Structural normalizers (closed-form) ----------
    # model name grouping normalizer
    # For grouping: extra plants a model name may touch beyond its first
    # Note: At the model level, each model_name has a fixed compatibility set
    # across plants. Therefore the normalizer can directly count how many
    # plants allow that model and compare it to the number of items of that
    # model. This yields a tight upper bound on the "extra plants" a model
    # could reasonably touch beyond its first.
    allowed_plants_per_model_name = {unique_model_name: sum(1 for p in range(len_plants_quantity_capacities) if unique_model_name in allowed_sets[p]) for unique_model_name in unique_model_names}
    extra_plants_max = 0
    for unique_model_name in unique_model_names:
        m_ = min(allowed_plants_per_model_name[unique_model_name], len(items_of_name[unique_model_name]))
        extra_plants_max += max(0, m_ - 1)
    extra_plants_max = max(1, extra_plants_max)  # avoid divide-by-zero

   
    # order id grouping normalizer
    # For order grouping: extra plants an order may touch beyond its first
    # A plant is considered 'allowed' for an order if it can produce at least one
    # item of that order (union across the order's models).
    # Rationale for difference vs model normalization:
    # - An order can contain items of different models, each with its own
    #   plant-compatibility set. Using the union acknowledges that some splits
    #   across plants may be unavoidable (e.g., item A only at P1 and item B
    #   only at P2). If we tried to mirror the model-level logic exactly (e.g.,
    #   by using an intersection or a single fixed set), we would under-estimate
    #   feasible consolidation and over-penalize inevitable splits.
    # - Thus, the order normalizer intentionally differs to provide a fair upper
    #   bound on potential "extra plants" at the order level.
    allowed_plants_per_order: Dict[str, int] = {}
    for oid in unique_orders:
        item_idxs = items_of_order[oid]
        cnt = 0
        for p in range(len_plants_quantity_capacities):
            # any item of this order compatible with plant p?
            if any(model_names[i] in allowed_sets[p] for i in item_idxs):
                cnt += 1
        allowed_plants_per_order[oid] = cnt
    extra_orders_max = 0
    for oid in unique_orders:
        m_ = min(allowed_plants_per_order[oid], len(items_of_order[oid]))
        extra_orders_max += max(0, m_ - 1)
    extra_orders_max = max(1, extra_orders_max)  # avoid divide-by-zero

    # ---------- Additive objectives → integer coefficients ----------
    K = 10_000  # global integer scaling for objective coefficients
    additive_terms: List[Tuple[int, List[int]]] = []   # (signed_coef, v_kept[i])
    additive_specs_info = {}

    for spec in additive_objectives:
        if spec.weight <= 0:
            additive_specs_info[spec.name] = {"ub": 0, "weight": spec.weight, "coef": 0, "sense": spec.sense, "used": False}
            continue
        if spec.sense not in ("maximize", "minimize"):
            raise ValueError(f"sense for '{spec.name}' must be 'maximize' or 'minimize'")
        if len(spec.values) != len_model_names:
            raise ValueError(f"values length for '{spec.name}' must equal #items")

        # Restrict to kept items
        v_kept = [int(spec.values[i]) for i in kept_items]
        if any(v < 0 for v in v_kept):
            raise ValueError(f"Objective '{spec.name}' has negative values; keep additive values nonnegative.")

        # Capacity-aware UB (fast)
        ub = _fractional_knapsack_ub(v_kept, quantities_kept, total_capacity)
        if ub <= 1e-9:
            additive_specs_info[spec.name] = {"ub": ub, "weight": spec.weight, "coef": 0, "sense": spec.sense, "used": False}
            continue

        # Convert normalized weight to an integer coefficient
        coef = int(round(K * float(spec.weight) / ub)) or 1
        signed_coef = coef if spec.sense == "maximize" else -coef

        additive_terms.append((signed_coef, v_kept))
        additive_specs_info[spec.name] = {"ub": ub, "weight": spec.weight, "coef": signed_coef, "sense": spec.sense, "used": True}

    # --------------------------- Build CP-SAT model ---------------------------

    m = cp_model.CpModel()

    # Decision variables
    is_assigned_to_plant = [[m.NewBoolVar(f"x_i{li}_p{p}") for p in range(len_plants_quantity_capacities)] for li in range(len(kept_items))]  # item i (local) -> plant p
    model_present_at_plant = [[m.NewBoolVar(f"z_f{ci}_p{p}") for p in range(len_plants_quantity_capacities)] for ci in range(len_unique_model_names)]                # model f present at plant p
    model_used_globally = [m.NewBoolVar(f"u_f{ci}") for ci in range(len_unique_model_names)]                                         # model f present anywhere
    is_plant_used = [m.NewBoolVar(f"y_p{p}") for p in range(len_plants_quantity_capacities)]                                           # plant p used
    is_order_present_at_plant  = [[m.NewBoolVar(f"zo_o{oi}_p{p}") for p in range(len_plants_quantity_capacities)] for oi in range(len_unique_orders)]         # order o present at plant p
    order_used_globally = [m.NewBoolVar(f"uo_o{oi}") for oi in range(len_unique_orders)]                                   # order o present anywhere

    # Each kept item assigned to at most one plant
    for li in range(len(kept_items)):
        m.Add(sum(is_assigned_to_plant[li][p] for p in range(len_plants_quantity_capacities)) <= 1)

    # Per-plant capacity (sum of item quantities)
    for p in range(len_plants_quantity_capacities):
        m.Add(sum(item_quantities[local_to_orig[li]] * is_assigned_to_plant[li][p] for li in range(len(kept_items)))
              <= plants_quantity_capacities[p])

    # Link plant usage y[p] <-> assignments x
    for p in range(len_plants_quantity_capacities):
        for li in range(len(kept_items)):
            m.Add(is_assigned_to_plant[li][p] <= is_plant_used[p])                         # if an item goes to p, p is used
        m.Add(sum(is_assigned_to_plant[li][p] for li in range(len(kept_items))) >= is_plant_used[p])  # if p is used, some item must be there

    # Compatibility & presence links (plus optional hard minimum)
    for unique_model_name in unique_model_names:
        ci = model_name_index[unique_model_name]
        idxs_local = [orig_to_local[i] for i in items_of_name[unique_model_name]]

        for p in range(len_plants_quantity_capacities):
            if unique_model_name not in allowed_sets[p]:
                # Not allowed: kill presence and assignments
                m.Add(model_present_at_plant[ci][p] == 0)
                for li in idxs_local:
                    m.Add(is_assigned_to_plant[li][p] == 0)
            else:
                # Assigning any item of model ⇒ presence at plant
                for li in idxs_local:
                    m.Add(is_assigned_to_plant[li][p] <= model_present_at_plant[ci][p])

                # Presence ⇒ at least one item (kept for clarity; redundant if hard min > 0)
                m.Add(sum(is_assigned_to_plant[li][p] for li in idxs_local) >= model_present_at_plant[ci][p])

                # HARD minimum total quantity per (model, plant)
                if min_allowed_qty_of_items_same_model_name_in_a_plant > 0:
                    m.Add(
                        sum(item_quantities[local_to_orig[li]] * is_assigned_to_plant[li][p] for li in idxs_local)
                        >= min_allowed_qty_of_items_same_model_name_in_a_plant * model_present_at_plant[ci][p]
                    )

                # Presence implies global model name-usage switch
                m.Add(model_present_at_plant[ci][p] <= model_used_globally[ci])

        # If model\ used globally, it must appear in at least one plant
        m.Add(sum(model_present_at_plant[ci][p] for p in range(len_plants_quantity_capacities)) >= model_used_globally[ci])

    # Order presence links (no hard/soft min at order level)
    for oid in unique_orders:
        oi = order_index[oid]
        idxs_local = [orig_to_local[i] for i in items_of_order[oid]]
        for p in range(len_plants_quantity_capacities):
            # Assigning any item of order ⇒ order presence at plant
            for li in idxs_local:
                m.Add(is_assigned_to_plant[li][p] <= is_order_present_at_plant [oi][p])
            # Presence ⇒ at least one item from that order at plant
            m.Add(sum(is_assigned_to_plant[li][p] for li in idxs_local) >= is_order_present_at_plant [oi][p])
            # Presence implies global order usage switch
            m.Add(is_order_present_at_plant [oi][p] <= order_used_globally[oi])
        # If order used globally, it must appear in at least one plant
        m.Add(sum(is_order_present_at_plant [oi][p] for p in range(len_plants_quantity_capacities)) >= order_used_globally[oi])

    # --------------------------- Objective assembly ---------------------------

    # Additive model name: Σ (signed_coef * Σ v[i] * x[i,·])
    additive_expr = 0
    for signed_coef, v_kept in additive_terms:
        additive_expr += signed_coef * sum(
            v_kept[li] * is_assigned_to_plant[li][p] for li in range(len(kept_items)) for p in range(len_plants_quantity_capacities)
        )

    # Structural terms:
    # - Grouping: extra plants per model = Σ z - Σ u  (minimize)
    # - Plants used: Σ y                                (minimize)
    extra_plants_expr = sum(model_present_at_plant[ci][p] for ci in range(len_unique_model_names) for p in range(len_plants_quantity_capacities)) - sum(model_used_globally[ci] for ci in range(len_unique_model_names))
    plants_used_expr  = sum(is_plant_used[p] for p in range(len_plants_quantity_capacities))
    # Order grouping: extra plants per order = Σ z_order - Σ u_order (minimize)
    extra_orders_expr = sum(is_order_present_at_plant [oi][p] for oi in range(len_unique_orders) for p in range(len_plants_quantity_capacities)) - sum(order_used_globally[oi] for oi in range(len_unique_orders))

    # Normalize structural terms to the same K scale
    def _coef(weight: float, denom_posint: int) -> int:
        if weight <= 0: return 0
        c = int(round(K * weight / max(1, denom_posint)))
        return max(1, c)

    c_group  = _coef(w_model_name_group,  extra_plants_max)
    c_plants = _coef(w_minimize_plants, plants_used_max)
    c_order  = _coef(w_model_order_id_group, extra_orders_max)

    # SOFT shortfall-only penalty (per allowed (model name , plant))
    soft_shortfall_vars: List[cp_model.IntVar] = []
    soft_shortfall_pairs: List[Tuple[str, str, cp_model.IntVar]] = []  # (model_label, plant_label, var)
    c_soft = 0
    denom_soft: Optional[int] = None

    if soft_min_qty_of_items_same_model_name_in_a_plant > 0 and w_soft_min_qty_of_items_same_model_name_in_a_plant > 0:
        allowed_pairs = [(model_name_index[unique_model_name], p)
                         for unique_model_name in unique_model_names for p in range(len_plants_quantity_capacities)
                         if unique_model_name in allowed_sets[p]]
        denom_soft = max(1, soft_min_qty_of_items_same_model_name_in_a_plant * len(allowed_pairs))
        c_soft = _coef(w_soft_min_qty_of_items_same_model_name_in_a_plant, denom_soft)

        for (ci, p) in allowed_pairs:
            unique_model_name = unique_model_names[ci]
            idxs_local = [orig_to_local[i] for i in items_of_name[unique_model_name]]

            # shortfall ∈ [0, soft_min] is sufficient (worst case: z=1, achieved=0)
            sf = m.NewIntVar(0, soft_min_qty_of_items_same_model_name_in_a_plant, f"sf_f{ci}_p{p}")

            # shortfall ≥ soft_min * z - Σ qty*x
            m.Add(
                sf >= soft_min_qty_of_items_same_model_name_in_a_plant * model_present_at_plant[ci][p]
                     - sum(item_quantities[local_to_orig[li]] * is_assigned_to_plant[li][p] for li in idxs_local)
            )

            soft_shortfall_vars.append(sf)
            soft_shortfall_pairs.append((unique_model_name, plant_label(p), sf))

    # Final objective: maximize additive_expr - penalties
    obj = additive_expr - c_group * extra_plants_expr - c_plants * plants_used_expr - c_order * extra_orders_expr
    if soft_shortfall_vars and c_soft > 0:
        obj = obj - c_soft * sum(soft_shortfall_vars)
    m.Maximize(obj)

    # --------------------------- Solve ---------------------------

    s = cp_model.CpSolver()
    s.parameters.max_time_in_seconds = float(time_limit_s)
    s.parameters.log_search_progress = bool(log)
    if random_seed is not None:
        s.parameters.random_seed = int(random_seed)
    # Only random_seed is handled; no threading/deterministic time controls.
    status = s.Solve(m)

    # --------------------------- Decode solution ---------------------------
    decoded = decode_solution(
        solver=s,
        status=status,
        num_items=len_model_names,
        num_plants=len_plants_quantity_capacities,
        kept_items=kept_items,
        local_to_orig=local_to_orig,
        name_to_index=name_to_index,
        unique_model_names=unique_model_names,
        model_name_index=model_name_index,
        items_of_name=items_of_name,
        item_names=item_names,
        model_names=model_names,
        item_quantities=item_quantities,
        plant_names=plant_names,
        plants_quantity_capacities=plants_quantity_capacities,
    allowed_model_names_per_plant=allowed_model_names_per_plant,
        unsupported_set=unsupported_set,
        unsupported_idx=unsupported_idx,
        x=is_assigned_to_plant,
        z=model_present_at_plant,
        extra_plants_expr=extra_plants_expr,
        soft_shortfall_vars=soft_shortfall_vars,
        soft_shortfall_pairs=soft_shortfall_pairs,
        additive_objectives=additive_objectives,
    )

    # --------------------------- Return structured result ---------------------------

    # Convert items map -> list of records with explicit name field (stable item order)
    items_array = [
        {"name": name, "quantity": item_quantities[name_to_index[name]], **rec}
        for name, rec in decoded["items_by_name"].items()
    ]

    return {
        # Item-level assignments (list of records)
        "items": items_array,
        # Plant/model_name summaries
        "plants_to_items": decoded["plants_to_items"],
        "plants_to_model_names": decoded["plants_to_model_names"],
        "model_name_to_plants": decoded["model_name_to_plants"],
        # Tallies
        "items_placed": decoded["items_placed"],
        "total_quantity_placed": decoded["total_quantity_placed"],
        "used_plants": decoded["used_plants_list"],
        "plants_used": decoded["plants_used_val"],
        "extra_plants": decoded["extra_plants_val"],
        "model_name_plants_used": decoded["model_names_plants_used"],
        "placed_per_model_name": decoded["placed_per_model_name"],
        # Upfront unsupported (renamed keys)
        "unsupported_items": decoded["unsupported_names"],
        "unsupported_items_by_model_name": _group_names_by_model_name(unsupported_idx, model_names, item_names),
        # Eligible but skipped in the solve
        "unallocated_items": decoded["unallocated_items"],
        # Markdown
        "plant_markdown_tables_by_plant": decoded["md_by_plant"],
        "plant_markdown_tables": decoded["md_plants_concat"],
        "unallocated_markdown_table": decoded["unallocated_md"],
        "unsupported_model_name_markdown_table": decoded["unsupported_md"],
        "markdown_all_tables": decoded["md_all"],
        # Diagnostics
        "objective_breakdown": {
            "status": s.StatusName(status),
            "additive_specs_info": additive_specs_info,
            "achieved_additive_raw": decoded["achieved"],
            "structural_normalizers": {
                "extra_plants_max": extra_plants_max,
                "extra_orders_max": extra_orders_max,
                "plants_used_max": plants_used_max,
                "total_capacity": total_capacity,
            },
            "soft_min_qty": {
                "threshold": soft_min_qty_of_items_same_model_name_in_a_plant,
                "weight": w_soft_min_qty_of_items_same_model_name_in_a_plant,
                "allowed_pairs": sum(1 for unique_model_name in unique_model_names for p in range(len_plants_quantity_capacities) if unique_model_name in allowed_sets[p]),
                "denom_soft": denom_soft,
                "coef": c_soft,
                "total_shortfall": decoded["soft_shortfall_total"],
                #"shortfall_by_pair": decoded["soft_shortfall_by_pair"],
            },
            "coefficients": {"K": K, "c_group": c_group, "c_plants": c_plants, "c_order": c_order}
        },
        "status": s.StatusName(status),
    }
