# tests

`test_si_ui.js` exercises the helpers the supplementary-information patch adds to
`review_merged.py` — which values are from the SI, the conflict flag, which rows and cells to
colour, and the card — against the real `traceId` / `traceRecs` lookup, with a stubbed DOM.

It needs `review_merged.py` to be imported and patched first, so it is not part of CI:

```bash
python setup_repo.py --from <your codes folder> --apply
python tests/extract_js.py          # src/review_app/review_merged.py -> tests/si_ui.js
node tests/test_si_ui.js
```
