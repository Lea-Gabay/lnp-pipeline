# Running the app

```bash
python src/review_app/review_app.py \
  --results_dir   <paragraph extractions: <paper>.json> \
  --content_dir   <parsed PDFs: <paper>_content.json> \
  --pdf_dir       <the paper PDFs> \
  --images_dir    <the figure images> \
  --image_results <label>=<image extraction JSON>     (repeatable: one per run) \
  --debug_dir     <the debug images of that run> \
  --merged_dir    <where the merge writes <paper>_merged.json> \
  --legend_dir    <legend_mapper output> \
  --merge_cmd     "<the command that merges ONE paper>"
```

`--merge_cmd` is a template run for one paper, with these placeholders:

| | |
|---|---|
| `{paper}` | the paper id |
| `{results}` `{blocks}` `{images}` | its inputs |
| `{images_selected}` | the run you picked per figure, in the Figures tab |
| `{merged_dir}` `{out}` | where the output goes |

Without `--merge_cmd` nothing is run from the browser: the app shows you the command to run
yourself, and reloads when the files change.

## A full example, supplementary information included

`scripts/run_review.example.sh` holds this with the paths at the top. The part that matters:

```bash
--merge_cmd "PYTHONPATH=$MERGE python $MERGE/merge_sources.py \
   --paragraphs {results} --tables {blocks} --images {images} --paper-id {paper} \
   --si-blocks     $SI_CONTENT \
   --si-images-dir $SI_IMAGES \
   --si-images     $SI_IMAGE_RESULTS \
   -o {out}"
```

Use `--si-root $SI` instead of the three `--si-*` flags when the SI outputs sit together in
one folder. A paper with no supplementary information merges exactly as before.

**No braces** may appear in the template other than the placeholders above: the app runs
`.format()` over it.

## Merging from the app

- **↻ Re-merge** — this paper.
- **↻↻ Merge all papers** — every paper never merged or out of date, in the background.
  Shift-click to re-merge every paper.
- A banner appears when the rows are older than the files they came from.
