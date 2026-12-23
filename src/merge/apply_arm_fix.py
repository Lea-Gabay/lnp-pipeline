#!/usr/bin/env python3
"""
apply_arm_fix.py - recover the experimental arms that merge_sources deletes as duplicates.

    python3 apply_arm_fix.py /path/to/merge_v5          # apply
    python3 apply_arm_fix.py /path/to/merge_v5 --check  # report only, change nothing

Run check_lost_arms.py FIRST on your merged folder: it tells you how many arms this recovers and
which bracket names it deliberately leaves alone.

WHAT IT CHANGES (5 edits, each with its own marker, so a second run is a clean no-op)

 1. merge_sources.py   import arm_names
 2. merge_sources.py   NameResolver.resolve() keeps a ROUTE bracket when it falls back to the base
                       name. Today 'AD-LP (it.)' resolves to 'AD-LP', collides with 'AD-LP (iv.)'
                       in coverage_key(), and fill_field() drops it with its tumour curve.
 3. formulation_dataset.py  import arm_names
 4. formulation_dataset.py  fkey() appends the route, so the two arms stay two formulations
                       instead of being folded back together at the dataset stage.
 5. formulation_dataset.py  the "fragment of a longer formulation name" test compares ROUTE-FREE
                       keys, so edit 4 cannot make 'AD-LP' look like a fragment of 'AD-LP (iv.)'.
                       Without this edit, edit 4 would drop the route-free name. They go together.

NOT changed: base_name() itself. Zeta, PDI, size and the paragraph-mention count must stay
route-blind - a particle has one zeta whichever vein it went into.

Copy arm_names.py next to merge_sources.py before running this.
"""
import re
import shutil
import sys
from pathlib import Path

EDITS = [
    ("merge_sources.py", "import arm_names as AN",
     "import normalize_values as NV\n",
     "import normalize_values as NV\nimport arm_names as AN\n"),

    ("merge_sources.py", "AN.keep_route(",
     """        b = norm_name(base_name(name))
        if b and b in self.known_base:
            return self.known_base[b]
        return str(name).strip()""",
     """        b = norm_name(base_name(name))
        if b and b in self.known_base:
            # 'AD-LP (it.)' must NOT become plain 'AD-LP': it would then collide with
            # 'AD-LP (iv.)' in coverage_key() and fill_field() would drop one whole arm.
            return AN.keep_route(self.known_base[b], name)
        return str(name).strip()"""),

    ("formulation_dataset.py", "import arm_names as AN",
     "import paper_fields as PF\n",
     "import arm_names as AN\nimport paper_fields as PF\n"),

    ("formulation_dataset.py", "AN.route_key(name)",
     ["""    if _RESOLVER is not None:
        return _RESOLVER(name)
    return _plain_fkey(name)""",
      """def fkey(name: str) -> str:
    return norm_name(base_name(name))"""],
     """    # The route is part of the identity: 'AD-LP (iv.)' and 'AD-LP (it.)' are two arms with
    # two tumour curves. Neither path below can see it - the alias resolver and _plain_fkey both
    # strip brackets - so the tag is appended once, here, where the two paths converge. Every
    # other bracket (Pt(IV), (pH 5.0), (n=5)) still disappears: route_key() returns '' for them.
    base = _RESOLVER(name) if _RESOLVER is not None else _plain_fkey(name)
    return base + AN.route_key(name)"""),

    ("formulation_dataset.py", "AN.route_free_key(",
     """    longer = [v for v in value_keys if v != k and len(k) >= 3 and k in v]""",
     """    # route-free comparison: 'adlp' is a prefix of 'adlpiv' but they are the same particle,
    # so the route variant must not make the plain name look like a fragment.
    longer = [v for v in value_keys if AN.route_free_key(v) != AN.route_free_key(k)
              and len(k) >= 3 and k in v]"""),

    ("dataset_schema.py", "administration_route: Optional[str]",
     "    is_main: bool = False\n",
     "    administration_route: Optional[str] = None   # intravenous / intratumoral / ... when the\n"
     "                                                 # sample name carries it, else None\n"
     "    is_main: bool = False\n"),

    ("dataset_schema.py", '"administration_route",',
     '    "paper", "formulation", "role", "is_main",',
     '    "paper", "formulation", "role", "administration_route", "is_main",'),

    ("formulation_dataset.py", '"administration_route": AN.route_in_name',
     '''        "role": f["role"], "role_why": f["role_why"], "is_main": f["key"] == main_key,''',
     '''        "role": f["role"], "role_why": f["role_why"], "is_main": f["key"] == main_key,
        "administration_route": AN.route_in_name(f["name"]),'''),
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
    if not (root / "merge_sources.py").exists():
        print(f"!! {root}/merge_sources.py not found - give the folder that holds merge_v5's python files")
        return 1
    if not (root / "arm_names.py").exists():
        print(f"!! copy arm_names.py into {root} first (the edits import it)")
        return 1

    texts = {}
    todo, done, missing = [], [], []
    for fn, marker, old, new in EDITS:
        p = root / fn
        if not p.exists():
            missing.append((fn, marker, f"{fn} not found"))
            continue
        if fn not in texts:
            texts[fn] = p.read_text(encoding="utf-8")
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
            missing.append((fn, marker,
                            f"anchor found {counts}x, expected exactly one to match once"))

    print(f"  already applied : {len(done)}")
    print(f"  to apply        : {len(todo)}")
    print(f"  cannot apply    : {len(missing)}")
    for fn, marker, why in missing:
        print(f"     !! {fn:<26}{marker[:34]:<36}{why}")
    for fn, marker, _o, _n in todo:
        print(f"     -> {fn:<26}{marker[:40]}")

    if missing:
        print("\n!! nothing written: fix the anchors above first "
              "(did you apply the December 15 / 16 patches?)")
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
        bak = p.with_suffix(p.suffix + ".bak_arm")
        if not bak.exists():                      # never overwrite an existing backup
            shutil.copy2(p, bak)
            print(f"  backup {bak.name}")
        p.write_text(texts[fn], encoding="utf-8")
        print(f"  wrote  {fn}")
    print(f"\n{len(todo)} edit(s) applied. Re-run merge_folder.py to rebuild the dataset.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
