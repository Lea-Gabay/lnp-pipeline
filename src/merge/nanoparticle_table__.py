"""
NanoparticleTableExtractor (v2)
===============================
Extracts formulation-level characterization data (size, PDI, zeta potential,
encapsulation efficiency, drug loading) from parsed-PDF "Table" blocks.

Improvements over v1
--------------------
* Label columns are auto-detected (not only row_indexes[0]); the "Sample /
  Formulation" column becomes `formulation`, the others go to `context`
  (e.g. Methodology = REV).
* Units are read from the header "(nm)", "[mV]", "%", from the cell itself
  ("105 ± 7 nm"), or fall back to a per-parameter default.
* Cells are parsed: raw, value, sd, min/max (ranges), unit.
* Merged cells (empty = same as above), group-header rows, multi-row headers
  and duplicated parameter columns are handled.
* Both orientations: parameters in columns ("wide") or in rows ("long").
* flatten_records() gives rows named like the paragraph pipeline
  (size_nm, pdi, zeta_potential_mv, encapsulation_efficiency_pct, ...).

Usage:
    python nanoparticle_table_.py <doc_content.json> [--raw]
"""

import json
import re
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Any, Dict, List, Optional

# ---------------------------------------------------------------------------
# 1. HEADER PATTERNS (order matters: specific first, generic "size" last)
# ---------------------------------------------------------------------------

HEADER_PATTERNS: "OrderedDict[str, re.Pattern]" = OrderedDict(
    (k, re.compile(p, re.I | re.X))
    for k, p in [
        ("pdi", r"""\bPDI\b | polydispersity(?:\s*index)?"""),
        ("zeta", r"""zeta[\s\-]*potential | ζ[\s\-]*potential | surface\s*charge
                     | \bzp\b | \bζ\b"""),
        ("ee", r"""encapsulation\s*efficienc(?:y|ies) | entrapment\s*efficienc(?:y|ies)
                   | efficienc(?:y|ies)\s+of\s+(?:encapsulation|entrapment)
                   | \bEE\b | \bEE%
                   | drug\s*loading\s*efficienc(?:y|ies) | loading\s*efficienc(?:y|ies)
                   | encapsulation\s*(?:rate|ratio)"""),
        ("dl", r"""drug\s*loading | loading\s*capacity | \bDL\b | \bLC\b"""),
        ("size", r"""particle\s*size | hydrodynamic\s*(?:size|diamete(?:r|rs))
                     | (?:mean|average|z-?average)\s*(?:size|diamete(?:r|rs))
                     | diamete(?:r|rs) | \bsize\b | \bd\.?\s*h\b | \bd_h\b | dₕ
                     | \bz-?average\b"""),
    ]
)

# output name used by the paragraph pipeline (PARAM_META keys)
PIPELINE_NAME = {
    "size": "size_nm",
    "pdi": "pdi",
    "zeta": "zeta_potential_mv",
    "ee": "encapsulation_efficiency_pct",
    "dl": "drug_loading_pct",
}

DEFAULT_UNIT = {"size": "nm", "pdi": None, "zeta": "mV", "ee": "%", "dl": "%"}

# header of the column that holds the formulation / sample name
FORMULATION_HINT = re.compile(
    r"\b(?:samples?|formulations?|codes?|names?|nanoparticles?|liposomes?|"
    r"groups?|batch(?:es)?|systems?|MBs?|NPs?|LNPs?)\b",
    re.I,
)

SIZE_TYPE_RX = OrderedDict([
    ("DLS", re.compile(r"\bDLS\b|dynamic\s+light", re.I)),
    ("z-average", re.compile(r"z-?average", re.I)),
    ("hydrodynamic", re.compile(r"hydrodynamic|\bd\.?\s*h\b|d_h|dₕ", re.I)),
    ("TEM", re.compile(r"\bTEM\b", re.I)),
    ("SEM", re.compile(r"\bSEM\b", re.I)),
])

KNOWN_UNIT = re.compile(r"^(?:d\.?\s*)?nm$|^[µμu]m$|^mV$|^%$|^mg\s*/\s*m[lL]$|^µg\s*/\s*m[lL]$",
                        re.I)
UNIT_TOKEN = re.compile(r"(?<![A-Za-z])((?:d\.?\s*)?nm|[µμ]m|mV|%)(?![A-Za-z])", re.I)
BRACKET_RX = re.compile(r"[\(\[]\s*([^()\[\]]{1,15}?)\s*[\)\]]")


