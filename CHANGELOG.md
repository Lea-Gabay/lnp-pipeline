# Changelog

## Unreleased

### Added
- **Supplementary information as a fourth source** (`src/merge/si_sources.py`).
  Priority `si_table > si_paragraph > si_image`, below every source of the article.
  SI never overwrites, only fills holes.
- Agreement check: where the SI and the article both have a value, the article's is kept
  and a real disagreement is flagged `si_conflict` and reported.
- `--si-root`: one folder with the SI outputs, sub-folders found by keyword.
- `rename_si_outputs.py`: retrofits the `<paper>__si` name space onto SI outputs that were
  extracted before being matched to their paper.

### Notes
- `tools/patch_merge_for_si.py` applies the SI hooks to `merge_sources.py` and
  `merge_folder.py`. Once the patch has been applied and committed, that tool is only
  history: keep it for reference, it is not part of a run.
