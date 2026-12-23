# Troubleshooting

### `AttributeError: module 'match_supplementary' has no attribute 'read_papers_folder'`
Python found an **older** `match_supplementary.py` — usually a stale copy in the folder you
ran from. `rename_si_outputs.py` names the file it loaded on its first line; point it at the
right one with `--matcher /path/to/match_supplementary.py`, or delete the old copy.

### The SI fills nothing
Check the line the merge prints first:
```
SI folder: results=…  content=…  images=N figure(s) from image_results.json
```
`-` means that piece was not found. If `results` and `content` are both `-`, the folder names
were not recognised: pass `--si-results` / `--si-blocks` explicitly.

Then check that the SI outputs carry the `<paper>__si` name. If they still have publisher
names, either run `rename_si_outputs.py` or pass `--si-map si_assignment.csv`.

### `N SI value(s) under a formulation name the article does not have`
Working as intended: the SI calls a formulation something the article never does, so the value
was parked rather than invented into a new row. If the name really is one of the paper's
formulations, map it with `--si-alias '{"L3": "LNP-3"}'` and merge again.

### `si_conflict` flags everywhere for one paper
The two extractions disagree systematically — usually a unit (nm vs µm, % vs fraction) read
differently in the article and in the SI. Open one in the review app: the trace record shows
the raw text and the unit conversion on both sides.

### A figure of the SI is ignored
`image_results.json` keys must carry the document name: `<paper>__si_Figure_3.png`. If the
images were renamed but the JSON keys were not, `rename_si_outputs.py --image-results <file>`
fixes the keys too.

### The patcher says it cannot find an anchor
Your `merge_sources.py` differs from the one the patch was written against. Nothing was
changed. Run it with `--show-manual` and make those edits by hand — each is one find/replace.
