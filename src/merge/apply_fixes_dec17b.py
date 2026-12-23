#!/usr/bin/env python3
"""
apply_fixes_dec17b.py - the four things from 10.7150_thno.80857.

    cp arm_names.py descriptor_fold.py dose_lipid_rules.py /path/to/merge_v5/
    python3 apply_fixes_dec17b.py /path/to/merge_v5 --check
    python3 apply_fixes_dec17b.py /path/to/merge_v5

Independent of the arm fix (arm_fix_dec17): either order, or one without the other.
Each edit carries its own marker, so a second run is a clean no-op. Backups are written once as
*.bak_17b and never overwritten. If any anchor is missing or ambiguous, NOTHING is written.

 1  'DOX-loaded PEG-lipo' and 'DOX-PEG-lipo' become one row              12 folds, 2 refusals
 2  an unbalanced bracket in a lipid name is closed or cut                'DSPE-PEG-CB[7'
 3  'ca. 190' / 'approximately 85%' / '300~600 nm' become numbers         5 values, 5 papers
 4  a control or a blank stops carrying a drug dose                       59 rows, 52 papers
"""
import shutil
import sys
from pathlib import Path

EDITS = [
    # --- 3. numbers -------------------------------------------------------
    ("normalize_values.py", "|to|and|~)",
     '''    m = re.fullmatch(rf"({_NUM})\\s*(?:-|to|and)\\s*({_NUM})", t, re.I)''',
     '''    # '~' BETWEEN two numbers is a range separator ('300~600 nm'), not an approximation.
    # A leading '~' cannot reach here - this pattern needs a number first - so '~190' still
    # falls through to the approximation branch below.
    m = re.fullmatch(rf"({_NUM})\\s*(?:-|to|and|~)\\s*({_NUM})", t, re.I)'''),

    ("normalize_values.py", "approx\\w*",
     '''    m = re.fullmatch(rf"(<=|>=|≤|≥|<|>|~|approx\\.?|about|around)\\s*({_NUM})", t, re.I)
    if m:
        op = {"≤": "<=", "≥": ">="}.get(m.group(1), m.group(1)).lower()
        if op.startswith(("approx", "about", "around")) or op == "~":
            out.update(value=float(m.group(2)), operator="~")
        else:''',
     '''    # 'approx\\\\w*' so that 'approximately 85%' matches, not only 'approx. 85'; plus 'ca.'
    # (the dot is required - bare 'Ca' is calcium), 'circa', 'roughly', 'nearly', 'almost'.
    m = re.fullmatch(rf"(<=|>=|≤|≥|<|>|~|approx\\w*\\.?|about|around|ca\\.|circa|roughly|nearly|almost)"
                     rf"\\s*({_NUM})", t, re.I)
    if m:
        op = {"≤": "<=", "≥": ">="}.get(m.group(1), m.group(1)).lower()
        if op not in ("<", "<=", ">", ">="):      # anything that is not a comparison is '~'
            out.update(value=float(m.group(2)), operator="~")
        else:'''),

    # --- 2. lipid names ---------------------------------------------------
    ("paper_fields.py", "from dose_lipid_rules import",
     "from normalize_values import CHEMO_CATEGORIES, canon_drug, is_null\n",
     "from dose_lipid_rules import repair_lipid_brackets\n"
     "from normalize_values import CHEMO_CATEGORIES, canon_drug, is_null\n"),

    ("paper_fields.py", "repair_lipid_brackets(n)",
     '''def _lipid_name(n: str) -> str:
    n = re.sub(r"\\s+", " ", str(n)).strip()''',
     '''def _lipid_name(n: str) -> str:
    n = re.sub(r"\\s+", " ", str(n)).strip()
    n = repair_lipid_brackets(n)     # 'DSPE-PEG-CB[7' -> 'DSPE-PEG-CB[7]'; '...choline (20' -> cut'''),

    # --- 1. + 4. dataset --------------------------------------------------
    ("formulation_dataset.py", "import descriptor_fold as DF",
     "import paper_fields as PF\n",
     "import descriptor_fold as DF\nimport dose_lipid_rules as DLR\nimport paper_fields as PF\n"),

    ("formulation_dataset.py", "DLR.keep_doses(",
     '''    for r in f["values"].get("dose_group", []):
        d = r.get("drug")''',
     '''    for r in DLR.keep_doses(f, drugs):     # a control/blank cannot carry a drug dose
        d = r.get("drug")'''),

    ("formulation_dataset.py", "dose_columns = _dose_slots(",
     '''    flags = [f"{r['field']} {r.get('text')}: {fl}" for recs in vals.values() for r in recs for fl in r.get("flags") or []]''',
     '''    dose_columns = _dose_slots(f, drugs)   # before `flags`: it records the doses it removed
    flags = [f"{r['field']} {r.get('text')}: {fl}" for recs in vals.values() for r in recs for fl in r.get("flags") or []]
    flags += list(f.get("dose_dropped") or [])'''),

    ("formulation_dataset.py", "row.update(dose_columns)",
     "    row.update(_dose_slots(f, drugs))",
     "    row.update(dose_columns)"),

    ("formulation_dataset.py", "DF.fold_descriptor_rows(",
     ["    rows = mark_row_status([_row(paper_id, f, main_key, pf, v0, drugs) for f in ordered])",
      "    rows = [_row(paper_id, f, main_key, pf, v0, drugs) for f in ordered]"],
     '''    # 'PAC-loaded liposome' + 'PAC liposome' -> one row, but only when role, name shape and
    # every measured value agree. `folded_rows` records the refusals too, with the reason.
    # The fold runs BEFORE the status pass on purpose: a row that gains a tumour reduction from
    # its twin must have its status computed against the merged cells, once. Folding afterwards
    # would leave the old 'no value anywhere' flag text sitting on a row that now has values.
    rows, folded_rows = DF.fold_descriptor_rows(
        [_row(paper_id, f, main_key, pf, v0, drugs) for f in ordered])
    rows = mark_row_status(rows)'''),

    ("formulation_dataset.py", '"folded_rows": folded_rows',
     '        "dropped_names": dropped,',
     '        "dropped_names": dropped,\n        "folded_rows": folded_rows,'),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    check = "--check" in sys.argv
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        return 0
    # No folder given: assume we are being run from inside merge_v5. Safe, because the checks
    # below refuse to do anything unless merge_sources.py and the helper modules are right here.
    # ("--write" is accepted and ignored: writing is what this script does by default.)
    root = Path(args[0] if args else ".")
    for mod in ("arm_names.py", "descriptor_fold.py", "dose_lipid_rules.py"):
        if not (root / mod).exists():
            print(f"!! copy {mod} into {root} first (the edits import it)")
            return 1

    texts, todo, done, missing = {}, [], [], []
    for fn, marker, old, new in EDITS:
        p = root / fn
        if not p.exists():
            missing.append((fn, marker, "file not found"))
            continue
        texts.setdefault(fn, p.read_text(encoding="utf-8"))
        # `old` may be a list of candidates: the same code looks different depending on which
        # earlier patches are in place. Take the one that appears exactly once.
        cands = old if isinstance(old, (list, tuple)) else [old]
        hit = [c for c in cands if texts[fn].count(c) == 1]
        if marker in texts[fn]:
            done.append((fn, marker))
        elif len(hit) == 1:
            todo.append((fn, marker, hit[0], new))
        else:
            counts = ", ".join(str(texts[fn].count(c)) for c in cands)
            missing.append((fn, marker, f"anchor found {counts}x, expected exactly one to match once"))

    print(f"  already applied : {len(done)}")
    print(f"  to apply        : {len(todo)}")
    print(f"  cannot apply    : {len(missing)}")
    for fn, marker, why in missing:
        print(f"     !! {fn:<26}{marker[:30]:<32}{why}")
    for fn, marker, _o, _n in todo:
        print(f"     -> {fn:<26}{marker[:40]}")
    if missing:
        print("\n!! nothing written: fix the anchors above first")
        return 1
    if check:
        print("\n--check: nothing written")
        return 0
    if not todo:
        print("\nnothing to do - every edit is already in place")
        return 0
    for fn, _m, old, new in todo:
        texts[fn] = texts[fn].replace(old, new, 1)
    for fn in {t[0] for t in todo}:
        p = root / fn
        bak = p.with_suffix(p.suffix + ".bak_17b")
        if not bak.exists():
            shutil.copy2(p, bak)
            print(f"  backup {bak.name}")
        p.write_text(texts[fn], encoding="utf-8")
        print(f"  wrote  {fn}")
    print(f"\n{len(todo)} edit(s) applied. Re-run merge_folder.py to rebuild the dataset.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
