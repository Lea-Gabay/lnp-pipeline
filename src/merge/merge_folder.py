"""
merge_folder.py
===============
Run merge_sources.py on every paper of a folder like merging_test/:

    merging_test/
        results/<paper>.json             paragraph extraction (nano2data)
        blocks/<paper>_content.json      parsed PDF (tables)
        image_results.json               images of ALL papers, named <paper>_Figure_N.png

    python merge_folder.py --root merging_test --out merging_test/merged

For every paper it writes
    <out>/<paper>_merged.json        the merged record (+ _merge_report)
    <out>/<paper>_provenance.json    where every value came from + every formula
    <out>/<paper>_formulations.json  treated dataset: one record per formulation (roles, values, sources,
                                     resolved paper fields)
    <out>/<paper>_trace.json         value id -> raw text, source, unit conversion, flags
and for the whole folder:
    <out>/dataset.csv    ONE ROW PER FORMULATION, fixed columns (dataset_schema.FormulationRow)
    <out>/dataset.xlsx   the same as Excel tables: sheet 'main' (main info), 'all' (every column), 'columns' (guide)
    <out>/trace.json     every value id used in dataset.csv (<column>_id) -> where it came from
    <out>/summary.json   one line per paper
"""

import argparse
import csv
import json
from pathlib import Path

