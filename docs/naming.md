# Why SI outputs are named `<paper>__si`

The merge finds which paper an image belongs to by cutting its name at `_Figure_N`:

```python
IMAGE_PAPER_RX = re.compile(r"^(?P<paper>.+?)_(?:Figure|Fig|Table|Scheme)_?\d+$", re.I)
```

With a **double** underscore, `10.1016_j.x__si_Figure_3` reads as the document
`10.1016_j.x__si`. That has three consequences, all of them wanted:

- SI Figure 3 can never be confused with the article's Figure 3, nor Table S2 with Table 2.
- The SI is its own document, so its figures, tables and paragraphs stay separable in the
  provenance.
- Recovering the paper is one call: `paper_id.removesuffix("__si")`.

A paper with two SI files gets `__si`, `__si2`, … always in the same order.

## Retrofitting it

If the SI was extracted **before** being matched to its paper, the outputs still carry the
publisher's name (`1-s2.0-S1742706120300921-mmc1`). `src/supplementary/rename_si_outputs.py`
renames them in place — results, blocks, figure images, and the keys inside
`image_results.json` — using the same tracing rules as `match_supplementary.py`:

```bash
python rename_si_outputs.py --papers Selected_PDFs --si supplementary_material_matched \
       --results results --blocks blocks --images-dir images \
       --image-results image_results.json          # look first
python rename_si_outputs.py ... --apply
python rename_si_outputs.py --undo si_rename_map.json --apply
```

It writes `si_assignment.csv` (paper ↔ SI document ↔ old name ↔ how it was matched), which
is also accepted by the merge as `--si-map` if you would rather not rename at all.
