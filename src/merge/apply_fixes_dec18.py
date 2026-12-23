#!/usr/bin/env python3
"""
apply_fixes_dec18.py - the four things the hand extraction exposed.

ORDER, from inside merge_v5:
    python apply_fixes_dec17b.py        (10 edits)   <- REQUIRED FIRST
    python apply_arm_fix.py             ( 8 edits)   <- any time; independent of this one
    python apply_fixes_dec18.py         ( 5 edits)   <- this one

dec17b is required first: this patch anchors on the `rows = mark_row_status(rows)` line that
dec17b produces. The arm fix touches fkey, resolve and the schema and never touches the row
pipeline, so it composes either way - but edit 1 below only has anything to do once the arm fix
is in, because without it no row ever carries a route.

Copy route_parent.py and merge_quality.py into merge_v5 first.

 1  a route arm inherits its parent's characterisation, and the bare parent row goes away
    Without this the route fix makes things worse: 'AD-LP' keeps the size/PDI/zeta while
    'AD-LP (iv.)' and 'AD-LP (it.)' keep the outcomes, and you get three rows where the hand
    extraction has two. Tested against 10.1016_j.ijpharm.2023.122822: 4/4 arms match by hand.

 2  rows invented from a nameless dose are dropped            221 rows, 138 papers
 3  a lipid composition that cannot be one is flagged          48 papers
 4  the tumour model comes from the line that was implanted    16 papers

Backups are written once as *.bak_18 and never overwritten. If any anchor is missing or
ambiguous, NOTHING is written.
"""
import shutil
import sys
from pathlib import Path

EDITS = [
    ("formulation_dataset.py", "import merge_quality as MQ",
     "import descriptor_fold as DF\n",
     "import descriptor_fold as DF\nimport merge_quality as MQ\nimport route_parent as RP\n"),

    ("formulation_dataset.py", "RP.fill_route_arms(",
     "    rows = mark_row_status(rows)\n",
     '''    # A route arm is the same particle as its bare parent, so it inherits the parent's
    # characterisation and the parent row goes away. Then the rows invented from a nameless
    # dose go, and the status pass runs on what is left - so 'paper_has_no_values' is decided
    # against the real rows. The two flag passes run last; they only add text.
    rows, route_parents = RP.fill_route_arms(rows)
    rows, invented_rows = MQ.drop_invented_rows(rows)
    rows = mark_row_status(rows)
    quality_flags = MQ.flag_impossible_lipids(rows) + MQ.flag_model_contradiction(rows)
''' ),

    ("formulation_dataset.py", '"invented_rows": invented_rows',
     '        "dropped_names": dropped,',
     '        "dropped_names": dropped,\n'
     '        "route_parents": route_parents,\n'
     '        "invented_rows": invented_rows,\n'
     '        "quality_flags": quality_flags,'),

    ("paper_fields.py", "import merge_quality as MQ",
     "from dose_lipid_rules import repair_lipid_brackets\n",
     "from dose_lipid_rules import repair_lipid_brackets\nimport merge_quality as MQ\n"),

    ("paper_fields.py", "MQ.tumour_model_from_text(",
     '    out["tumor_model"] = most_specific("tumor_model", _counts(other, "tumor_model"))',
     '''    out["tumor_model"] = most_specific("tumor_model", _counts(other, "tumor_model"))
    # 'MDA-MB-231 cells and orthotopic 4 T1 tumor bearing mice' gave Xenograft, because the human
    # line is named first. The model is decided by the line that was IMPLANTED - the one nearest
    # an implantation word in an in-vivo paragraph - so here it is 4T1, a mouse line: Allograft.
    _tm, _tm_why = MQ.tumour_model_from_text(out["tumor_model"].get("value"), texts,
                                             _in_vivo_paragraphs(other, texts))
    if _tm_why:
        out["tumor_model"]["dropped"] = list(out["tumor_model"].get("dropped") or []) + [
            {"value": out["tumor_model"].get("value"), "why": _tm_why}]
        out["tumor_model"]["value"] = _tm
        out["tumor_model"]["rule"] = _tm_why'''),
]


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    check = "--check" in sys.argv
    if "-h" in sys.argv or "--help" in sys.argv:
        print(__doc__)
        return 0
    root = Path(args[0] if args else ".")
    for mod in ("route_parent.py", "merge_quality.py", "arm_names.py"):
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
        print(f"     !! {fn:<26}{marker[:34]:<36}{why}")
    for fn, marker, _o, _n in todo:
        print(f"     -> {fn:<26}{marker[:40]}")
    if missing:
        print("\n!! nothing written. Apply apply_fixes_dec17b.py and apply_arm_fix.py first:")
        print("   this patch anchors on lines those two produce.")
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
        bak = p.with_suffix(p.suffix + ".bak_18")
        if not bak.exists():
            shutil.copy2(p, bak)
            print(f"  backup {bak.name}")
        p.write_text(texts[fn], encoding="utf-8")
        print(f"  wrote  {fn}")
    print(f"\n{len(todo)} edit(s) applied. Re-run merge_folder.py to rebuild the dataset.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
