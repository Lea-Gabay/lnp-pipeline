#!/usr/bin/env python3
"""
check_paths.py - why is the PDF / the figures / the supplementary information not showing?

Almost always the answer is the same: a file is there, but under a name the app does not
expect. This compares, for every paper, what the app looks for against what is actually in
each folder, and when nothing matches it shows you the names that ARE there.

Give it the same paths as your launcher:

    python tools/check_paths.py \\
      --results_dir  .../new_extraction_pdfs_v3 \\
      --content_dir  .../new_content_text \\
      --pdf_dir      .../Selected_PDFs \\
      --images_dir   .../final_chosed_images \\
      --image_results .../final_chosed_results_image_2.json \\
      --merged_dir   .../final_data_merged \\
      --si_content   .../sm_pdfs_content_vl_pro_content \\
      --si_images_dir .../si/final_debug_sm_images \\
      --si_images    .../si/final_sm_images.json

Reads only. Nothing is changed.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

IMAGE_PAPER_RX = re.compile(r"^(?P<paper>.+?)_(?:Figure|Fig|Table|Scheme)_?\d+$", re.I)
SHOW = 4            # how many example names to print when something does not match


def paper_of_image(name: str):
    m = IMAGE_PAPER_RX.match(Path(name).stem)
    return m.group("paper") if m else None


def load_json(path):
    if not path:
        return None, "not given"
    p = Path(path)
    if not p.exists():
        return None, f"MISSING: {p}"
    try:
        return json.loads(p.read_text(encoding="utf-8")), None
    except Exception as e:
        return None, f"unreadable ({type(e).__name__}: {e})"


def listdir(path, pattern="*"):
    p = Path(path) if path else None
    if not p or not p.is_dir():
        return []
    return sorted(x.name for x in p.glob(pattern)
                  if x.is_file() and not x.name.startswith("."))


def head(names, n=SHOW):
    return "\n".join(f"        {x}" for x in list(names)[:n]) or "        (the folder is empty)"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    for name in ("results_dir", "content_dir", "pdf_dir", "images_dir", "image_results",
                 "merged_dir", "si_content", "si_images_dir", "si_images"):
        ap.add_argument("--" + name)
    ap.add_argument("--results_suffix", default=None,
                    help="what follows the paper id in the results file name; guessed if omitted")
    a = ap.parse_args(argv)

    # ---- the papers ----------------------------------------------------------------------
    res_files = listdir(a.results_dir, "*.json")
    if not res_files:
        raise SystemExit(f"No .json in --results_dir ({a.results_dir}): nothing to check.")
    suffix = a.results_suffix
    if suffix is None:
        stems = [f[:-5] for f in res_files]
        common = Counter(re.search(r"(_[a-z0-9]+)$", s).group(1) for s in stems
                         if re.search(r"(_[a-z0-9]+)$", s))
        suffix = common.most_common(1)[0][0] if common and common.most_common(1)[0][1] > len(stems) / 2 else ""
    papers = [f[:-5][: -len(suffix)] if suffix and f[:-5].endswith(suffix) else f[:-5] for f in res_files]
    print(f"papers           : {len(papers)} in {a.results_dir}")
    print(f"paper id         : the file name without '{suffix}.json'" if suffix
          else "paper id         : the file name without '.json'")
    print(f"  e.g.           : {papers[0]}")

    rows = []

    def part(title, folder, expect, names_on_disk, note=""):
        """expect(paper) -> the name the app looks for; report how many papers are covered."""
        if not folder:
            print(f"\n{title}: not given")
            return
        have = set(names_on_disk)
        hits = [p for p in papers if expect(p) in have]
        print(f"\n{title}")
        print(f"  folder         : {folder}")
        print(f"  files there    : {len(have)}")
        print(f"  papers matched : {len(hits)} of {len(papers)}" + (f"   {note}" if note else ""))
        if len(hits) < len(papers):
            miss = [p for p in papers if expect(p) not in have][:2]
            print(f"  looked for     :")
            print(head([expect(p) for p in miss]))
            print(f"  what is there  :")
            print(head(sorted(have)))
        rows.append((title, len(hits), len(papers), len(have)))

    part("THE PAPER PDF", a.pdf_dir, lambda p: f"{p}.pdf", listdir(a.pdf_dir, "*.pdf"))
    part("THE PARSED PDF (tables)", a.content_dir, lambda p: f"{p}_content.json",
         listdir(a.content_dir, "*.json"))
    part("THE MERGE OUTPUT", a.merged_dir, lambda p: f"{p}_formulations.json",
         listdir(a.merged_dir, "*.json"), note="(0 is normal before the first merge)")

    # ---- figures -------------------------------------------------------------------------
    for title, path, want in (("THE FIGURES OF THE ARTICLE", a.image_results, lambda p: p),
                              ("THE FIGURES OF THE SUPPLEMENTARY INFORMATION", a.si_images,
                               lambda p: f"{p}__si")):
        print(f"\n{title}")
        raw = path
        if raw and "=" in raw and not Path(raw).exists():
            raw = raw.split("=", 1)[1]                 # the app's label=path form
        data, err = load_json(raw)
        print(f"  file           : {raw or '(not given)'}")
        if err:
            print(f"  !! {err}")
            rows.append((title, 0, len(papers), 0))
            continue
        owners = Counter(paper_of_image(k) for k in data)
        matched = [p for p in papers if owners.get(want(p))]
        print(f"  keys           : {len(data)}")
        print(f"  papers matched : {len(matched)} of {len(papers)}")
        if not matched:
            print("  looked for keys starting with:")
            print(head([want(p) + "_Figure_1.png" for p in papers[:2]]))
            print("  the keys that are there:")
            print(head(list(data)))
            unnamed = owners.get(None, 0)
            if unnamed:
                print(f"        ({unnamed} key(s) do not end in _Figure_N at all)")
        rows.append((title, len(matched), len(papers), len(data)))

    # ---- the SI tables -------------------------------------------------------------------
    part("THE SUPPLEMENTARY TABLES", a.si_content, lambda p: f"{p}__si_content.json",
         listdir(a.si_content, "*.json"))
    # The images of a figure are either a file per figure, or — as image2datanano writes them —
    # ONE FOLDER per figure holding grid_read / grid / grid_sN. Counting files at the top level
    # only (what this tool used to do) reports a folder full of sub-folders as empty.
    print("\nTHE SUPPLEMENTARY FIGURE IMAGES")
    if not a.si_images_dir:
        print("  not given")
    else:
        root = Path(a.si_images_dir)
        entries = [x for x in (root.iterdir() if root.is_dir() else []) if not x.name.startswith(".")]
        files = [x for x in entries if x.is_file()]
        folders = [x for x in entries if x.is_dir()]
        hits = [p_ for p_ in papers if any(x.name.startswith(p_ + "__si") for x in entries)]
        print(f"  folder         : {root}")
        print(f"  layout         : {len(folders)} sub-folder(s) (one per figure), {len(files)} loose file(s)")
        print(f"  papers matched : {len(hits)} of {len(papers)}")
        if folders:
            inner = sorted(x.name for x in folders[0].iterdir() if not x.name.startswith("."))[:4]
            print(f"  e.g.           : {folders[0].name}/  ->  " + ", ".join(inner))
        if not hits and entries:
            print("  looked for names starting with:")
            print(head([p_ + "__si" for p_ in papers[:2]]))
            print("  what is there  :")
            print(head(sorted(x.name for x in entries)))
        rows.append(("THE SUPPLEMENTARY FIGURE IMAGES", len(hits), len(papers), len(entries)))

    # ---- verdict ---------------------------------------------------------------------------
    print("\n" + "=" * 72)
    for title, n, total, present in rows:
        state = ("ok" if n == total else
                 ("nothing there" if present == 0 else "NONE MATCH") if n == 0 else
                 f"only {n}/{total}")
        print(f"  {state:<14} {title.lower()}"
              + ("" if n or present else "   (the folder/file is empty — nothing to match)"))
    # a name problem is files present that match nothing; an empty folder is a different story
    bad = [t for t, n, _tot, present in rows
           if n == 0 and present and "merge output" not in t.lower()]
    if any("supplementary" in t.lower() for t in bad):
        print("\nThe supplementary files are there but not under <paper>__si… names.")
        print("That is what src/supplementary/rename_si_outputs.py is for:")
        print("    python src/supplementary/rename_si_outputs.py --papers <PDF folder> \\")
        print("        --si <SI source folder> --blocks <SI content folder> \\")
        print("        --images-dir <SI images folder> --image-results <SI image json>")
        print("    (add --apply once the list looks right)")
    if any("supplementary" not in t.lower() for t in bad):
        print("\nFor the non-SI rows above: compare 'looked for' with 'what is there'. The app")
        print("derives every name from the paper id, so a different prefix or suffix in one")
        print("folder is enough to make everything in it invisible.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())