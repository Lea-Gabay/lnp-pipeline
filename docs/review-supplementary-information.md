# Values from the supplementary information

When the merge ran with `si_sources.py`, some cells were filled from the paper's
supplementary information rather than the article. They are **green and marked SI**.

Correcting one works exactly like any other cell — double-click, or use the Save box in the
detail pane. The override does not care where the value came from.

## The card

Under the table, **From the supplementary information** shows:

- which SI documents were used, and how many values each field gained
- every SI cell, clickable: it opens in the detail pane so you can correct it
- **where the SI and the article disagree** — the article's value was kept, so one of the two
  extractions is wrong and both are worth a look
- **SI values under a name the article does not have.** These were deliberately not used: a
  wrong row is worse than a missing value. If such a name really is one of the paper's
  formulations, map it with `--si-alias '{"L3": "LNP-3"}'` in the merge command and merge again.

The checkbox **only rows with SI values** narrows the table to the rows worth checking.

## If the green does not appear

- the paper must have been merged *after* the SI support was added — press ↻ Re-merge
- the card reads `_merge_report["si"]` from `<paper>_merged.json` in `--merged_dir`
- the green cells come from the trace record's `source` (`si_table`, `si_paragraph`,
  `si_image`); if the card lists cells but they are not coloured, that is where to look
