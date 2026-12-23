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

# where it goes -> what to look for ("name/" means a whole package folder)
PARTS = {
    "src/merge": [
        "merge_sources.py", "merge_folder.py", "formulation_dataset.py", "dataset_schema.py",
        "dataset_excel.py", "normalize_values.py", "paper_fields.py", "nanoparticle_table__.py",
        "calculate_tumour_reduction.py", "reorganize_pipeline/",
    ],
    "src/supplementary": [
        "get_supplementary.py", "match_supplementary.py", "sm_to_pdf.py", "make_lista_ficheiros.py",
    ],
    "src/legend": [
        "legend_mapper.py", "check_legend_maps.py", "make_legend_synthetic.py", "test_legend_mapper.py",
    ],
}
# these three must come from ONE folder: mixing versions breaks in ways that are hard to see
TOGETHER = {"src/review_app": ["review_app.py", "review_merged.py", "review_extras.py"]}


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
    print(f"Mode:            {'MOVE' if a.move else 'copy'}"
          + ("" if a.apply else "   (dry run: nothing is changed)"))

    missing = []
    for dest_rel, names in PARTS.items():
        print(f"\n{dest_rel}/")
        for name in names:
            hits = find(src, name)
            if not hits:
                print(f"   !! not found  {name}")
                missing.append(name)
                continue
            what = place(hits[0], HERE / dest_rel / name.rstrip("/"), a.move, a.apply, a.force)
            print(f"   {what:<13} {name}" + (f"   <- {hits[0]}" if what in ("copy", "move") else ""))

    for dest_rel, names in TOGETHER.items():
        print(f"\n{dest_rel}/")
        folder, files, others = choose_folder(src, names, a.pick_app)
        if folder is None:
            print("   !! none of " + ", ".join(names) + " found")
            missing += names
        else:
            print(f"   all of them from {folder}")
            for other in others:
                when = time.strftime("%Y-%m-%d", time.localtime(max(
                    p.stat().st_mtime for p in other.iterdir() if p.name in names)))
                print(f"   (not used: {other}  {when} — --pick-app to choose it)")
            for name in names:
                p = files.get(name)
                if p is None:
                    print(f"   !! not found  {name} in that folder")
                    missing.append(name)
                    continue
                what = place(p, HERE / dest_rel / name, a.move, a.apply, a.force)
                print(f"   {what:<13} {name}")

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
