<h1 align="center">lnp-pipeline</h1>

<p align="center">
  <b>Turning lipid-nanoparticle papers into one clean table.</b><br>
  Paragraphs, tables, figures and supplementary information of a paper are merged into
  one row per formulation — and every number can be traced back to the sentence,
  table cell or figure point it came from, in a review app built for correcting it.
</p>

<p align="center">
  <img alt="python" src="https://img.shields.io/badge/python-3.10%2B-3776AB?logo=python&logoColor=white">
  <img alt="status" src="https://img.shields.io/badge/status-research%20code-orange">
  <img alt="license" src="https://img.shields.io/badge/license-MIT-green">
  <img alt="tests" src="https://github.com/OWNER/lnp-pipeline/actions/workflows/ci.yml/badge.svg">
</p>

---

## What this does

A paper states the same fact in several places, and never all of them in one place.
The particle size may be in the abstract, the PDI only in Table 2, the biodistribution only
in Figure 5, and the per-formulation zeta potential only in Table S1 of the supplementary
information. This repository reads all four and fills **one row per formulation**.

```mermaid
flowchart LR
    PDF[Paper PDF] --> P[paragraph extraction]
    PDF --> T[parsed tables]
    PDF --> F[figure extraction]
    SI[Supplementary PDF] --> SIT[SI tables]
    SI --> SIP[SI text]
    SI --> SIF[SI figures]
    P --> M{{merge_sources.py}}
    T --> M
    F --> M
    SIT --> M
    SIP --> M
    SIF --> M
    M --> R[one row per formulation]
    M --> V[provenance + trace]
    R --> X[dataset.csv / dataset.xlsx]
```

**The rule that makes it trustworthy:** sources have a fixed priority and a lower one can only
fill a hole — it can never overwrite a value a higher one already gave.

```
paragraph  >  table  >  image  >  si_table  >  si_paragraph  >  si_image
└──────── the article ────────┘  └── the supplementary information ──┘
```

## Setting it up the first time

The code is already on your computer. One script builds this repository around it — it copies
your files into place, applies the supplementary-information patches, runs the tests and makes
the first commit:

```bash
unzip lnp-pipeline.zip && cd lnp-pipeline
python setup_repo.py --from ~/Projects/LNP_Project/codes            # look first
python setup_repo.py --from ~/Projects/LNP_Project/codes --apply
```

Your own folders are left untouched: this repository gets a copy, so the setup you run every
day keeps working. Pass `--move` if you would rather move them in.

Then put it on GitHub (a new repository has no remote, so `git push` alone cannot work):

```bash
gh repo create lnp-pipeline --private --source=. --push      # with the GitHub CLI
```

or make an **empty** repository on github.com and

```bash
git remote add origin https://github.com/<your-user>/lnp-pipeline.git
git push -u origin main
```

## Using it

```bash
# merge a folder of papers, supplementary information included
cd src/merge
python merge_folder.py --root merging_test --out merging_test/merged \
       --si-root /path/to/supplementary_outputs

# check and correct the result in the browser
cp scripts/run_review.example.sh scripts/run_review.sh    # edit the paths at the top
./scripts/run_review.sh
```

## Layout

| Folder | What lives there |
|---|---|
| `src/merge/` | the merge itself: `merge_sources.py`, `merge_folder.py`, the `reorganize_pipeline` package, the dataset schema, and `si_sources.py` |
| `src/review_app/` | the browser app that shows where every value came from and lets you correct it |
| `src/supplementary/` | getting the supplementary information and tying it to its paper: download, match, convert, rename |
| `src/legend/` | reading figure legends, so a figure's curves can be named |
| `tools/` | one-off maintenance scripts (the two SI patches) |
| `scripts/` | the launcher for the review app |
| `tests/` | tests that run without any data, on a stand-in merge module |
| `docs/` | how the pipeline fits together, and the decisions behind it |

## Documentation

| | |
|---|---|
| [docs/pipeline.md](docs/pipeline.md) | how a paper becomes a row, step by step |
| [docs/supplementary-information.md](docs/supplementary-information.md) | the SI as a fourth source: the four rules, the agreement check |
| [docs/naming.md](docs/naming.md) | why SI outputs are named `<paper>__si` |
| [docs/importing.md](docs/importing.md) | which of your files go where |
| [docs/troubleshooting.md](docs/troubleshooting.md) | the errors that actually happen |

### The review app

| | |
|---|---|
| [docs/review-running.md](docs/review-running.md) | every option, and a full command |
| [docs/review-overrides.md](docs/review-overrides.md) | how your corrections are stored, and what *stale* means |
| [docs/review-supplementary-information.md](docs/review-supplementary-information.md) | seeing and correcting values that came from the SI |
| [docs/review-final-table.md](docs/review-final-table.md) | building `dataset_final.csv` / `.xlsx` |

An automatic extraction is only usable if a human can check it quickly and correct it without
breaking the next run. An edit is never written into the merge output: it goes to
`review_data/overrides/` and is re-applied on top of every later merge.

```
merged rows  +  your corrections  =  what you see  =  what the final table holds
```

## License

MIT — see [LICENSE](LICENSE). Replace the copyright line with your own name or your lab's.
