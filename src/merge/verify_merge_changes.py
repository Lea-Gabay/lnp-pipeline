#!/usr/bin/env python3
"""
verify_merge_changes.py
=======================
Check what is actually in the three merge files, and that everything imports and runs.

    cd merge_v5
    python verify_merge_changes.py

Looks for a distinctive marker per change rather than comparing whole blocks, so it gives the same
answer whether the file uses LF or CRLF and whatever else differs from the project copy.
"""

import importlib
import sys
from pathlib import Path

# (file, label, marker that exists ONLY after the change, how many times it must appear)
MARKERS = [
    ("formulation_dataset.py", "1. new imports", "from new_fields import attach_new_fields", 1),
    ("formulation_dataset.py", "1. new imports (name_doses)", "base_name_keeping_dose", 2),
    ("formulation_dataset.py", "2. fkey folds spellings", "_RESOLVER", 3),
    ("formulation_dataset.py", "2. fkey folds spellings (_plain_fkey)", "def _plain_fkey", 1),
    ("formulation_dataset.py", "3. build_dataset takes source", "source: Optional[dict] = None", 1),
    ("formulation_dataset.py", "4. main needs a value", "main_sort_key(f, nvals)", 1),
    ("formulation_dataset.py", "5. attach the new fields", "attach_new_fields(snap, forms", 1),
    ("formulation_dataset.py", "5. derive relations", "derive_relations(forms, paper_id", 1),
    ("formulation_dataset.py", "5. doses from names", "attach_name_doses(forms, drugs", 1),
    ("formulation_dataset.py", "6a. new columns in the row", "**new_field_columns(f),", 1),
    ("formulation_dataset.py", "6b. new flags in the flags column", 'f.get("new_flags")', 1),
    ("formulation_dataset.py", "6c. clean_row before validate", "validate_row(clean_row(row))", 1),
    ("formulation_dataset.py", "7. row_status over the paper", "mark_row_status([_row(", 1),
    ("formulation_dataset.py", "7b. report", '"unplaced_new_fields"', 1),
    ("formulation_dataset.py", "7c. new fields in formulations", '"new_fields":', 1),
    ("dataset_schema.py", "8a. row_status column", "row_status: Optional[str] = None", 1),
    ("dataset_schema.py", "8b. row_status in the clean sheet", '"row_status", "n_flags",', 1),
    ("dataset_schema.py", "the 19 new columns", "ligand_density_unit: Optional[str] = None", 1),
    ("dataset_schema.py", "the new columns in the clean sheet", '"ligand_density_unit",', 1),
    ("merge_sources.py", "9. source passed to build_dataset", "paragraph_data.get(\"source\")", 1),
    # --- 16 December ---
    ("formulation_dataset.py", "D16 1. import formulation_dose", "from formulation_dose import", 1),
    ("formulation_dataset.py", "D16 2. formulation doses split out", "split_own_doses(_f, _form_names", 1),
    ("formulation_dataset.py", "D16 3. the columns in the row", "**formulation_dose_columns(", 1),
    ("formulation_dataset.py", "D16 4. the flags", "formulation_dose_flags(f.get", 1),
    ("formulation_dataset.py", "D16 5. reported", '"formulation_doses"', 1),
    ("dataset_schema.py", "D16 6. dose_formulation columns", "dose_formulation_mg_kg: Optional[str] = None", 1),
    ("dataset_schema.py", "D16 7. in the clean sheet", '"dose_formulation_mg_kg", "dose_formulation_unit",', 1),
]

MODULES = ["new_fields", "registry_aliases", "row_cleanup", "sample_relations", "name_doses",
           "formulation_dose"]


def main() -> int:
    bad = 0
    print("=== the three edited files ===\n")
    cache = {}
    for fname, label, marker, want in MARKERS:
        path = Path(fname)
        if fname not in cache:
            if not path.exists():
                print(f"  !! {fname} not found - are you inside merge_v5?")
                return 1
            cache[fname] = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        n = cache[fname].count(marker)
        ok = n >= want
        if n > want and want == 1:
            ok, note = False, f"appears {n}x - the edit may have been applied twice"
        else:
            note = "" if ok else f"missing (found {n}, expected at least {want})"
        if not ok:
            bad += 1
        print(f"  {'OK  ' if ok else 'FAIL'} {fname:26s} {label:40s} {note}")

    print("\n=== the five new modules ===\n")
    for mod in MODULES:
        try:
            importlib.import_module(mod)
            print(f"  OK   {mod}.py imports")
        except Exception as e:
            bad += 1
            print(f"  FAIL {mod}.py: {type(e).__name__}: {e}")

    print("\n=== does it actually run? ===\n")
    try:
        sys.path.insert(0, ".")
        import formulation_dataset as FD
        import dataset_schema as DS
        from new_fields import ALL_NEW_COLUMNS
        cols = set(DS.COLUMNS)
        missing = [c for c in ALL_NEW_COLUMNS if c not in cols]
        print(f"  {'OK  ' if not missing else 'FAIL'} the 19 new columns are all in the schema"
              + (f" - missing {missing}" if missing else ""))
        bad += bool(missing)
        print(f"  {'OK  ' if 'row_status' in cols else 'FAIL'} row_status is in the schema")
        bad += "row_status" not in cols
        from formulation_dose import FORMULATION_DOSE_COLUMNS
        miss2 = [c for c in FORMULATION_DOSE_COLUMNS if c not in cols]
        print(f"  {'OK  ' if not miss2 else 'FAIL'} the dose_formulation columns are in the schema"
              + (f" - missing {miss2}" if miss2 else ""))
        bad += bool(miss2)
        from row_cleanup import dose_other_kind
        checks = [("Had-lp: 30 mg/kg", "dose"), ("unspecified: 1.8 mM", "concentration"),
                  ("unspecified: 5 mL", None)]
        okk = all(dose_other_kind(t) == w for t, w in checks)
        print(f"  {'OK  ' if okk else 'FAIL'} dose_other_kind() tells a dose from a concentration")
        bad += not okk
        out = FD.build_dataset({}, [], "verify", None, {}, {})
        n_rows = len(out.get("rows", []))
        print(f"  OK   build_dataset() runs on an empty paper ({n_rows} rows, no exception)")
        for key in ("unplaced_new_fields", "derived_relations", "doses_from_names",
                    "formulation_doses"):
            print(f"  {'OK  ' if key in out else 'FAIL'} build_dataset() reports '{key}'")
            bad += key not in out
    except Exception as e:
        bad += 1
        import traceback
        print(f"  FAIL {type(e).__name__}: {e}")
        traceback.print_exc(limit=4)

    print("\n" + ("ALL GOOD - re-run the merge:  python merge_folder.py ..." if not bad
                  else f"{bad} problem(s) above"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
