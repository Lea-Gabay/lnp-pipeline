#!/usr/bin/env python3
"""
apply_dec19.py - fold the dye-labelled twin into the particle it is a copy of.

    python apply_dec19.py --check
    python apply_dec19.py

Requires apply_fixes_dec18.py first: it anchors on the row pipeline that patch builds.
Copy label_fold.py into merge_v5 alongside route_parent.py and merge_quality.py.

Measured over 654 papers: 84 dye twins found, 69 folded, 15 kept with a reason.
6,246 -> 6,177 rows. imaging_agent filled on 158 -> 195 rows. 0 rows with a measurement removed.
"""
import shutil
import sys
from pathlib import Path

EDITS = [
    ("formulation_dataset.py", "import label_fold as LF",
     "import merge_quality as MQ\n",
     "import label_fold as LF\nimport merge_quality as MQ\n"),

    ("formulation_dataset.py", "LF.fold_dye_twins(",
     "    rows, invented_rows = MQ.drop_invented_rows(rows)\n",
     '''    # A fluorescent batch of a particle that already has its own row: the biodistribution and
    # the dye move onto the parent and the twin goes. After fill_route_arms so an arm is already
    # whole, before drop_invented_rows so a folded twin is not judged separately.
    rows, dye_twins = LF.fold_dye_twins(rows)
    rows, invented_rows = MQ.drop_invented_rows(rows)
'''),

    ("formulation_dataset.py", '"dye_twins": dye_twins',
     '        "invented_rows": invented_rows,',
     '        "invented_rows": invented_rows,\n        "dye_twins": dye_twins,'),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    check = "--check" in sys.argv
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        return 0
    root = Path(args[0] if args else ".")
    if not (root / "label_fold.py").exists():
        print(f"!! copy label_fold.py into {root} first")
        return 1

    texts, todo, done, missing = {}, [], [], []
    for fn, marker, old, new in EDITS:
        p = root / fn
        if not p.exists():
            missing.append((fn, marker, "file not found"))
            continue
        texts.setdefault(fn, p.read_text(encoding="utf-8"))
        if marker in texts[fn]:
            done.append((fn, marker))
        elif texts[fn].count(old) == 1:
            todo.append((fn, marker, old, new))
        else:
            missing.append((fn, marker, f"anchor found {texts[fn].count(old)}x, expected once"))

    print(f"  already applied : {len(done)}")
    print(f"  to apply        : {len(todo)}")
    print(f"  cannot apply    : {len(missing)}")
    for fn, marker, why in missing:
        print(f"     !! {fn:<26}{marker[:34]:<36}{why}")
    for fn, marker, _o, _n in todo:
        print(f"     -> {fn:<26}{marker[:40]}")
    if missing:
        print("\n!! nothing written. Apply apply_fixes_dec18.py first.")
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
        bak = p.with_suffix(p.suffix + ".bak_19")
        if not bak.exists():
            shutil.copy2(p, bak)
            print(f"  backup {bak.name}")
        p.write_text(texts[fn], encoding="utf-8")
        print(f"  wrote  {fn}")
    print(f"\n{len(todo)} edit(s) applied. Re-run merge_folder.py to rebuild the dataset.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
