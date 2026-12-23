#!/usr/bin/env python3
"""
apply_biodist_units.py - let biodistribution in instrument units reach its columns.

    python apply_biodist_units.py --check
    python apply_biodist_units.py

Copy biodist_units.py into merge_v5 first. Edit 4 needs apply_fixes_dec18.py; the first three
stand alone. Backup once as *.bak_bio.

Measured: 210 rows in 68 papers have biodistribution and carry none of it into a column - 1,120
values. On 10.1016_j.jconrel.2025.114019 the columns go from 1 value to 24.
"""
import shutil
import sys
from pathlib import Path

EDITS = [
    ("formulation_dataset.py", "import biodist_units as BU",
     "import paper_fields as PF\n",
     "import biodist_units as BU\nimport paper_fields as PF\n"),

    ("formulation_dataset.py", "BU.choose_biodist_unit(",
     '''def _bio_unit_pref(recs):
    units = {r.get("unit") for r in recs}
    return "%ID/g" if "%ID/g" in units else "%ID" if "%ID" in units else None''',
     '''def _bio_unit_pref(recs):
    # the unit covering the MOST ORGANS, %ID/g then %ID winning ties. One unit per formulation,
    # never mixed - that invariant is unchanged; what changes is that an instrument unit is now
    # allowed to be the one, instead of the columns being left empty.
    return BU.choose_biodist_unit(recs)'''),

    ("formulation_dataset.py", "# instrument units are allowed here",
     '''    ok = [r for r in recs if r.get("value") is not None and not r.get("flags") and r.get("unit") in ("%ID/g", "%ID")
          and r.get("organ")]''',
     '''    # instrument units are allowed here; _bio_unit_pref picks which single one is used
    ok = [r for r in recs if r.get("value") is not None and not r.get("flags")
          and r.get("unit") and r.get("organ")]'''),

    ("formulation_dataset.py", "BU.flag_instrument_biodist_unit(",
     "    quality_flags = MQ.flag_impossible_lipids(rows) + MQ.flag_model_contradiction(rows)",
     "    quality_flags = (MQ.flag_impossible_lipids(rows) + MQ.flag_model_contradiction(rows)\n"
     "                     + BU.flag_instrument_biodist_unit(rows))"),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    check = "--check" in sys.argv
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        return 0
    root = Path(args[0] if args else ".")
    if not (root / "biodist_units.py").exists():
        print(f"!! copy biodist_units.py into {root} first")
        return 1
    texts, todo, done, missing = {}, [], [], []
    for fn, marker, old, new in EDITS:
        p = root / fn
        if not p.exists():
            missing.append((fn, marker, "file not found")); continue
        texts.setdefault(fn, p.read_text(encoding="utf-8"))
        if marker in texts[fn]:
            done.append((fn, marker))
        elif texts[fn].count(old) == 1:
            todo.append((fn, marker, old, new))
        else:
            missing.append((fn, marker, f"anchor found {texts[fn].count(old)}x, expected once"))
    print(f"  already applied : {len(done)}\n  to apply        : {len(todo)}\n"
          f"  cannot apply    : {len(missing)}")
    for fn, marker, why in missing:
        print(f"     !! {fn:<26}{marker[:34]:<36}{why}")
    for fn, marker, _o, _n in todo:
        print(f"     -> {fn:<26}{marker[:40]}")
    if missing:
        print("\n!! nothing written. Edit 4 needs apply_fixes_dec18.py applied first.")
        return 1
    if check:
        print("\n--check: nothing written"); return 0
    if not todo:
        print("\nnothing to do - every edit is already in place"); return 0
    for fn, _m, old, new in todo:
        texts[fn] = texts[fn].replace(old, new, 1)
    for fn in {t[0] for t in todo}:
        p = root / fn
        bak = p.with_suffix(p.suffix + ".bak_bio")
        if not bak.exists():
            shutil.copy2(p, bak); print(f"  backup {bak.name}")
        p.write_text(texts[fn], encoding="utf-8"); print(f"  wrote  {fn}")
    print(f"\n{len(todo)} edit(s) applied. Re-run merge_folder.py to rebuild the dataset.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
