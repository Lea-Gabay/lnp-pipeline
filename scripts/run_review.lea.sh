#!/usr/bin/env bash
# Run the review app FROM THIS REPOSITORY, with the supplementary information switched on.
#
#   ./scripts/run_review.lea.sh
#
# Only SI_IMAGE_RESULTS below needs your attention. Everything else is your usual command.
#
# THE ENVIRONMENT: this script does not make one. It uses whichever python is active, so
# activate the environment you already merge in first:
#
#     conda activate xlmexlab
#
# The app itself is stdlib only, but the merge it launches needs numpy, pydantic and openpyxl;
# the check below stops with a clear message instead of a traceback if they are missing.
set -euo pipefail

REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE=/Users/leagabay/Downloads/test_grounded
PROJ=/Users/leagabay/Projects/LNP_Project

# ---- the code: this repository, not your old folders ------------------------------------
APP=$REPO/src/review_app/review_app.py
MERGE=$REPO/src/merge                       # merge_sources.py + si_sources.py

# ---- your data, unchanged ------------------------------------------------------------------
RESULTS=$BASE/new_extraction_pdfs_v3
CONTENT=$BASE/new_content_text
PDFS=$PROJ/Selected_PDFs
IMAGES=$PROJ/codes/data_treatment/Selected_PDFs_content/final_chosed_images
IMAGE_RESULTS=$BASE/final_chosed_results_image_2.json
DEBUG=$BASE/final_chosed_images_debug
LEGENDS=$BASE/out_legends

# ---- a NEW merged folder, so merge_v7 stays untouched and you can compare ----------------
MERGED=$BASE/final_data_merged

# ---- the supplementary information ----------------------------------------------------------
# Leave SI_CONTENT empty to merge without the SI entirely.
SI_CONTENT=$BASE/sm_pdfs_content_vl_pro_content        # folder with the SI <doc>_content.json
SI_IMAGES=$BASE/si/final_debug_sm_images                       # folder with the SI figure images
SI_IMAGE_RESULTS=$BASE/si/final_sm_images.json                                   # the SI image-extraction JSON, if you have one

# Two versions of the SI patch are in the wild and they take different flags. Ask the merge
# which one it is rather than guessing, so this script works either way and you never have to
# undo a patch just to run it.
SI_FLAGS=""
if [ -n "$SI_CONTENT" ]; then
  HELP="$(python "$MERGE/merge_sources.py" --help 2>&1 || true)"
  if printf '%s' "$HELP" | grep -q -- "--si-root"; then
    SI_VERSION="folder flags (--si-root / --si-blocks)"
    SI_FLAGS="--si-blocks $SI_CONTENT --si-images-dir $SI_IMAGES"
    [ -n "$SI_IMAGE_RESULTS" ] && SI_FLAGS="$SI_FLAGS --si-images $SI_IMAGE_RESULTS"
  elif printf '%s' "$HELP" | grep -q -- "--si-tables"; then
    # the older patch takes ONE document per paper; {paper} is filled in by the review app
    SI_VERSION="per-paper flags (--si-tables)"
    SI_FLAGS="--si-tables $SI_CONTENT/{paper}__si_content.json"
    [ -n "$SI_IMAGE_RESULTS" ] && SI_FLAGS="$SI_FLAGS --si-images $SI_IMAGE_RESULTS"
  else
    SI_VERSION="none: merge_sources.py has no SI support (run tools/patch_merge_for_si.py)"
  fi
else
  SI_VERSION="switched off (SI_CONTENT is empty)"
fi

# ---- is this python able to run the merge? ------------------------------------------------
PYBIN="$(command -v python)"
MISSING="$(python - <<'PYCHECK'
import importlib.util            # must be imported as a submodule: "import importlib" is not enough
print(" ".join(m for m in ("numpy", "pydantic") if importlib.util.find_spec(m) is None))
PYCHECK
)"
PYCHECK_RC=$?
if [ $PYCHECK_RC -ne 0 ]; then
  echo "Could not ask $PYBIN what it has installed (the check itself failed)."
  echo "Carrying on: if the merge needs something it will say so."
elif [ -n "$MISSING" ]; then
  echo "The active python is missing: $MISSING"
  echo "  python here is: $PYBIN"
  echo "  activate the environment you normally merge in, e.g.:  conda activate xlmexlab"
  echo "  (the review app alone would work, but every merge would fail)"
  exit 1
fi
python - <<'PYCHECK' || echo "note: openpyxl is missing, so the final table is written as CSV only."
import importlib.util, sys
sys.exit(0 if importlib.util.find_spec("openpyxl") else 1)
PYCHECK

mkdir -p "$MERGED"
echo "python: $PYBIN"
echo "app:    $APP"
echo "merge:  $MERGE/merge_sources.py"
echo "output: $MERGED"
echo "SI:     $SI_VERSION"
[ -n "$SI_FLAGS" ] && echo "        $SI_FLAGS"
echo

python "$APP" \
  --results_dir   "$RESULTS" \
  --content_dir   "$CONTENT" \
  --pdf_dir       "$PDFS" \
  --images_dir    "$IMAGES" \
  --image_results "fading=$IMAGE_RESULTS" \
  --image_results "si=$SI_IMAGE_RESULTS" \
  --debug_dir     "$DEBUG" \
  --debug_dir     "si=$SI_IMAGES" \
  --merged_dir    "$MERGED" \
  --legend_dir    "$LEGENDS" \
  --merge_cmd     "PYTHONPATH=$MERGE python $MERGE/merge_sources.py --paragraphs {results} --tables {blocks} --images {images} --paper-id {paper} $SI_FLAGS -o {out}"