# ---------------------------------------------------------------------------
# 2. SMALL HELPERS
# ---------------------------------------------------------------------------

def _clean(cell: Optional[str]) -> str:
    if cell is None:
        return ""
    t = str(cell).replace("\u2212", "-").replace("\u2013", "-").replace("\u2014", "-")
    t = t.replace("\u03bc", "\u00b5")
    return re.sub(r"\s+", " ", t).strip()


def _norm_unit(u: Optional[str]) -> Optional[str]:
    if not u:
        return None
    u = u.strip()
    low = u.lower().replace(" ", "")
    if low in ("nm", "d.nm", "dnm"):
        return "nm"
    if low in ("um", "\u00b5m"):
        return "\u00b5m"
    if low == "mv":
        return "mV"
    return u


def _to_float(s: str) -> Optional[float]:
    s = s.strip()
    if re.fullmatch(r"[-+]?\d{1,3}(?:,\d{3})+(?:\.\d+)?", s):   # 1,100 -> thousands
        s = s.replace(",", "")
    else:
        s = s.replace(",", ".")                                    # 0,21 -> decimal
    try:
        return float(s)
    except ValueError:
        return None


def identify_column_type(header_text: str) -> Optional[str]:
    text = _clean(header_text)
    if not text:
        return None
    for label, rx in HEADER_PATTERNS.items():
        if rx.search(text):
            return label
    return None


def unit_from_header(header_text: str, param: str) -> Optional[str]:
    """(nm) / [mV] / 'Size, nm' / '%'  ->  normalised unit, else default."""
    text = _clean(header_text)
    for m in BRACKET_RX.finditer(text):
        cand = m.group(1).strip()
        if KNOWN_UNIT.match(cand):
            return _norm_unit(cand)
    if "%" in text:                      # also handles truncated "Entrapment efficiency (%"
        return "%"
    m = UNIT_TOKEN.search(text)
    if m:
        return _norm_unit(m.group(1))
    return DEFAULT_UNIT.get(param)


def size_type_from_header(header_text: str) -> Optional[str]:
    for name, rx in SIZE_TYPE_RX.items():
        if rx.search(header_text):
            return name
    return None


_NUM = r"[-+]?\d+(?:[.,]\d+)?"
_UNIT_TAIL = r"(?P<unit>[A-Za-z\u00b5%°][\w/.%\u00b5·]*)?"
RANGE_RX = re.compile(
    rf"^\s*(?P<a>\d+(?:[.,]\d+)?)\s*(?:-|to)\s*(?P<b>\d+(?:[.,]\d+)?)\s*{_UNIT_TAIL}\s*$", re.I)
VALUE_RX = re.compile(
    rf"^\s*(?P<v>{_NUM})\s*(?:(?:±|\+/-|\+-|\u00b1)\s*(?P<sd>\d+(?:[.,]\d+)?))?\s*{_UNIT_TAIL}\s*$")


def parse_cell(raw: Optional[str], header_unit: Optional[str] = None) -> Dict[str, Any]:
    text = _clean(raw)
    out: Dict[str, Any] = {"raw": text, "value": None, "sd": None,
                           "min": None, "max": None, "unit": header_unit}
    if not text:
        return out
    text_n = text.replace("+/-", "±")

    m = RANGE_RX.match(text_n)
    if m:
        a, b = _to_float(m.group("a")), _to_float(m.group("b"))
        out.update(min=a, max=b)
        if m.group("unit"):
            out["unit"] = _norm_unit(m.group("unit"))
        return out

    m = VALUE_RX.match(text_n)
    if m:
        out["value"] = _to_float(m.group("v"))
        if m.group("sd"):
            out["sd"] = _to_float(m.group("sd"))
        if m.group("unit"):
            out["unit"] = _norm_unit(m.group("unit"))   # unit written in the cell wins
    return out


def _unique_key(param: str, used) -> str:
    if param not in used:
        return param
    i = 2
    while f"{param}_{i}" in used:
        i += 1
    return f"{param}_{i}"


# ---------------------------------------------------------------------------
# 3. HEADER / LABEL COMBINATION
# ---------------------------------------------------------------------------

