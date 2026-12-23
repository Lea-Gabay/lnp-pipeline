#!/usr/bin/env python3
"""
apply_parents.py - parents from the names, and no lipid the paper never mentions.

    python apply_parents.py --check
    python apply_parents.py

Copy parents_and_lipids.py into merge_v5 first. Edit 2 needs apply_fixes_dec18.py.
Backup once as *.bak_par.

 1  paper_fields.py          a component whose name is absent from the text is removed
 2  formulation_dataset.py   parent_formulation / differs_by / difference_detail, from the names
"""
import shutil
import sys
from pathlib import Path

EDITS = [
    ("paper_fields.py", "import parents_and_lipids as PL",
     "from dose_lipid_rules import repair_lipid_brackets\n",
     "from dose_lipid_rules import repair_lipid_brackets\nimport parents_and_lipids as PL\n"),

    ("paper_fields.py", "PL.drop_phantom_lipids(",
     '        comps = [c for c in v.get("components") or [] if not is_null(c.get("lipid"))]',
     '''        comps = [c for c in v.get("components") or [] if not is_null(c.get("lipid"))]
        # 'Cholesterol' in a paper whose only lipid is glycerophosphoCHOLine, and whose materials
        # list has Ac-DEVD-CHO: the match came from inside a longer word. If the text never names
        # the component as a word, it is not in the paper.
        comps, _phantom_lipids = PL.drop_phantom_lipids(comps, texts)''' ),

    ("formulation_dataset.py", "import parents_and_lipids as PL",
     "import paper_fields as PF\n",
     "import paper_fields as PF\nimport parents_and_lipids as PL\n"),

    ("formulation_dataset.py", "PL.derive_parents(",
     "    rows = mark_row_status(rows)\n",
     '''    # 'adlp' is inside 'hadlp' and inside 'adlpalg': the paper puts the difference in the
    # name, so the parent and the difference can be read from it. Only fills these three columns
    # where they are still empty, so anything the extraction found itself wins.
    parent_links = PL.derive_parents(rows, list(drugs or ()))
    rows = mark_row_status(rows)
'''),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    check = "--check" in sys.argv
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__); return 0
    root = Path(args[0] if args else ".")
    if not (root / "parents_and_lipids.py").exists():
        print(f"!! copy parents_and_lipids.py into {root} first"); return 1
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
        print(f"     !! {fn:<28}{marker[:32]:<34}{why}")
    for fn, marker, _o, _n in todo:
        print(f"     -> {fn:<28}{marker[:40]}")
    if missing:
        print("\n!! nothing written. Apply apply_fixes_dec17b.py and apply_fixes_dec18.py first.")
        return 1
    if check:
        print("\n--check: nothing written"); return 0
    if not todo:
        print("\nnothing to do - every edit is already in place"); return 0
    for fn, _m, old, new in todo:
        texts[fn] = texts[fn].replace(old, new, 1)
    for fn in {t[0] for t in todo}:
        p = root / fn
        bak = p.with_suffix(p.suffix + ".bak_par")
        if not bak.exists():
            shutil.copy2(p, bak); print(f"  backup {bak.name}")
        p.write_text(texts[fn], encoding="utf-8"); print(f"  wrote  {fn}")
    print(f"\n{len(todo)} edit(s) applied. Re-run merge_folder.py to rebuild the dataset.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
