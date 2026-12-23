#!/usr/bin/env python3
"""Wire coating / targeting_ligand / ligand_target through the merge and the app.

Run it from anywhere sensible -- inside merge_v5, inside new_app_2, or from the folder above
them. It looks for each file by name nearby and prints the path it settled on.

    python apply_new_columns.py            # dry run
    python apply_new_columns.py --write    # apply, keeps .bak files
"""
import sys, shutil
from pathlib import Path

SCHEMA = "merge_v5/dataset_schema.py"
PAPERF = "merge_v5/paper_fields.py"
FORMDS = "merge_v5/formulation_dataset.py"
APPMRG = "new_app_2/review_merged.py"
APPXTR = "new_app_2/review_extras.py"

EDITS = [
# ---------------------------------------------------------------- schema
("schema: per-formulation + paper columns", SCHEMA, [
 ('''    ligand_name: Optional[str] = None
    ligand_density_id: Optional[str] = None''',
  '''    ligand_name: Optional[str] = None
    ligand_density_id: Optional[str] = None
    # what is on the OUTSIDE of this particle: "PEG", "cancer cell membrane", "protein corona".
    # Per formulation on purpose -- a paper that compares a coated particle with a bare one needs
    # them to differ here, which a paper-level column could never show.
    coating: Optional[str] = None
    # what the targeting ligand binds: DLL4, HER2, CD44. The ligand itself goes in ligand_name.
    ligand_target: Optional[str] = None''')]),
("schema: paper-level columns", SCHEMA, [
 ('''    paper_peg_coat: Optional[str] = None''',
  '''    paper_peg_coat: Optional[str] = None
    paper_coating: Optional[str] = None            # every coating the paper mentions
    paper_targeting_ligand: Optional[str] = None   # every ligand the paper attaches
    paper_ligand_target: Optional[str] = None      # what those ligands bind'''),
 ('''    paper_targeting_type: Optional[str] = None''',
  '''    paper_targeting_type: Optional[str] = None
    paper_coating: Optional[str] = None            # every coating the paper mentions
    paper_targeting_ligand: Optional[str] = None   # every ligand the paper attaches
    paper_ligand_target: Optional[str] = None      # what those ligands bind''')]),
("schema: MAIN_COLUMNS", SCHEMA, [
 ('''    "ligand_density", "ligand_density_unit", "ligand_name",''',
  '''    "ligand_density", "ligand_density_unit", "ligand_name", "ligand_target", "coating",''')]),
("schema: MAIN_COLUMNS paper block", SCHEMA, [
 ('''    "paper_peg_coat", "paper_targeting_type", "paper_route_subtype", "paper_tumor_model", "paper_immune_status",''',
  '''    "paper_peg_coat", "paper_coating", "paper_targeting_type", "paper_targeting_ligand",
    "paper_ligand_target", "paper_route_subtype", "paper_tumor_model", "paper_immune_status",''')]),
# ---------------------------------------------------------------- paper_fields
("paper_fields: collect the new fields", PAPERF, [
 ('''    for f in ("route", "route_subtype", "targeting_type", "lamellarity"):
        out[f] = _most_frequent(f, _counts(other, f))''',
  '''    for f in ("route", "route_subtype", "targeting_type", "lamellarity"):
        out[f] = _most_frequent(f, _counts(other, f))
    # coating, ligand and target are lists, not a single winner: a paper that compares a
    # PEGylated particle with a membrane-coated one uses both, and _most_frequent would throw
    # one away. The per-formulation `coating` column says which sample has which.
    for f in ("coating", "targeting_ligand", "ligand_target"):
        c = _counts(other, f)
        vals = []
        for v in c:
            for part in str(v).split(";"):
                part = part.strip()
                if part and part not in vals:
                    vals.append(part)
        out[f] = ({"value": "; ".join(vals), "rule": "every value named in the paper",
                   "seen": _seen(c)} if vals else
                  {"value": None, "rule": "not reported", "seen": []})''')]),
# ---------------------------------------------------------------- formulation_dataset
("formulation_dataset: emit coating + ligand_target", FORMDS, [
 ('''        "bioconjugation": "; ".join(sorted({str(r.get("nature")) for r in vals.get("bioconjugation_nature", []) if r.get("nature")})) or None,''',
  '''        "bioconjugation": "; ".join(sorted({str(r.get("nature")) for r in vals.get("bioconjugation_nature", []) if r.get("nature")})) or None,
        # set by coating_assign.assign_coating() from the formulation's own name; see that module
        # for why this is per formulation and not a paper field.
        "coating": f.get("coating"),
        "ligand_target": f.get("ligand_target"),''')]),
# ---------------------------------------------------------------- the app
("app: MAIN_COLUMNS_FALLBACK", APPMRG, [
 ('''    "ee_pct", "dl_pct", "bioconjugation",''',
  '''    "ee_pct", "dl_pct", "bioconjugation", "coating", "ligand_name", "ligand_target",''')]),
("app: paper columns in the fallback", APPMRG, [
 ('''    "paper_peg_coat", "paper_targeting_type", "paper_route_subtype", "paper_tumor_model", "paper_immune_status",''',
  '''    "paper_peg_coat", "paper_coating", "paper_targeting_type", "paper_targeting_ligand",
    "paper_ligand_target", "paper_route_subtype", "paper_tumor_model", "paper_immune_status",''')]),
("app: show coating next to the composition", APPMRG, [
 ('''COLUMN_MOVES = [
    (["paper_lipid_composition", "paper_lipid_ratio", "paper_lipid_ratio_type"],''',
  '''COLUMN_MOVES = [
    (["coating", "ligand_name", "ligand_target"],
     "after", ["bioconjugation", "dl_pct", "ee_pct"]),
    (["paper_lipid_composition", "paper_lipid_ratio", "paper_lipid_ratio_type"],'''),
 # ... and a fallback needing only the opening bracket, whatever formatting follows it
 ('''COLUMN_MOVES = [\n''',
  '''COLUMN_MOVES = [
    (["coating", "ligand_name", "ligand_target"],
     "after", ["bioconjugation", "dl_pct", "ee_pct"]),\n''')]),
("app: put coating with the surface chemistry, not in Identification", APPXTR, [
 # topics_for() places an unknown column by the first EXTRA_TOPIC prefix that fits, and
 # "coating" fits none of them, so it would land in Identification next to paper, formulation
 # and role. It belongs with surfactant / ionizable / peg / ligand.
 ('''("surfactant", "ionizable", "peg_", "ligand_"), "Additional Elements"''',
  '''("surfactant", "ionizable", "peg_", "ligand_", "coating"), "Additional Elements"'''),
]),
("formulation_dataset: actually CALL assign_coating", FORMDS, [
 # Without this the coating column exists and stays empty forever: _row() reads f["coating"]
 # and nothing sets it. It goes right after PF.resolve(), the first point where both `ordered`
 # and `pf` exist, and before the _row() comprehension that consumes them. Imported at the call
 # site so a missing coating_assign.py leaves the merge working instead of breaking it.
 ('''    pf = PF.resolve(other_fields or {}, texts, ordered, main, drugs, cats)''',
  '''    pf = PF.resolve(other_fields or {}, texts, ordered, main, drugs, cats)
    # Each formulation's own coating, from its name and its sample_difference record, kept to the
    # coatings this paper actually mentions. Must run before _row(), which reads f["coating"].
    try:
        from coating_assign import assign_coating
        _pc = pf.get("coating") if isinstance(pf, dict) else None
        if isinstance(_pc, dict):
            _pc = _pc.get("value")
        assign_coating({f["key"]: f for f in ordered},
                       [c.strip() for c in str(_pc or "").split(";") if c.strip()])
    except ImportError:
        pass'''),
 ('''pf = PF.resolve(other_fields or {}, texts, ordered, main, drugs, cats)''',
  '''pf = PF.resolve(other_fields or {}, texts, ordered, main, drugs, cats)
    try:
        from coating_assign import assign_coating
        _pc = pf.get("coating") if isinstance(pf, dict) else None
        if isinstance(_pc, dict):
            _pc = _pc.get("value")
        assign_coating({f["key"]: f for f in ordered},
                       [c.strip() for c in str(_pc or "").split(";") if c.strip()])
    except ImportError:
        pass'''),
]),
]