def _combine_header_rows(grid, header_rows, n_cols, label_cols) -> List[str]:
    """Join multi-row headers per column; forward-fill spanning cells on
    multi-row headers (e.g. 'Size (nm)' spanning 'Blank | Loaded')."""
    rows = []
    for r in header_rows:
        if r >= len(grid):
            continue
        row = [_clean(grid[r][c]) if c < len(grid[r]) else "" for c in range(n_cols)]
        if len(header_rows) > 1:
            last = ""
            for c in range(n_cols):
                if c in label_cols:
                    continue
                if row[c]:
                    last = row[c]
                else:
                    row[c] = last
        rows.append(row)
    combined = []
    for c in range(n_cols):
        parts = []
        for row in rows:
            if row[c] and row[c] not in parts:
                parts.append(row[c])
        combined.append(" ".join(parts).strip())
    return combined


def _is_mostly_text(grid, col, header_rows) -> bool:
    vals = [_clean(r[col]) for i, r in enumerate(grid)
            if i not in header_rows and col < len(r) and _clean(r[col])]
    if not vals:
        return False
    numeric = sum(1 for v in vals if VALUE_RX.match(v) or RANGE_RX.match(v))
    return numeric / len(vals) < 0.5


# ---------------------------------------------------------------------------
# 4. CORE: ONE TABLE BLOCK -> RECORDS
# ---------------------------------------------------------------------------

def extract_table_block(table_block: Dict[str, Any]) -> List[Dict[str, Any]]:
    grid: List[List[str]] = table_block.get("block") or []
    if not grid:
        return []

    header_rows: List[int] = list(table_block.get("column_headers") or [0])
    parser_label_cols: List[int] = list(table_block.get("row_indexes") or [])
    n_cols = max(len(r) for r in grid)

    meta = {
        "table_number": table_block.get("number"),
        "caption": _clean(table_block.get("caption") or ""),
        "filepath": table_block.get("filepath"),
        "page": table_block.get("page"),
    }

    # --- first pass: which columns look like parameters? -------------------
    prelim_headers = _combine_header_rows(grid, header_rows, n_cols, set(parser_label_cols))
    header_hits = sum(1 for h in prelim_headers if identify_column_type(h))

    # first-column / label-column text hits (long orientation test)
    label_probe = parser_label_cols or [0]
    label_texts = [
        _clean(" ".join(grid[r][c] for c in label_probe if c < len(grid[r])))
        for r in range(len(grid)) if r not in header_rows
    ]
    label_hits = sum(1 for t in label_texts if identify_column_type(t))

    if header_hits == 0 and label_hits == 0:
        return []                                  # not a characterization table

    if header_hits >= label_hits:
        return _extract_wide(grid, header_rows, parser_label_cols, n_cols, meta)
    return _extract_long(grid, header_rows, parser_label_cols, n_cols, meta)


# ---- wide: parameters in columns, formulations in rows --------------------

def _extract_wide(grid, header_rows, parser_label_cols, n_cols, meta):
    headers = _combine_header_rows(grid, header_rows, n_cols, set(parser_label_cols))

    # parameter columns (by header). Duplicates kept as size, size_2, ...
    col_to_key: Dict[int, str] = {}
    col_to_param: Dict[int, str] = {}
    for c, h in enumerate(headers):
        p = identify_column_type(h)
        if p:
            col_to_key[c] = _unique_key(p, col_to_key.values())
            col_to_param[c] = p
    param_cols = set(col_to_key)

    # label columns: parser-provided OR non-parameter text columns
    label_cols = [
        c for c in range(n_cols)
        if c not in param_cols and (c in parser_label_cols or _is_mostly_text(grid, c, header_rows))
    ]
    if not label_cols:
        label_cols = [c for c in range(n_cols) if c not in param_cols][:1]

    # which label column holds the formulation/sample name?
    form_col = None
    for c in reversed(label_cols):
        if FORMULATION_HINT.search(headers[c] or ""):
            form_col = c
            break
    if form_col is None and label_cols:
        form_col = label_cols[-1]

    records: List[Dict[str, Any]] = []
    last_label: Dict[int, str] = {}
    group: Optional[str] = None

    for r, row in enumerate(grid):
        if r in header_rows:
            continue
        cells = [_clean(row[c]) if c < len(row) else "" for c in range(n_cols)]
        has_param_value = any(cells[c] for c in param_cols)

        # group-header row: a single non-empty cell and no parameter values
        nonempty = [c for c, v in enumerate(cells) if v]
        if nonempty and not has_param_value and len(nonempty) == 1:
            group = cells[nonempty[0]]
            continue
        if not has_param_value:
            continue

        # merged / blank label cells -> forward fill (never the formulation col)
        for c in label_cols:
            if cells[c]:
                last_label[c] = cells[c]
            elif c != form_col and c in last_label:
                cells[c] = last_label[c]

        formulation = cells[form_col] if form_col is not None else ""
        context = {headers[c] or f"col{c}": cells[c]
                   for c in label_cols if c != form_col and cells[c]}
        if group:
            context["group"] = group
        if not formulation:
            formulation = " | ".join(context.values()) or f"row_{r}"

        rec: Dict[str, Any] = {"formulation": formulation, "context": context}
        for c, key in col_to_key.items():
            param = col_to_param[c]
            cell = parse_cell(cells[c], unit_from_header(headers[c], param))
            cell["header"] = headers[c]
            if param == "size":
                cell["type"] = size_type_from_header(headers[c])
            rec[key] = cell
        rec.update(meta)
        records.append(rec)
    return records


