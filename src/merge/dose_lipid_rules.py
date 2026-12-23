"""
dose_lipid_rules.py
===================
Two small rules, each measured on the 654-paper dataset before being written.

A. impossible_dose()  - a control or a blank does not receive a drug dose.
   The extraction reads "mice received PBS, blank CB[7]-lipo or DOX-CB[7]-lipo at 4 mg/kg DOX"
   and hangs the 4 mg/kg on every group in the sentence. Measured: 59 control/blank rows carry a
   drug dose that cannot be theirs - PBS with 'Paclitaxel: 1.5 mg/kg', Saline with
   'Docetaxel: 10 mg/kg', 'Blank LPs' with 'Pt-54: 15 mg/kg'.

   But 8 of those rows carry something real, so the rule is NOT "controls have no dose":
       PBS 'unspecified: 200 µL',  Control '0.2 mL',  blank liposomes '4 mL'
   That is the INJECTION VOLUME of the control arm, a true fact about the experiment. It stays.

   So: on a control or a blank, drop a dose expressed per body weight, or one that names a real
   drug of the paper. Keep volumes. And on ANY role drop a "dose" in mm³ - a tumour volume that
   leaked into the dose field (2 rows).

B. repair_lipid_brackets() - close or cut an unbalanced bracket in a lipid name.
   'DSPE-PEG-CB[7' arrives already broken from the extraction, and ends up in
   paper_lipid_composition as written. Two shapes, two different repairs:
       'DSPE-PEG-CB[7'                      -> 'DSPE-PEG-CB[7]'   a chemical multiplicity: close it
       '...-3-phosphocholine (20'           -> '...-3-phosphocholine'  a truncated aside: cut it
   The test is what is inside: only digits (and a colon, as in '20:0') means it belongs to the
   name; anything else is the start of a parenthetical that the extraction cut off.
"""

import re
from typing import Any, Dict, Optional

# after normalize_unit(), a per-body-weight dose is canonicalised to exactly this
WEIGHT_UNITS = {"mg/kg"}
_WEIGHT_RX = re.compile(r"(mg|µg|μg|ug|ng|g|nmol|µmol|μmol|mmol|mol|iu|u)\s*[/·]\s*kg|kg\s*\^?\s*-\s*1", re.I)
_VOLUME_RX = re.compile(r"^\s*(m|µ|μ|u|n)?\s*[lL]\s*$")
_NOT_A_DOSE_RX = re.compile(r"mm\s*\^?\s*3|mm³|cm\s*\^?\s*3|cm³", re.I)


def _is_weight_dose(unit: Any) -> bool:
    u = str(unit or "").strip()
    return u in WEIGHT_UNITS or bool(_WEIGHT_RX.search(u))


def _is_volume(unit: Any) -> bool:
    return bool(_VOLUME_RX.match(str(unit or "")))


def impossible_dose(role: Optional[str], rec: Dict[str, Any], drugs=()) -> Optional[str]:
    """Why this dose record cannot belong to a formulation with this role, or None to keep it."""
    unit = rec.get("unit")
    if _NOT_A_DOSE_RX.search(str(unit or "")):
        return f"'{unit}' is a volume of tumour, not a dose"
    if role not in ("control", "blank"):
        return None
    if _is_volume(unit):
        return None                     # the injected volume of the control arm: keep it
    drug = rec.get("drug")
    what = "a control group receives the vehicle" if role == "control" else "a blank carries no drug"
    if _is_weight_dose(unit):
        named = f" of {drug}" if drug and drug in drugs else ""
        return f"a dose per body weight{named} on a {role} row: {what}"
    if drug and drug in drugs:
        return f"a dose of {drug} on a {role} row: {what}"
    return None


def repair_lipid_brackets(name: Any) -> str:
    """'DSPE-PEG-CB[7' -> 'DSPE-PEG-CB[7]';  '...phosphocholine (20' -> '...phosphocholine'."""
    s = str(name or "").strip()
    # A SQUARE bracket is a chemical multiplicity and belongs to the name - CB[7], cucurbit[7]uril,
    # DSPE-PEG[2000]. Close it, if what follows is a number.
    while s.count("[") > s.count("]"):
        i = s.rfind("[")
        inner = s[i + 1:]
        s = (s + "]") if (inner.strip() and re.fullmatch(r"[\d:.,\s]+", inner)) else s[:i].strip(" -,;:")
    # A ROUND bracket is an aside the extraction cut off - '(SPC', '(20' from '(20:0 PC)',
    # '(CFPE'. Closing it would invent a name, so cut from the bracket.
    while s.count("(") > s.count(")"):
        s = s[:s.rfind("(")].strip(" -,;:")
    for op, cl in (("[", "]"), ("(", ")")):
        while s.count(cl) > s.count(op):        # a stray closing bracket
            s = s.replace(cl, "", 1)
    return s.strip(" -,;:")


def keep_doses(f: Dict[str, Any], drugs=()) -> list:
    """The dose records a formulation may keep. The rest go to f['dose_dropped'] as readable
    sentences, which _row() appends to the row's `flags` - removed, never silently."""
    kept, dropped = [], []
    for r in (f.get("values") or {}).get("dose_group") or []:
        why = impossible_dose(f.get("role"), r, drugs)
        if why:
            dropped.append(f"dose {r.get('text')} {r.get('unit') or ''}".rstrip() + f" removed: {why}")
        else:
            kept.append(r)
    f["dose_dropped"] = dropped
    return kept
