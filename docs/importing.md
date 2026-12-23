# Bringing your files into this repository

This repository ships the structure, the documentation and the supplementary-information
tooling. The pipeline modules are yours; `setup_repo.py` copies them in and does the rest.

```bash
python setup_repo.py --from ~/Projects/LNP_Project/codes            # look first
python setup_repo.py --from ~/Projects/LNP_Project/codes --apply
```

It looks for each file below under the folder you give (at any depth) and copies it to its
place. Anything it cannot find is listed, and nothing is overwritten unless you pass `--force`.

## src/merge/

| | |
|---|---|
| `merge_sources.py` | merge one paper |
| `merge_folder.py` | merge a folder of papers |
| `formulation_dataset.py` | merged record → one record per formulation |
| `dataset_schema.py` | the fixed column list (pydantic) |
| `dataset_excel.py` | the Excel writer |
| `normalize_values.py` | values, units, bounds, plausibility flags |
| `paper_fields.py` | one value per paper-level field |
| `nanoparticle_table__.py` | reading tables |
| `calculate_tumour_reduction.py` | axis classification, V0, reduction |
| `reorganize_pipeline/` | the whole package: extractors, post-processors, registry |
| `si_sources.py` | **already here** — the supplementary-information source |

## src/supplementary/

| | |
|---|---|
| `get_supplementary.py` | download the SI of every paper |
| `match_supplementary.py` | work out which paper each SI file belongs to |
| `sm_to_pdf.py` | convert SI files to PDF |
| `make_lista_ficheiros.py` | the file list |
| `rename_si_outputs.py` | **already here** — retrofit the `__si` name space |

## src/legend/

| | |
|---|---|
| `legend_mapper.py` | figure legend → which curve is which group |
| `check_legend_maps.py`, `make_legend_synthetic.py`, `test_legend_mapper.py` | its tests |

## After importing

```bash
python tools/patch_merge_for_si.py --dir src/merge            # look first
python tools/patch_merge_for_si.py --dir src/merge --apply
python -m pytest tests -q
git add -A && git commit -m "Import pipeline, add supplementary-information source"
```

Once the patch is committed, `tools/patch_merge_for_si.py` has done its job — keep it for
reference, it is not part of a run.

## src/review_app/

| | |
|---|---|
| `review_app.py` | the server, the page, the Figures and Legends tabs |
| `review_merged.py` | the Merged table tab: rows, trace, overrides, final table |
| `review_extras.py` | the topics and column order of the hand extraction |

All three must come from the **same** folder: mixing an old `review_extras.py` with a new
`review_merged.py` breaks in ways that are hard to see. `setup_repo.py` picks the folder that
holds the most of them, newest first, and says which copies it rejected; `--pick-app new_app_2`
forces one.
