# How a paper becomes a row

## The four sources

| Source | Where it comes from | File |
|---|---|---|
| paragraphs | the article's text, one extraction per paragraph | `results/<paper>.json` |
| tables | the parsed PDF | `blocks/<paper>_content.json` |
| figures | curves and bars read out of the images | `image_results.json` |
| supplementary | the same three, for the SI document | `<si-root>/…`, named `<paper>__si` |

## The order of work

1. **Clean the paragraph extraction.** Values that are `null`, doses of 0, biodistribution
   entries whose organ is unknown — all removed, each with its paragraph number written down.
2. **Paragraphs** go through the `reorganize_pipeline` extractors. Each paragraph is also run
   on its own, so every value knows which paragraph gave it.
3. **Tables** fill what the paragraphs did not. The table's *legend* decides whether a table
   with organ names really is biodistribution, and supplies the unit when the table has none.
4. **Figures** are cleaned, classified by their y-axis, and turned into tumour reduction,
   tumour volume or biodistribution entries.
5. **Supplementary information** fills what is still missing — see
   [supplementary-information.md](supplementary-information.md).
6. **Post-processors** run on the merged record, three of them replaced so that zeta, PDI and
   charge are per formulation rather than an average over all of them.

## What "filling a hole" means

A value is not blocked by a field already having *something*. It is blocked per
**coverage key**:

| Field | A value is blocked when the same … already has one |
|---|---|
| size, PDI, zeta, EE, drug loading | formulation |
| biodistribution | formulation **and** organ **and** time point |
| tumour volume | formulation, same kind (absolute vs change), same time |
| tumour reduction | formulation — but a reduction *calculated* from a figure is kept next to a reported one |

So a 2 h liver value never hides a 24 h liver value, and a per-formulation PDI from the SI
still lands even though another formulation already has one.

## What comes out

| File | What it holds |
|---|---|
| `<paper>_merged.json` | the merged record + `_merge_report` (what each source gave, what was skipped and why) |
| `<paper>_provenance.json` | every value with its origin, every calculation with its equation and numbers |
| `<paper>_formulations.json` | one record per formulation, ready for the table |
| `<paper>_trace.json` | value id → raw text, source, unit conversion, flags |
| `dataset.csv` / `dataset.xlsx` | one row per formulation, fixed columns |

Every value column `<x>` has an `<x>_id` partner pointing into `trace.json`. That is what the
review app follows when you click a cell.
