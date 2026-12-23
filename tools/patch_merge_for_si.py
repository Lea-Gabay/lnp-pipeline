#!/usr/bin/env python3
"""
patch_merge_for_si.py - add the supplementary-information source to the merge.

It makes a handful of small, exact edits to YOUR merge_sources.py and merge_folder.py so that
si_sources.py is used:

  merge_sources.py
    1. fill_field counts any source (so si_table / si_paragraph / si_image can be counted)
    2. merge_paper(..., si=None, si_alias=None)
    3. the SI pass runs after the images and before the flags / dataset / post-processors
    4. _merge_report gets "priority" with the SI steps and a "si" report
    5. _provenance gets "si"
    6. the CLI gets --si-paragraphs / --si-tables / --si-images / --si-name / --si-alias
  merge_folder.py
    7. it finds <paper>__si* by itself and passes it to merge_paper
    8. --si-alias / --no-si, and the SI line in the console output and in summary.json

Nothing is overwritten without a backup (<file>.bak1, .bak2, ...), every edit is checked
before anything is written (if one anchor does not match, NOTHING is changed and the edit is
printed for you to do by hand), and running it twice changes nothing.

    python patch_merge_for_si.py --dir /path/to/merge_v5            # look first
    python patch_merge_for_si.py --dir /path/to/merge_v5 --apply
    python patch_merge_for_si.py --dir /path/to/merge_v5 --revert   # back to the newest backup

si_sources.py must be in the same folder as merge_sources.py.
"""
from __future__ import annotations

import argparse
import ast
import shutil
import sys
from pathlib import Path