def locate(rel: str, root: Path):
    """Find 'merge_v5/dataset_schema.py' whether you are above merge_v5, inside it, or beside it.

    review_merged.py exists in more than one folder of this repo, so a match whose parent
    directory has the right name always wins over a bare name match.
    """
    want_dir, name = Path(rel).parts[0], Path(rel).name
    bases = [root, root.parent, root.parent.parent]
    exact, loose = [], []
    for b in bases:
        for c in [b / rel, b / name] + sorted(b.glob(f"*/{name}")):
            if not c.exists() or c in exact or c in loose:
                continue
            (exact if c.parent.name == want_dir else loose).append(c)
    return (exact + loose)[0] if (exact or loose) else None


def main() -> int:
    write = "--write" in sys.argv
    root = Path(next((a for a in sys.argv[1:] if not a.startswith("-")), ".")).resolve()
    todo, blocked, cache, where = [], [], {}, {}
    for label, fname, cands in EDITS:
        path = where.get(fname) or locate(fname, root)
        if path is None:
            blocked.append((label, f"{Path(fname).name} not found near {root}")); continue
        where[fname] = path
        text = cache.get(fname) or path.read_text()
        def done(o, n):
            mark = next((l.strip() for l in n.splitlines()
                         if len(l.strip()) > 25 and l.strip() not in o), None)
            return bool(mark) and mark in text
        if any(done(o, n) for o, n in cands):
            blocked.append((label, "already applied")); continue
        hit = next(((o, n) for o, n in cands if text.count(o) == 1), None)
        if hit is None:
            blocked.append((label, f"anchor found {', '.join(str(text.count(o)) for o,_ in cands)}x, need 1"))
            continue
        cache[fname] = text.replace(hit[0], hit[1], 1)
        todo.append((label, fname))
    if where:
        print("  files found:")
        for f, p in where.items():
            print(f"     {Path(f).name:<26}{p}")
        print()
    for l, f in todo:
        print(f"  will patch  {Path(f).name:<26} {l}")
    for l, w in blocked:
        print(f"  CANNOT      {'':<34} {l}  ({w})")
    if not write:
        print(f"\n  {len(todo)} to apply, {len(blocked)} cannot. Re-run with --write.")
        return 0
    for fname, text in cache.items():
        p = where[fname]
        shutil.copy2(p, str(p) + ".bak")
        p.write_text(text)
        print(f"\n  wrote {p}  (backup {p.name}.bak)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