# ---- long: parameters in rows, formulations in columns ---------------------

def _extract_long(grid, header_rows, parser_label_cols, n_cols, meta):
    label_cols = parser_label_cols or [0]
    headers = _combine_header_rows(grid, header_rows, n_cols, set(label_cols))
    form_cols = [c for c in range(n_cols) if c not in label_cols and headers[c]]

    records_by_col: Dict[int, Dict[str, Any]] = {
        c: {"formulation": headers[c], "context": {}} for c in form_cols
    }

    for r, row in enumerate(grid):
        if r in header_rows:
            continue
        label = _clean(" ".join(_clean(row[c]) for c in label_cols if c < len(row)))
        param = identify_column_type(label)
        if not param:
            continue
        unit = unit_from_header(label, param)
        for c in form_cols:
            rec = records_by_col[c]
            key = _unique_key(param, rec.keys())
            cell = parse_cell(row[c] if c < len(row) else "", unit)
            cell["header"] = label
            if param == "size":
                cell["type"] = size_type_from_header(label)
            rec[key] = cell

    records = []
    for rec in records_by_col.values():
        rec.update(meta)
        records.append(rec)
    return records


# ---------------------------------------------------------------------------
# 5. DOCUMENT-LEVEL ENTRY POINTS
# ---------------------------------------------------------------------------

def extract_tables_from_doc(doc_json_path: str) -> List[Dict[str, Any]]:
    data = json.loads(Path(doc_json_path).read_text(encoding="utf-8"))
    out: List[Dict[str, Any]] = []
    for block in data.get("blocks", []):
        if str(block.get("type", "")).lower() != "table":
            continue
        out.extend(extract_table_block(block))
    return out


