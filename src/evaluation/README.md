# Evaluating the model extraction against `hand_extraction.xlsx`

```bash
pip install openpyxl matplotlib        # scipy optional: optimal row assignment
python evaluate.py --hand  hand_extraction.xlsx \
                   --model model_extraction.xlsx \
                   --out   eval_out --boot 2000 --converge 300
```
`--hand` is the reference, `--model` the thing being scored. (`--gold`/`--pred` still
work if you have them in a script.)

Output in `eval_out/`: **`report.xlsx`** (summary / per_field / per_paper / errors /
skipped_gold / columns / unannotated_model_values / convergence / field_power /
saturation), `errors.csv`, `metrics.json`, `convergence.png`.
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
| `analysis.py` | convergence, per-field power, schema saturation, the chart |
| `make_fake_pred.py` | builds a perturbed copy of the hand file to test the scorer; delete later |
| `make_big_demo.py` | blows the demo up to N papers so the convergence curve can be tried out |

Every sheet follows **your workbook's column order**, and `per_field` carries the banner
section each field sits under (*Nanoparticle Characterization*, *Outcomes* …). `errors.csv`
is sorted paper → row → column, the order you would read the spreadsheet in.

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

## "How many papers do I need?" — `--converge 300`

Three different questions hide inside that one, and they have different answers. The
`convergence`, `field_power` and `saturation` sheets answer them separately.

**1. Precision of the score — the `convergence` sheet and `convergence.png`.**
Take k of your N papers at random (without replacement, because the question is what
would have happened had you annotated k instead of N), score them, repeat a few hundred
times, and watch the 95 % interval. Left panel: the estimate and its spread as papers are
added. Right panel: how fast the interval narrows, with the number of papers needed for
the half-width you ask for (`--converge-target`, default ±0.05).

Two details that decide whether the answer is honest:
- The spread is fitted as `half-width ≈ c/√k`, **corrected for sampling without
  replacement**. Without the correction the spread collapses as k approaches N — the
  subsets stop being independent — and the fit promises convergence far sooner than it
  arrives. On the test set that correction moved the answer from 2 papers to 5 and the
  fit R² from 0.66 to 0.98.
- At k = N there is only one possible subset, so its spread is 0 by construction. That
  point is excluded from the fit and from the right-hand panel.

**2. Which fields are measurable at all — the `field_power` sheet.**
A field with 4 annotated values has a 95 % interval of roughly ±0.4 on its recall: its F1
is noise no matter how precise it looks. Each field gets the Wilson interval for the
number of gold instances it actually has, a verdict (*measurable* / *too few examples to
judge*), and how many instances it would need. Expect most fields to start in the second
category — **the headline metric converges long before the individual fields do**, and
per-field numbers are what you actually act on when fixing prompts.

**3. Whether the papers are varied enough — the `saturation` sheet.**
A species-accumulation curve over the distinct category values in the hand set, with a
Chao1 estimate of how many you have not met yet. Only closed-vocabulary fields count; a
size in nm is unique by definition and would send the estimate to infinity. If the curve
is still climbing at 19 papers, the next paper still brings tumour models, routes and
lipids the pipeline has never been tested on — **however tight the interval is**.

Precision and coverage are independent. A set of 19 near-identical papers gives a very
tight interval around a number that will not survive contact with a different kind of
paper. Read both sheets before deciding you have enough.
