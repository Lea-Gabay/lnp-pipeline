"""
route_parent.py
===============
The companion to the route fix. Without it, the route fix trades one wrong answer for another.

A paper measures a liposome ONCE and then gives it by two routes. The characterisation table says
"AD-LP"; the tumour figures say "AD-LP (iv.)" and "AD-LP (it.)". Those are three different names,
so once fkey() keeps the route they become three rows:

    AD-LP          83.1 nm  0.168  -20.1 mV  67.2 %      (no efficacy)
    AD-LP (iv.)                                           1750 mm3   7.89 %
    AD-LP (it.)                                           1500 mm3  21.05 %

The hand extraction of 10.1016_j.ijpharm.2023.122822 says what it should be: two rows, each
carrying BOTH the characterisation and its own outcome, because the particle is the same particle.

So: a route arm inherits every empty cell from its route-free parent, EXCEPT the things that are
measured per arm - tumour reduction, tumour volume, biodistribution, IC50. The parent row is then
dropped, but only if it has no outcome of its own; a paper that reports an outcome for the bare
name as well keeps that row.

Dose IS inherited. A dose written once for "AD-LP" applies to both ways of giving it; if an arm
states its own dose, the arm's own value is already there and nothing is copied over it.

This never invents a number. It copies a measurement the paper made of this exact particle onto
the rows that are that particle. The thing it will NOT do is copy across a real formulation change:
'AD-LP' and 'AD-LP@ALG' are different keys with no route between them, so the liposome-in-hydrogel
never inherits the free liposome's size - which is the question the hand extraction raised, and
the answer there is no.
"""

import re
from typing import Any, Dict, List, Tuple

from arm_names import route_in_name, route_key

# measured per arm: never inherited
PER_ARM = (
    "tumour_reduction_pct", "tumour_reduction_text", "tumour_reduction_source",
    "tumour_reduction_reported_pct", "tumour_reduction_calculated_pct",
    "tumour_reduction_calculated_how",
    "final_tumour_volume_mm3", "final_tumour_volume_text", "final_tumour_volume_when",
    "final_tumour_volume_time_days", "final_tumour_volume_source", "final_tumour_volume_how",
    "tumour_volume_change_text", "ic50", "ic50_unit", "ic50_cell_line",
)
# identity of the row: never inherited
IDENTITY = ("paper", "formulation", "aliases", "role_why", "is_main", "administration_route",
            "row_status", "flags", "n_flags", "paragraph_mentions")


def _is_per_arm(col: str) -> bool:
    return col in PER_ARM or col.startswith("biodist") or col == "biodistribution_n_values"


def _inheritable(col: str) -> bool:
    return col not in IDENTITY and not _is_per_arm(col) and not col.endswith("_id")


def _empty(v: Any) -> bool:
    return v in (None, "", [], {}) or (isinstance(v, float) and v != v)


def _is_count(col: str) -> bool:
    """A count is not an outcome. biodistribution_n_values is 0 on every row that has no
    biodistribution, and 0 is not empty - which made _has_outcome() true for EVERY parent and
    stopped a single one from being dropped. Found on 10.1016_j.ijpharm.2023.122822, which came
    out with 14 rows where the hand extraction has 7."""
    return col.endswith("_n_values")


def _has_outcome(row: Dict[str, Any]) -> bool:
    for c, v in row.items():
        if not _is_per_arm(c) or _is_count(c):
            continue
        if c.endswith(("_text", "_source", "_how", "_when")) or _empty(v):
            continue
        return True
    return False


def _base_key(name: Any) -> str:
    """The name with its route bracket removed, normalised - 'AD-LP (iv.)' and 'AD-LP' agree."""
    s = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", str(name or "")).strip().lower()
    return re.sub(r"[^a-z0-9µ@+]", "", s)


def fill_route_arms(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[dict]]:
    """Returns (rows, report). Call once per paper, after _row() and before mark_row_status()."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(_base_key(r.get("formulation")), []).append(r)

    report: List[dict] = []
    drop = set()
    for key, group in groups.items():
        arms = [r for r in group if route_in_name(r.get("formulation"))]
        parents = [r for r in group if not route_in_name(r.get("formulation"))]
        if not arms or len(parents) != 1:
            continue
        parent = parents[0]
        # One arm and one parent are the same experiment written twice: the text reports
        # 'HAD-LP@ALG' and the figure draws 'HAD-LP@ALG (it.)'. The parent's reported reduction
        # belongs on the arm, next to the calculated one - that is the pair the schema is for.
        # With two or more arms a parent outcome is ambiguous, so the parent is kept and flagged.
        solo = len(arms) == 1
        for arm in arms:
            taken = []
            for col, v in parent.items():
                if (_inheritable(col) or (solo and not _is_count(col) and col not in IDENTITY)) \
                        and not _empty(v) and _empty(arm.get(col)):
                    arm[col] = v
                    taken.append(col)
                    idc = col + "_id"
                    if idc in parent and _empty(arm.get(idc)):
                        arm[idc] = parent[idc]
            # merge.py's own priority is paragraph > table > image, so once an arm holds both a
            # reported and a calculated reduction the headline column must be the reported one.
            # Filling empty cells alone left tumour_reduction_pct on the figure value (69.74)
            # while the text's 72.6 sat in tumour_reduction_reported_pct.
            rep_v = arm.get("tumour_reduction_reported_pct")
            if not _empty(rep_v) and arm.get("tumour_reduction_pct") != rep_v:
                arm["tumour_reduction_pct"] = rep_v
                for a, b in (("tumour_reduction_id", "tumour_reduction_reported_id"),
                             ("tumour_reduction_text", None)):
                    if b and not _empty(arm.get(b)):
                        arm[a] = arm[b]
                arm["tumour_reduction_source"] = parent.get("tumour_reduction_source") or \
                    arm.get("tumour_reduction_source")
                taken.append("tumour_reduction_pct")
            if taken:
                report.append({"action": "inherited", "arm": arm.get("formulation"),
                               "from": parent.get("formulation"),
                               "columns": sorted(c for c in taken if not c.startswith("paper_")),
                               "why": "same particle, given by a different route"})
        if _has_outcome(parent) and not solo:
            report.append({"action": "parent kept", "formulation": parent.get("formulation"),
                           "why": f"the bare name has an outcome of its own and there are "
                                  f"{len(arms)} arms, so which arm it belongs to is not decidable"})
        else:
            drop.add(id(parent))
            report.append({"action": "parent dropped", "formulation": parent.get("formulation"),
                           "into": [a.get("formulation") for a in arms],
                           "why": "characterisation only; every value of it now sits on the arms"})
    return [r for r in rows if id(r) not in drop], report
