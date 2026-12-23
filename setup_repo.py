#!/usr/bin/env python3
"""
setup_repo.py - build this repository around the code already on your computer.

Run it once, from inside this folder:

    python setup_repo.py --from ~/Projects/LNP_Project/codes            # look first
    python setup_repo.py --from ~/Projects/LNP_Project/codes --apply

It does, in order:
  1. finds your merge, supplementary, legend and review-app files under --from and copies
     them into src/  (--move to move them instead of copying)
  2. applies the supplementary-information patch to merge_sources.py, merge_folder.py and
     review_merged.py                                        (skip with --no-patch)
  3. runs the tests                                          (skip with --no-test)
  4. git init + first commit                                 (skip with --no-git)
  5. prints the two commands that put it on GitHub

Nothing of yours is deleted. By default your working copy is left exactly as it is and this
repository gets a copy, so the setup you run every day keeps working while you try this one.
Files already here are not overwritten unless you pass --force.
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".pytest_cache", ".ipynb_checkpoints"}

# Where each part goes, and the file that identifies its folder. EVERY .py file next to that
# anchor is taken, plus every package folder (one holding __init__.py). A hand-written list of
# names is the wrong tool here: it silently misses a module added later, and the merge then dies
# with ModuleNotFoundError on the first paper.
GROUPS = {
    "src/merge": {"anchor": "merge_sources.py",
                  "expect": ["merge_folder.py", "formulation_dataset.py", "dataset_schema.py",
                             "normalize_values.py", "calculate_tumour_reduction.py"]},
    "src/supplementary": {"anchor": "match_supplementary.py",
                          "expect": ["get_supplementary.py", "sm_to_pdf.py"]},
    "src/legend": {"anchor": "legend_mapper.py", "expect": ["check_legend_maps.py"]},
    # these three must come from ONE folder: mixing versions breaks in ways that are hard to see
    "src/review_app": {"anchor": "review_merged.py",
                       "together": ["review_app.py", "review_merged.py", "review_extras.py"]},
}

def find(root: Path, name: str):
    want_dir = name.endswith("/")
    hits = [p for p in root.rglob(name.rstrip("/"))
            if p.is_dir() == want_dir and not any(part in SKIP_DIRS for part in p.parts)]
    return sorted(hits, key=lambda p: (-p.stat().st_mtime, len(p.parts)))


def choose_folder(root: Path, names, pick):
    """One folder for a group of files: the one holding the most of them, newest first."""
    by_dir: dict = {}
    for name in names:
        for p in find(root, name):
            if pick and pick not in p.parts:
                continue
            d = by_dir.setdefault(p.parent, {"files": {}, "mtime": 0.0})
            d["files"][name] = p
            d["mtime"] = max(d["mtime"], p.stat().st_mtime)
    if not by_dir:
        return None, {}, []
    best = max(by_dir.items(), key=lambda kv: (len(kv[1]["files"]), kv[1]["mtime"]))
    others = [d for d in by_dir if d != best[0]]
    return best[0], best[1]["files"], others


def place(src: Path, dest: Path, move: bool, apply: bool, force: bool) -> str:
    if dest.exists() and not force:
        return "already here"
    if not apply:
        return "move" if move else "copy"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        if dest.exists():
            shutil.rmtree(dest)
        if move:
            shutil.move(str(src), str(dest))
        else:
            shutil.copytree(src, dest, ignore=shutil.ignore_patterns(*SKIP_DIRS, "*.pyc"))
    elif move:
        shutil.move(str(src), str(dest))
    else:
        shutil.copy2(src, dest)
    return "moved" if move else "copied"


FAILED: list = []


def run(cmd, label=None, **kw):
    print("    $ " + " ".join(str(c) for c in cmd))
    r = subprocess.run(cmd, cwd=HERE, **kw)
    if r.returncode != 0:
        FAILED.append(label or Path(str(cmd[1])).name)
        print(f"    ^ this step failed (exit {r.returncode}); carrying on")
    return r


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--from", dest="src", required=True,
                    help="the folder that holds merge_v5, new_app_2, claude, legend_work ...")
    ap.add_argument("--apply", action="store_true", help="do it (default: only say what would happen)")
    ap.add_argument("--move", action="store_true",
                    help="move your files in instead of copying them (your working copy loses them)")
    ap.add_argument("--force", action="store_true", help="replace files already in this repository")
    ap.add_argument("--pick-app", help="which folder the review app comes from, e.g. new_app_2")
    ap.add_argument("--no-patch", action="store_true", help="do not apply the SI patches")
    ap.add_argument("--no-test", action="store_true", help="do not run the tests")
    ap.add_argument("--no-git", action="store_true", help="do not git init / commit")
    a = ap.parse_args(argv)

    src = Path(a.src).expanduser().resolve()
    if not src.is_dir():
        sys.exit(f"Not a folder: {src}")
    if src == HERE or HERE in src.parents:
        sys.exit("--from must not be this repository: point it at your own code folder")

    print(f"Your code:       {src}")
    print(f"This repository: {HERE}")
    mv, ap, fo, a_pick = a.move, a.apply, a.force, a.pick_app
    print(f"Mode:            {'MOVE' if a.move else 'copy'}"
          + ("" if a.apply else "   (dry run: nothing is changed)"))

    missing, extras = [], []
    for dest_rel, spec in GROUPS.items():
        print(f"\n{dest_rel}/")
        if spec.get("together"):
            folder, _files, others = choose_folder(src, spec["together"], a_pick)
            if folder is None:
                print("   !! none of " + ", ".join(spec["together"]) + " found")
                missing += spec["together"]
                continue
            for other in others:
                print(f"   (not used: {other} — --pick-app to choose it)")
        else:
            hits = find(src, spec["anchor"])
            if not hits:
                print(f"   !! {spec['anchor']} not found: this part was skipped")
                missing.append(spec["anchor"])
                continue
            folder = hits[0].parent

        print(f"   from {folder}")
        taken = []
        for item in sorted(folder.iterdir()):
            if item.name.startswith(".") or item.name in SKIP_DIRS:
                continue
            is_pkg = item.is_dir() and (item / "__init__.py").exists()
            if not (is_pkg or (item.is_file() and item.suffix == ".py")):
                continue
            if spec.get("together") and item.name not in spec["together"]:
                continue
            what = place(item, HERE / dest_rel / item.name, mv, ap, fo)
            taken.append(item.name)
            print(f"   {what:<13} {item.name}" + ("/" if is_pkg else ""))
        for name in spec.get("expect", []):
            if name not in taken:
                print(f"   !! expected but not in that folder: {name}")
                missing.append(name)
        known = set(spec.get("expect", []) + [spec["anchor"]] + spec.get("together", []))
        unexpected = [t for t in taken if t not in known]
        if unexpected:
            extras.append((dest_rel, unexpected))

    if extras:
        print("\nAlso taken — everything beside the anchor is copied so nothing is missed. "
              "Delete what you do not want:")
        for dest_rel, names in extras:
            print(f"   {dest_rel}/  " + ", ".join(names))

    if missing:
        print(f"\n{len(missing)} file(s) were not found under {src}:")
        print("   " + ", ".join(sorted(set(missing))))
        print("   Copy them in by hand, or point --from at the folder that holds them.")

    if not a.apply:
        print("\nDry run. Add --apply to do it.")
        return

    if not a.no_patch:
        print("\nApplying the supplementary-information patches")
        run([sys.executable, "tools/patch_merge_for_si.py", "--dir", "src/merge", "--apply"],
            label="the merge patch")
        run([sys.executable, "tools/patch_review_for_si.py", "--dir", "src/review_app", "--apply"],
            label="the review-app patch")

    if not a.no_test:
        print("\nTests")
        run([sys.executable, "-m", "pytest", "tests", "-q"], label="the tests")

    if not a.no_git:
        print("\nGit")
        if (HERE / ".git").is_dir():
            print("    (already a git repository, leaving it alone)")
        else:
            run(["git", "init", "-b", "main"])
            run(["git", "add", "-A"])
            run(["git", "commit", "-q", "-m",
                 "Lipid-nanoparticle extraction pipeline and review app"])

    if FAILED:
        print("\n!! " + ", ".join(FAILED) + " did not succeed — read the output above before "
              "you push. Your files were still placed, and nothing of yours was deleted.")

    print(f"""
Done.

To put it on GitHub — with the GitHub CLI, one command:

    gh repo create lnp-pipeline --private --source=. --push

Without it: make an EMPTY repository on github.com (no README, no .gitignore), then

    git remote add origin https://github.com/<your-user>/lnp-pipeline.git
    git push -u origin main

`git push` on its own cannot work before one of those: a new repository has no remote yet.

Then, to run the review app:
    cp scripts/run_review.example.sh scripts/run_review.sh   # edit the paths at the top
    ./scripts/run_review.sh
""")


if __name__ == "__main__":
    main()
