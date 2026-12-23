#!/usr/bin/env python3
"""
apply_dec19b.py - one control per paper, and names that are descriptions rather than samples.

    python apply_dec19b.py --check
    python apply_dec19b.py

Needs apply_fixes_dec18.py and the merge_quality.py shipped with this script.
Backup once as *.bak_19b.

 1  merge_filler_duplicates   'conventional undecorated liposome' == 'undecorated liposome'
 2  absorb_generic_names      'liposomes', 'dual antibodies' -> the main formulation
 3  merge_controls            'control' + 'Disease Control' -> one row   56 rows, 50 papers
"""
import shutil
import sys
from pathlib import Path

EDITS = [
    ("formulation_dataset.py", "MQ.merge_controls(",
     "    rows, invented_rows = MQ.drop_invented_rows(rows)\n",
     '''    # 'conventional undecorated liposome' is 'undecorated liposome'; 'liposomes' and 'dual
    # antibodies' name no particular sample, so their values go to the main formulation the way
    # any unnamed value does; and a paper has one control group however many names it uses.
    rows, filler_dupes = MQ.merge_filler_duplicates(rows)
    rows, generic_names = MQ.absorb_generic_names(rows)
    rows, merged_controls = MQ.merge_controls(rows)
    rows, invented_rows = MQ.drop_invented_rows(rows)
'''),
    ("formulation_dataset.py", '"merged_controls": merged_controls',
     '        "invented_rows": invented_rows,',
     '        "invented_rows": invented_rows,\n'
     '        "filler_dupes": filler_dupes,\n'
     '        "generic_names": generic_names,\n'
     '        "merged_controls": merged_controls,'),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    check = "--check" in sys.argv
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__); return 0
    root = Path(args[0] if args else ".")
    mq = root / "merge_quality.py"
    if not mq.exists():
        print(f"!! copy merge_quality.py into {root} first"); return 1
    if "merge_controls" not in mq.read_text(encoding="utf-8"):
        print("!! that merge_quality.py is an older one. Replace it with the copy shipped here.")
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
        print("\n!! nothing written. Apply apply_fixes_dec18.py first."); return 1
    if check:
        print("\n--check: nothing written"); return 0
    if not todo:
        print("\nnothing to do - every edit is already in place"); return 0
    for fn, _m, old, new in todo:
        texts[fn] = texts[fn].replace(old, new, 1)
    for fn in {t[0] for t in todo}:
        p = root / fn
        bak = p.with_suffix(p.suffix + ".bak_19b")
        if not bak.exists():
            shutil.copy2(p, bak); print(f"  backup {bak.name}")
        p.write_text(texts[fn], encoding="utf-8"); print(f"  wrote  {fn}")
    print(f"\n{len(todo)} edit(s) applied. Re-run merge_folder.py to rebuild the dataset.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
