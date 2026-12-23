# Corrections

## Where they go

Never into the merge output. Every edit is written to

```
<review_dir>/overrides/<paper>_overrides.json
```

and applied on top of the merged rows each time they are read. Re-merging does not lose them.

## What is recorded

Each edit stores the value it replaced (`was`). If a later merge produces a *different* value
than the one you replaced, the override is marked **stale** and listed at the top of the
cross-check, rather than quietly hiding the new number. Your value is still used — you decide
whether to reset it.

## What cannot be edited

- provenance columns (`_id`, `_source`, `_text`, `_attached`, …)
- derived columns — `size_category`, `pdi_category`, `charge_group` are recomputed from the
  column they come from, so edit `size_nm` and the category follows

## Rows

- **+ row** adds a formulation the merge missed.
- **⊘** leaves a row out of the final table without deleting anything.
- **↺** resets every edit of a row.

## The final table

**Build final table** writes `dataset_final.csv` and `dataset_final.xlsx` from every paper plus
your edits, with `edited_columns`, `edit_notes` and `row_added_by_hand` so a reader can see
which cells a human touched.
