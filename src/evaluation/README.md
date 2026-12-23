# Evaluating the model extraction against `hand_extraction.xlsx`

```bash
pip install openpyxl          # scipy optional: enables optimal row assignment
python evaluate.py --gold hand_extraction.xlsx \
                   --pred model_extraction.xlsx \
                   --out  eval_out --boot 2000
```

Output in `eval_out/`: **`report.xlsx`** (summary / per_field / per_paper / errors /
skipped_gold / columns / unannotated_model_values), `errors.csv`, `metrics.json`.
Read `errors.csv` first — the metrics say *that* something is wrong, it says *what*.

The two files do **not** need the same columns or the same column names. Ids, `_text`,
`_attached`, `_source`, `flags` and the rest of the provenance are never scored.

## Files
| file | role |
|---|---|
| `field_spec.py` | **the file you edit** — synonyms, tolerances, weights, column aliases |
| `compare.py` | one cell → one verdict; cargo/biodistribution group comparators; row matching |
| `loader.py` | reads either workbook, finds the header, harmonises column and paper names |
| `evaluate.py` | the CLI |
| `make_fake_pred.py` | builds a perturbed copy of the hand file to test the scorer; delete later |

## Six decisions behind the numbers

**1. Rows are matched on formulation name before any cell is compared.**
Your names differ by one character and mean different samples: `AD-LP (iv.)` vs
`AD-LP (it.)`, `L-pPDL1-9k` vs `L-pPDL1-24k`, `DLL4-DAPT@SLNs` vs `DR5-DAPT@SLNs`. A plain
fuzzy ratio puts all of those above 0.85 and would quietly pair the wrong rows, corrupting
every downstream number. So two names can only match when their **digits are identical**
and their **token overlap clears 0.60**; one name inside another matches only when the
extra words are qualifiers (`Saline` = `Saline (disease control)`, but `CNC` ≠ `PC/CNC`).
Near-ties are listed in the `match_warnings` sheet.

**2. Five outcomes per cell, not right/wrong.** Most of the 151 columns are empty on any
given row, so plain accuracy would read ~95 % and mean nothing.
`TP` right · `WRONG` wrong value · `FN` missed · `FP` invented · `TN` correctly empty.
**`FP` is the hallucination counter, `FN` the coverage counter** — prompt changes trade one
against the other, so they are never merged.

**3. Paper-level columns are scored once per paper.** `paper_tumor_model`, `paper_therapy`,
`paper_lipid_composition` … repeat identically on every row. Scored per row, the
7-formulation paper would contribute its tumour model seven times and outvote the others.

**4. Columns the hand file never fills are not scored.** 82 columns are empty throughout
the current hand file, all of biodistribution among them. Scoring them would count every
model value as invented — true only if the annotator checked that section and found
nothing. They are listed with their counts in `unannotated_model_values`; pass
`--score-unannotated` once you know the blanks are real negatives.

**5. Annotator questions are skipped, not scored.** Cells like
*"podemos assumir o do parent?"* are neither a gold value nor a blank. They are excluded
and listed in the `skipped_gold` sheet (8 of them right now).

**6. `role` is scored as loose text, weight 0.5.** In the hand file it holds prose
("dual DLL4+DR5 functionalised SLN; best in vitro and in vivo performance"), not a label.
As a closed category it would read 0 % on every paper. If you want it scored properly,
split it into a `role` label column plus a `role_why` note column.

## Which number to report
**`cell_f1_macro`** — the mean of the per-paper F1. The micro figure is dominated by
whichever paper has the most formulations. Alongside it: `value_accuracy` (of the cells it
filled where you had a value, how many were right), `miss_rate`, `hallucination_rate`, and
`row F1` for whether it found the right formulations at all.

`--boot` resamples **whole papers**, not cells: rows of one paper share a PDF, a parser run
and a prompt, so a cell-level bootstrap would give intervals several times too narrow. With
19 papers the interval will still be wide — that is honest, not a defect.

## Before the first real run
- Check `report.xlsx` → `columns` to confirm every column you care about is scored.
- Check `match_warnings`; if a pair looks wrong, add the distinguishing token to the name
  or raise `NAME_TOKEN_MIN` in `compare.py`.
- Add your abbreviations to `SYNONYMS` in `field_spec.py` (`DOX`→doxorubicin is in; your
  corpus will need more). Each one you add converts a false error into a true match.
- Tolerances live in `SPECS`: size ±2 % or 1 nm, PDI ±0.01, zeta ±1 mV, EE ±1 pp,
  tumour reduction ±5 pp. Change them to what you would accept in the paper.
