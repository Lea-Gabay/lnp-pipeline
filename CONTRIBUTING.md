# Working on this

## Before changing the merge

Run the tests. They need no data and no pipeline dependencies:

```bash
python -m pytest tests -q
```

## The one rule of the merge

**A lower-priority source may only fill a hole.** Any change that lets a table overwrite a
paragraph, or the supplementary information overwrite the article, is a bug however sensible
the individual value looks. If a lower source seems more trustworthy for some field, that is a
*flag*, not an overwrite — see how `si_conflict` is done in `src/merge/si_sources.py`.

## Provenance is not optional

Every value carries `source` and `from`. Any new source must set both, and must add itself to
the report, or the review app cannot show where the number came from and nobody can check it.

## Adding a column

`dataset_schema.py` validates every row with `extra="forbid"`: a column that is not declared
there is an error, not a silent new column. Add it to the schema first.

## Style

Plain stdlib where possible, docstrings that say *why* rather than *what*, and comments at the
places where a reader would otherwise ask "why not the obvious thing?". No framework.
