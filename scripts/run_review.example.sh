#!/usr/bin/env bash
# Copy to run_review.sh (git-ignored) and edit the paths.
set -euo pipefail

# ---- your folders -----------------------------------------------------------------------
BASE=/Users/leagabay/Downloads/test_grounded
PROJ=/Users/leagabay/Projects/LNP_Project
REPO="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MERGE=$REPO/src/merge                            # merge_sources.py + si_sources.py live here

RESULTS=$BASE/test10_v5                          # paragraph extractions
CONTENT=$BASE/input                              # parsed PDFs
PDFS=$PROJ/Selected_PDFs
IMAGES=$PROJ/codes/data_treatment/Selected_PDFs_content/final_chosed_images
IMAGE_RESULTS=$BASE/final_chosed_results_image_2.json
DEBUG=$BASE/final_chosed_images_debug
MERGED=$BASE/merge_v7
LEGENDS=$BASE/out_legends

# ---- the supplementary information ------------------------------------------------------
# Either point at ONE folder holding results/ content/ images/ + image_results.json:
#   SI_ROOT=$BASE/si_outputs
# or name the pieces, which is safer when they sit among unrelated folders:
SI_CONTENT=$BASE/sm_pdfs_content_vl_pro_content          # <doc>_content.json
SI_IMAGES=$BASE/sm_images_final                          # the SI figure images
SI_IMAGE_RESULTS=$BASE/CHANGE_ME_sm_image_results.json   # what was read out of them
# SI_RESULTS=$BASE/sm_extraction_json                    # add --si-results if you have it

# ---- go -----------------------------------------------------------------------------------
python "$REPO/src/review_app/review_app.py" \
  --results_dir   "$RESULTS" \
  --content_dir   "$CONTENT" \
  --pdf_dir       "$PDFS" \
  --images_dir    "$IMAGES" \
  --image_results "fading=$IMAGE_RESULTS" \
  --debug_dir     "$DEBUG" \
  --merged_dir    "$MERGED" \
  --legend_dir    "$LEGENDS" \
  --merge_cmd     "PYTHONPATH=$MERGE python $MERGE/merge_sources.py --paragraphs {results} --tables {blocks} --images {images} --paper-id {paper} --si-blocks $SI_CONTENT --si-images-dir $SI_IMAGES --si-images $SI_IMAGE_RESULTS -o {out}"
