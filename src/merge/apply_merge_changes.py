#!/usr/bin/env python3
"""
apply_merge_changes.py  -  merge_v5 changes of 15 December 2026
==============================================================
Run this ONCE from inside your merge_v5 folder, with new_fields.py, registry_aliases.py and
row_cleanup.py next to it:

    cd merge_v5
    python apply_merge_changes.py            # shows what it would change
    python apply_merge_changes.py --write    # writes it (a .bak copy is kept)

Every edit is checked before anything is written: if one anchor is not found, NOTHING is changed and
the script says which one, so a half-patched file is not possible.

What it changes and why
-----------------------
formulation_dataset.py
  1. imports the three new modules
  2. fkey() consults the paper's own spelling map, so 'HIFU+PLip' and 'HIFU-PLip' are one row
  3. build_dataset() takes the extraction's `source` block (where that spelling map lives)
  4. the main formulation must have at least one measured value (24 rows were a main row with none)
  5. attach_new_fields() runs after attach_values()
  6. _row() writes the new columns, the cleanup, and the new flags
  7. build_dataset() marks row_status over all rows of the paper at the end
dataset_schema.py
  8. the row_status column (+ in MAIN_COLUMNS)
merge_sources.py
  9. passes the source block into build_dataset
"""

import shutil
import sys
from pathlib import Path
from typing import List

WRITE = "--write" in sys.argv