# ----------------------------------------------------------------- the edits
# (name, anchor, replacement). The anchor must appear EXACTLY ONCE.
# MARKERS[name] is a string that exists ONLY in the patched file: it is what makes
# running this script twice a no-op (several anchors survive their own edit).
MERGE_SOURCES = [
    ("1. fill_field counts any source",
     "        organized[field].append(c)\n"
     "        covered[key].append(c)\n"
     "        known_values.append((num, key[0] is None, key, c))\n"
     "        field_has_values = True\n"
     "        rep[source] += 1\n",
     "        organized[field].append(c)\n"
     "        covered[key].append(c)\n"
     "        known_values.append((num, key[0] is None, key, c))\n"
     "        field_has_values = True\n"
     "        rep[source] = rep.get(source, 0) + 1      # si_table / si_paragraph / si_image too\n"),

    ("2. merge_paper takes si=",
     "                paper_id: Optional[str] = None, use_overrides: bool = True,\n"
     "                build_dataset: bool = True) -> dict:\n",
     "                paper_id: Optional[str] = None, use_overrides: bool = True,\n"
     "                build_dataset: bool = True, si=None,\n"
     "                si_alias: Optional[dict] = None) -> dict:\n"),

    ("3. the SI pass",
     "    # paragraph-reported tumour reductions: no calculation, say so\n",
     "    # ---- supplementary information: fills ONLY what the paper left empty ---- si-merge patch v3\n"
     "    #      si_table > si_paragraph > si_image (see si_sources.py for the four rules)\n"
     "    priority = [\"paragraph\", \"table\", \"image\"]\n"
     "    si_report = None\n"
     "    if si:\n"
     "        from si_sources import SI_SOURCES, fill_from_si   # lazy: avoids a circular import\n"
     "        si_report = fill_from_si(organized, resolver, report, fill_level, si,\n"
     "                                 v0=v0, alias=si_alias)\n"
     "        priority += list(SI_SOURCES)\n"
     "\n"
     "    # paragraph-reported tumour reductions: no calculation, say so\n"),

    ("4. _merge_report",
     '        "paper": paper_id, "priority": ["paragraph", "table", "image"], "fill_level": fill_level,\n',
     '        "paper": paper_id, "priority": priority, "fill_level": fill_level, "si": si_report,\n'),

    ("5. _provenance",
     '        "paper_fields": dataset["paper_fields"] if dataset else None,\n'
     "    }\n",
     '        "paper_fields": dataset["paper_fields"] if dataset else None,\n'
     '        "si": si_report,\n'
     "    }\n"),

    ("6a. CLI arguments",
     '    ap.add_argument("--images")\n'
     '    ap.add_argument("--paper-id")\n',
     '    ap.add_argument("--images")\n'
     '    ap.add_argument("--paper-id")\n'
     '    ap.add_argument("--si-root", help="ONE folder with the supplementary-information outputs "\n'
     '                                      "(sub-folders results/ content/ images/ + image_results.json); "\n'
     '                                      "the documents of --paper-id are found inside it")\n'
     '    ap.add_argument("--si-results", help="override: folder with the SI <document>.json")\n'
     '    ap.add_argument("--si-blocks", help="override: folder with the SI <document>_content.json")\n'
     '    ap.add_argument("--si-images", help="the SI image_results JSON")\n'
     '    ap.add_argument("--si-images-dir", help="override: folder with the SI figure images")\n'
     '    ap.add_argument("--si-map", help="si_assignment.csv, if the SI outputs were never renamed")\n'
     '    ap.add_argument("--si-paragraphs", help="one SI document: results/<paper>__si.json")\n'
     '    ap.add_argument("--si-tables", help="one SI document: blocks/<paper>__si_content.json")\n'
     '    ap.add_argument("--si-name", help="name of that one SI document (default <paper-id>__si)")\n'
     '    ap.add_argument("--si-alias", help=\'JSON {"L3": "LNP-3"}: SI name -> formulation of the paper\')\n'
     '    ap.add_argument("--no-si", action="store_true", help="ignore the supplementary information")\n'),

    ("6b. CLI passes the SI on",
     "    args = ap.parse_args()\n"
     "    result = merge_paper(_load_json(args.paragraphs), tables=args.tables, images=_load_json(args.images),\n"
     "                         v0=_load_json(args.v0), fill_level=args.fill_level, skip_post=args.skip_post,\n"
     "                         keep_entries=args.keep_entries, paper_id=args.paper_id,\n"
     "                         use_overrides=not args.no_overrides)\n",
     "    args = ap.parse_args()\n"
     "    si_docs = si_from_args(args)\n"
     "    result = merge_paper(_load_json(args.paragraphs), tables=args.tables, images=_load_json(args.images),\n"
     "                         v0=_load_json(args.v0), fill_level=args.fill_level, skip_post=args.skip_post,\n"
     "                         keep_entries=args.keep_entries, paper_id=args.paper_id,\n"
     "                         use_overrides=not args.no_overrides, si=si_docs,\n"
     "                         si_alias=_maybe_json(args.si_alias))\n"),

    ("6c. CLI prints what the SI added",
     '    for f, r in sorted(rep["fields"].items()):\n'
     "        print(f\"  {f:<30} paragraph={r['paragraph']:<3} +table={r['table']:<3} \"\n"
     "              f\"+image={r['image']:<3} skipped={len(r['skipped'])}\")\n",
     '    for f, r in sorted(rep["fields"].items()):\n'
     "        print(f\"  {f:<30} paragraph={r.get('paragraph', 0):<3} +table={r.get('table', 0):<3} \"\n"
     "              f\"+image={r.get('image', 0):<3} +SI={si_filled(r):<3} skipped={len(r['skipped'])}\")\n"
     '    if rep.get("si"):\n'
     "        from si_sources import si_line\n"
     '        print(si_line(rep["si"]))\n'),

    ("6d. si_filled helper",
     "def _load_json(path):\n",
     "def si_filled(field_report: dict) -> int:\n"
     '    """How many values of this field came from the supplementary information."""\n'
     "    return sum(v for k, v in field_report.items()\n"
     "               if k.startswith(\"si_\") and isinstance(v, int))\n"
     "\n"
     "\n"
     "def _maybe_json(path):\n"
     '    """_load_json, but a path that is not there is simply nothing: one paper having no\n'
     '    supplementary information must never stop the merge of a whole folder."""\n'
     "    return _load_json(path) if path and Path(path).exists() else None\n"
     "\n"
     "\n"
     "def si_from_args(args):\n"
     '    """The SI documents of this paper: from --si-root (a whole folder, several documents\n'
     '    possible), or from --si-paragraphs / --si-tables / --si-images (one document).\n'
     '    Returns None when there is no supplementary information for this paper."""\n'
     "    if getattr(args, \"no_si\", False):\n"
     "        return None\n"
     "    import si_sources\n"
     "    if args.si_root or args.si_results or args.si_blocks or args.si_images_dir:\n"
     "        tree = si_sources.si_tree(root=args.si_root, results=args.si_results, blocks=args.si_blocks,\n"
     "                                  images_json=args.si_images, images_dir=args.si_images_dir)\n"
     "        print(si_sources.tree_line(tree))\n"
     "        if not args.paper_id:\n"
     "            print(\"  ! --si-root needs --paper-id to know which SI documents are this paper's\")\n"
     "            return None\n"
     "        docs = si_sources.si_documents_for(args.paper_id, tree,\n"
     "                                           si_sources.read_assignment(args.si_map) if args.si_map else None)\n"
     "        return docs or None\n"
     "    if not (args.si_paragraphs or args.si_tables or args.si_images):\n"
     "        return None\n"
     "    doc = {\"name\": args.si_name or (f\"{args.paper_id}__si\" if args.paper_id else \"SI\"),\n"
     "           \"paragraphs\": _maybe_json(args.si_paragraphs),\n"
     "           \"tables\": args.si_tables if args.si_tables and Path(args.si_tables).exists() else None,\n"
     "           \"images\": _maybe_json(args.si_images) or {}}\n"
     "    return [doc] if (doc[\"paragraphs\"] or doc[\"tables\"] or doc[\"images\"]) else None\n"
     "\n"
     "\n"
     "def _load_json(path):\n"),
]

