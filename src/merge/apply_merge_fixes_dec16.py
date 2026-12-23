#!/usr/bin/env python3
"""
apply_merge_fixes_dec16.py
==========================
Two merge-side corrections found while reading 10.1016_j.ijpharm.2023.122822.
Run from inside merge_v5, AFTER the 15 December patch:

    python apply_merge_fixes_dec16.py            # dry run
    python apply_merge_fixes_dec16.py --write    # applies, keeps a .bak

Needs formulation_dose.py and the new row_cleanup.py next to it.

FIX 2 - a dose named after the formulation never reached a number column
------------------------------------------------------------------------
    "therapeutic_molecule": "HAD-LP", "sample_code": "HAD-LP", "value": 30.0, "unit": "mg/kg"

canon_drug("HAD-LP") is 'had-lp', which is not in paper_drugs, so _dose_slots() had no slot for it
and wrote it to dose_other as text. 90 rows across 64 papers have a mg/kg dose stranded like that
with dose_a_mg_kg empty; in that paper it is ALL FOUR of its in-vivo doses (30, 30, 10, 10 mg/kg).

These go to dose_formulation_mg_kg, NOT to dose_a_mg_kg: "30 mg/kg of HAD-LP" is an amount of
particle, while dose_a_mg_kg promises an amount of therapeutic_molecule_a. Mixing the two in one
column would leave no way to tell which kind a number is, in the column meant for comparing doses
across 654 papers.

FIX 3 - excipients passed the "is this a sample?" test
------------------------------------------------------
dose_other counted as evidence whatever was in it, so 'ALG' (the hydrogel matrix, 5 mL) and
'Ca^2 +' (the crosslinker, 1.8 mM) sat in the dataset as role 'test' with no row_status. 53 rows
across 31 papers. A volume and a concentration are not doses. row_cleanup.dose_other_kind() now
tells them apart, and a row whose only amount is an in-vitro concentration is marked
'in_vitro_only' rather than 'phantom' - 'Erastin (free)' at 10 uM IS a sample, just not an
animal one.
"""

import shutil
import sys
from pathlib import Path
from typing import List

WRITE = "--write" in sys.argv

EDITS = {
"formulation_dataset.py": [
("1. import formulation_dose",
 """from name_doses import attach_name_doses, base_name_keeping_dose
from new_fields import attach_new_fields, new_field_columns""",
 """from formulation_dose import (formulation_dose_columns, formulation_dose_flags,
                               split_own_doses)
from name_doses import attach_name_doses, base_name_keeping_dose
from new_fields import attach_new_fields, new_field_columns"""),

("2. take the formulation-named doses out of the slots",
 """    name_doses_added = attach_name_doses(forms, drugs, paper_id, canon_drug, drug_label)""",
 """    name_doses_added = attach_name_doses(forms, drugs, paper_id, canon_drug, drug_label)
    # A dose whose "drug" is a formulation of this paper is an amount of particle, not of a drug.
    # Runs AFTER attach_name_doses so a dose read out of a sample name is considered too.
    _form_names = [x.get("name") for x in forms.values() if x.get("name")]
    for _f in forms.values():
        _f["own_doses"] = split_own_doses(_f, _form_names, drugs)"""),

("3. the formulation-dose columns in the row",
 """    row = {
        **new_field_columns(f),""",
 """    row = {
        **new_field_columns(f),
        **formulation_dose_columns(f.get("own_doses") or []),"""),

("4. say so in the flags",
 """    flags += [x for x in (f.get("new_flags") or []) if x not in flags]""",
 """    flags += [x for x in (f.get("new_flags") or []) if x not in flags]
    flags += [x for x in formulation_dose_flags(f.get("own_doses") or []) if x not in flags]"""),

("5. report it",
 """        "doses_from_names": name_doses_added,""",
 """        "doses_from_names": name_doses_added,
        "formulation_doses": [{"formulation": x.get("name"),
                               "doses": [{"value": r.get("value"), "unit": r.get("unit"),
                                          "named": r.get("_formulation_dosed")}
                                         for r in (x.get("own_doses") or [])]}
                              for x in forms.values() if x.get("own_doses")],"""),
],

"dataset_schema.py": [
("6. the dose_formulation columns",
 """    dose_other: Optional[str] = None             # doses of a drug that is not in the a/b/c slots""",
 """    dose_other: Optional[str] = None             # doses of a drug that is not in the a/b/c slots
    # The dose of the FORMULATION, not of a drug: the paper writes "HAD-LP, 30 mg/kg". Kept apart
    # from dose_a/b/c_mg_kg on purpose - those are an amount of therapeutic_molecule_a/b/c, this is
    # an amount of particle, and one column holding both would be uncomparable across papers.
    # Several dose levels are written together, like the slots: "5; 10".
    dose_formulation_mg_kg: Optional[str] = None
    dose_formulation_unit: Optional[str] = None   # mg/kg unless the paper used something else
    dose_formulation_schedule: Optional[str] = None
    dose_formulation_id: Optional[str] = None"""),

("7. dose_formulation in the clean sheet",
 """    "dose_a_mg_kg", "dose_b_mg_kg", "dose_c_mg_kg", "dose_a_schedule",""",
 """    "dose_a_mg_kg", "dose_b_mg_kg", "dose_c_mg_kg", "dose_a_schedule",
    "dose_formulation_mg_kg", "dose_formulation_unit",
    "dose_other","""),
],
}

