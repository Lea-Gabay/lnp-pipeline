# The final table

**Build final table** collects every paper's merged rows, applies your overrides and writes
two files into `--review_dir`:

| | |
|---|---|
| `dataset_final.csv` | every column |
| `dataset_final.xlsx` | sheet `hand_layout` (the column order and names of your hand extraction, with the topic row), `main`, `all` |

Three extra columns say what a human did:

| | |
|---|---|
| `edited_columns` | which cells you corrected |
| `edit_notes` | the reason you typed, if any |
| `row_added_by_hand` | the row was not produced by the merge |

Excluded rows are left out; `include_excluded` keeps them with an `excluded` column instead.

`openpyxl` is needed for the Excel file. Without it only the CSV is written, and the app says so.