EDITS = {
"formulation_dataset.py": [
("1. import the new modules",
 """import paper_fields as PF
from dataset_schema import validate_row""",
 """import paper_fields as PF
from dataset_schema import validate_row
from name_doses import attach_name_doses, base_name_keeping_dose
from new_fields import attach_new_fields, new_field_columns
from registry_aliases import AliasResolver
from row_cleanup import clean_row, main_sort_key, mark_row_status
from sample_relations import derive_relations"""),

("2. fkey() folds the paper's own spellings",
 '''def fkey(name: str) -> str:
    return norm_name(base_name(name))''',
 '''def _plain_fkey(name: str) -> str:
    """base_name() drops a bracketed qualifier - 'tNLG (tumor-specific)' -> 'tNLG' - which is right,
    but it also dropped a bracketed DOSE, and that merged two arms of a dose-response experiment into
    one row: 'Free PTX (0.85 mg/Kg)' and 'Free PTX (8.54 mg/Kg)' became one row with
    dose_a = "0.85; 8.54" and a single tumour reduction, so the second arm's outcome was lost.
    These names come from the legend of a figure series; each is its own arm. The dose bracket is
    kept here, so the arms stay separate rows, and sample_relations gives each one
    parent_formulation + differs_by = 'dose'. merge_sources.base_name() is unchanged."""
    return norm_name(base_name_keeping_dose(name))


# Set by build_dataset() for the paper it is working on, from source.formulation_spellings.
# It is a module-level value because fkey() is called from eight places inside this file; it is
# overwritten at the top of every build_dataset() call, so one paper's map can never be used for
# another. merge_sources.py calls build_dataset() for one paper at a time.
_RESOLVER = None


def fkey(name: str) -> str:
    """norm_name(base_name(name)), with the paper's own spelling map folded in.

    norm_name keeps '+' but drops '-', so 'HIFU+PLip' and 'HIFU-PLip' used to be two rows. The
    extraction now writes the paper's alias map into source.formulation_spellings, built by regex
    over the paper's own text, so it is there even when the per-paper registry call fails."""
    if _RESOLVER is not None:
        return _RESOLVER(name)
    return _plain_fkey(name)'''),

("3. build_dataset() takes the source block",
 '''def build_dataset(snapshot: dict, texts: List[str], paper_id: Optional[str], v0: Optional[dict] = None,
                  other_fields: Optional[dict] = None) -> dict:
    snap = snapshot''',
 '''def build_dataset(snapshot: dict, texts: List[str], paper_id: Optional[str], v0: Optional[dict] = None,
                  other_fields: Optional[dict] = None, source: Optional[dict] = None) -> dict:
    global _RESOLVER
    _RESOLVER = AliasResolver(source, _plain_fkey)
    snap = snapshot'''),

("4. the main formulation must have a measured value",
 '''    main = max(tests, key=lambda f: (f["mentions"], nvals.get(f["key"], 0)), default=None)''',
 '''    main = max(tests, key=lambda f: main_sort_key(f, nvals), default=None)'''),

("5. attach the new fields",
 '''    unassigned = attach_values(snap, forms, main_key, drugs, texts, paper_id)''',
 '''    unassigned = attach_values(snap, forms, main_key, drugs, texts, paper_id)
    unplaced_new = attach_new_fields(snap, forms, main_key, paper_id, fkey)
    derived_relations = derive_relations(forms, paper_id, fkey)
    name_doses_added = attach_name_doses(forms, drugs, paper_id, canon_drug, drug_label)'''),

("6a. the new columns go into the row",
 '''    row = {
        "paper": paper, "formulation": f["name"],''',
 '''    row = {
        **new_field_columns(f),
        "paper": paper, "formulation": f["name"],'''),

("6b. the new flags go into the flags column",
 '''    flags = [f"{r['field']} {r.get('text')}: {fl}" for recs in vals.values() for r in recs for fl in r.get("flags") or []]''',
 '''    flags = [f"{r['field']} {r.get('text')}: {fl}" for recs in vals.values() for r in recs for fl in r.get("flags") or []]
    flags += [x for x in (f.get("new_flags") or []) if x not in flags]'''),

("6c. clean the row before it is validated",
 '''    return validate_row(row)''',
 '''    return validate_row(clean_row(row))'''),

("7. mark row_status over all rows of the paper",
 '''    rows = [_row(paper_id, f, main_key, pf, v0, drugs) for f in ordered]''',
 '''    rows = mark_row_status([_row(paper_id, f, main_key, pf, v0, drugs) for f in ordered])'''),

("7b. report what the new fields could not place",
 '''        "dropped_names": dropped,
        "unassigned": unassigned,''',
 '''        "dropped_names": dropped,
        "unassigned": unassigned,
        "unplaced_new_fields": unplaced_new,
        "derived_relations": derived_relations,
        "doses_from_names": name_doses_added,
        "folded_spellings": _RESOLVER.merged_pairs() if _RESOLVER else [],
        "ambiguous_spellings": _RESOLVER.ambiguous if _RESOLVER else [],'''),

("7c. the new fields in the formulations block",
 '''            "combination": PF.combination_of(f, drugs, cats), "load": f["load"],
            "values": f["values"],''',
 '''            "combination": PF.combination_of(f, drugs, cats), "load": f["load"],
            "new_fields": {k: v["cols"] for k, v in (f.get("new") or {}).items()},
            "values": f["values"],'''),
],

"dataset_schema.py": [
("0a. the 19 columns that tell samples apart (the 12 December change)",
 """    dl_id: Optional[str] = None
    bioconjugation: Optional[str] = None""",
 """    dl_id: Optional[str] = None
    # --- composition that tells samples apart (December 2026) ---
    # surfactant / stabiliser: Pluronic F-68, Brij-58, Tween 80, TPGS.
    # Two surfactants with different amounts cannot share one number, so
    # surfactant_pct / surfactant_unit are filled only when the paper names one;
    # the `surfactant` text column always carries each name with its own amount.
    surfactant: Optional[str] = None
    surfactant_pct: Optional[float] = None
    surfactant_unit: Optional[str] = None        # % w/v, % v/v, wt%, mg/mL
    surfactant_id: Optional[str] = None
    # ionizable / cationic lipid: VEBIL, Dlin-MC3-DMA, SM-102, DOTAP
    ionizable_lipid: Optional[str] = None
    ionizable_lipid_role: Optional[str] = None   # formulation | comparator
    ionizable_lipid_id: Optional[str] = None
    # how much PEG-lipid is in the formulation
    peg_lipid_pct: Optional[float] = None
    peg_lipid_unit: Optional[str] = None         # mol% | wt%
    peg_lipid_name: Optional[str] = None         # DSPE-PEG2000, DMG-PEG2000
    peg_lipid_id: Optional[str] = None
    # targeting-ligand density: the peptides/um2 series of a titration study
    ligand_density: Optional[float] = None
    ligand_density_unit: Optional[str] = None    # peptides/um2 | peptides/nm2 | peptides/particle
    ligand_name: Optional[str] = None
    ligand_density_id: Optional[str] = None
    # what makes this sample different from another one of the same paper
    parent_formulation: Optional[str] = None     # the sample it is compared with
    differs_by: Optional[str] = None             # lipid_composition | coating | targeting_ligand | cargo | dose | irradiation ...
    difference_detail: Optional[str] = None      # in the paper's own words
    difference_id: Optional[str] = None
    bioconjugation: Optional[str] = None"""),

("0b. the new columns in the clean sheet",
 """    "ee_pct", "dl_pct", "bioconjugation",
    "dose_a_mg_kg",""",
 """    "ee_pct", "dl_pct", "bioconjugation",
    "surfactant", "surfactant_pct", "surfactant_unit",
    "ionizable_lipid", "ionizable_lipid_role",
    "peg_lipid_pct", "peg_lipid_unit", "peg_lipid_name",
    "ligand_density", "ligand_density_unit", "ligand_name",
    "parent_formulation", "differs_by", "difference_detail",
    "dose_a_mg_kg","""),

("8a. the row_status column",
 '''    # quality
    flags: Optional[str] = None
    n_flags: int = 0''',
 '''    # quality
    # None                 the paper measured something about this formulation
    # 'phantom'            no value anywhere and mentioned in <=1 paragraph: not a sample
    # 'no_value_mentioned_often' no value, but in 2+ paragraphs: either a lost value or a
    #                      molecule / ligand that is not a formulation - mixed, read by hand
    # 'treatment_not_a_formulation'  the name IS the treatment ('Laser', 'X-ray')
    # 'dose_label_not_a_formulation' the name IS a dose ('300mg/kg')
    # 'paper_has_no_values' no value was extracted for ANY sample of this paper
    row_status: Optional[str] = None
    flags: Optional[str] = None
    n_flags: int = 0'''),

("8b. row_status in the clean sheet",
 '''    "imaging_a", "imaging_b", "imaging_c", "n_flags",
]''',
 '''    "imaging_a", "imaging_b", "imaging_c", "row_status", "n_flags",
]'''),
],

"merge_sources.py": [
("9. pass the source block into build_dataset",
 '''        dataset = _build(snapshot, texts, paper_id, calcs.get("V0"), other)''',
 '''        dataset = _build(snapshot, texts, paper_id, calcs.get("V0"), other,
                         paragraph_data.get("source"))'''),
],
}