MERGE_FOLDER = [
    ("7a. import si_sources",
     "from merge_sources import merge_paper, paper_of_image, write_outputs\n",
     "from merge_sources import merge_paper, paper_of_image, si_filled, write_outputs\n"
     "import si_sources                                  # si-merge patch v3\n"),

    ("7b. --si-alias / --no-si",
     '    ap.add_argument("--out", help="default <root>/merged")\n',
     '    ap.add_argument("--out", help="default <root>/merged")\n'
     '    ap.add_argument("--si-root", help="ONE folder with the supplementary-information outputs: "\n'
     '                                      "sub-folders results/ content/ images/ and image_results.json "\n'
     '                                      "(your own names are recognised: see si_sources.DIR_ALIASES)")\n'
     '    ap.add_argument("--si-results", help="override: folder with the SI <document>.json")\n'
     '    ap.add_argument("--si-blocks", help="override: folder with the SI <document>_content.json")\n'
     '    ap.add_argument("--si-images", help="override: the SI image_results JSON")\n'
     '    ap.add_argument("--si-images-dir", help="override: folder with the SI figure images")\n'
     '    ap.add_argument("--si-map", help="si_assignment.csv from rename_si_outputs.py; only needed "\n'
     '                                     "if the SI outputs were never renamed to <paper>__si")\n'
     '    ap.add_argument("--si-alias", help=\'JSON {"<paper>": {"L3": "LNP-3"}} or {"L3": "LNP-3"}: \'\n'
     "                                       'SI formulation name -> name used in the paper')\n"
     '    ap.add_argument("--no-si", action="store_true",\n'
     '                    help="ignore the supplementary information (merge the papers alone)")\n'),

    ("7c. find the SI folder",
     '    v0 = json.loads(Path(args.v0).read_text(encoding="utf-8")) if args.v0 else None\n',
     '    v0 = json.loads(Path(args.v0).read_text(encoding="utf-8")) if args.v0 else None\n'
     '    si_alias_all = json.loads(Path(args.si_alias).read_text(encoding="utf-8")) if args.si_alias else {}\n'
     '    si_map = si_sources.read_assignment(args.si_map) if args.si_map else None\n'
     '    si_tree = None if args.no_si else si_sources.si_tree(\n'
     '        root=args.si_root, results=args.si_results, blocks=args.si_blocks,\n'
     '        images_json=args.si_images, images_dir=args.si_images_dir,\n'
     '        fallback_results=results_dir, fallback_blocks=blocks_dir, fallback_images=images)\n'
     '    print(si_sources.tree_line(si_tree))\n'),

    ("7d. skip the SI documents as papers, and feed them to their paper",
     '    for res_path in sorted(results_dir.glob("*.json")):\n'
     "        paper = res_path.stem\n"
     '        blocks_path = blocks_dir / f"{paper}_content.json"\n'
     "        n_images = sum(1 for k in images if paper_of_image(k) == paper)\n"
     "        print(f\"\\n=== {paper}  (tables: {'yes' if blocks_path.exists() else 'no'}, images: {n_images})\")\n"
     "        result = merge_paper(json.loads(res_path.read_text(encoding=\"utf-8\")),\n"
     "                             tables=str(blocks_path) if blocks_path.exists() else None,\n"
     "                             images=images, v0=v0, fill_level=args.fill_level,\n"
     "                             skip_post=args.skip_post, paper_id=paper)\n",
     '    for res_path in sorted(results_dir.glob("*.json")):\n'
     "        paper = res_path.stem\n"
     "        if si_sources.si_name_of(paper):\n"
     "            continue                      # <paper>__si is a document OF a paper, not a paper\n"
     '        blocks_path = blocks_dir / f"{paper}_content.json"\n'
     "        n_images = sum(1 for k in images if paper_of_image(k) == paper)\n"
     "        si_docs = si_sources.si_documents_for(paper, si_tree, si_map)\n"
     "        alias = si_alias_all.get(paper, si_alias_all) if si_alias_all else None\n"
     "        print(f\"\\n=== {paper}  (tables: {'yes' if blocks_path.exists() else 'no'}, \"\n"
     "              f\"images: {n_images}, SI: {len(si_docs) or 'no'})\")\n"
     "        result = merge_paper(json.loads(res_path.read_text(encoding=\"utf-8\")),\n"
     "                             tables=str(blocks_path) if blocks_path.exists() else None,\n"
     "                             images=images, v0=v0, fill_level=args.fill_level,\n"
     "                             skip_post=args.skip_post, paper_id=paper,\n"
     "                             si=si_docs or None, si_alias=alias)\n"),

    ("8a. the SI column in the console",
     '        for f, r in sorted(rep["fields"].items()):\n'
     "            print(f\"  {f:<30} paragraph={r['paragraph']:<3} +table={r['table']:<3} \"\n"
     "                  f\"+image={r['image']:<3} skipped={len(r['skipped'])}\")\n",
     '        for f, r in sorted(rep["fields"].items()):\n'
     "            print(f\"  {f:<30} paragraph={r.get('paragraph', 0):<3} +table={r.get('table', 0):<3} \"\n"
     "                  f\"+image={r.get('image', 0):<3} +SI={si_filled(r):<3} skipped={len(r['skipped'])}\")\n"
     '        if rep.get("si"):\n'
     "            print(si_sources.si_line(rep[\"si\"]))\n"),

    ("8b. the SI in summary.json",
     '            "fields": {f: {k: r[k] for k in ("paragraph", "table", "image")} for f, r in rep["fields"].items()},\n',
     '            "fields": {f: {**{k: r.get(k, 0) for k in ("paragraph", "table", "image")},\n'
     '                           "si": si_filled(r)} for f, r in rep["fields"].items()},\n'
     '            "si": {"documents": [d["document"] for d in (rep.get("si") or {}).get("documents", [])],\n'
     '                   "filled": (rep.get("si") or {}).get("filled", {}),\n'
     '                   "conflicts": len((rep.get("si") or {}).get("conflicts", [])),\n'
     '                   "unassigned": len((rep.get("si") or {}).get("unassigned", []))},\n'),
]

