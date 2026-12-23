#!/usr/bin/env python3
"""
check_new_fields.py
===================
What the five new fields WOULD produce, read straight from the extraction output - before you merge
anything. Use it on the big run to see whether a rerun is worth it.

    python check_new_fields.py results/            # a folder of <paper>_extracted.json
    python check_new_fields.py results/ --detail   # every value, per paper

It does not need merge_v5: it replays extract_everything_else (the catch-all extractor) and the
formulation list from source.formulation_spellings, then runs the real attach_new_fields().
The numbers are therefore close to, but not identical with, what the merge will produce - the merge
knows the roles and the main formulation properly.
"""

import collections
import json
import re
import sys
import unicodedata
from collections import Counter, OrderedDict
from pathlib import Path

from new_fields import ALL_NEW_COLUMNS, NEW_FIELD_SPECS, attach_new_fields, new_field_columns
from registry_aliases import AliasResolver

FIELDS = [s.field for s in NEW_FIELD_SPECS]
CTRL = re.compile(r"\b(pbs|control|saline|vehicle|untreated|nacl)\b", re.I)
FREE = re.compile(r"^free\b|\bsolution\b|\bsuspension\b", re.I)
BLANK = re.compile(r"blank|empty|unloaded|drug[- ]free", re.I)


def norm_name(s):
    if s is None:
        return ""
    t = unicodedata.normalize("NFKC", str(s)).lower().replace("μ", "µ")
    t = re.sub(r"[^a-z0-9µ@+]", "", t)
    return t[:-1] if len(t) > 3 and t.endswith("s") else t


def base_name(s):
    return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", str(s or "")).strip()


def plain_fkey(n):
    return norm_name(base_name(n))


def one(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    src = d.get("source") or {}
    snap = collections.defaultdict(list)
    screened = Counter()
    for r in d.get("results", []):
        ex = r.get("extraction") or {}
        if not isinstance(ex, dict):
            continue
        for k in FIELDS:
            v = ex.get(k)
            if v in (None, "", [], {}, False):
                continue
            if v is True:
                screened[k] += 1
            for it in (v if isinstance(v, list) else [v]):
                if it not in snap[k]:
                    snap[k].append(it)
    rk = AliasResolver(src, plain_fkey)
    forms = OrderedDict()
    for c in (src.get("formulation_spellings") or {}):
        k = rk(c)
        if k in forms:
            continue
        role = ("control" if CTRL.search(c) else "free_drug" if FREE.search(c)
                else "blank" if BLANK.search(c) else "test")
        forms[k] = {"key": k, "name": c, "role": role, "spellings": Counter({c: 1}),
                    "therapeutic_molecules": [], "load": [], "values": {}}
    main_key = next((k for k, f in forms.items() if f["role"] == "test"), None)
    unplaced = attach_new_fields(snap, forms, main_key, Path(path).stem, rk)
    return forms, unplaced, screened, rk


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    folder = Path(sys.argv[1])
    detail = "--detail" in sys.argv
    files = sorted(folder.rglob("*_extracted.json"))
    if not files:
        print(f"no *_extracted.json under {folder}")
        return 1

    rows = Counter()
    papers = Counter()
    screened_only = Counter()
    unplaced_n = 0
    folds = 0
    for fp in files:
        forms, unplaced, screened, rk = one(fp)
        unplaced_n += len(unplaced)
        folds += len(rk.merged_pairs())
        got = []
        for k, f in forms.items():
            cols = new_field_columns(f)
            filled = {c: v for c, v in cols.items() if v is not None and not c.endswith("_id")}
            if filled:
                got.append((f["name"], filled))
        for fld in FIELDS:
            n = sum(1 for f in forms.values() if (f.get("new") or {}).get(fld))
            rows[fld] += n
            if n:
                papers[fld] += 1
            elif screened.get(fld):
                screened_only[fld] += 1
        if detail and got:
            print(f"\n### {fp.name}")
            for nm, c in got:
                print(f"    {nm[:30]:32s} {c}")

    print(f"\n{'='*74}\n{len(files)} papers\n")
    print(f"{'field':<20} {'rows filled':>12} {'papers':>8} {'screened True only':>20}")
    for fld in FIELDS:
        print(f"{fld:<20} {rows[fld]:>12} {papers[fld]:>8} {screened_only[fld]:>20}")
    print(f"\nspellings folded into one row: {folds}")
    print(f"entries that could not be placed: {unplaced_n}")
    print("\n'screened True only' is a paper where the extraction said the paper HAS the property but")
    print("returned no detail. Those papers need a hand check or a rerun.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