NEW_MODULES = ["new_fields.py", "registry_aliases.py", "row_cleanup.py", "sample_relations.py",
               "name_doses.py"]


def _marker(old: str, new: str) -> str:
    """The first line `new` adds that `old` does not have.

    Comparing the WHOLE replacement block to decide "already applied" is unreliable: for an edit whose
    old text is a prefix of its new text (the import block, the attach_values call, the report keys)
    the comparison can fail even when the edit is in place, and then a re-run either reports a
    missing anchor or applies the edit a second time. One line that exists only after the edit is a
    far better signal, and it does not care about CRLF or about anything else in the file."""
    old_lines = set(old.split("\n"))
    for line in new.split("\n"):
        if line.strip() and line not in old_lines:
            return line
    return ""


# Signatures of an EARLIER version of this patch. Several edits add lines after their anchor, so
# their anchor still matches once they are applied; re-applying them on top of an older version
# would duplicate the imports and the attach_new_fields() call instead of upgrading them. When one
# of these is found the script refuses and says how to start clean.
OLD_VERSION_SIGNS = [
    ("formulation_dataset.py", "from new_fields import attach_new_fields",
     "from name_doses import", "the December 15 patch was applied from an earlier version of this "
     "script, before name_doses.py and sample_relations.py existed"),
]


def _half_applied(here: Path) -> List[str]:
    out = []
    for fname, present, absent, why in OLD_VERSION_SIGNS:
        path = here / fname
        if not path.exists():
            continue
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n")
        if present in text and absent not in text:
            out.append(f"{fname}: {why}")
    return out


def main() -> int:
    here = Path(".").resolve()
    half = _half_applied(here)
    if half:
        print("!! This folder is PART-PATCHED, so nothing was written.\n")
        for h in half:
            print("   -", h)
        print("\nSeveral edits add lines after their anchor, so their anchor still matches once they")
        print("are applied. Re-applying on top would duplicate them rather than upgrade them.")
        print("\nStart from the backups the earlier run made, then apply once:\n")
        for f in EDITS:
            print(f"   cp {f}.bak {f}")
        print("   python apply_merge_changes.py --write")
        print("   python verify_merge_changes.py")
        print("\nIf a .bak is missing, check out that file from git instead.")
        return 1
    missing = [m for m in NEW_MODULES if not (here / m).exists()]
    if missing:
        print(f"!! put these next to this script first: {', '.join(missing)}")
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
        print("Check it with:  python verify_merge_changes.py")
        return 0

    print(f"\n{'WRITING' if WRITE else 'DRY RUN - nothing written'}: {len(todo)} file(s)")
    for path, flat, newline, _changed in todo:
        out = flat.replace("\n", newline) if newline == "\r\n" else flat
        if WRITE:
            # Never overwrite an existing .bak: the first run's backup is the only copy of the
            # original, and a second run would otherwise replace it with the already-patched file.
            bak = path.with_suffix(path.suffix + ".bak")
            if bak.exists():
                note = f"(backup kept from an earlier run: {bak.name})"
            else:
                shutil.copy2(path, bak)
                note = f"(backup: {bak.name})"
            path.write_text(out, encoding="utf-8", newline="")
            print(f"   + {path.name}  {note}")
        else:
            print(f"   + {path.name}  would change")
    if not WRITE:
        print("\nrun again with --write to apply")
    else:
        print("\nDone. Check it:  python verify_merge_changes.py")
        print("Then re-run the merge:  python merge_folder.py ...")
    return 0


if __name__ == "__main__":
    sys.exit(main())