MARKERS = {
    "1. fill_field counts any source": "rep.get(source, 0) + 1      # si_table",
    "2. merge_paper takes si=": "si_alias: Optional[dict] = None) -> dict:",
    "3. the SI pass": "supplementary information: fills ONLY what the paper left empty",
    "4. _merge_report": '"priority": priority, "fill_level": fill_level, "si": si_report,',
    "5. _provenance": '"si": si_report,\n    }',
    "6a. CLI arguments": '"--si-root"',
    "6b. CLI passes the SI on": "si_docs = si_from_args(args)",
    "6c. CLI prints what the SI added": "+SI={si_filled(r)",
    "6d. si_filled helper": "def si_filled(field_report: dict) -> int:",
    "7a. import si_sources": "\nimport si_sources",
    "7b. --si-alias / --no-si": '"--si-root"',
    "7c. find the SI folder": "si_tree = None if args.no_si else si_sources.si_tree(",
    "7d. skip the SI documents as papers, and feed them to their paper": "si_sources.si_documents_for(paper, si_tree",
    "8a. the SI column in the console": "+SI={si_filled(r)",
    "8b. the SI in summary.json": '"si": {"documents": [d["document"]',
}

FILES = {"merge_sources.py": MERGE_SOURCES, "merge_folder.py": MERGE_FOLDER}
SENTINEL = "si-merge patch v3"


