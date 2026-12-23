#!/usr/bin/env python3
"""
clean_dataset.py - split the dataset into the rows you work with and the rows you don't.

    python3 clean_dataset.py dataset_final.xlsx [-o dataset_clean.xlsx]
    python3 clean_dataset.py dataset.csv

Writes ONE workbook with three sheets. Nothing is deleted - every row is still in `all`.

    clean      rows that carry at least one real measurement       -> the sheet to work in
    excluded   rows that do not, each with the reason              -> the sheet to spot-check
    all        everything, unchanged                               -> the audit trail

WHY NOT A BLACKLIST OF NAMES
A 'Ca^2 +' row is obviously not a liposome, and the tempting fix is to drop rows whose name looks
like an ion, a salt or a buffer. Tested against the 6,246-row dataset, that rule deletes real data:
  CA-4   is Combretastatin A-4, a vascular-disrupting drug - 48.72 % tumour reduction
  MGF    carries a 53.57 % reduction
  N2     has a size, a zeta and an EE: it is a formulation code, not nitrogen
  PBS and Saline are 245 rows of CONTROL groups, and they hold the control tumour volume that
         every tumour reduction in that paper is calculated against. Deleting them is worse than
         keeping Ca^2 +.
Three of nine name matches were wrong. So the rule here is not what a row is CALLED but what it
CARRIES: a row with no size, zeta, PDI, EE, DL, dose, tumour, IC50 or biodistribution value is not
a sample, whatever its name. 'Ca^2 +' is excluded because it holds nothing - and CA-4 survives.

MEASURED on the 654-paper dataset: 5,009 clean / 1,237 excluded, 647 papers keep rows,
244 of 245 PBS/Saline control rows kept, 0 control rows holding a tumour volume excluded.
"""
import argparse
import collections
import os
import sys

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from row_cleanup import mark_row_status

REASON = {
    "phantom": "no measured value anywhere in the row",
    "paper_has_no_values": "NOTHING was extracted for this whole paper - check the PDF / re-run",
    "in_vitro_only": "only cell-culture numbers, no animal data",
    "no_value_mentioned_often": "named in the text many times but never with a value",
    "treatment_not_a_formulation": "a treatment (irradiation, surgery...), not a nanoparticle",
    "dose_label_not_a_formulation": "a dose label read as a sample name",
}


def load(path):
    if str(path).lower().endswith((".csv", ".tsv")):
        df = pd.read_csv(path, sep="\t" if str(path).lower().endswith(".tsv") else ",")
    else:
        xl = pd.ExcelFile(path)
        sheet = "all" if "all" in xl.sheet_names else xl.sheet_names[0]
        df = xl.parse(sheet)
    return df.astype(object).where(pd.notna(df), None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    ap.add_argument("-o", "--output", default=None)
    ap.add_argument("--recompute", action="store_true",
                    help="recompute row_status even when the column is already there")
    a = ap.parse_args()

    df = load(a.dataset)
    rows = df.to_dict("records")
    if a.recompute or "row_status" not in df.columns or all(r.get("row_status") is None for r in rows):
        by_paper = collections.defaultdict(list)
        for r in rows:
            by_paper[r.get("paper")].append(r)
        for rs in by_paper.values():
            mark_row_status(rs)
        print("row_status computed here (the merge did not write it)")
    else:
        print("row_status taken from the file")

    for r in rows:
        r["excluded_because"] = REASON.get(r.get("row_status"), r.get("row_status"))
    keep = [r for r in rows if not r.get("row_status")]
    drop = [r for r in rows if r.get("row_status")]

    papers = {r.get("paper") for r in rows}
    kept_papers = {r.get("paper") for r in keep}
    print(f"\n  all       {len(rows):>5} rows   {len(papers):>4} papers")
    print(f"  clean     {len(keep):>5} rows   {len(kept_papers):>4} papers")
    print(f"  excluded  {len(drop):>5} rows\n")
    for status, n in collections.Counter(r["row_status"] for r in drop).most_common():
        print(f"     {status:<30}{n:>5}   {REASON.get(status, '')}")

    empty = sorted(papers - kept_papers)
    if empty:
        print(f"\n  !! {len(empty)} paper(s) keep NO clean row - look at these by hand:")
        for p in empty:
            print(f"       {p}")

    out = a.output or os.path.splitext(a.dataset)[0].replace("_final", "") + "_clean.xlsx"
    cols = [c for c in df.columns] + ["row_status", "excluded_because"]
    cols = list(dict.fromkeys(cols))
    with pd.ExcelWriter(out, engine="openpyxl") as w:
        pd.DataFrame(keep)[[c for c in cols if c != "excluded_because"]].to_excel(
            w, sheet_name="clean", index=False)
        pd.DataFrame(drop)[cols].to_excel(w, sheet_name="excluded", index=False)
        pd.DataFrame(rows)[cols].to_excel(w, sheet_name="all", index=False)
    print(f"\nwrote {out}  (sheets: clean / excluded / all)")


if __name__ == "__main__":
    main()
