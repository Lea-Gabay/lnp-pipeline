"""
biodist_units.py
================
Let a biodistribution value reach its column even when the paper reports it in the instrument's
own units.

`_bio_slots` accepts only %ID and %ID/g. Everything else is dropped: 'Average Radiant Efficiency
x10^3 [uJ/s/cm^2]/[uW/cm^2]', 'Fluorescence intensity', 'ug/g'. Measured over the 654-paper
dataset: 210 rows in 68 papers have biodistribution values and carry NONE of them into a column -
1,120 individual values. IVIS radiant efficiency is how most of these papers report where the
particle went, so the columns are empty for exactly the papers that did the experiment.

THE RULE, and it is one sentence: take the unit that covers the MOST ORGANS; if two cover the
same number, prefer %ID/g, then %ID, then whatever the paper used most.

Why coverage first. In 10.1016_j.jconrel.2025.114019 the text gives a single %ID number for the
tumour and the figure gives eight organs in radiant efficiency. Preferring %ID keeps one value and
throws away the organ profile; preferring coverage keeps all eight and says in
`biodist_tumour_unit` what they are. A %ID/g profile over the same organs still wins, because it
ties on coverage and wins the tie-break.

What does NOT change: one unit per formulation, never mixed. That invariant is the reason these
columns can be read at all, and it is untouched.

Cross-paper comparability is the cost, and it is why `is_comparable_biodist_unit()` exists and why
the row is flagged: a radiant efficiency is comparable WITHIN its paper (tumour against liver,
treated against control) and meaningless between papers. Filter on `biodist_tumour_unit` before
aggregating. To go back to the old behaviour, set PREFER_COVERAGE = False.
"""

import re
from collections import Counter
from typing import Any, Dict, List, Optional

PREFER_COVERAGE = True
COMPARABLE = ("%ID/g", "%ID")
_RANK = {"%ID/g": 2, "%ID": 1}


def is_comparable_biodist_unit(unit: Any) -> bool:
    """True for a percent-of-injected-dose unit, which means something outside its own paper."""
    return str(unit or "").strip() in COMPARABLE


def choose_biodist_unit(recs: List[Dict[str, Any]]) -> Optional[str]:
    """The one unit this formulation's biodistribution columns will use."""
    units = [r.get("unit") for r in recs if r.get("unit")]
    if not units:
        return None
    if not PREFER_COVERAGE:
        for u in COMPARABLE:
            if u in units:
                return u
        return Counter(units).most_common(1)[0][0]
    organs: Dict[str, set] = {}
    for r in recs:
        u = r.get("unit")
        if u:
            organs.setdefault(u, set()).add(str(r.get("organ") or "").lower())
    # most organs, then %ID/g over %ID over anything else, then the most entries
    return max(units, key=lambda u: (len(organs.get(u, ())), _RANK.get(u, 0), units.count(u)))


def flag_instrument_biodist_unit(rows: List[Dict[str, Any]]) -> List[dict]:
    """Flag every row whose biodistribution is in an instrument unit, so nobody aggregates it."""
    out = []
    for r in rows:
        u = r.get("biodist_tumour_unit") or r.get("biodist_offtarget_1_unit")
        if not u or is_comparable_biodist_unit(u):
            continue
        txt = (f"biodistribution is in '{str(u)[:60]}', not %ID or %ID/g: comparable between the "
               f"organs of THIS paper, not between papers - filter on biodist_tumour_unit before "
               f"aggregating")
        old = r.get("flags")
        parts = [p for p in (old.split(" | ") if isinstance(old, str) and old else []) if p]
        if txt not in parts:
            parts.append(txt)
        r["flags"] = " | ".join(parts) or None
        r["n_flags"] = len(parts)
        out.append({"formulation": r.get("formulation"), "unit": u})
    return out