def check(text: str, edits):
    """-> (ok, done, missing). `done` = already patched, `missing` = anchor not found.
    The marker is checked BEFORE the anchor: several anchors survive their own edit, so
    without this a second run would apply them again."""
    ok, done, missing = [], [], []
    for name, anchor, new in edits:
        marker = MARKERS.get(name)
        if marker and marker in text:
            done.append(name)
            continue
        n = text.count(anchor)
        if n == 1:
            ok.append((name, anchor, new))
        elif n == 0:
            missing.append((name, anchor, new, "the anchor was not found"))
        else:
            missing.append((name, anchor, new, f"the anchor appears {n} times"))
    return ok, done, missing


def backup(path: Path) -> Path:
    n = 1
    while path.with_suffix(path.suffix + f".bak{n}").exists():
        n += 1
    dest = path.with_suffix(path.suffix + f".bak{n}")
    shutil.copy2(path, dest)
    return dest


def first_backup(path: Path):
    """.bak1 = the file as it was BEFORE the first patch: that is what --revert restores."""
    baks = sorted(path.parent.glob(path.name + ".bak*"),
                  key=lambda p: int(p.suffix.replace(".bak", "") or 0))
    return baks[0] if baks else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=".", help="folder with merge_sources.py and merge_folder.py")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: only report)")
    ap.add_argument("--revert", action="store_true",
                    help="restore each file as it was before the FIRST patch (.bak1)")
    ap.add_argument("--show-manual", action="store_true",
                    help="print every edit as find/replace, to do it by hand")
    a = ap.parse_args(argv)
    root = Path(a.dir).expanduser()

    if a.revert:
        for fname in FILES:
            p = root / fname
            b = first_backup(p)
            if b:
                shutil.copy2(b, p)
                print(f"  {fname} <- {b.name} (the file as it was before the first patch)")
            else:
                print(f"  {fname}: no backup found")
        return

    if not (root / "si_sources.py").exists():
        print(f"!! si_sources.py is not in {root}: copy it there first (the merge imports it).")

    plan = {}
    blocked = False
    for fname, edits in FILES.items():
        path = root / fname
        if not path.exists():
            sys.exit(f"Not found: {path}  (use --dir to point at your merge_v5 folder)")
        text = path.read_text(encoding="utf-8")
        if "si_sources" in text and SENTINEL not in text:
            sys.exit(f"{fname} already has an EARLIER version of this patch.\n"
                     f"  undo it first:  python {Path(__file__).name} --dir {root} --revert\n"
                     f"  then:           python {Path(__file__).name} --dir {root} --apply")
        ok, done, missing = check(text, edits)
        plan[fname] = (path, text, ok)
        print(f"\n{fname}")
        for name, *_ in ok:
            print(f"   will change   {name}")
        for name in done:
            print(f"   already there {name}")
        for name, _anchor, _new, why in missing:
            print(f"   !! CANNOT      {name}: {why}")
            blocked = True

    if blocked:
        print("\nYour file differs from the one this patch was written for, so NOTHING was changed.")
        print("Make the edits marked '!! CANNOT' by hand: each is 'find the first block, replace with")
        print("the second' — run with --show-manual to print them.")
        if a.show_manual:
            for fname, edits in FILES.items():
                for name, anchor, new in edits:
                    print(f"\n----- {fname}: {name}\n--- find ---\n{anchor}--- replace with ---\n{new}")
        sys.exit(1)

    if a.show_manual:
        for fname, edits in FILES.items():
            for name, anchor, new in edits:
                print(f"\n----- {fname}: {name}\n--- find ---\n{anchor}--- replace with ---\n{new}")
        return

    total = sum(len(ok) for _p, _t, ok in plan.values())
    if not total:
        print("\nEverything is already patched: nothing to do.")
        return
    if not a.apply:
        print(f"\n{total} edit(s) WOULD be made. Add --apply to do it.")
        return

    for fname, (path, text, ok) in plan.items():
        if not ok:
            continue
        new_text = text
        for _name, anchor, new in ok:
            new_text = new_text.replace(anchor, new, 1)
        try:
            ast.parse(new_text)                      # never write a file that does not parse
        except SyntaxError as e:
            sys.exit(f"!! the patched {fname} would not parse ({e}); nothing was written")
        b = backup(path)
        path.write_text(new_text, encoding="utf-8")
        print(f"  {fname}: {len(ok)} edit(s) applied (backup: {b.name})")
    print("\nDone. Now run merge_folder.py as usual: the <paper>__si documents are picked up by themselves.")


if __name__ == "__main__":
    main()
