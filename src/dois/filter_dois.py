"""
Merge literature-search exports (Scopus, Web of Science, PubMed), remove duplicates,
drop papers from journals on a predatory list, and mark the papers you already have.

Usage:
    python filter_dois.py --exports exports_folder --have my_dois.xlsx \
        --predatory The_Predatory_Journals_List_2025.xlsx --out final_dois.xlsx

--exports   folder with the files exported from the databases. Accepted:
            Scopus  CSV export (.csv)
            WoS     "Excel" export (.xls/.xlsx) or "Tab delimited" export (.txt)
            PubMed  "Save > CSV" export (.csv)
--have      file with the DOIs you already have (.xlsx/.csv/.txt). DOIs are found
            anywhere in the file, so the column name doesn't matter.
--predatory the predatory journals list (journal names in column B).

Output sheets:
    Final         non-predatory papers; rows you already have are green
    Predatory     papers removed because their journal is on the list (check these!)
    Summary       counts
"""
import argparse
import re
import sys
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter

DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"'<>,;]+", re.I)
UNDERSCORE_DOI_RE = re.compile(r"(?<![\w/])10\.\d{4,9}_[^\s\"'<>,;/]+", re.I)

# Publishers whose journals are ALL on the predatory list -> flag by DOI prefix,
# so papers are caught even when the journal name is missing or written differently.
PREDATORY_PREFIXES = {
    "10.3389": "Frontiers",
    "10.3390": "MDPI",
    "10.1155": "Hindawi",
    "10.18632": "Impact Journals (Oncotarget/Aging)",
}
# Single journals on the list identified by the start of their DOI
PREDATORY_DOI_STARTS = {
    "10.2147/ijn.": "International Journal of Nanomedicine (Dove)",
}

# Column names used by each database, mapped to our standard names
COLUMN_MAP = {
    "doi": ["DOI", "DI", "Doi"],
    "title": ["Title", "Article Title", "TI", "Document Title"],
    "journal": ["Source title", "Source Title", "SO", "Journal/Book", "Journal", "Publication Title"],
    "year": ["Year", "Publication Year", "PY", "Create Date"],
}


def clean_doi(value):
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return None
    m = DOI_RE.search(str(value))
    if not m:
        return None
    return m.group(0).rstrip(".").lower()


def norm_journal(name):
    if name is None or (isinstance(name, float) and pd.isna(name)):
        return ""
    s = str(name).lower()
    s = re.sub(r"\([^)]*\)", " ", s)          # drop "(AOCRJ)" style abbreviations
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"^the ", "", s.strip())
    return re.sub(r"\s+", " ", s).strip()


def doi_key(d):
    """Compare DOIs in file-name style so '10.1093/nar/gkab1' == '10.1093_nar_gkab1'."""
    return re.sub(r"[^a-z0-9.\-]", "_", d.lower()) if isinstance(d, str) else None


def norm_title(t):
    return re.sub(r"[^a-z0-9]", "", str(t).lower()) if isinstance(t, str) else ""


def read_table(path):
    suf = path.suffix.lower()
    if suf in (".xlsx", ".xls"):
        return pd.read_excel(path, dtype=str)
    if suf == ".csv":
        return pd.read_csv(path, dtype=str, encoding_errors="replace")
    if suf == ".txt":  # WoS tab-delimited
        return pd.read_csv(path, sep="\t", dtype=str, index_col=False,
                           quoting=3, encoding="utf-8-sig", encoding_errors="replace")
    return None


def guess_source(path, df):
    cols = set(df.columns)
    if "Source title" in cols or "EID" in cols:
        return "Scopus"
    if "UT (Unique WOS ID)" in cols or "UT" in cols or "Article Title" in cols:
        return "Web of Science"
    if "PMID" in cols or "Journal/Book" in cols:
        return "PubMed"
    return path.stem


def standardize(df, source):
    out = pd.DataFrame()
    for std, options in COLUMN_MAP.items():
        col = next((c for c in options if c in df.columns), None)
        out[std] = df[col] if col else None
    out["doi"] = out["doi"].map(clean_doi)
    out["year"] = out["year"].astype(str).str.extract(r"(\d{4})")[0]
    out["source"] = source
    return out


def load_exports(folder):
    frames = []
    for p in sorted(Path(folder).iterdir()):
        df = read_table(p)
        if df is None or df.empty:
            continue
        src = guess_source(p, df)
        frames.append(standardize(df, src))
        print(f"  {p.name}: {len(df)} records ({src})")
    if not frames:
        sys.exit("No export files found in " + str(folder))
    return pd.concat(frames, ignore_index=True)


def deduplicate(df):
    df["key"] = df["doi"].fillna("title:" + df["title"].map(norm_title))
    df = df[df["key"] != "title:"]
    grouped = df.groupby("key", sort=False)
    merged = grouped.first()
    merged["source"] = grouped["source"].agg(lambda s: "; ".join(sorted(set(s))))
    return merged.reset_index(drop=True)


def key_to_doi(key):
    """Best guess to turn a file-name style key back into a DOI for display."""
    return key if "/" in key else key.replace("_", "/", 1)


