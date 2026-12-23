# src/review_app

The review app. Flat imports (`import review_merged`, `import review_extras`), so these files
stay in one folder.

| | |
|---|---|
| `review_app.py` | the server, the page, the Figures and Legends tabs |
| `review_merged.py` | the Merged table tab: rows, trace, overrides, final table |
| `review_extras.py` | the topics and column order of the hand extraction |

Bring them in with `python setup_repo.py --from <your codes folder> --apply`.
