#!/usr/bin/env python3
"""
lipid_report.py - list the lipid-composition entries worth a human eye. Changes nothing.

    python3 lipid_report.py dataset_final.xlsx [-o lipid_review.csv]

WHY THIS IS A REPORT AND NOT A FIX
In 10.7150_thno.80857 the composition reads

    DSPE-PEG : DSPE-PEG-SH : DSPE-PEG-CB[7 : soy lecithin : Cholesterol : DSPE-PEG-CD : PEG-lipo : lecithin

Two things are wrong: 'DSPE-PEG-CB[7' has a broken bracket, and 'PEG-lipo' is a FORMULATION of the
paper, not a lipid. The bracket is fixed automatically (apply_fixes_dec17b, edit 2). Dropping a
component because it also happens to be a formulation name is NOT, and here is why.

Across the 654 papers, 86 components match a formulation name in 66 papers. Most of them are real
lipids that the paper simply named a formulation after:

    DSPC, DOPC, DAPC, SM-102, ALC-0315, DDA-SS-DMA, scFv-PEG-DSPE, DSPE-PEG-CS,
    Span 60, Span 80, Tween 40, Tween 80, lecithin

Deleting those would empty the composition column for papers where it is correct. Only a handful
are genuinely wrong - 'PEG-lipo', 'Lip-HJB', 'SSL-DiR' (formulations) and 'RAP', 'CA4', 'TMX',
'DHA' (drugs). There is no rule separating those from DAPC that I can write and defend, so this
script lists all of them, flags which ones look like a lipid, and leaves the decision to you.

Columns: paper, component, also_a_formulation, looks_like_lipid, full_composition, n_components.
Sort by `looks_like_lipid` = no and work down that list.
"""
import argparse
import csv
import os
import re
import unicodedata

import pandas as pd

LIPID_RX = re.compile(
    r"^(DS|DP|DO|DM|DL|DE|DA|DD|HS|POPC|POPE|SOPC|EPC|MPEG|PEG|CHOL|CHEMS|DC|DOTAP|DOTMA|"
    r"SM-?\d|ALC-?\d|KC2|MC3|C1[0-9]-|9-|SPC|HSPC|HEPC|EPG|PA|PS|PI|PG|PC|PE|sphingo|cerami|"
    r"phosphatidyl|glycero|stearoyl|oleoyl|palmitoyl|myristoyl|arachidoyl|lauroyl|lyso)", re.I)
SURF_RX = re.compile(r"^(tween|span|poloxamer|pluronic|brij|cremophor|solutol|tpgs|labrasol|"
                     r"lecithin|soy|egg|soya|phospholipon|lipoid)", re.I)
LONG_CHEM_RX = re.compile(r"\d,\d-|sn-glycero|-N-\[|-N-\(|polyethylene\s*glycol", re.I)


def norm(s):
    t = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", str(s or "")).strip()
    t = unicodedata.normalize("NFKC", t).lower().replace("\u03bc", "\u00b5")
    t = re.sub(r"[^a-z0-9\u00b5@+]", "", t)
    return t[:-1] if len(t) > 3 and t.endswith("s") else t


def looks_like_lipid(name):
    return bool(LIPID_RX.match(name) or SURF_RX.match(name) or LONG_CHEM_RX.search(name))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("dataset")
    ap.add_argument("-o", "--output", default="lipid_review.csv")
    a = ap.parse_args()
    xl = pd.ExcelFile(a.dataset)
    sheet = "all" if "all" in xl.sheet_names else xl.sheet_names[0]
    df = xl.parse(sheet).astype(object)
    df = df.where(pd.notna(df), None)

    out = []
    for paper, g in df.groupby("paper"):
        lc = next((x for x in g["paper_lipid_composition"].tolist() if x), None)
        if not lc:
            continue
        parts = [p.strip() for p in str(lc).split(":") if p.strip()]
        fkeys = {norm(x): str(x) for x in g["formulation"].tolist() if x}
        for p in parts:
            unbalanced = p.count("[") != p.count("]") or p.count("(") != p.count(")")
            match = fkeys.get(norm(p))
            if not match and not unbalanced:
                continue
            out.append({"paper": paper, "component": p,
                        "also_a_formulation": match or "",
                        "unbalanced_bracket": "yes" if unbalanced else "",
                        "looks_like_lipid": "yes" if looks_like_lipid(p) else "no",
                        "full_composition": str(lc)[:300], "n_components": len(parts)})

    suspect = [r for r in out if r["looks_like_lipid"] == "no" and r["also_a_formulation"]]
    broken = [r for r in out if r["unbalanced_bracket"]]
    print(f"{len(out)} entries worth a look, in {len({r['paper'] for r in out})} papers")
    print(f"   {len(broken)} with a broken bracket   -> fixed automatically by apply_fixes_dec17b")
    print(f"   {len(out) - len(suspect) - len(broken) + len([r for r in broken if r['also_a_formulation']])}"
          f" that look like real lipids sharing a name with a formulation -> probably fine")
    print(f"   {len(suspect)} that do NOT look like a lipid -> CHECK THESE\n")
    print(f"   {'paper':<30}{'component':<26}{'also a formulation':<26}")
    for r in sorted(suspect, key=lambda r: r["paper"])[:60]:
        print(f"   {r['paper'][:28]:<30}{r['component'][:24]:<26}{r['also_a_formulation'][:24]:<26}")

    with open(a.output, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["paper", "component", "also_a_formulation",
                                           "unbalanced_bracket", "looks_like_lipid",
                                           "full_composition", "n_components"])
        w.writeheader()
        w.writerows(sorted(out, key=lambda r: (r["looks_like_lipid"], r["paper"])))
    print(f"\nwrote {a.output}  ({len(out)} rows)")


if __name__ == "__main__":
    main()