NEW_MODULES = ["formulation_dose.py", "row_cleanup.py"]
NEEDS_DEC15 = [("formulation_dataset.py", "attach_name_doses",
                "the 15 December patch is not applied yet - run apply_merge_changes.py first")]


def _marker(old: str, new: str) -> str:
    old_lines = set(old.split("\n"))
    for line in new.split("\n"):
        if line.strip() and line not in old_lines:
            return line
    return ""


def main() -> int:
    here = Path(".").resolve()
    missing = [m for m in NEW_MODULES if not (here / m).exists()]
    if missing:
        print(f"!! put these next to this script first: {', '.join(missing)}")
        return 1
    for fname, needle, why in NEEDS_DEC15:
        p = here / fname
        if p.exists() and needle not in p.read_text(encoding="utf-8"):
            print(f"!! {why}")
            return 1
    if "dose_other_kind" not in (here / "row_cleanup.py").read_text(encoding="utf-8"):
        print("!! row_cleanup.py here is the old one - replace it with the new version first")
        return 1

    planned, problems = [], []
    for fname, edits in EDITS.items():
        path = here / fname
        if not path.exists():
            problems.append(f"{fname}: not found in {here}")
            continue
        text = path.read_text(encoding="utf-8")
        newline = "\r\n" if "\r\n" in text else "\n"
        flat = text.replace("\r\n", "\n")
        for label, old, new in edits:
            mark = _marker(old, new)
            if mark and mark in flat:
                print(f"   = {fname}: {label} - already applied, skipped")
                continue
            n = flat.count(old)
            if n != 1:
                problems.append(f"{fname}: {label} - anchor found {n} times, expected once")
                continue
            flat = flat.replace(old, new, 1)
        planned.append((path, flat, newline, flat != text.replace("\r\n", "\n")))

    if problems:
        print("\n!! NOTHING was written. Fix these first:\n")
        for p in problems:
            print("   -", p)
        return 1

    todo = [p for p in planned if p[3]]
    if not todo:
        print("\nEverything is already applied - nothing to do.")
        return 0
    print(f"\n{'WRITING' if WRITE else 'DRY RUN - nothing written'}: {len(todo)} file(s)")
    for path, flat, newline, _ in todo:
        out = flat.replace("\n", newline) if newline == "\r\n" else flat
        if WRITE:
            bak = path.with_suffix(path.suffix + ".dec16.bak")
            if not bak.exists():
                shutil.copy2(path, bak)
            path.write_text(out, encoding="utf-8", newline="")
            print(f"   + {path.name}  (backup: {bak.name})")
        else:
            print(f"   + {path.name}  would change")
    if not WRITE:
        print("\nrun again with --write to apply")
    else:
        print("\nDone. Check it:  python verify_merge_changes.py")
    return 0


if __name__ == "__main__":
    sys.exit(main())