from dataset_excel import write_xlsx
from dataset_schema import COLUMNS
from merge_sources import merge_paper, paper_of_image, si_filled, write_outputs
import si_sources                                  # si-merge patch v2


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="merging_test")
    ap.add_argument("--results", help="default <root>/results")
    ap.add_argument("--blocks", help="default <root>/blocks")
    ap.add_argument("--images", help="default <root>/image_results.json")
    ap.add_argument("--v0", help='optional manual JSON {"<paper>_Figure_42": 100}')
    ap.add_argument("--fill-level", choices=["sample", "field"], default="sample")
    ap.add_argument("--skip-post", nargs="*", default=[])
    ap.add_argument("--out", help="default <root>/merged")
    ap.add_argument("--si-root", help="ONE folder with the supplementary-information outputs: "
                                      "sub-folders results/ content/ images/ and image_results.json "
                                      "(your own names are recognised: see si_sources.DIR_ALIASES)")
    ap.add_argument("--si-results", help="override: folder with the SI <document>.json")
    ap.add_argument("--si-blocks", help="override: folder with the SI <document>_content.json")
    ap.add_argument("--si-images", help="override: the SI image_results JSON")
    ap.add_argument("--si-images-dir", help="override: folder with the SI figure images")
    ap.add_argument("--si-map", help="si_assignment.csv from rename_si_outputs.py; only needed "
                                     "if the SI outputs were never renamed to <paper>__si")
    ap.add_argument("--si-alias", help='JSON {"<paper>": {"L3": "LNP-3"}} or {"L3": "LNP-3"}: '
                                       'SI formulation name -> name used in the paper')
    ap.add_argument("--no-si", action="store_true",
                    help="ignore the supplementary information (merge the papers alone)")
    args = ap.parse_args()

    root = Path(args.root)
    results_dir = Path(args.results or root / "results")
    blocks_dir = Path(args.blocks or root / "blocks")
    images_path = Path(args.images or root / "image_results.json")
    out_dir = Path(args.out or root / "merged")
    out_dir.mkdir(parents=True, exist_ok=True)

    images = json.loads(images_path.read_text(encoding="utf-8")) if images_path.exists() else {}
    v0 = json.loads(Path(args.v0).read_text(encoding="utf-8")) if args.v0 else None
    si_alias_all = json.loads(Path(args.si_alias).read_text(encoding="utf-8")) if args.si_alias else {}
    si_map = si_sources.read_assignment(args.si_map) if args.si_map else None
    si_tree = None if args.no_si else si_sources.si_tree(
        root=args.si_root, results=args.si_results, blocks=args.si_blocks,
        images_json=args.si_images, images_dir=args.si_images_dir,
        fallback_results=results_dir, fallback_blocks=blocks_dir, fallback_images=images)
    print(si_sources.tree_line(si_tree))
    summary = []
    all_rows = []
    all_trace = {}

    for res_path in sorted(results_dir.glob("*.json")):
        paper = res_path.stem
        if si_sources.si_name_of(paper):
            continue                      # <paper>__si is a document OF a paper, not a paper
        blocks_path = blocks_dir / f"{paper}_content.json"
        n_images = sum(1 for k in images if paper_of_image(k) == paper)
        si_docs = si_sources.si_documents_for(paper, si_tree, si_map)
        alias = si_alias_all.get(paper, si_alias_all) if si_alias_all else None
        print(f"\n=== {paper}  (tables: {'yes' if blocks_path.exists() else 'no'}, "
              f"images: {n_images}, SI: {len(si_docs) or 'no'})")
        result = merge_paper(json.loads(res_path.read_text(encoding="utf-8")),
                             tables=str(blocks_path) if blocks_path.exists() else None,
                             images=images, v0=v0, fill_level=args.fill_level,
                             skip_post=args.skip_post, paper_id=paper,
                             si=si_docs or None, si_alias=alias)
        prov = result["_provenance"]
        rep = result["_merge_report"]
        v0info = prov["calculations"]["V0"]
        ds = result.get("dataset") or {}
        all_rows += ds.get("rows", [])
        all_trace.update(ds.get("trace", {}))
        print(f"  formulations: {len(ds.get('rows', []))} kept "
              f"(main = {ds.get('main_formulation', {}).get('name')}), {len(ds.get('dropped_names', []))} names dropped, "
              f"{len(ds.get('unassigned', []))} values unassigned")
        write_outputs(result, out_dir / f"{paper}_merged.json")
        for f, r in sorted(rep["fields"].items()):
            print(f"  {f:<30} paragraph={r.get('paragraph', 0):<3} +table={r.get('table', 0):<3} "
                  f"+image={r.get('image', 0):<3} +SI={si_filled(r):<3} skipped={len(r['skipped'])}")
        if rep.get("si"):
            print(si_sources.si_line(rep["si"]))
        print(f"  V0 = {v0info.get('value')} {v0info.get('unit') or ''} (rule {v0info.get('rule')})")
        if rep["post_processor_errors"]:
            print(f"  !! post-processor errors: {rep['post_processor_errors']}")
        summary.append({
            "paper": paper,
            "fields": {f: {**{k: r.get(k, 0) for k in ("paragraph", "table", "image")},
                           "si": si_filled(r)} for f, r in rep["fields"].items()},
            "si": {"documents": [d["document"] for d in (rep.get("si") or {}).get("documents", [])],
                   "filled": (rep.get("si") or {}).get("filled", {}),
                   "conflicts": len((rep.get("si") or {}).get("conflicts", [])),
                   "unassigned": len((rep.get("si") or {}).get("unassigned", []))},
            "V0": {"value": v0info.get("value"), "unit": v0info.get("unit"), "rule": v0info.get("rule")},
            "tumour_reductions_from_images": [
                {"image": c.get("image"), "series": (c.get("treated") or {}).get("series")
                 or (c.get("treated") or {}).get("bar") or c.get("series") or c.get("group"),
                 "value_pct": (c.get("reduction") or {}).get("value_pct", c.get("value_pct")),
                 "dropped": c.get("dropped", False)}
                for c in prov["calculations"]["tumour_reduction"]],
            "post_processor_errors": rep["post_processor_errors"],
            "flags": rep.get("flags", {}),
            "paper_fields": {f: (v or {}).get("value") for f, v in (ds.get("paper_fields") or {}).items()},
        })

    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False, default=str),
                                          encoding="utf-8")
    with open(out_dir / "dataset.csv", "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=COLUMNS)             # same columns for every run, every paper
        w.writeheader()
        w.writerows(all_rows)
    write_xlsx(all_rows, out_dir / "dataset.xlsx")            # sheets: main (clean), all, columns
    (out_dir / "trace.json").write_text(json.dumps(all_trace, indent=1, ensure_ascii=False, default=str),
                                        encoding="utf-8")
    print(f"\nWrote {len(summary)} papers to {out_dir} (dataset.csv: {len(all_rows)} formulation rows)")


if __name__ == "__main__":
    main()
