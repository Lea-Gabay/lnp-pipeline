#!/usr/bin/env python3
"""Where did the coating go? Walks the chain and names the first broken link.

Point it at your OUTPUT, not at the code: it wants the *_extracted.json, *_formulations.json and
dataset*.xlsx your runs produce. Run it with no argument from anywhere in the project and it
searches outward until it finds them, then prints the folder it used.

    python check_coating.py                 # search from here, then outward
    python check_coating.py ../results      # or name the folder yourself
"""
import json, sys, glob, os
from pathlib import Path


def say(ok, label, detail=""):
    print(f"  {'OK  ' if ok else 'MISS'}  {label:<46}{detail}")
    return ok


PATTERNS = ("**/*_extracted.json", "**/*_formulations.json", "**/dataset*.xlsx")


def pick_root(start: Path, named: bool) -> Path:
    """The nearest folder that actually holds output. merge_v5/ and the app folder hold code."""
    if named:
        return start
    here = start.resolve()
    # Two levels only. Searching further wanders into sibling projects: from an empty
    # .../LNP_Project/codes/merge_v5 a three-level walk reaches ~/Projects and happily reports on
    # somebody else's run. The counts printed below make a wrong pick visible either way.
    for level in (here, *here.parents[:2]):
        for pat in PATTERNS:
            try:
                if next(level.glob(pat), None) is not None:
                    return level
            except OSError:
                pass
    return here


def main() -> int:
    named = len(sys.argv) > 1
    root = pick_root(Path(sys.argv[1] if named else "."), named)
    print(f"  looking under {root.resolve()}")
    if not named and root.resolve() != Path(".").resolve():
        print(f"  (searched outward from {Path('.').resolve()}: no output files there)")
    found = {p: sorted(root.glob(p)) for p in PATTERNS}
    for pat, hits in found.items():
        if hits:
            print(f"    {len(hits):>4} x {pat.split('/')[-1]:<24} first: {hits[0]}")
    if not any(found.values()):
        print("\n  No output files found at all. This script reads what your runs PRODUCE, not\n"
              "  the code: point it at the folder holding *_formulations.json / dataset*.xlsx,\n"
              "  e.g.  python check_coating.py ../merged\n")
        return 1
    print()
    broken = None

    # ---- 1. extraction -----------------------------------------------------
    ex = sorted(glob.glob(str(root / "**" / "*_extracted.json"), recursive=True))[:40]
    if not ex:
        say(False, "1. extraction output", "no *_extracted.json found")
    else:
        hits = 0
        for p in ex:
            try:
                d = json.load(open(p))
            except Exception:
                continue
            for r in d.get("results", []):
                e = (r or {}).get("extraction") or {}
                if isinstance(e, dict) and e.get("coating"):
                    hits += 1
        if not say(hits > 0, "1. extraction wrote a coating",
                   f"{hits} paragraphs across {len(ex)} files"):
            broken = broken or ("extraction",
                "nano2data has not been re-run with the new nanoparticle_paragraph.py, so no\n"
                "        coating exists anywhere upstream. Nothing in the merge can invent it.")

    # ---- 2. merge: paper level --------------------------------------------
    fo = sorted(glob.glob(str(root / "**" / "*_formulations.json"), recursive=True))[:40]
    if not fo:
        say(False, "2. merge output", "no *_formulations.json found")
    else:
        paper_hits, form_hits, n = 0, 0, 0
        for p in fo:
            try:
                f = json.load(open(p))
            except Exception:
                continue
            n += 1
            pf = f.get("paper_fields") or {}
            v = pf.get("coating")
            if isinstance(v, dict):
                v = v.get("value")
            if v:
                paper_hits += 1
            for x in f.get("formulations") or []:
                if x.get("coating"):
                    form_hits += 1
        if not say(paper_hits > 0, "2. paper_fields resolved a coating",
                   f"{paper_hits} of {n} papers"):
            broken = broken or ("paper_fields",
                "paper_fields.resolve() is not collecting it. Check the union block the patch\n"
                "        added for ('coating', 'targeting_ligand', 'ligand_target').")
        if not say(form_hits > 0, "3. a formulation carries a coating",
                   f"{form_hits} formulations"):
            broken = broken or ("assign_coating",
                "assign_coating() is never called, so f['coating'] is always None and _row()\n"
                "        writes an empty column. This is the edit named\n"
                "        'formulation_dataset: actually CALL assign_coating'.")

    # ---- 3. the sheet ------------------------------------------------------
    xl = sorted(glob.glob(str(root / "**" / "dataset*.xlsx"), recursive=True))[:5]
    if not xl:
        say(False, "4. dataset*.xlsx", "none found")
    else:
        try:
            import openpyxl
        except ImportError:
            print("      (openpyxl not importable, skipping the sheet)")
            xl = []
        for p in xl:
            wb = openpyxl.load_workbook(p, read_only=True)
            ws = wb.active
            hdr = [c.value for c in next(ws.iter_rows(max_row=1))]
            if "coating" not in hdr:
                say(False, f"4. column in {Path(p).name}", "no 'coating' column at all")
                broken = broken or ("schema",
                    "dataset_schema.py has no coating field, or this sheet predates the change.\n"
                    "        Re-run the merge after patching the schema.")
                continue
            i = hdr.index("coating")
            filled = sum(1 for r in ws.iter_rows(min_row=2, values_only=True) if r[i])
            say(filled > 0, f"4. filled in {Path(p).name}", f"{filled} rows")

    print()
    if broken:
        print(f"  FIRST BROKEN LINK: {broken[0]}\n        {broken[1]}")
    else:
        print("  the whole chain looks connected.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
