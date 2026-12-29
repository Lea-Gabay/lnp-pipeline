"""
loader.py
=========
Read the two Excel files and line them up.

Both files are read the same way, so it does not matter which one came from a person and
which from the pipeline:
  * the header row is found by looking for the row that holds 'paper' and 'formulation'
    (hand_extraction.xlsx has a merged banner row above it: 'Nanoparticle
    Characterization', 'Outcomes' ...),
  * column names are normalised and mapped through COLUMN_ALIASES, so 'tumour_volume (t)'
    and 'final_tumour_volume_mm3' are one column,
  * the paper id is normalised, so 10.1016/j.ijpharm.2023.122822 and
    10.1016_j.ijpharm.2023.122822.pdf are the same paper.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path
from typing import Any, Dict, List, Tuple

from field_spec import canon_col, is_null

HEADER_KEYS = {"paper", "formulation"}


def norm_paper(value: Any) -> str:
    """'10.1016_j.ijpharm.2023.122822.pdf' -> '10.1016/j.ijpharm.2023.122822'."""
    s = str(value or "").strip().lower()
    s = re.sub(r"\.pdf$|\.json$|\.xlsx$", "", s)
    s = re.sub(r"^.*/(?=10\.)", "", s)            # drop any folder prefix
    s = s.replace("\\", "/")
    # the first underscore of a DOI-like id stands for the slash
    if "/" not in s and s.startswith("10."):
        s = s.replace("_", "/", 1)
    return s.strip().strip("/")


def _rows_from_xlsx(path: Path, sheet: str | None = None) -> List[List[Any]]:
    import openpyxl
    wb = openpyxl.load_workbook(path, data_only=True, read_only=True)
    ws = wb[sheet] if sheet else wb.worksheets[0]
    return [list(r) for r in ws.values]


def _rows_from_csv(path: Path) -> List[List[Any]]:
    with path.open(newline="", encoding="utf-8-sig") as fh:
        return [list(r) for r in csv.reader(fh)]


def find_header(rows: List[List[Any]], look: int = 10) -> int:
    for i, r in enumerate(rows[:look]):
        cells = {canon_col(c) for c in r if c is not None}
        if HEADER_KEYS <= cells:
            return i
    for i, r in enumerate(rows[:look]):              # fall back: any row naming a paper
        if any(canon_col(c) == "paper" for c in r if c is not None):
            return i
    return 0


def load_sections(path: str | Path, sheet: str | None = None) -> Dict[str, str]:
    """The merged banner row above the header ('Nanoparticle Characterization',
    'Outcomes', ...) mapped onto every column it spans, so the report can group the
    fields the way the workbook does."""
    path = Path(path)
    rows = _rows_from_xlsx(path, sheet) if path.suffix.lower() in (".xlsx", ".xlsm") \
        else _rows_from_csv(path)
    if not rows:
        return {}
    h = find_header(rows)
    if h == 0:
        return {}
    banner = rows[h - 1]
    header = [canon_col(c) if c is not None else "" for c in rows[h]]
    out, current = {}, ""
    for i, col in enumerate(header):
        if i < len(banner) and banner[i] not in (None, ""):
            current = str(banner[i]).strip()
        if col:
            out[col] = current
    return out


def load_table(path: str | Path, sheet: str | None = None) -> Tuple[List[Dict[str, Any]], List[str]]:
    """-> (rows as dicts keyed by canonical column name, column order as written)."""
    path = Path(path)
    rows = _rows_from_xlsx(path, sheet) if path.suffix.lower() in (".xlsx", ".xlsm") \
        else _rows_from_csv(path)
    if not rows:
        return [], []
    h = find_header(rows)
    header = [canon_col(c) if c is not None else "" for c in rows[h]]

    # a duplicated column name would silently overwrite: keep the first, note the rest
    seen, cols = set(), []
    for i, c in enumerate(header):
        if not c or c in seen:
            header[i] = ""
            continue
        seen.add(c)
        cols.append(c)

    out: List[Dict[str, Any]] = []
    for r in rows[h + 1:]:
        rec = {header[i]: (r[i] if i < len(r) else None)
               for i in range(len(header)) if header[i]}
        if is_null(rec.get("paper")) and is_null(rec.get("formulation")):
            continue                                  # blank spacer row
        rec["paper"] = norm_paper(rec.get("paper"))
        out.append(rec)
    return out, cols


def align_columns(gold_cols: List[str], pred_cols: List[str]) -> Dict[str, List[str]]:
    g, p = set(gold_cols), set(pred_cols)
    return {"both": [c for c in gold_cols if c in p],
            "gold_only": [c for c in gold_cols if c not in p],
            "pred_only": [c for c in pred_cols if c not in g]}