def predatory_reason(doi, journal, pred_names):
    if norm_journal(journal) in pred_names:
        return f"Revista na lista: {journal}"
    if isinstance(doi, str):
        d = doi.lower()
        prefix = d.split("/")[0].split("_")[0]
        if prefix in PREDATORY_PREFIXES:
            return f"Editora {PREDATORY_PREFIXES[prefix]} (DOI {prefix}): todas as revistas dela estao na lista"
        for start, name in PREDATORY_DOI_STARTS.items():
            if doi_key(d).startswith(doi_key(start)):
                return f"Revista na lista: {name} (pelo DOI)"
    return ""


def load_have(path):
    p = Path(path)
    if p.suffix.lower() in (".xlsx", ".xls"):
        sheets = pd.read_excel(p, sheet_name=None, header=None, dtype=str)
        text = " ".join(" ".join(df.fillna("").values.ravel()) for df in sheets.values())
    else:
        text = p.read_text(encoding="utf-8", errors="replace")
    dois = {d.rstrip(".").lower() for d in DOI_RE.findall(text)}
    # Also accept file-name style DOIs: 10.1002_cbdv.202500249(_content.json / .pdf)
    for m in UNDERSCORE_DOI_RE.findall(text):
        d = re.sub(r"(_content)?\.(json|pdf|txt|xml|html?)$", "", m, flags=re.I)
        dois.add(d.rstrip(".").lower())
    return {doi_key(d) for d in dois}


def load_predatory(path):
    wb = load_workbook(path, read_only=True)
    names = set()
    for row in wb.active.iter_rows(values_only=True):
        for v in row:
            if isinstance(v, str) and norm_journal(v):
                names.add(norm_journal(v))
    return names


def write_excel(final, predatory, summary, out):
    cols = ["doi", "title", "journal", "year", "source", "already_have", "reason"]
    headers = ["DOI", "Title", "Journal", "Year", "Found in", "Already have", "Why predatory"]
    with pd.ExcelWriter(out, engine="openpyxl") as xw:
        final[cols].set_axis(headers, axis=1).to_excel(xw, "Final", index=False)
        predatory[cols].set_axis(headers, axis=1).to_excel(xw, "Predatory", index=False)
        summary.to_excel(xw, "Summary", index=False)

    wb = load_workbook(out)
    green = PatternFill("solid", fgColor="C6EFCE")
    for name in ("Final", "Predatory", "Summary"):
        ws = wb[name]
        for c in ws[1]:
            c.font = Font(bold=True)
        ws.freeze_panes = "A2"
        widths = {"A": 32, "B": 70, "C": 40, "D": 8, "E": 26, "F": 13, "G": 60} if name != "Summary" else {"A": 45, "B": 12}
        for col, w in widths.items():
            ws.column_dimensions[col].width = w
        if name != "Summary":
            ws.auto_filter.ref = ws.dimensions
            for row in ws.iter_rows(min_row=2):
                if row[5].value == "Yes":
                    for c in row:
                        c.fill = green
                if row[0].value:
                    row[0].hyperlink = "https://doi.org/" + row[0].value
    wb.save(out)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--exports", required=True)
    ap.add_argument("--have", required=True)
    ap.add_argument("--predatory", required=True)
    ap.add_argument("--out", default="final_dois.xlsx")
    a = ap.parse_args()

    print("Reading exports:")
    raw = load_exports(a.exports)
    papers = deduplicate(raw)
    have = load_have(a.have)
    pred = load_predatory(a.predatory)

    papers["already_have"] = papers["doi"].map(doi_key).isin(have).map({True: "Yes", False: "No"})

    # DOIs you already have that the searches did not find: add them too, so they are checked
    found = set(papers["doi"].map(doi_key).dropna())
    extra = sorted(have - found)
    if extra:
        papers = pd.concat([papers, pd.DataFrame({
            "doi": [key_to_doi(k) for k in extra], "title": None, "journal": None, "year": None,
            "source": "So no teu ficheiro", "already_have": "Yes"})], ignore_index=True)

    papers["reason"] = [predatory_reason(d, j, pred) for d, j in zip(papers["doi"], papers["journal"])]
    is_pred = papers["reason"] != ""
    final = papers[~is_pred].sort_values(["already_have", "year"], ascending=[False, False])
    predatory = papers[is_pred].sort_values(["reason", "journal"])

    summary = pd.DataFrame({
        "Step": ["Records in all exports", "Unique papers (searches + your file, no duplicates)",
                 "Removed: predatory journal", "Final papers", "  of which you already have (green)",
                 "  of which are new", "DOIs in your 'already have' file",
                 "Already-have DOIs that are in a predatory journal",
                 "Already-have DOIs not found by the searches"],
        "Count": [len(raw), len(papers), len(predatory), len(final),
                  (final["already_have"] == "Yes").sum(), (final["already_have"] == "No").sum(),
                  len(have), (predatory["already_have"] == "Yes").sum(), len(extra)],
    })
    write_excel(final, predatory, summary, a.out)
    print(summary.to_string(index=False))
    print("Why papers were removed:")
    print(predatory["reason"].value_counts().head(10).to_string())
    print("Saved", a.out)


if __name__ == "__main__":
    main()