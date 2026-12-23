# The supplementary information as a fourth source

The SI is treated as **its own document of the same paper**, not as a new kind of extraction.
Its outputs go through exactly the same extractors as the article.

## Priority

```
paragraph  >  table  >  image  >  si_table  >  si_paragraph  >  si_image
```

Note the order *inside* the SI is the reverse of the article's. In the main text the prose is
the authoritative statement and a table often repeats it. In the SI the prose is mostly method
boilerplate, while the tables carry the full per-formulation characterisation — which is
exactly what the rows are usually missing.

## The four rules

**1. The SI never overwrites.** It is filled last, through the same `fill_field`, so a value
only lands where the article left a hole.

**2. Tables before paragraphs inside the SI** — for the reason above.

**3. Only formulations the article has.** An SI sample name that does not resolve to a
formulation of the article is **not** added as a new row; it is parked in `unassigned` for
review. A wrong row is worse than a missing value. Map the ones you recognise:

```bash
--si-alias '{"L3": "LNP-3"}'
```

**4. Nothing from the SI reaches the paper-level fields** (`tumor_model`, `route`, `therapy`…).
Those are decided by how many *paragraphs* mention each value, and the SI's method boilerplate
would flip them.

## The agreement check

Where the SI *also* has a value for a cell the article already filled, the SI value is not
used — but the two are compared. A disagreement beyond `SI_CONFLICT_RTOL` (5 %) puts a flag on
the article's value:

```
si_conflict: the SI gives 0.28 for this value, the paper 0.12
```

and a row in `_merge_report["si"]["conflicts"]`.

This is worth more than it looks: the overlap between the two sources is a measure of how
often the main-text extraction is right, obtained without hand labelling anything.

## Using it

```bash
# one folder holding everything the SI produced
python merge_folder.py --root merging_test --out merging_test/merged \
       --si-root /path/to/si_outputs
```

```
<si-root>/
    results/   <doc>.json           paragraph extraction
    content/   <doc>_content.json   parsed PDF -> tables
    images/    <doc>_Figure_3.png   figure images
    image_results.json              what was read out of them
```

The sub-folders are found by keyword, so your own names work: `sm_extraction_json`,
`sm_pdfs_content_vl_pro_content`, `sm_images_final`. Override any of them with
`--si-results`, `--si-blocks`, `--si-images`, `--si-images-dir`. `--no-si` turns it all off.

For one paper at a time, `merge_sources.py` takes the same options plus `--paper-id`.

## What it reports

`_merge_report["si"]` and `_provenance["si"]` carry: which documents were used, how many values
each field gained, every disagreement, every parked name, and any error per step. The console
prints a summary line per paper, and the merged table gains a `+SI=` column.
