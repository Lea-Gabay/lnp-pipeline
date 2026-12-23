"""
formulation_dose.py
===================
A dose whose "drug" is the formulation's OWN NAME.

    "therapeutic_molecule": "HAD-LP",  "sample_code": "HAD-LP",  "value": 30.0,  "unit": "mg/kg"

The extraction answers "which drug was dosed?" with the name of the formulation, which is what the
paper usually writes ("mice were given HAD-LP at 30 mg/kg"). canon_drug("HAD-LP") is then 'had-lp',
which is not in paper_drugs, so _dose_slots() cannot find a slot for it and sends it to dose_other as
free text. The dose is real, it is in mg/kg, and it ends up unusable.

Measured on the 6,246-row dataset: 90 rows across 64 papers have a mg/kg dose sitting in dose_other
under the formulation's own name with dose_a_mg_kg empty - 'Pmfn: 9 mg/kg', 'Eltsl-hoc: 2.5 mg/kg',
'Icg-ii: 10 mg/kg'. In 10.1016_j.ijpharm.2023.122822 it is ALL FOUR of the paper's in-vivo doses.

Why its own column and not dose_a_mg_kg
--------------------------------------
dataset_schema.py promises that dose_a_mg_kg is the dose of therapeutic_molecule_a. "30 mg/kg of
HAD-LP" is the dose of the whole particle, not of a named drug, and for most of these rows the
formulation has no drug in its slots at all. Putting both kinds of number in one column would mean
some values are mg of drug per kg and others are mg of particle per kg, with nothing to tell them
apart - and that column is meant for comparing doses across 654 papers. So it gets
dose_formulation_mg_kg, which says what it is.

One rule, no guessing: a dose named after the formulation ALWAYS goes to the formulation column,
even when the formulation happens to carry exactly one drug. Whether "AD-LP 30 mg/kg" means 30 mg/kg
of particle or of artesunate equivalent is not decidable from the sentence, and guessing would put a
wrong number in a column that looks authoritative.
"""

import re
import unicodedata
from collections import OrderedDict
from typing import Any, Dict, List, Optional

FORMULATION_DOSE_COLUMNS = ["dose_formulation_mg_kg", "dose_formulation_unit",
                            "dose_formulation_schedule", "dose_formulation_id"]


def _norm(s: Any) -> str:
    """merge_sources.norm_name, inlined so this module imports nothing from the merge."""
    if s is None:
        return ""
    t = unicodedata.normalize("NFKC", str(s)).lower().replace("μ", "µ")
    t = re.sub(r"[^a-z0-9µ@+]", "", t)
    return t[:-1] if len(t) > 3 and t.endswith("s") else t


def _base(s: Any) -> str:
    return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", str(s or "")).strip()


def is_formulation_name(drug: Any, f: dict, paper_forms=(), drugs=()) -> Optional[str]:
    """The formulation name this 'drug' is, or None when it is a real drug.

    Matches the formulation's OWN name and also any OTHER formulation of the same paper: the
    hydrogel arms of 10.1016_j.ijpharm.2023.122822 are dosed at "10 mg/kg of HAD-LP", naming the
    liposome inside the gel. That is still an amount of particle, not an amount of drug, so it
    belongs in the same column.

    A drug that is in paper_drugs always wins, so a free-drug arm named after its own cargo
    ('Gemcitabine' dosed with gemcitabine) keeps its proper per-drug slot.
    """
    d = _norm(_base(drug))
    if not d or d in {_norm(x) for x in drugs}:
        return None
    for n in [f.get("name")] + list(f.get("spellings") or {}) + list(paper_forms):
        if n and d == _norm(_base(n)):
            return str(n)
    return None


def split_own_doses(f: dict, paper_forms=(), drugs=()) -> List[dict]:
    """Take the formulation-named doses OUT of f['values']['dose_group'] and return them.

    Removing them is the point: left in place, _dose_slots() would also write them into dose_other
    and the same number would appear twice, in two columns, with two meanings.
    """
    recs = f.get("values", {}).get("dose_group")
    if not isinstance(recs, list):
        return []
    own, rest = [], []
    for r in recs:
        matched = is_formulation_name(r.get("drug"), f, paper_forms, drugs) if isinstance(r, dict) else None
        if matched:
            r["drug_matched"] = (f"'{r.get('drug')}' is the formulation '{matched}', not a drug: "
                                 f"recorded as a dose of the formulation itself")
            r["_formulation_dosed"] = matched
            own.append(r)
        else:
            rest.append(r)
    f["values"]["dose_group"] = rest
    return own


def formulation_dose_columns(own: List[dict]) -> Dict[str, Any]:
    """The dose_formulation_* columns. Several dose levels are written together, like the slots:
    dose_formulation_mg_kg = "5; 10"."""
    row: Dict[str, Any] = {c: None for c in FORMULATION_DOSE_COLUMNS}
    if not own:
        return row
    # the same dose written twice (once with a schedule, once without) is one dose
    seen: "OrderedDict[tuple, dict]" = OrderedDict()
    for r in own:
        key = (r.get("value"), r.get("min"), r.get("max"), r.get("unit"))
        if key in seen:
            if not seen[key].get("schedule") and r.get("schedule"):
                seen[key] = r
            continue
        seen[key] = r
    uniq = list(seen.values())
    units = {r.get("unit") for r in uniq if r.get("unit")}
    row["dose_formulation_mg_kg"] = "; ".join(r.get("text") or "" for r in uniq) or None
    row["dose_formulation_unit"] = (units.pop() if len(units) == 1 else
                                    "; ".join(sorted(u for u in units if u)) or None)
    row["dose_formulation_schedule"] = "; ".join(
        dict.fromkeys(r["schedule"] for r in uniq if r.get("schedule"))) or None
    row["dose_formulation_id"] = "; ".join(r["id"] for r in uniq if r.get("id")) or None
    return row


def formulation_dose_flags(own: List[dict]) -> List[str]:
    if not own:
        return []
    units = {r.get("unit") for r in own if r.get("unit")}
    if units and units != {"mg/kg"}:
        return [f"dose of the formulation as a whole, in {', '.join(sorted(u for u in units if u))}: "
                f"not comparable with the per-drug mg/kg doses"]
    named = sorted({str(r.get("_formulation_dosed")) for r in own if r.get("_formulation_dosed")})
    return [f"dose given as an amount of formulation ({', '.join(named)}), not broken down by drug"]
