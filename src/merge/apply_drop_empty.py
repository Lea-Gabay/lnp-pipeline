#!/usr/bin/env python3
"""
apply_drop_empty.py - remove rows that carry no measured value at all.

    python apply_drop_empty.py --check
    python apply_drop_empty.py

Needs apply_fixes_dec18.py first (it anchors on the row pipeline that patch builds), and the
merge_quality.py shipped with this script. Backup once as *.bak_empty.

Measured over 654 papers: 6,246 -> 4,288 rows. Every value is retained - 1,615 sizes before and
after, 1,833 tumour reductions before and after - because the 1,958 rows removed held none.
654 papers in, 654 papers out. Fill rates: size 26% -> 38%, tumour reduction 29% -> 43%.

Stricter than row_status on purpose: in the 11-paper run three of the empty rows ('CNC',
'DiD-labeled CNC', 'FITC*DLL4-DAPT@SLNs') carried no status and would have survived a
status-based filter.
"""
import shutil
import sys
from pathlib import Path

EDITS = [
    ("formulation_dataset.py", "MQ.drop_empty_rows(",
     "    rows = mark_row_status(rows)\n",
     '''    rows = mark_row_status(rows)
    # A row with no size, PDI, zeta, EE, dose, reduction, volume, IC50, biodistribution or ligand
    # density records nothing. After mark_row_status so each dropped row's status is reported
    # with it; a paper whose rows are ALL empty keeps them, flagged, rather than disappearing.
    rows, empty_rows = MQ.drop_empty_rows(rows)
'''),
    ("formulation_dataset.py", '"empty_rows": empty_rows',
     '        "invented_rows": invented_rows,',
     '        "invented_rows": invented_rows,\n        "empty_rows": empty_rows,'),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    check = "--check" in sys.argv
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        return 0
    root = Path(args[0] if args else ".")
    if not (root / "merge_quality.py").exists():
        print(f"!! copy merge_quality.py into {root} first")
        return 1
    if "drop_empty_rows" not in (root / "merge_quality.py").read_text(encoding="utf-8"):
        print("!! the merge_quality.py in that folder is the older one, without drop_empty_rows.")
        print("   Replace it with the copy shipped alongside this script.")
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
        print("\n!! nothing written. Apply apply_fixes_dec18.py first.")
        return 1
    if check:
        print("\n--check: nothing written"); return 0
    if not todo:
        print("\nnothing to do - every edit is already in place"); return 0
    for fn, _m, old, new in todo:
        texts[fn] = texts[fn].replace(old, new, 1)
    for fn in {t[0] for t in todo}:
        p = root / fn
        bak = p.with_suffix(p.suffix + ".bak_empty")
        if not bak.exists():
            shutil.copy2(p, bak); print(f"  backup {bak.name}")
        p.write_text(texts[fn], encoding="utf-8"); print(f"  wrote  {fn}")
    print(f"\n{len(todo)} edit(s) applied. Re-run merge_folder.py to rebuild the dataset.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
