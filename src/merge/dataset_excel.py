"""
dataset_excel.py
================
Writes dataset.xlsx with
    main     the main information, one row per formulation (dataset_schema.MAIN_COLUMNS)
    all      every column of dataset.csv
    columns  what each column means
Both data sheets are Excel tables (filters, banded rows), with a frozen header and the first two columns.
Dose cells with one level ("18") are written as numbers; several levels ("5; 10") stay text.
"""

import re
from typing import List

from dataset_schema import COLUMNS, MAIN_COLUMNS, FormulationRow

DESCRIPTIONS = {
    "role": "test / free_drug / probe / blank / control / reference",
    "is_main": "the formulation the paper is about (test role, most mentioned)",
    "combination": "Monotherapy, or Combination (chemo)therapy when one formulation carries 2+ drugs",
    "size_category": "<10 / 10-100 / 100-200 / >200 nm",
    "pdi_category": "0-0.1 / 0.1-0.2 / 0.2-0.3 / >0.3 (a bound like <0.2 lists the possible bins)",
    "dose_a_mg_kg": "dose of therapeutic_molecule_a in mg/kg; '5; 10' = two dose levels",
    "dose_b_mg_kg": "dose of therapeutic_molecule_b in mg/kg",
    "dose_c_mg_kg": "dose of therapeutic_molecule_c in mg/kg",
    "initial_tumour_volume_mm3": "V0: tumour volume when treatment starts (paper level)",
    "final_tumour_volume_mm3": "latest absolute tumour volume (text, table or figure; figure increments + V0)",
    "tumour_reduction_reported_pct": "tumour reduction written in the text / a table",
    "tumour_reduction_calculated_pct": "tumour reduction calculated from a figure: (1 - V_treated/V_control) x 100",
    "biodist_tumour_value": "tumour accumulation at the LATEST time point (all times in biodist_tumour_all_times)",
    "biodist_tumour_unit": "%ID/g if the paper reports it, else %ID; the same unit for tumour and off-target organs",
    "flags": "implausible values and values from sentences that cite other work (kept, not dropped)",
}


def _cell(col, v):
    if isinstance(v, str) and re.fullmatch(r"dose_[abc]_mg_kg", col) and re.fullmatch(r"-?\d+(\.\d+)?", v):
        return float(v)
    return v


def _sheet(wb, title, cols: List[str], rows: List[dict]):
    from openpyxl.styles import Alignment, Font
    from openpyxl.utils import get_column_letter
    from openpyxl.worksheet.table import Table, TableStyleInfo
    ws = wb.create_sheet(title)
    ws.append(cols)
    for r in rows:
        ws.append([_cell(c, r.get(c)) for c in cols])
    for i, c in enumerate(cols, start=1):
        width = max([len(c)] + [len(str(r.get(c))) for r in rows if r.get(c) is not None][:200])
        ws.column_dimensions[get_column_letter(i)].width = min(max(10, width + 2), 45)
        ws.cell(1, i).font = Font(bold=True)
        ws.cell(1, i).alignment = Alignment(wrap_text=True, vertical="top")
    ws.freeze_panes = "C2"
    if rows:
        ref = f"A1:{get_column_letter(len(cols))}{len(rows) + 1}"
        t = Table(displayName=f"t_{title}", ref=ref)
        t.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
        ws.add_table(t)
    return ws


def write_xlsx(rows: List[dict], path) -> bool:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Font
    except ImportError:
        print("  (dataset.xlsx skipped: pip install openpyxl)")
        return False
    wb = Workbook()
    wb.remove(wb.active)
    _sheet(wb, "main", MAIN_COLUMNS, rows)
    _sheet(wb, "all", COLUMNS, rows)
    ws = wb.create_sheet("columns")
    ws.append(["column", "in main sheet", "type", "meaning"])
    for c in ws[1]:
        c.font = Font(bold=True)
    for c, fld in FormulationRow.model_fields.items():
        typ = str(fld.annotation).replace("typing.", "").replace("Optional[", "").rstrip("]").replace("<class '", "").replace("'>", "")
        meaning = DESCRIPTIONS.get(c) or ("id of the value in trace.json (raw text, source, conversions, flags)"
                                          if c.endswith("_id") else "")
        ws.append([c, "yes" if c in MAIN_COLUMNS else "", typ, meaning])
    for col, w in zip("ABCD", (38, 14, 10, 90)):
        ws.column_dimensions[col].width = w
    ws.freeze_panes = "A2"
    wb.save(path)
    return True