def flatten_records(records: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """One row per (formulation, parameter), named like the paragraph pipeline."""
    rows = []
    for rec in records:
        for key, val in rec.items():
            if not isinstance(val, dict) or "raw" not in val:
                continue
            base = re.sub(r"_\d+$", "", key)
            if base not in PIPELINE_NAME or not val["raw"]:
                continue
            rows.append({
                "parameter_name": PIPELINE_NAME[base],
                "value": val["value"] if val["value"] is not None else val["raw"],
                "sd": val["sd"],
                "min": val["min"],
                "max": val["max"],
                "unit": val["unit"],
                "type": val.get("type"),
                "sample_code": rec["formulation"],
                "context": rec["context"],
                "raw": val["raw"],
                "page": rec.get("page"),
                "table_number": rec.get("table_number"),
                "source": "table",
            })
    return rows


# ---------------------------------------------------------------------------
# 6. BIODISTRIBUTION TABLES (organs x formulations x time)
#    Uses: organ names in headers/labels, TIME from header rows / label cells /
#    caption, UNIT (%ID/g ...) from caption / headers.
# ---------------------------------------------------------------------------

ORGAN_ALTS = OrderedDict([
    ("blood", r"blood|plasma|serum"),
    ("brain", r"brain"),
    ("heart", r"heart|cardiac"),
    ("kidney", r"kidney|renal"),
    ("liver", r"liver|hepatic"),
    ("lung", r"lung|pulmonary"),
    ("spleen", r"spleen|splenic"),
    ("thyroid", r"thyroid(?:\s+gland)?"),
    ("tumour", r"tumou?r"),
    ("intestine", r"(?:small\s+|large\s+)?intestine|gut|colon"),
    ("stomach", r"stomach"),
    ("muscle", r"muscle"),
    ("bone marrow", r"bone\s+marrow"),
    ("bone", r"bone|femur"),
    ("pancreas", r"pancreas"),
    ("skin", r"skin"),
    ("bladder", r"bladder"),
    ("thymus", r"thymus"),
    ("lymph node", r"lymph\s+nodes?"),
    ("adrenal", r"adrenals?(?:\s+gland)?"),
    ("fat", r"fat|adipose"),
    ("uterus", r"uterus"),
    ("ovary", r"ovary|ovaries"),
])
ORGAN_RX = [(name, re.compile(rf"^(?:{alts})s?$", re.I)) for name, alts in ORGAN_ALTS.items()]

BIO_UNIT_RX = [
    (re.compile(r"%\s*ID\s*/\s*g|%\s*ID\s*per\s*g|%\s*injected\s*dose\s*(?:per|/)\s*gram"
                r"|%\s*dose\s*/\s*g|\bID\s*/\s*g", re.I), "%ID/g"),
    (re.compile(r"%\s*ID\s*/\s*(?:organ|tissue)", re.I), "%ID/organ"),
    (re.compile(r"%\s*ID\b|%\s*injected\s*dose", re.I), "%ID"),
    (re.compile(r"[µu]g\s*/\s*g", re.I), "µg/g"),
    (re.compile(r"ng\s*/\s*g", re.I), "ng/g"),
    (re.compile(r"mg\s*/\s*g", re.I), "mg/g"),
]

TIME_RX = re.compile(
    r"(?<![\w.])(\d+(?:\.\d+)?)\s*(h(?:ou)?rs?|h|min(?:ute)?s?|d(?:ay)?s?|w(?:ee)?ks?)(?![A-Za-z])",
    re.I)
TIME_HDR = re.compile(r"\btime\b|time\s*point|post[-\s]*inj", re.I)
_TIME_NOISE = re.compile(r"post[-\s]*inj\w*|p\.?i\.?|after|injection|time|point|[\s:,()\-]+", re.I)


def identify_organ(text: str) -> Optional[str]:
    t = re.sub(r"[\(\[].*?[\)\]]", "", _clean(text))
    t = re.sub(r"%\s*ID\s*/?\s*g?", "", t, flags=re.I).strip(" ,:*")
    if not t or len(t) > 25:
        return None
    for name, rx in ORGAN_RX:
        if rx.match(t):
            return name
    return None


def _find_bio_unit(texts: List[str]) -> Optional[str]:
    for t in texts:
        t = _clean(t)
        for rx, unit in BIO_UNIT_RX:
            if rx.search(t):
                return unit
    return None


def find_time(text: str) -> Optional[Dict[str, Any]]:
    m = TIME_RX.search(_clean(text))
    if not m:
        return None
    u = m.group(2).lower()
    val = float(m.group(1))
    if u.startswith("h"):
        hours = val
    elif u.startswith("m"):
        hours = val / 60.0
    elif u.startswith("d"):
        hours = val * 24.0
    else:
        hours = val * 168.0
    return {"label": _clean(m.group(0)), "hours": hours, "span": m.span()}


def _time_only(text: str) -> Optional[Dict[str, Any]]:
    """'1h', '24 h post-injection' -> time; 'HSLN 1h' -> None (has other text)."""
    text = _clean(text)
    t = find_time(text)
    if not t:
        return None
    s, e = t["span"]
    return t if not _TIME_NOISE.sub("", text[:s] + text[e:]) else None


def _strip_time(text: str) -> str:
    text = _clean(text)
    t = find_time(text)
    if not t:
        return text
    s, e = t["span"]
    return _clean((text[:s] + " " + text[e:]).strip(" ,:-()"))


def _time_from_cell(cell: str, header: str) -> Optional[Dict[str, Any]]:
    """Label cell of a 'Time (h)' column: '1h' or just '1' (unit from header, default h)."""
    t = find_time(cell)
    if t:
        return t
    m = re.fullmatch(r"\d+(?:\.\d+)?", _clean(cell))
    if not m:
        return None
    hu = re.search(r"\b(min(?:ute)?s?|h(?:ou)?rs?|h|d(?:ay)?s?)\b", header or "", re.I)
    return find_time(f"{cell}{hu.group(1) if hu else 'h'}")


def _caption_times(caption: str) -> List[Dict[str, Any]]:
    cap = re.sub(r"^\s*(?:table|tab\.?)\s*\d+[.:]?", "", _clean(caption), flags=re.I)
    # "at 1, 2, and 4h" / "1-4 h" is a list of time points, not one -> ambiguous
    if re.search(r"\d\s*(?:,|and|&|/|-|to)\s*\d", cap):
        return []
    return [t for t in [find_time(cap)] if t]


def _bio_row(organ_raw, organ, cell, unit, formulation, time, ctx, meta):
    return {
        "parameter_name": "biodistribution",
        "organ": organ,
        "organ_raw": organ_raw,
        "value": cell["value"] if cell["value"] is not None else cell["raw"],
        "sd": cell["sd"],
        "unit": cell["unit"] if (cell["unit"] and cell["unit"] != unit and cell["value"] is not None
                                 and unit is None) else unit,
        "sample_code": formulation,
        "time": time["label"] if time else None,
        "time_hours": time["hours"] if time else None,
        "context": ctx,
        "raw": cell["raw"],
        "page": meta.get("page"),
        "table_number": meta.get("table_number"),
        "caption": meta.get("caption"),
        "source": "table",
    }


def _bio_wide(grid, n_cols, meta):
    """Organs in columns. A row with >=3 organ names starts (or restarts) a block;
    non-organ cells in that row give the time ('1h') -> context for rows below."""
    caption = meta.get("caption") or ""
    cap_unit = _find_bio_unit([caption])
    cap_times = _caption_times(caption)

    out: List[Dict[str, Any]] = []
    cur_map: Optional[Dict[int, str]] = None
    cur_headers: List[str] = []
    cur_time = None
    time_col = None
    cur_unit = cap_unit
    group = None

    for row in grid:
        cells = [_clean(row[c]) if c < len(row) else "" for c in range(n_cols)]
        omap = {c: identify_organ(t) for c, t in enumerate(cells) if t and identify_organ(t)}

        if len(omap) >= 3:                                   # (sub-)header row
            cur_map, cur_headers = omap, cells
            cur_time, time_col, group = None, None, None
            others = [cells[c] for c in range(n_cols) if c not in omap and cells[c]]
            for c in range(n_cols):
                if c in omap or not cells[c]:
                    continue
                t = _time_only(cells[c])
                if t:
                    cur_time = t
                elif TIME_HDR.search(cells[c]):
                    time_col = c
            cur_unit = _find_bio_unit([cells[c] for c in omap] + others) or cap_unit
            continue

        if cur_map is None:
            continue
        nonempty = [c for c, v in enumerate(cells) if v]
        if not any(cells[c] for c in cur_map):               # stray group / time row
            if len(nonempty) == 1:
                t = _time_only(cells[nonempty[0]])
                if t:
                    cur_time = t
                else:
                    group = cells[nonempty[0]]
            continue

        row_time, formulation, ctx = cur_time, None, {}
        for c in range(n_cols):
            if c in cur_map or not cells[c]:
                continue
            if c == time_col:
                row_time = _time_from_cell(cells[c], cur_headers[c]) or row_time
            elif formulation is None:
                formulation = cells[c]
            else:
                ctx[cur_headers[c] or f"col{c}"] = cells[c]
        if formulation and not row_time and find_time(formulation):
            row_time = find_time(formulation)
            formulation = _strip_time(formulation)
        if not row_time and len(cap_times) == 1:
            row_time = cap_times[0]
        if group:
            ctx["group"] = group
        formulation = formulation or " | ".join(ctx.values()) or "unknown"

        for c, organ in cur_map.items():
            if not cells[c]:
                continue
            unit = _find_bio_unit([cur_headers[c]]) or cur_unit
            out.append(_bio_row(cur_headers[c], organ, parse_cell(cells[c], unit),
                                unit, formulation, row_time, ctx, meta))
    return out


def _bio_long(grid, n_cols, meta):
    """Organs in rows; header row(s) hold formulation (and maybe time) per column."""
    caption = meta.get("caption") or ""
    cap_unit = _find_bio_unit([caption])
    cap_times = _caption_times(caption)

    def cells_of(row):
        return [_clean(row[c]) if c < len(row) else "" for c in range(n_cols)]

    hits = [sum(1 for row in grid if identify_organ(cells_of(row)[c] or "")) for c in range(n_cols)]
    label_col = max(range(n_cols), key=lambda c: hits[c])
    first = next((i for i, row in enumerate(grid) if identify_organ(cells_of(row)[label_col])), None)
    if first is None:
        return []

    header_rows = [cells_of(grid[i]) for i in range(first) if any(cells_of(grid[i]))]
    if len(header_rows) > 1:                                  # spanning cells
        for row in header_rows:
            last = ""
            for c in range(n_cols):
                if c == label_col:
                    continue
                if row[c]:
                    last = row[c]
                else:
                    row[c] = last

    col_form: Dict[int, str] = {}
    col_time: Dict[int, Optional[Dict[str, Any]]] = {}
    for c in range(n_cols):
        if c == label_col:
            continue
        parts, t = [], None
        for row in header_rows:
            txt = row[c]
            if not txt:
                continue
            to = _time_only(txt)
            if to:
                t = to
                continue
            ft = find_time(txt)
            if ft:
                t, txt = ft, _strip_time(txt)
            if txt and txt not in parts:
                parts.append(txt)
        if parts or t:
            col_form[c] = " ".join(parts) or f"col{c}"
            col_time[c] = t

    unit_all = _find_bio_unit([cells for row in header_rows for cells in row]
                              + [cells_of(grid[i])[label_col] for i in range(first)]) or cap_unit

    out: List[Dict[str, Any]] = []
    row_time = None
    for i in range(first, len(grid)):
        cells = cells_of(grid[i])
        organ = identify_organ(cells[label_col])
        if not organ:
            nonempty = [c for c, v in enumerate(cells) if v]
            if len(nonempty) == 1:
                t = _time_only(cells[nonempty[0]])
                if t:
                    row_time = t
            continue
        unit = _find_bio_unit([cells[label_col]]) or unit_all
        for c, form in col_form.items():
            if not cells[c]:
                continue
            t = col_time.get(c) or row_time or (cap_times[0] if len(cap_times) == 1 else None)
            out.append(_bio_row(cells[label_col], organ, parse_cell(cells[c], unit),
                                unit, form, t, {}, meta))
    return out


def extract_biodistribution_block(table_block: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Flat rows: one per (sample_code, time, organ). Empty list if not a
    biodistribution table (needs >=3 organ names in a header row or label column)."""
    grid = table_block.get("block") or []
    if not grid:
        return []
    n_cols = max(len(r) for r in grid)
    meta = {
        "table_number": table_block.get("number"),
        "caption": _clean(table_block.get("caption") or ""),
        "filepath": table_block.get("filepath"),
        "page": table_block.get("page"),
    }
    cells = [[_clean(r[c]) if c < len(r) else "" for c in range(n_cols)] for r in grid]
    wide = any(sum(1 for t in row if t and identify_organ(t)) >= 3 for row in cells)
    long_ = any(sum(1 for row in cells if row[c] and identify_organ(row[c])) >= 3
                for c in range(n_cols))
    if wide:
        return _bio_wide(grid, n_cols, meta)
    if long_:
        return _bio_long(grid, n_cols, meta)
    return []


def extract_all_from_doc(doc_json_path: str, flat: bool = True) -> Dict[str, List[Dict[str, Any]]]:
    """Every Table block -> biodistribution rows OR characterization records."""
    data = json.loads(Path(doc_json_path).read_text(encoding="utf-8"))
    char: List[Dict[str, Any]] = []
    bio: List[Dict[str, Any]] = []
    for block in data.get("blocks", []):
        if str(block.get("type", "")).lower() != "table":
            continue
        rows = extract_biodistribution_block(block)
        if rows:
            bio.extend(rows)
        else:
            char.extend(extract_table_block(block))
    return {"characterization": flatten_records(char) if flat else char,
            "biodistribution": bio}


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit("usage: python nanoparticle_table_.py <doc_content.json> [--raw]")
    result = extract_all_from_doc(sys.argv[1], flat="--raw" not in sys.argv)
    print(json.dumps(result, indent=2, ensure_ascii=False))
