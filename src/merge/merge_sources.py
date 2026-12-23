"""
merge_sources.py
================
Merge the three extraction sources of ONE paper into a single record, and
write down WHERE every value came from and HOW every number was calculated.

    priority:   paragraphs  >  tables  >  images

Order of work
-------------
0. Clean the paragraph extraction: drop entries with value null (size, zeta, PDI,
   EE, tumour size/volume, tumour reduction, IC50), doses with value 0/null and
   biodistribution "of_target" entries whose organ is unknown. Every removal is
   logged with its paragraph number.
1. Paragraphs go through the reorganize_pipeline EXTRACTORS. Each paragraph is
   also run on its own, so every value knows which paragraph(s) it came from.
2. Tables fill what the paragraphs did not give. The table LEGEND (caption,
   footnotes, and paragraphs that cite "Table N") decides whether a table with
   organ names really is biodistribution (an "organ weight" table is not) and
   gives the unit when the table itself has none.
3. Image series are cleaned and turned into tumour reduction / tumour volume /
   biodistribution entries, and fill what is still missing.
4. The reorganize_pipeline POST-PROCESSORS run on the merged data, except
   three that are replaced here (MERGE_POST_OVERRIDES):
     average_zeta_potential + charge_group  -> per formulation; the paper value is
                                               the MAIN formulation, not the mean of all
     average_pdi                            -> same idea
     normalize_dose_group                   -> keeps doses with schedule "unknown"

V0 (initial tumour volume), first rule that works:
    1. paragraph tumor_size_or_volume: sample unknown, state unknown, comparasion absolute
    2. image: first point of an absolute tumour-volume time-course (control series)
    3. paragraph tumor_size_or_volume of the control group
   A manual --v0 {"Figure_42": 100} wins for that figure.

Outputs: merged record (+ `_merge_report`) and `_provenance` (own file in the CLI)
with paragraph index, every value + "from", other fields, calculations (V0, every
tumour reduction with equation, numbers and reasons, averages), table decisions,
removed inputs and skipped values.

Usage:
    python merge_sources.py --paragraphs results/<paper>.json --tables blocks/<paper>_content.json \
                            --images image_results.json --paper-id <paper> -o <paper>_merged.json
For a whole folder use merge_folder.py.
"""

from __future__ import annotations

import argparse
import contextlib
import copy
import importlib
import io
import json
import re
import unicodedata
from collections import OrderedDict, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

import numpy as np

from reorganize_pipeline import pipeline as _pipeline  # noqa: F401  (registers extractors/post-processors)
from reorganize_pipeline.normalize import normalize_numeric_value
from reorganize_pipeline.pipeline import PIPELINE_POST_ORDER
from reorganize_pipeline.registry import EXTRACTORS, POST_PROCESSORS

import normalize_values as NV
import arm_names as AN


def _import_any(*names):
    for name in names:
        for mod in (name, f"xlmexlab.{name}"):
            try:
                return importlib.import_module(mod)
            except ImportError:
                continue
    return None


TABLE_MOD = _import_any("nanoparticle_table__", "nanoparticle_table_")
TUMOUR_MOD = _import_any("calculate_tumour_reduction")
MISSING_MODULES = [m for m, mod in (("nanoparticle_table__.py", TABLE_MOD),
                                    ("calculate_tumour_reduction.py", TUMOUR_MOD)) if mod is None]
if MISSING_MODULES:
    print(f"!! WARNING: {', '.join(MISSING_MODULES)} not found next to merge_sources.py "
          f"({Path(__file__).resolve().parent}). Without calculate_tumour_reduction.py NO tumour reduction, "
          f"tumour volume or V0 is calculated from the figures; without nanoparticle_table__.py tables are ignored.")


# ===========================================================================
# CONFIG
# ===========================================================================

FILLABLE_FIELDS = {
    "size_nm", "pdi", "zeta_potential_mv", "encapsulation_efficiency_pct",
    "drug_loading_pct", "biodistribution", "tumor_reduction", "tumor_size_or_volume",
}
DROP_NULL_FIELDS = FILLABLE_FIELDS | {"ic50"}          # entries with value null are removed
SAMPLE_KEYS = ("sample_code", "drug_name", "methodology")
UNKNOWN_SAMPLES = {"", "unknown", "not extractable", "not_extractable", "none",
                   "n/a", "na", "null", "-"}
METHOD_WORDS = {"dls", "tem", "sem", "zaverage", "hydrodynamic", "nta", "afm",
                "dynamiclightscattering", "malvern", "zetasizer", "preparation"}

SAME_VALUE_RTOL = 0.02
IMPLAUSIBLE_REDUCTION = (-1000.0, 100.0)
DROP_IMAGE_IF = {"negative volume", "negative value"}
MAX_POINTS_PER_BAR = 3
TEXT_SNIPPET = 200

BIO_AXIS_RX = re.compile(r"%\s*ID|ID\s*/\s*g|injected\s*dose|biodistribution|accumulation", re.I)
SKIP_SERIES_RX = re.compile(r"rank|p[-\s]?value|signific|\bdiff", re.I)
VOLUME_UNIT_RX = re.compile(r"mm\s*\^?\s*3|mm³|cm\s*\^?\s*3|cm³|\bml\b|µl|μl", re.I)
WEIGHT_AXIS_RX = re.compile(r"weight|mass", re.I)
CONTROL_RX = getattr(TUMOUR_MOD, "CONTROL_RX", None) or re.compile(
    r"\b(pbs|control|saline|vehicle|sham|untreated|nacl)\b", re.I)
IMAGE_PAPER_RX = re.compile(r"^(?P<paper>.+?)_(?:Figure|Fig|Table|Scheme)_?\d+$", re.I)

# table legend -> is a table with organ names really biodistribution?
BIO_LEGEND_RX = re.compile(r"distribution|accumulat|uptake|%\s*ID|injected\s*dose|retention|"
                           r"radioactivity|fluorescence\s+intensity", re.I)
NOT_BIO_LEGEND_RX = re.compile(r"weight|\bindex\b|coefficient|histolog|h(a)?ematolog|biochem|"
                               r"toxicity|\bbody\b|pathology", re.I)

# equations shown for each kind of tumour y-axis
VOLUME_EQUATION = {
    "absolute": "V(t) = y(t)                      (the y-axis already is the tumour volume)",
    "change_abs": "V(t) = V0 + ΔV(t)              (the y-axis is the volume added since day 0)",
    "change_pct": "V(t) = V0 × (1 + y(t)/100)     (the y-axis is the % change from day 0)",
    "change_frac": "V(t) = V0 × (1 + y(t))        (the y-axis is the change from day 0 as a fraction)",
    "relative_pct": "V(t) = V0 × y(t)/100         (the y-axis is V/V0 in %)",
    "relative_ratio": "V(t) = V0 × y(t)           (the y-axis is V/V0)",
}
AXIS_REASON = {
    "reduction_pct": "the label mentions reduction / inhibition / regression / TGI, so the axis already IS the tumour reduction in %",
    "reduction_frac": "the label mentions reduction / inhibition / regression / TGI and the values are <= 1, so it is a fraction (x 100)",
    "relative_pct": "the label mentions relative / normalised / fold / ratio (or % without a volume unit) and the curves start near 100, so y = V/V0 in %",
    "relative_ratio": "the label mentions relative / normalised / fold / ratio and the curves start near 1, so y = V/V0",
    "change_abs": "the label mentions increment / increase / change / growth together with a volume unit, so y = volume added since the start (V0 is needed)",
    "change_pct": "the label mentions increment / increase / change / growth together with %, so y = % change from the start",
    "change_frac": "the label mentions change / growth without % or unit and values are small, so y = change as a fraction",
    "absolute": "the label is a tumour volume / size / weight without relative or change words, so y is the measured value itself",
}
REDUCTION_EQUATION = "TR(%) = (1 − V_treated(t) / V_control(t)) × 100"
REDUCTION_WHY = ("tumour reduction compares treated and control tumours at the SAME time point: "
                 "how much smaller (in %) the treated tumours are than the untreated ones")


# ===========================================================================
# SMALL HELPERS
# ===========================================================================

def norm_name(s: Any) -> str:
    if s is None:
        return ""
    t = unicodedata.normalize("NFKC", str(s)).lower().replace("μ", "µ")
    t = re.sub(r"[^a-z0-9µ@+]", "", t)
    if len(t) > 3 and t.endswith("s"):
        t = t[:-1]
    return t


def base_name(s: Any) -> str:
    """'tNLG (tumor-specific)' -> 'tNLG' (text in brackets removed)."""
    return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", str(s or "")).strip()


def is_unknown_sample(s: Any) -> bool:
    if s is None:
        return True
    return str(s).strip().lower() in UNKNOWN_SAMPLES or norm_name(s) in METHOD_WORDS


def sample_of(entry: dict) -> Optional[str]:
    for k in SAMPLE_KEYS:
        v = entry.get(k)
        if isinstance(v, str) and not is_unknown_sample(v):
            return v
    return None


def as_number(value: Any) -> Optional[float]:
    v = normalize_numeric_value(value) if value is not None else None
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def entry_number(entry: Any) -> Optional[float]:
    if isinstance(entry, dict):
        return as_number(entry.get("value"))
    return as_number(entry)


_is_null = NV.is_null


def _key(v: Any) -> str:
    return json.dumps(v, sort_keys=True, default=str, ensure_ascii=False)


def _g(x: Optional[float], nd: int = 4) -> str:
    return "None" if x is None else f"{round(float(x), nd):g}"


def _natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


def paper_of_image(name: str) -> Optional[str]:
    m = IMAGE_PAPER_RX.match(Path(name).stem)
    return m.group("paper") if m else None


_ORGAN_SEARCH = None


def organ_of(entry: dict) -> Optional[str]:
    global _ORGAN_SEARCH
    if _ORGAN_SEARCH is None:
        alts = getattr(TABLE_MOD, "ORGAN_ALTS", {}) or {
            "liver": "liver|hepatic", "spleen": "spleen", "kidney": "kidney|renal",
            "lung": "lung", "heart": "heart", "tumour": "tumou?r", "blood": "blood|plasma"}
        _ORGAN_SEARCH = [(n, re.compile(rf"\b(?:{a})s?\b", re.I)) for n, a in alts.items()]
    for key in ("organ", "condition", "organ_raw"):
        text = entry.get(key)
        if not isinstance(text, str):
            continue
        for name, rx in _ORGAN_SEARCH:
            if rx.search(text):
                return name
    return None


def time_of(entry: dict) -> Optional[float]:
    """Time in hours of a biodistribution entry (time_hours, 'time' or 'condition' text)."""
    th = entry.get("time_hours")
    if isinstance(th, (int, float)) and not isinstance(th, bool):
        return float(th)
    if TABLE_MOD is None:
        return None
    for k in ("time", "condition"):
        t = entry.get(k)
        if isinstance(t, str):
            ft = TABLE_MOD.find_time(t)
            if ft:
                return ft["hours"]
    return None


def _identify_organ(label: str) -> Optional[str]:
    """Strict: the WHOLE label must be an organ."""
    if TABLE_MOD is not None:
        return TABLE_MOD.identify_organ(str(label))
    t = re.sub(r"[\(\[].*?[\)\]]", "", str(label)).strip(" ,:*")
    for name, alts in {"liver": "liver|hepatic", "spleen": "spleen", "kidney": "kidney|renal",
                       "lung": "lung", "heart": "heart", "tumour": "tumou?r", "blood": "blood|plasma",
                       "brain": "brain", "thyroid": "thyroid"}.items():
        if re.fullmatch(rf"(?:{alts})s?", t, re.I):
            return name
    return None


# ===========================================================================
# NAME RESOLVER: table / image names -> paragraph spelling
# ===========================================================================

class NameResolver:
    """Exact match after normalisation; second try without the text in brackets
    ('tNLG (tumor-specific)' -> 'tNLGs'). No fuzzy matching ('GEM' != 'GEM NCs')."""

    def __init__(self, organized: dict):
        self.known: Dict[str, str] = {}
        self.known_base: Dict[str, str] = {}
        for group in organized.get("formulations", []) or []:
            if isinstance(group, dict):
                for name in group:
                    self._add(name)
            elif isinstance(group, str):
                self._add(group)
        for field in FILLABLE_FIELDS:
            for e in organized.get(field, []) or []:
                if isinstance(e, dict):
                    self._add(sample_of(e))

    def _add(self, name):
        if isinstance(name, str) and not is_unknown_sample(name):
            self.known.setdefault(norm_name(name), name)
            self.known_base.setdefault(norm_name(base_name(name)), name)

    def resolve(self, name: Optional[str]) -> Optional[str]:
        if name is None or is_unknown_sample(name):
            return None
        n = norm_name(name)
        if n in self.known:
            return self.known[n]
        b = norm_name(base_name(name))
        if b and b in self.known_base:
            # 'AD-LP (it.)' must NOT become plain 'AD-LP': it would then collide with
            # 'AD-LP (iv.)' in coverage_key() and fill_field() would drop one whole arm.
            return AN.keep_route(self.known_base[b], name)
        return str(name).strip()


# ===========================================================================
# 0. CLEAN THE PARAGRAPH EXTRACTION (null values, dose 0, unknown organs)
# ===========================================================================

NULL_STRINGS = NV.NULL_STRINGS          # 'unknown' included: one spelling of nothing (point 7)

# fluorescent / imaging probes: never a drug ("ICG" is left alone: it is also a photothermal agent)
DYE_NAMES = {"dir", "dii", "did", "dio", "c6", "coumarin-6", "coumarin 6", "coumarin6", "courmarin-6",
             "cy3", "cy5", "cy5.5", "cy7", "fitc", "rhodamine", "rhodamine b", "rhodamine-dextran",
             "dapi", "hoechst", "calcein", "nile red", "propidium iodide", "pi", "cfse"}
# wrong entries of cargo_map in nanoparticle_paragraph.py: dFdC / Gemzar are gemcitabine
WRONG_CARGO = [(re.compile(r"\bdFdC|\bgemzar", re.I), re.compile(r"methotrexate|\bMTX\b", re.I),
                "Methotrexate", "Gemcitabine", "antimetabolite")]


def is_dye(name: Any) -> bool:
    n = re.sub(r"^free\s+", "", str(name or "").strip().lower())
    return n in DYE_NAMES


normalize_nulls = NV.normalize_nulls    # 'null', 'not_extractable', 'unknown', 'N/A', '' -> None, once, at input


def fix_cargos(ext: dict, text: str, n: int, page, changes: list) -> None:
    """Methotrexate coming from 'dFdC'/'Gemzar' -> Gemcitabine; dyes are imaging probes, not drugs."""
    def log(what, before, after, why):
        changes.append({"paragraph": n, "page": page, "field": what, "before": before, "after": after, "why": why})

    for trigger, real_rx, wrong, right, cat in WRONG_CARGO:
        if not trigger.search(text or "") or real_rx.search(text or ""):
            continue
        why = f"the text has '{trigger.pattern}' but never names {wrong}: the cargo_map entry is wrong"
        cargos, cats = ext.get("cargos") or [], ext.get("categories_cargos") or []
        if wrong in cargos:
            new_c, new_k = [], []
            for i, c in enumerate(cargos):
                c2 = right if c == wrong else c
                if c2 in new_c:
                    continue
                new_c.append(c2)
                new_k.append(cat if c == wrong else (cats[i] if i < len(cats) else None))
            log("cargos", cargos, new_c, why)
            ext["cargos"], ext["categories_cargos"] = new_c, new_k
        llm = ext.get("cargos LLM")
        if isinstance(llm, dict) and wrong in llm:
            info = llm.pop(wrong)
            llm.setdefault(right, {**info, "category": cat})
            log("cargos LLM", wrong, right, why)
        forms = ext.get("formulations")
        if isinstance(forms, dict):
            for f in forms.values():
                tm = f.get("therapeutic_molecule") if isinstance(f, dict) else None
                if isinstance(tm, list) and wrong in tm:
                    f["therapeutic_molecule"] = list(dict.fromkeys(right if t == wrong else t for t in tm))

    llm = ext.get("cargos LLM")
    if isinstance(llm, dict):
        for name, info in llm.items():
            if is_dye(name) and isinstance(info, dict) and (info.get("is_drug") or info.get("category") != "imaging_probe"):
                log("cargos LLM", {name: dict(info)}, {name: {**info, "is_drug": False, "category": "imaging_probe"}},
                    "fluorescent dye / imaging probe, not a therapeutic drug")
                info["is_drug"], info["category"] = False, "imaging_probe"


def clean_extraction(ext: dict, n: int, page, removed: list, text: str = "",
                     changes: Optional[list] = None) -> dict:
    ext = normalize_nulls(copy.deepcopy(ext))
    fix_cargos(ext, text, n, page, changes if changes is not None else [])

    def drop(field, entry, reason):
        removed.append({"paragraph": n, "page": page, "field": field, "reason": reason, "entry": entry})

    # biodistribution as {"of_target_1": {organ, percent, unit, sample_code}} -> list of entries
    bio = ext.get("biodistribution")
    if isinstance(bio, dict) and any(str(k).startswith("of_target") for k in bio):
        rows = []
        for k, t in bio.items():
            if not isinstance(t, dict):
                continue
            organ = t.get("organ")
            val = t.get("percent", t.get("value"))
            if is_unknown_sample(organ):
                drop("biodistribution", {k: t}, "organ unknown")
                continue
            if _is_null(val) or as_number(val) is None:
                drop("biodistribution", {k: t}, "value null")
                continue
            rows.append({"value": val, "unit": t.get("unit"), "organ": organ, "condition": organ,
                         "sample_code": t.get("sample_code"), "of_target": k})
        ext["biodistribution"] = rows or False

    for field in DROP_NULL_FIELDS:
        vals = ext.get(field)
        if not isinstance(vals, list):
            continue
        keep = []
        for e in vals:
            if isinstance(e, dict) and "value" in e and _is_null(e.get("value")):
                drop(field, e, "value null")
                continue
            keep.append(e)
        ext[field] = keep or False

    doses = ext.get("dose_group")
    if isinstance(doses, list):
        keep = []
        for d in doses:
            if isinstance(d, dict):
                v = as_number(d.get("value"))
                if _is_null(d.get("value")) or v is None:
                    drop("dose_group", d, "value null")
                    continue
                if v == 0:
                    drop("dose_group", d, "value 0")
                    continue
            keep.append(d)
        ext["dose_group"] = keep or False

    # size.py groups by drug_name: paragraph sizes only carry sample_code
    for e in ext.get("size_nm") or []:
        if isinstance(e, dict) and "drug_name" not in e and not is_unknown_sample(e.get("sample_code")):
            e["drug_name"] = e["sample_code"]
    return ext


# ===========================================================================
# 1. PARAGRAPHS (extractors only) + which paragraph gave what
# ===========================================================================

def organize_paragraphs(paragraph_data: dict):
    """Returns (organized, paragraph_index, origin, removed, texts, corrections)."""
    if "results" not in paragraph_data:
        raise ValueError("paragraph JSON must be the raw extraction file with a 'results' list "
                         "(the input of reorganize_pipeline, not its output)")
    organized: "defaultdict[str, list]" = defaultdict(list)
    paragraph_index: Dict[int, dict] = {}
    origin: Dict[Tuple[str, str], List[int]] = defaultdict(list)
    removed: List[dict] = []
    corrections: List[dict] = []
    texts: List[str] = []

    n = 0
    for item in paragraph_data.get("results", []):
        if item.get("type") != "paragraph":
            continue
        n += 1
        text = item.get("text") or item.get("content") or ""
        texts.append(text)
        paragraph_index[n] = {"page": item.get("page"), "text": text[:TEXT_SNIPPET]}
        ext = clean_extraction(item.get("extraction", {}) or {}, n, item.get("page"), removed,
                               text=text, changes=corrections)
        shared, alone_ext = copy.deepcopy(ext), copy.deepcopy(ext)
        for extract in EXTRACTORS:
            extract(shared, organized)
        alone: "defaultdict[str, list]" = defaultdict(list)
        for extract in EXTRACTORS:
            extract(alone_ext, alone)
        for field, vals in alone.items():
            for v in (vals if isinstance(vals, list) else [vals]):
                lst = origin[(field, _key(v))]
                if n not in lst:
                    lst.append(n)

    refs = {}
    for field in FILLABLE_FIELDS:
        for i, e in enumerate(organized.get(field, []) or []):
            if isinstance(e, dict):
                refs[(field, i)] = origin.get((field, _key(e)), [])
    for (field, i), ns in refs.items():
        e = organized[field][i]
        e.setdefault("source", "paragraph")
        e["from"] = [{"paragraph": k, "page": paragraph_index[k]["page"]} for k in ns]
    return organized, paragraph_index, origin, removed, texts, corrections


def other_fields_provenance(organized, origin, paragraph_index) -> dict:
    out = {}
    for field, vals in organized.items():
        if field in FILLABLE_FIELDS:
            continue
        rows = []
        for v in (vals if isinstance(vals, list) else [vals]):
            ns = origin.get((field, _key(v)), [])
            rows.append({"value": v,
                         "from": [{"paragraph": k, "page": paragraph_index[k]["page"]} for k in ns]})
        out[field] = rows
    return out


# ===========================================================================
# 2. TABLES (legend-aware)
# ===========================================================================

def _preprocess_block(b: dict) -> dict:
    """Merged-cell rows ('Before lyophilisation' repeated in every cell) become group
    rows with one cell, and are removed from the header rows."""
    grid = [[("" if c is None else str(c)) for c in row] for row in (b.get("block") or [])]
    headers = list(b.get("column_headers") or [0])
    group_rows = []
    for i, row in enumerate(grid):
        ne = [c.strip() for c in row if c and c.strip()]
        if len(ne) >= 2 and len(set(ne)) == 1 and not re.search(r"\d", ne[0]):
            grid[i] = [ne[0]] + [""] * (len(row) - 1)
            group_rows.append(i)
    headers = [h for h in headers if h not in group_rows]
    if not headers:
        headers = [next((i for i in range(len(grid)) if i not in group_rows), 0)]
    return {**b, "block": grid, "column_headers": headers}


def _sentences_citing(num, text_blocks) -> List[Tuple[Any, str]]:
    rx = re.compile(rf"\bTables?\s*{num}\b", re.I)
    out = []
    for page, text in text_blocks:
        if not rx.search(text or ""):
            continue
        for s in re.split(r"(?<=[.!?])\s+", text):
            if rx.search(s):
                out.append((page, s.strip()))
    return out


def _bio_unit_from_legend(num, caption, footnotes, text_blocks) -> Optional[dict]:
    find = TABLE_MOD._find_bio_unit
    u = find([caption or ""])
    if u:
        return {"unit": u, "from": f"caption: '{caption}'"}
    u = find([footnotes or ""])
    if u:
        return {"unit": u, "from": f"footnotes: '{footnotes}'"}
    for page, sent in _sentences_citing(num, text_blocks):
        u = find([sent])
        if u:
            return {"unit": u, "from": f"paragraph text (page {page}): '{sent[:200]}'"}
    return None


def load_tables(path_or_data):
    """Returns (tables, table_meta, decisions)."""
    empty = {"characterization": [], "biodistribution": []}
    if path_or_data is None:
        return empty, {}, []
    meta: Dict[Any, dict] = {}
    decisions: List[dict] = []
    if isinstance(path_or_data, (str, Path)):
        path = Path(path_or_data)
        if not path.exists():
            return empty, {}, []
        data = json.loads(path.read_text(encoding="utf-8"))
        if "blocks" in data:
            if TABLE_MOD is None:
                raise ImportError("nanoparticle_table__.py not importable")
            blocks = data["blocks"]
            text_blocks = [(b.get("page"), b.get("content") or b.get("text") or "")
                           for b in blocks if str(b.get("type", "")).lower() in ("paragraph", "text")]
            char, bio = [], []
            for b in blocks:
                if str(b.get("type", "")).lower() != "table":
                    continue
                num = b.get("number")
                name = Path(b.get("filepath") or f"Table_{num}").name
                caption, foot = b.get("caption") or "", b.get("footnotes") or ""
                meta[num] = {"name": name, "caption": caption, "footnotes": foot or None,
                             "page": b.get("page"), "file": path.name}
                pb = _preprocess_block(b)
                legend = f"{caption} {foot}"
                with contextlib.redirect_stdout(io.StringIO()):
                    rows = TABLE_MOD.extract_biodistribution_block(pb)
                if rows:
                    if NOT_BIO_LEGEND_RX.search(legend) and not BIO_LEGEND_RX.search(legend):
                        decisions.append({"table": name, "decision": "not biodistribution",
                                          "why": f"organ names in the table, but the legend says "
                                                 f"'{caption.strip()}'"})
                        continue
                    unit_info = _bio_unit_from_legend(num, caption, foot, text_blocks)
                    for r in rows:
                        if r.get("unit"):
                            r["unit_from"] = "table header / caption"
                        elif unit_info:
                            r["unit"], r["unit_from"] = unit_info["unit"], unit_info["from"]
                        else:
                            r["unit_from"] = "not found (no unit in the table, legend or text)"
                    bio.extend(rows)
                    decisions.append({"table": name, "decision": "biodistribution",
                                      "why": ("legend says: '" + caption.strip() + "'")
                                      if BIO_LEGEND_RX.search(legend) else
                                      "organ names in the table; legend neither confirms nor excludes",
                                      "rows": len(rows), "unit": rows[0].get("unit"),
                                      "unit_from": rows[0].get("unit_from"),
                                      "times": sorted({r.get("time") for r in rows if r.get("time")})})
                else:
                    with contextlib.redirect_stdout(io.StringIO()):
                        flat = TABLE_MOD.flatten_records(TABLE_MOD.extract_table_block(pb))
                    char.extend(flat)
                    decisions.append({"table": name,
                                      "decision": "characterization" if flat else "ignored",
                                      "why": f"{len(flat)} size/PDI/zeta/EE/DL cells" if flat
                                      else "no size / PDI / zeta / EE / drug-loading columns",
                                      "caption": caption.strip()})
            return {"characterization": char, "biodistribution": bio}, meta, decisions
        data_ = data
    else:
        data_ = path_or_data
    for row in data_.get("characterization", []) + data_.get("biodistribution", []):
        meta.setdefault(row.get("table_number"), {"name": f"Table {row.get('table_number')}",
                                                  "caption": row.get("caption"), "page": row.get("page")})
    return data_, meta, decisions


def _table_from(row, meta) -> dict:
    m = meta.get(row.get("table_number"), {})
    d = {"table": m.get("name") or f"Table {row.get('table_number')}",
         "number": row.get("table_number"), "caption": m.get("caption") or row.get("caption"),
         "page": row.get("page") or m.get("page"), "row": row.get("sample_code"), "cell": row.get("raw")}
    if m.get("footnotes"):
        d["footnotes"] = m["footnotes"]
    if row.get("context"):
        d["row_context"] = row["context"]
    return d


def table_entries(tables, meta, resolver: NameResolver) -> Dict[str, list]:
    out: Dict[str, list] = defaultdict(list)
    for row in tables.get("characterization", []) or []:
        field = row.get("parameter_name")
        if field not in FILLABLE_FIELDS:
            continue
        value = row.get("value")
        if row.get("min") is not None and row.get("max") is not None:
            value = f"{row['min']}-{row['max']}"
        if as_number(value) is None:
            continue
        sample = resolver.resolve(row.get("sample_code"))
        e = {"value": value, "unit": row.get("unit"), "sample_code": sample or "not extractable",
             "sample_raw": row.get("sample_code"), "source": "table", "from": _table_from(row, meta)}
        if row.get("sd") is not None:
            e["sd"] = row["sd"]
        if row.get("context"):
            e["context"] = row["context"]
        if field == "size_nm":
            e["drug_name"] = e["sample_code"]
            e["size_type"] = row.get("type")
        elif field == "pdi":
            e["methodology"] = e["sample_code"]
        out[field].append(e)

    for row in tables.get("biodistribution", []) or []:
        if as_number(row.get("value")) is None:
            continue
        sample = resolver.resolve(row.get("sample_code"))
        organ = row.get("organ")
        cond = organ + (f" {row['time']}" if row.get("time") else "") if organ else None
        out["biodistribution"].append({
            "value": row.get("value"), "sd": row.get("sd"), "unit": row.get("unit"),
            "organ": organ, "condition": cond, "sample_code": sample or "not extractable",
            "sample_raw": row.get("sample_code"),
            "time": row.get("time"), "time_hours": row.get("time_hours"), "source": "table",
            "from": {**_table_from(row, meta), "organ_raw": row.get("organ_raw"),
                     "unit_from": row.get("unit_from")},
        })
    return out


# ===========================================================================
# 3. IMAGES: cleaning
# ===========================================================================

def _to_float(v) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if v == v else None
    if isinstance(v, str):
        try:
            return float(v.strip().replace("−", "-").replace(",", "."))
        except ValueError:
            return None
    return None


def clean_image_json(raw: dict) -> Dict[str, dict]:
    figs: Dict[str, dict] = {}
    for fig_file in sorted(raw or {}, key=_natural_key):
        outer = raw[fig_file]
        inner = outer.get(fig_file, outer) if isinstance(outer, dict) else {}
        fig_key = Path(fig_file).stem
        warnings: List[str] = []
        series_warnings: Dict[str, List[str]] = defaultdict(list)
        series_raw = {}
        for k, v in inner.items():
            if k in ("x_axis", "y_axis") or not isinstance(v, list):
                continue
            name = re.sub(r"\s+", " ", str(k)).strip()
            if SKIP_SERIES_RX.search(name):
                warnings.append(f"series '{name}' ignored (statistics, not data)")
                continue
            series_raw[name] = v
        all_x = [p[0] for pts in series_raw.values() for p in pts
                 if isinstance(p, (list, tuple)) and len(p) >= 2]
        categorical = bool(all_x) and all(_to_float(x) is None for x in all_x)
        series: Dict[str, list] = {}
        for name, pts in series_raw.items():
            good = []
            for p in pts:
                if not isinstance(p, (list, tuple)) or len(p) < 2:
                    continue
                y = _to_float(p[1])
                x = str(p[0]).strip() if categorical else _to_float(p[0])
                if x is None or y is None:
                    continue
                good.append((x, y))
            if not categorical:
                by_x: Dict[float, list] = defaultdict(list)
                for x, y in good:
                    by_x[x].append(y)
                good = sorted((x, sum(ys) / len(ys)) for x, ys in by_x.items())
                if len(good) < 2:
                    warnings.append(f"series '{name}' dropped (< 2 points)")
                    continue
                ys = [y for _, y in good]
                if len(ys) >= 3 and max(ys) == min(ys):
                    series_warnings[name].append("flat series (check extraction)")
            if good:
                series[name] = good
        figs[fig_key] = {"file": fig_file, "x_axis": inner.get("x_axis"), "y_axis": inner.get("y_axis"),
                         "series": series, "categorical": categorical, "warnings": warnings,
                         "series_warnings": series_warnings}
    return figs


def _axis_unit(y_axis: str, weight: bool) -> Optional[str]:
    if weight:
        m = re.search(r"\(\s*(mg|g)\s*\)", y_axis or "", re.I)
        return m.group(1) if m else None
    m = VOLUME_UNIT_RX.search(y_axis or "")
    return m.group(0).replace(" ", "") if m else None


def _bio_unit(y_axis: str) -> Optional[str]:
    if TABLE_MOD is not None:
        u = TABLE_MOD._find_bio_unit([y_axis or ""])
        if u:
            return u
    if re.search(r"ID\s*/\s*g", y_axis or "", re.I):
        return "%ID/g"
    return y_axis or None


# ===========================================================================
# 3b. V0
# ===========================================================================

def v0_from_paragraphs(organized) -> Tuple[Optional[dict], Optional[dict]]:
    rule1 = rule3 = None
    for e in organized.get("tumor_size_or_volume", []) or []:
        if not isinstance(e, dict) or e.get("source", "paragraph") != "paragraph":
            continue
        num = entry_number(e)
        if num is None or num <= 0:
            continue
        unit = e.get("unit")
        if unit and not VOLUME_UNIT_RX.search(str(unit)):
            continue
        comp = str(e.get("comparasion") or e.get("comparison") or "").lower()
        if (rule1 is None and is_unknown_sample(e.get("sample_code"))
                and is_unknown_sample(e.get("state")) and comp == "absolute"):
            rule1 = e
        if rule3 is None and CONTROL_RX.search(str(e.get("sample_code") or "")):
            rule3 = e
    return rule1, rule3


def v0_from_images(figs) -> Optional[dict]:
    if TUMOUR_MOD is None:
        return None
    for key, fig in figs.items():
        if fig["categorical"] or not fig["series"] or WEIGHT_AXIS_RX.search(fig["y_axis"] or ""):
            continue
        if TUMOUR_MOD.classify_axis(fig["y_axis"], fig["series"]) != "absolute":
            continue
        ctrl = TUMOUR_MOD.find_control(list(fig["series"]), key)
        name = ctrl or next(iter(fig["series"]))
        x, y = fig["series"][name][0]
        if y <= 0:
            continue
        return {"value": y, "unit": _axis_unit(fig["y_axis"], False),
                "from": {"image": fig["file"], "series": name, "point": [x, y], "y_axis": fig["y_axis"]}}
    return None


def _strip(e: dict) -> dict:
    return {k: v for k, v in e.items() if k not in ("from", "source")}


def resolve_v0(organized, figs) -> dict:
    rule1, rule3 = v0_from_paragraphs(organized)
    rule2 = v0_from_images(figs)
    tried = [
        {"rule": 1, "description": "paragraph tumor_size_or_volume: sample_code unknown, state unknown, "
                                   "comparasion absolute", "found": rule1 is not None},
        {"rule": 2, "description": "image: first point of an absolute tumour-volume figure",
         "found": rule2 is not None},
        {"rule": 3, "description": "paragraph tumor_size_or_volume of the control group",
         "found": rule3 is not None},
    ]
    if rule1 is not None:
        return {"value": entry_number(rule1), "unit": rule1.get("unit"), "rule": 1,
                "from": {"paragraphs": rule1.get("from"), "entry": _strip(rule1)}, "rules_checked": tried}
    if rule2 is not None:
        return {**rule2, "rule": 2, "rules_checked": tried}
    if rule3 is not None:
        return {"value": entry_number(rule3), "unit": rule3.get("unit"), "rule": 3,
                "from": {"paragraphs": rule3.get("from"), "entry": _strip(rule3)}, "rules_checked": tried}
    return {"value": None, "rule": None, "from": None, "rules_checked": tried}


# ===========================================================================
# 3c. IMAGES -> entries + calculations
# ===========================================================================

def _bracket(xs, ys, t) -> dict:
    """Points used to read y at time t (the point itself, or the two around it)."""
    for x, y in zip(xs, ys):
        if x == t:
            return {"points": [[x, y]], "interpolation": None}
    for i in range(len(xs) - 1):
        if xs[i] < t < xs[i + 1]:
            x1, y1, x2, y2 = xs[i], ys[i], xs[i + 1], ys[i + 1]
            y = y1 + (y2 - y1) * (t - x1) / (x2 - x1)
            return {"points": [[x1, y1], [x2, y2]],
                    "interpolation": f"y({_g(t)}) = {_g(y1)} + ({_g(y2)} - {_g(y1)}) × "
                                     f"({_g(t)} - {_g(x1)}) / ({_g(x2)} - {_g(x1)}) = {_g(y)}"}
    return {"points": [], "interpolation": "outside the curve"}


def _v0_reason(kind, v0info, v0) -> Any:
    if kind == "absolute":
        return "not needed: the y-axis already is the volume"
    if kind == "change_abs":
        return {"value": v0, "rule": v0info.get("rule"), "from": v0info.get("from"),
                "why": "needed: V0 is added to every increment, so it changes the reduction"}
    note = ("cancels: V_treated / V_control = (V0·a)/(V0·b) = a/b, so V0 does not change the reduction; "
            "it only turns the volumes into mm³")
    if v0 is None:
        return {"value": None, "why": note + " (no V0 found: volumes shown in units of V0)"}
    return {"value": v0, "rule": v0info.get("rule"), "from": v0info.get("from"), "why": note}


def _bio_entries(key, fig, resolver, out, log):
    names = list(fig["series"])
    series_are_organs = bool(names) and sum(1 for n in names if _identify_organ(n)) > len(names) / 2
    bucket: Dict[Tuple[str, str], list] = defaultdict(list)
    for name, pts in fig["series"].items():
        for label, y in pts:
            sample, organ_raw = (label, name) if series_are_organs else (name, label)
            bucket[(sample, organ_raw)].append((label, y))
    unit = _bio_unit(fig["y_axis"])
    notes = []
    for (sample, organ_raw), pts in bucket.items():
        ys = [y for _, y in pts]
        if len(ys) > MAX_POINTS_PER_BAR:
            notes.append(f"{sample}/{organ_raw}: {len(ys)} points for one bar -> dropped")
            continue
        y = sum(ys) / len(ys)
        if y < 0:
            notes.append(f"{sample}/{organ_raw}: negative value {_g(y)} -> dropped")
            continue
        organ = _identify_organ(organ_raw)
        if organ is None:
            notes.append(f"{sample}/{organ_raw}: organ not recognised -> dropped")
            continue
        warns = list(fig["series_warnings"].get(sample if not series_are_organs else organ_raw, []))
        if len(ys) > 1:
            warns.append(f"{len(ys)} points for one bar averaged: {[_g(v) for v in ys]}")
        out["biodistribution"].append({
            "value": round(y, 4), "unit": unit, "organ": organ, "condition": organ,
            "sample_code": resolver.resolve(sample) or "not extractable",
            "source": "image", "figure": key, "warnings": warns,
            "from": {"image": fig["file"], "series": organ_raw if series_are_organs else sample,
                     "x_label": sample if series_are_organs else organ_raw,
                     "points": [[l, v] for l, v in pts], "y_axis": fig["y_axis"]}})
    log.append({"figure": key, "image": fig["file"], "used_as": "biodistribution",
                "orientation": "organs = series" if series_are_organs else "organs = x labels",
                "warnings": fig["warnings"] + notes, "series_warnings": dict(fig["series_warnings"])})


def _bar_groups(fig) -> Tuple[Dict[str, dict], List[str]]:
    notes = []
    series = fig["series"]
    groups: Dict[str, dict] = {}
    if all(len(p) == 1 for p in series.values()):
        for name, pts in series.items():
            groups[name] = {"value": pts[0][1], "points": [list(pts[0])], "series": name}
        return groups, notes
    last = list(series)[-1]
    if len(series) > 1:
        notes.append(f"several series; used the last one ('{last}')")
    bucket = defaultdict(list)
    for label, y in series[last]:
        bucket[label].append(y)
    for label, ys in bucket.items():
        if len(ys) > MAX_POINTS_PER_BAR:
            notes.append(f"'{label}': {len(ys)} points for one bar -> dropped")
            continue
        groups[label] = {"value": sum(ys) / len(ys), "points": [[label, y] for y in ys], "series": last}
        if len(ys) > 1:
            notes.append(f"'{label}': {len(ys)} points averaged")
    return groups, notes


def _vf(f, y) -> str:
    """Formula text of calculate_tumour_reduction.to_volume without its leading 'V = '."""
    t = f(round(float(y), 4))
    return t[4:] if t.startswith("V = ") else t


def _reduction_entry(name, value, time, ctrl, fig, key, resolver, warns, frm, calc_short=None) -> dict:
    e = {"value": round(float(value), 2), "unit": "%",
         "sample_code": resolver.resolve(name) or "not extractable", "time": time,
         "reference": ctrl, "source": "image", "figure": key, "warnings": warns,
         "from": {"image": fig["file"], **frm}}
    if calc_short:
        e["calculation"] = calc_short
    return e


def _tumour_from_timecourse(key, fig, kind, v0info, resolver, out, calcs, log):
    series = fig["series"]
    v0 = v0info.get("value") if v0info else None
    why_axis = f"y-axis '{fig['y_axis']}': {AXIS_REASON[kind]}"
    if kind.startswith("reduction"):
        for name, pts in series.items():
            x, y = pts[-1]
            val = y * 100 if kind == "reduction_frac" else y
            calc = {"figure": key, "image": fig["file"], "y_axis": fig["y_axis"], "axis_type": kind,
                    "series": name, "time": x, "why": {"axis_type": why_axis,
                                                       "time": "last point of the curve"},
                    "equation": "TR(%) = y(t_last)" + (" × 100" if kind == "reduction_frac" else ""),
                    "values_used": {"point": [x, y]},
                    "formula": f"TR = {_g(y)}{' × 100' if kind == 'reduction_frac' else ''} = {_g(val)} %",
                    "value_pct": round(val, 2)}
            calcs.append(calc)
            out["tumor_reduction"].append(_reduction_entry(
                name, val, x, None, fig, key, resolver, list(fig["series_warnings"].get(name, [])),
                {"series": name, "point": [x, y]},
                {"equation": calc["equation"], "with_numbers": calc["formula"], "why": why_axis}))
        return

    ctrl = TUMOUR_MOD.find_control(list(series), key)
    if ctrl is None:
        log.append({"figure": key, "image": fig["file"], "used_as": None,
                    "reason": "tumour figure without a control series (PBS/control/saline...)"})
        return
    try:
        TUMOUR_MOD.to_volume(kind, 0.0, v0)
    except ValueError:
        log.append({"figure": key, "image": fig["file"], "used_as": None, "axis_type": kind,
                    "reason": "increment axis needs V0 and no V0 was found", "V0": v0info})
        return

    cx = [p[0] for p in series[ctrl]]
    cy = [p[1] for p in series[ctrl]]
    for name, pts in series.items():
        if name == ctrl:
            continue
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        t = min(xs[-1], cx[-1])
        if t < max(xs[0], cx[0]):
            log.append({"figure": key, "series": name, "dropped": ["no time shared with the control"]})
            continue
        y_t = float(np.interp(t, xs, ys))
        y_c = float(np.interp(t, cx, cy))
        v_t, f_t = TUMOUR_MOD.to_volume(kind, y_t, v0)
        v_c, f_c = TUMOUR_MOD.to_volume(kind, y_c, v0)
        red = TUMOUR_MOD.reduction(float(v_t), float(v_c))
        warns = list(fig["series_warnings"].get(name, []))
        if v_t < 0 or v_c < 0:
            warns.append("negative volume (check V0 / extraction)")
        if red is not None and not (IMPLAUSIBLE_REDUCTION[0] <= red <= IMPLAUSIBLE_REDUCTION[1]):
            warns.append("implausible reduction value")
        numbers = (f"V_treated = {_vf(f_t, y_t)} = {_g(v_t, 2)};  "
                   f"V_control = {_vf(f_c, y_c)} = {_g(v_c, 2)};  "
                   f"TR = (1 − {_g(v_t, 2)} / {_g(v_c, 2)}) × 100 = {red} %")
        calc = {
            "figure": key, "image": fig["file"], "y_axis": fig["y_axis"], "axis_type": kind,
            "equation": {"volume": VOLUME_EQUATION[kind], "reduction": REDUCTION_EQUATION},
            "why": {"axis_type": why_axis,
                    "equation": REDUCTION_WHY,
                    "control": f"'{ctrl}' matches the control words (PBS, control, saline, vehicle, sham, untreated, NaCl)",
                    "time": f"treated curve ends at {_g(xs[-1])}, control curve at {_g(cx[-1])}: "
                            f"t = the last time both have = {_g(t)}",
                    "V0": _v0_reason(kind, v0info, v0)},
            "time": t,
            "values_used": {
                "treated": {"series": name, **_bracket(xs, ys, t), "y_at_t": round(y_t, 4)},
                "control": {"series": ctrl, **_bracket(cx, cy, t), "y_at_t": round(y_c, 4)},
                "V0": v0},
            "treated": {"series": name, "raw_y": round(y_t, 4), "interpolated": t not in xs,
                        "formula": f_t(round(y_t, 4)), "V": round(float(v_t), 4)},
            "control": {"series": ctrl, "raw_y": round(y_c, 4), "interpolated": t not in cx,
                        "formula": f_c(round(y_c, 4)), "V": round(float(v_c), 4)},
            "reduction": {"formula": f"(1 − V_treated / V_control) × 100 = "
                                     f"(1 − {_g(v_t, 2)} / {_g(v_c, 2)}) × 100", "value_pct": red},
            "with_numbers": numbers,
            "warnings": warns,
        }
        calcs.append(calc)
        if any(any(d in w for d in DROP_IMAGE_IF) for w in warns):
            calc["dropped"] = True
            log.append({"figure": key, "series": name, "dropped": warns})
            continue
        if red is not None:
            out["tumor_reduction"].append(_reduction_entry(
                name, red, t, ctrl, fig, key, resolver, warns,
                {"series": name, "control": ctrl, "time": t},
                {"equation": f"{VOLUME_EQUATION[kind].split('(the')[0].strip()};  {REDUCTION_EQUATION}",
                 "with_numbers": numbers, "why": why_axis}))

    if kind == "absolute":
        unit = _axis_unit(fig["y_axis"], False) or "mm3"
        for name, pts in series.items():
            x, y = pts[-1]
            if y < 0:
                log.append({"figure": key, "series": name, "dropped": ["negative volume"]})
                continue
            out["tumor_size_or_volume"].append({
                "value": y, "unit": unit, "sample_code": resolver.resolve(name) or "not extractable",
                "state": "absolute", "comparasion": None, "time": x, "is_control": name == ctrl,
                "source": "image", "figure": key, "warnings": list(fig["series_warnings"].get(name, [])),
                "from": {"image": fig["file"], "series": name, "point": [x, y], "y_axis": fig["y_axis"]}})
    elif not kind.startswith("reduction") and v0 is not None:
        # increment / % change / relative axes: the volume itself is calculated with V0 (last point of each curve)
        unit = v0info.get("unit") or "mm3"
        for name, pts in series.items():
            x, y = pts[-1]
            v, f = TUMOUR_MOD.to_volume(kind, float(y), v0)
            if v < 0:
                log.append({"figure": key, "series": name, "dropped": ["negative calculated volume"]})
                continue
            out["tumor_size_or_volume"].append({
                "value": round(float(v), 4), "unit": unit, "sample_code": resolver.resolve(name) or "not extractable",
                "state": "absolute", "comparasion": "absolute", "time": x, "is_control": name == ctrl,
                "source": "image", "figure": key, "warnings": list(fig["series_warnings"].get(name, [])),
                "calculation": {"equation": VOLUME_EQUATION[kind], "with_numbers": f"{f(round(float(y), 4))} = {_g(v, 2)}",
                                "V0": {"value": v0, "rule": v0info.get("rule"), "from": v0info.get("from")}},
                "from": {"image": fig["file"], "series": name, "point": [x, y], "y_axis": fig["y_axis"]}})


def _tumour_from_bars(key, fig, kind, v0info, resolver, out, calcs, log):
    groups, notes = _bar_groups(fig)
    weight = bool(WEIGHT_AXIS_RX.search(fig["y_axis"] or ""))
    measure = "tumour weight" if weight else "tumour volume"
    v0 = v0info.get("value") if v0info else None
    vals = [g["value"] for g in groups.values()]
    figure_warns = list(notes)
    if len(vals) > 1 and max(vals) == min(vals):
        figure_warns.append("all bars identical (check extraction)")
    why_axis = f"y-axis '{fig['y_axis']}': {AXIS_REASON[kind]}"

    if kind.startswith("reduction"):
        for name, g in groups.items():
            if CONTROL_RX.search(name):
                continue
            val = g["value"] * 100 if kind == "reduction_frac" else g["value"]
            formula = f"TR = {_g(g['value'])}{' × 100' if kind == 'reduction_frac' else ''} = {_g(val)} %"
            calcs.append({"figure": key, "image": fig["file"], "y_axis": fig["y_axis"], "axis_type": kind,
                          "chart": "bar", "group": name, "equation": "TR(%) = bar height",
                          "why": {"axis_type": why_axis}, "values_used": {"bar": g["points"]},
                          "formula": formula, "value_pct": round(val, 2), "warnings": figure_warns})
            out["tumor_reduction"].append(_reduction_entry(
                name, val, None, None, fig, key, resolver, figure_warns, {"bar": name, "points": g["points"]},
                {"equation": "TR(%) = bar height", "with_numbers": formula, "why": why_axis}))
        log.append({"figure": key, "image": fig["file"], "used_as": "tumour (bar chart)",
                    "axis_type": kind, "warnings": fig["warnings"] + figure_warns})
        return

    ctrl = TUMOUR_MOD.find_control(list(groups), key)
    log.append({"figure": key, "image": fig["file"], "used_as": f"tumour (bar chart, {measure})",
                "axis_type": kind, "control": ctrl, "warnings": fig["warnings"] + figure_warns})
    if ctrl is None:
        log[-1]["reason"] = "no control bar (PBS/control/saline...)"
        return
    try:
        v_c, f_c = TUMOUR_MOD.to_volume(kind, groups[ctrl]["value"], v0)
    except ValueError:
        log[-1]["reason"] = "increment axis needs V0 and no V0 was found"
        return
    for name, g in groups.items():
        if name == ctrl:
            continue
        v_t, f_t = TUMOUR_MOD.to_volume(kind, g["value"], v0)
        warns = list(figure_warns)
        if v_t < 0 or v_c < 0:
            warns.append("negative value (check extraction)")
        red = TUMOUR_MOD.reduction(float(v_t), float(v_c))
        if red is not None and not (IMPLAUSIBLE_REDUCTION[0] <= red <= IMPLAUSIBLE_REDUCTION[1]):
            warns.append("implausible reduction value")
        eq_red = REDUCTION_EQUATION.replace("V_", "W_") if weight else REDUCTION_EQUATION
        numbers = (f"treated = {_vf(f_t, g['value'])} = {_g(v_t, 2)};  "
                   f"control = {_vf(f_c, groups[ctrl]['value'])} = {_g(v_c, 2)};  "
                   f"TR = (1 − {_g(v_t, 2)} / {_g(v_c, 2)}) × 100 = {red} %")
        calc = {"figure": key, "image": fig["file"], "y_axis": fig["y_axis"], "axis_type": kind,
                "chart": "bar", "measure": measure,
                "equation": {"value": VOLUME_EQUATION[kind], "reduction": eq_red},
                "why": {"axis_type": why_axis, "equation": REDUCTION_WHY + " (end-point bars)",
                        "control": f"bar '{ctrl}' matches the control words",
                        "V0": _v0_reason(kind, v0info, v0)},
                "values_used": {"treated_bar": g["points"], "control_bar": groups[ctrl]["points"], "V0": v0},
                "treated": {"bar": name, "raw_y": round(g["value"], 4),
                            "formula": f_t(round(g["value"], 4)), "V": round(float(v_t), 4)},
                "control": {"bar": ctrl, "raw_y": round(groups[ctrl]["value"], 4),
                            "formula": f_c(round(groups[ctrl]["value"], 4)), "V": round(float(v_c), 4)},
                "reduction": {"formula": f"(1 − treated / control) × 100 = (1 − {_g(v_t, 2)} / {_g(v_c, 2)}) × 100",
                              "value_pct": red},
                "with_numbers": numbers, "warnings": warns}
        calcs.append(calc)
        if any(any(d in w for d in DROP_IMAGE_IF) for w in warns):
            calc["dropped"] = True
            log.append({"figure": key, "series": name, "dropped": warns})
            continue
        if red is not None:
            e = _reduction_entry(name, red, None, ctrl, fig, key, resolver, warns,
                                 {"bar": name, "control": ctrl},
                                 {"equation": eq_red, "with_numbers": numbers, "why": why_axis})
            e["measure"] = measure
            out["tumor_reduction"].append(e)
    if kind == "absolute" and not weight:
        unit = _axis_unit(fig["y_axis"], False) or "mm3"
        for name, g in groups.items():
            if g["value"] < 0:
                continue
            out["tumor_size_or_volume"].append({
                "value": round(g["value"], 4), "unit": unit,
                "sample_code": resolver.resolve(name) or "not extractable", "state": "absolute",
                "comparasion": None, "is_control": name == ctrl, "source": "image", "figure": key,
                "warnings": list(figure_warns),
                "from": {"image": fig["file"], "bar": name, "points": g["points"], "y_axis": fig["y_axis"]}})


def image_entries(images_raw, resolver, organized, v0_override=None):
    out: Dict[str, list] = defaultdict(list)
    log: List[dict] = []
    calcs = {"V0": None, "tumour_reduction": []}
    figs = clean_image_json(images_raw or {})
    v0info = resolve_v0(organized, figs)
    calcs["V0"] = v0info
    if not figs:
        return out, log, calcs

    timecourse, bars = [], []
    for key, fig in figs.items():
        if not fig["series"]:
            log.append({"figure": key, "image": fig["file"], "used_as": None,
                        "reason": "no usable series", "warnings": fig["warnings"]})
            continue
        organ_labels = fig["categorical"] and (
            sum(1 for n in fig["series"] if _identify_organ(n)) > len(fig["series"]) / 2
            or sum(1 for pts in fig["series"].values() for l, _ in pts if _identify_organ(l))
            > sum(len(p) for p in fig["series"].values()) / 2)
        if BIO_AXIS_RX.search(fig["y_axis"] or "") or organ_labels:
            _bio_entries(key, fig, resolver, out, log)
            continue
        kind = TUMOUR_MOD.classify_axis(fig["y_axis"], fig["series"]) if TUMOUR_MOD else None
        if kind is None:
            log.append({"figure": key, "image": fig["file"], "used_as": None,
                        "reason": f"y-axis not tumour / biodistribution: {fig['y_axis']}"})
            continue
        (bars if fig["categorical"] else timecourse).append((key, fig, kind))

    bars.sort(key=lambda t: bool(WEIGHT_AXIS_RX.search(t[1]["y_axis"] or "")))
    for key, fig, kind in timecourse:
        fv0 = v0info
        if v0_override and key in v0_override:
            fv0 = {"value": float(v0_override[key]), "rule": "manual --v0", "from": "v0 file"}
        if not kind.startswith("reduction"):
            log.append({"figure": key, "image": fig["file"], "used_as": "tumour", "axis_type": kind,
                        "V0": fv0.get("value"), "warnings": fig["warnings"],
                        "series_warnings": dict(fig["series_warnings"])})
        _tumour_from_timecourse(key, fig, kind, fv0, resolver, out, calcs["tumour_reduction"], log)
    for key, fig, kind in bars:
        fv0 = v0info
        if v0_override and key in v0_override:
            fv0 = {"value": float(v0_override[key]), "rule": "manual --v0", "from": "v0 file"}
        _tumour_from_bars(key, fig, kind, fv0, resolver, out, calcs["tumour_reduction"], log)
    return out, log, calcs


# ===========================================================================
# 4. FILL LOGIC (paragraph > table > image)
# ===========================================================================

def coverage_key(field: str, entry: dict) -> Tuple:
    s = norm_name(sample_of(entry)) or None
    if field == "biodistribution":
        return (s, organ_of(entry))
    return (s,)


def _vol_kind(e: dict) -> str:
    return "change" if str(e.get("comparasion") or "").lower() in ("increase", "decrease", "change") else "absolute"


def fill_field(organized, field, candidates, source, fill_level, report) -> None:
    """Biodistribution is per (formulation, organ, TIME): a 2 h value is not
    blocked by a 1 h value; an entry without time blocks every time."""
    rep = report.setdefault(field, {"paragraph": 0, "table": 0, "image": 0, "skipped": []})
    current = organized.get(field) or []
    if not isinstance(current, list):
        return
    dicts = [e for e in current if isinstance(e, dict) and entry_number(e) is not None]
    plain = [e for e in current if not isinstance(e, dict) and entry_number(e) is not None]
    field_has_values = bool(dicts or plain)
    candidates = list(candidates)
    if not candidates:
        return
    if fill_level == "field" and field_has_values:
        rep["skipped"].append({"source": source, "n": len(candidates),
                               "reason": "field already filled by a higher-priority source"})
        return

    covered: Dict[Tuple, List[dict]] = defaultdict(list)
    for e in dicts:
        covered[coverage_key(field, e)].append(e)
    known_values = [(entry_number(e), sample_of(e) is None, coverage_key(field, e), e) for e in dicts]
    known_values += [(entry_number(v), True, None, None) for v in plain]

    def blocking(key, c):
        if key[0] is None or key not in covered:
            return None
        if field == "tumor_reduction" and c.get("source") == "image":
            # a reduction calculated from a figure is kept NEXT TO the reported one (both go to the dataset)
            return next((e for e in covered[key] if e.get("source") == "image"
                         and e.get("figure") == c.get("figure")), None)
        if field == "tumor_size_or_volume":
            # an absolute volume is not blocked by an 'increase of 220 mm³', nor by a value at another time
            for e in covered[key]:
                same_kind = _vol_kind(e) == _vol_kind(c)
                te, tc = NV.time_days(e), NV.time_days(c)
                if same_kind and (te is None or tc is None or abs(te - tc) < 1e-6):
                    return e
            return None
        if field != "biodistribution":
            return covered[key][0]
        ct = time_of(c)
        for e in covered[key]:
            et = time_of(e)
            if ct is None or et is None or abs(et - ct) < 1e-6:
                return e
        return None

    for c in candidates:
        key = coverage_key(field, c)
        num = entry_number(c)
        label = {"source": source, "sample": c.get("sample_code"), "value": c.get("value"),
                 "from": c.get("from")}
        if field == "biodistribution":
            label["organ"] = c.get("organ")
            label["time"] = c.get("time")
        kept = blocking(key, c)
        if kept is not None:
            rep["skipped"].append({**label, "reason": "sample already reported by higher-priority source",
                                   "kept": {"source": kept.get("source"), "value": kept.get("value"),
                                            "from": kept.get("from")}})
            continue
        dup = None if (field == "tumor_reduction" and c.get("source") == "image" and key[0] is not None) else next((kv for kv in known_values if kv[0] is not None and num is not None
                    and abs(kv[0] - num) <= SAME_VALUE_RTOL * max(abs(kv[0]), abs(num), 1e-9)
                    and (kv[1] or key[0] is None)
                    and (field != "biodistribution" or kv[2] is None or kv[2][1] == key[1])), None)
        if dup:
            k = dup[3] or {}
            rep["skipped"].append({**label, "reason": "same value already present (unnamed sample)",
                                   "kept": {"source": k.get("source"), "value": k.get("value"),
                                            "from": k.get("from")}})
            continue
        if key[0] is None and field_has_values and field != "biodistribution":
            rep["skipped"].append({**label, "reason": "no sample name and field already has values"})
            continue
        organized[field].append(c)
        covered[key].append(c)
        known_values.append((num, key[0] is None, key, c))
        field_has_values = True
        rep[source] = rep.get(source, 0) + 1      # si_table / si_paragraph / si_image too


# ===========================================================================
# 5. MAIN FORMULATION, PER-FORMULATION ZETA / PDI, AVERAGES
# ===========================================================================

def main_formulation(entries: dict, texts: List[str]) -> dict:
    """The formulation the paper is about = the named sample (with size/zeta/PDI/EE)
    mentioned in the most paragraphs ('tNLG (tumor-specific)' counted as 'tNLG')."""
    names: "OrderedDict[str, int]" = OrderedDict()
    for f in ("size_nm", "zeta_potential_mv", "pdi", "encapsulation_efficiency_pct"):
        for e in entries.get(f, []):
            s = sample_of(e) if isinstance(e, dict) else None
            if s:
                names[s] = names.get(s, 0) + 1
    counts = {}
    for name in names:
        b = base_name(name)
        if len(b) < 2:
            continue
        rx = re.compile(r"(?<![A-Za-z0-9])" + re.escape(b) + r"s?(?![A-Za-z0-9])", re.I)
        counts[name] = sum(1 for t in texts if rx.search(t or ""))
    if not counts:
        return {"name": None, "mentions": {}, "rule": "no named formulation with size/zeta/PDI/EE"}
    best = max(counts, key=lambda n: (counts[n], names[n]))
    if counts[best] == 0:
        return {"name": None, "mentions": counts, "rule": "no formulation name found in the paragraphs"}
    return {"name": best, "mentions": dict(sorted(counts.items(), key=lambda kv: -kv[1])),
            "rule": "named formulation mentioned in the most paragraphs"}


def _mean_of(entries: List[dict]) -> Tuple[Optional[float], str, list]:
    """Mean of exact values (and range midpoints). Bounds ('<0.2') are listed but never averaged;
    if a group only has bounds, the tightest bound is reported instead of a number."""
    used, rows, bounds = [], [], []
    for e in entries:
        num, how = NV.number_for_mean(e.get("value"))
        rows.append({"value": e.get("value"), "number_used": num, "how": how,
                     "source": e.get("source"), "from": e.get("from")})
        if num is not None:
            used.append(num)
        else:
            p = NV.parse_value(e.get("value"))
            if p["operator"]:
                bounds.append(NV.text_of(p))
    if used:
        m = sum(used) / len(used)
        f = f"({' + '.join(_g(v) for v in used)}) / {len(used)} = {_g(m)}"
        if bounds:
            f += f"   (bounds not averaged: {', '.join(bounds)})"
        return m, f, rows
    return None, ("only bounds: " + ", ".join(bounds)) if bounds else "no number", rows


def per_sample(entries: List[dict]) -> "OrderedDict[Optional[str], dict]":
    groups: "OrderedDict[Optional[str], dict]" = OrderedDict()
    for e in entries:
        if not isinstance(e, dict):
            continue
        p = NV.parse_value(e.get("value"))
        if p["value"] is None and p["operator"] is None:
            continue
        s = sample_of(e)
        k = norm_name(base_name(s)) if s else None
        g = groups.setdefault(k, {"sample": s or "(no formulation name)", "entries": []})
        g["entries"].append(e)
    for g in groups.values():
        g["mean"], g["formula"], g["values"] = _mean_of(g["entries"])
        if g["mean"] is None:
            g["bound_only"] = g["formula"]
    return groups


def choose_paper_value(groups, main_name) -> Tuple[Optional[dict], str]:
    mk = norm_name(base_name(main_name)) if main_name else None
    if mk and mk in groups:
        return groups[mk], f"value of the main formulation '{main_name}'"
    if None in groups:
        return groups[None], ("the main formulation has no own value: used the values without a "
                              "formulation name (paragraph text about the paper's particle)")
    if groups:
        m, f, _ = _mean_of([e for g in groups.values() for e in g["entries"]])
        return ({"sample": "(all formulations)", "mean": m, "formula": f},
                "no value for the main formulation and none without a name: mean of all formulations")
    return None, "no values"


def charge_of(z: float) -> str:
    return "negative" if z < -10 else "neutral" if z < 10 else "positive"


def pdi_bin(p: float) -> str:
    return "0-0.1" if p <= 0.1 else "0.1-0.2" if p <= 0.2 else "0.2-0.3" if p <= 0.3 else ">0.3"


def explain_and_summarise(entries: dict, main: dict) -> dict:
    out = {"main_formulation": main}
    groups = defaultdict(list)
    for e in entries.get("size_nm", []):
        if isinstance(e, dict):
            groups[e.get("drug_name", "unknown")].append(e)
    size_rows = []
    for drug, es in groups.items():
        avg, formula, rows = _mean_of(es)
        if avg is None and formula == "no number":
            continue
        cat = None if avg is None else "0-10" if avg <= 10 else "10-100" if avg <= 100 else "100-200" if avg <= 200 else ">200"
        size_rows.append({"group (drug_name)": drug, "values": rows, "formula": formula, "mean": avg,
                          "size_category": cat})
    if size_rows:
        out["size_nm"] = {"rule": "size.py: mean per formulation (drug_name)", "groups": size_rows}

    for field, unit, cat_name, cat_fn in (("zeta_potential_mv", "mV", "charge_group", charge_of),
                                          ("pdi", None, "pdi_bin", pdi_bin)):
        g = per_sample(entries.get(field, []))
        if not g:
            continue
        chosen, why = choose_paper_value(g, main.get("name"))
        def rnd(x):
            return None if x is None else round(x, 4)

        def cat(x, bound_text=None):
            if x is not None:
                return cat_fn(x)
            p = NV.parse_value((bound_text or "").replace("only bounds: ", "").split(",")[0])
            if p["operator"]:
                return NV.text_of(p) + " (bound only)"   # '<0.2' is NOT a bin: it may be 0.05 or 0.19
            return None
        out[field] = {
            "rule": "mean PER FORMULATION of exact values; bounds (<0.2) are never averaged; the paper value is the "
                    "main formulation (not the mean of all)",
            "by_formulation": [{"sample": v["sample"], "values": v["values"], "formula": v["formula"],
                                "mean": rnd(v["mean"]), cat_name: cat(v["mean"], v.get("bound_only"))} for v in g.values()],
            "paper_value": {"sample": chosen["sample"], "value": rnd(chosen["mean"]),
                            "formula": chosen["formula"], cat_name: cat(chosen["mean"], chosen.get("bound_only")),
                            "why": why, "unit": unit}}
        if field == "zeta_potential_mv":
            out[field]["paper_value"]["category_rule"] = "< -10 mV negative, -10 to 10 neutral, >= 10 positive"
    return out


def make_post_overrides(summary: dict, dose_notes: list) -> dict:
    """Replacements for three reorganize_pipeline post-processors (see docstring)."""

    def zeta(organized):
        s = summary.get("zeta_potential_mv")
        if not s:
            return
        pv = s["paper_value"]
        organized["zeta_potential_mv"] = [{"value": pv["value"], "unit": "mV", "sample_code": pv["sample"],
                                           "basis": pv["why"]}]
        organized["zeta_potential_by_formulation"] = [
            {"sample": r["sample"], "value": r["mean"], "charge_group": r["charge_group"]}
            for r in s["by_formulation"]]
        organized["charge_group"] = pv["charge_group"]

    def charge(organized):
        pass                                         # done in zeta()

    def pdi(organized):
        s = summary.get("pdi")
        if not s:
            return
        organized["pdi"] = s["paper_value"]["pdi_bin"]
        organized["pdi_by_formulation"] = [{"sample": r["sample"], "value": r["mean"], "pdi_bin": r["pdi_bin"]}
                                           for r in s["by_formulation"]]

    def dose(organized):
        if "dose_group" not in organized:
            return
        forms = organized.get("formulations") or {}
        fmap = {norm_name(k): v for k, v in forms.items()} if isinstance(forms, dict) else {}
        kept = []
        for d in organized["dose_group"]:
            if not isinstance(d, dict):
                continue
            v = as_number(d.get("value"))
            if v is None or v == 0:
                dose_notes.append({"entry": d, "reason": "value 0 or null"})
                continue
            if d.get("unit") in {"μg/mL", "µg/mL", "not extractable"}:
                dose_notes.append({"entry": d, "reason": "in-vitro concentration / no unit, not a dose"})
                continue
            if _is_null(d.get("therapeutic_molecule")):
                f = fmap.get(norm_name(d.get("sample_code")))
                if f:
                    d["therapeutic_molecule"] = f.get("therapeutic_molecule")
            kept.append(d)
        organized["dose_group"] = kept

    def numeric(organized):
        """Replaces normalize_numeric_fields: '186.7±5.3' -> value 186.7 + sd 5.3; '<0.2' -> value None,
        operator '<', max 0.2 (a bound is never averaged by the size/zeta/PDI steps); '55 to 60' -> min/max
        (value = midpoint, operator 'range'); units converted to one canonical unit per field."""
        for field in sorted(STRUCTURED_FIELDS):
            for e in organized.get(field) or []:
                if isinstance(e, dict) and ("value" in e or "percent" in e):
                    structure_value(field, e)

    return {"average_zeta_potential": zeta, "charge_group": charge, "average_pdi": pdi,
            "normalize_dose_group": dose, "normalize_numeric_fields": numeric}


STRUCTURED_FIELDS = {"size_nm", "pdi", "zeta_potential_mv", "encapsulation_efficiency_pct", "drug_loading_pct",
                     "tumor_size_or_volume", "tumor_reduction", "ic50", "dose_group", "biodistribution"}


def structure_value(field: str, e: dict) -> dict:
    if e.get("_structured"):
        return e
    raw = e.get("value", e.get("percent"))
    p = NV.parse_value(raw)
    if p["sd"] is None and as_number(e.get("sd")) is not None:
        p["sd"] = abs(as_number(e.get("sd")))
    unit, factor, note = NV.normalize_unit(field, e.get("unit"))
    p = NV.apply_unit(p, factor)
    e["value_raw"] = raw
    e["value"] = ((p["min"] + p["max"]) / 2 if p["operator"] == "range" else p["value"])
    for k in ("sd", "operator", "min", "max"):
        if p[k] is not None:
            e[k] = p[k]
    if e.get("unit") != unit:
        e["unit_raw"] = e.get("unit")
        e["unit"] = unit
    if note:
        e["unit_note"] = note
    if field == "dose_group" and e.get("therapeutic_molecule"):
        c = NV.canon_drug(e["therapeutic_molecule"])
        e["therapeutic_molecule_raw"] = e["therapeutic_molecule"]
        e["therapeutic_molecule"] = NV.drug_label(c)
    e["_structured"] = True
    return e


def flag_entries(organized: dict, texts: List[str]) -> Dict[str, int]:
    """Point 8: plausibility + 'from a cited sentence' flags on every value, BEFORE the snapshot, so the
    merged JSON, the provenance and the dataset all carry them. Nothing is dropped."""
    n = defaultdict(int)
    for field in sorted(STRUCTURED_FIELDS):
        for e in organized.get(field) or []:
            if not isinstance(e, dict):
                continue
            p = NV.parse_value(e.get("value", e.get("percent")))
            unit, factor, _ = NV.normalize_unit(field, e.get("unit"))
            p = NV.apply_unit(p, factor)
            flags = list(e.get("flags") or [])
            flags += [f for f in NV.plausibility_flags(field, p, unit) if f not in flags]
            if e.get("source", "paragraph") == "paragraph":
                paras = [texts[f["paragraph"] - 1] for f in (e.get("from") or [])
                         if isinstance(f, dict) and isinstance(f.get("paragraph"), int) and 1 <= f["paragraph"] <= len(texts)]
                cf = NV.citation_flag(p, paras)
                if cf and cf not in flags:
                    flags.append(cf)
            if flags:
                e["flags"] = flags
                n[field] += len(flags)
    return dict(n)


def _resolved(entry: Any) -> dict:
    """Accept both shapes of paper_fields:
       new  (paper_fields.resolve):           {"value": ..., "all": [...], "rule": ...}
       old  (formulation_dataset._paper_fields): [{"value": ..., "paragraphs": n}, ...]  (most frequent first)"""
    if isinstance(entry, dict):
        return entry
    if isinstance(entry, list):
        vals = [x.get("value") if isinstance(x, dict) else x for x in entry]
        vals = [v for v in vals if v is not None]
        return {"value": vals[0] if vals else None, "all": vals, "rule": "most frequent (old paper_fields format)"}
    return {"value": entry}


def apply_resolved_fields(organized: dict, pf: Dict[str, Any]) -> None:
    """Point 5: one value per paper-level field in the merged record (every value seen stays in
    _provenance.paper_fields with its paragraph count and the reason it was dropped)."""
    pf = {k: _resolved(v) for k, v in (pf or {}).items()}
    simple = ["type", "subtype", "tumor_model", "immune_status", "cancer_type", "breast_cancer_subtype",
              "study_strategy", "route", "route_subtype", "targeting_type", "peg_coat", "lamellarity"]
    for f in simple:
        if f in pf:
            organized[f] = pf[f].get("value")
    if "type" in pf:
        organized["type"] = {"type": pf["type"].get("value"), "subtype": (pf.get("subtype") or {}).get("value")}
        organized.pop("subtype", None)
    if "therapy" in pf:
        organized["therapy"] = {"main": pf["therapy"].get("value"), "all": pf["therapy"].get("all", []),
                                "combined": (pf.get("combined_therapy") or {}).get("value"),
                                "combined_detail": (pf.get("combined_therapy") or {}).get("detail")}
    if "imaging" in pf:
        organized["imaging"] = pf["imaging"].get("all", [])
    lc = pf.get("lipid_composition") or {}
    if lc.get("components"):                     # only the new format carries the full composition + ratios
        organized["lipid_composition"] = {k: lc.get(k) for k in ("value", "components", "ratio", "ratio_type",
                                                                  "pct_text", "confidence", "rule")}


# ===========================================================================
# 6. MAIN ENTRY POINT
# ===========================================================================

def merge_paper(paragraph_data: dict, tables=None, images: Optional[dict] = None,
                v0: Optional[Dict[str, float]] = None, fill_level: str = "sample",
                skip_post: Iterable[str] = (), keep_entries: bool = False,
                paper_id: Optional[str] = None, use_overrides: bool = True,
                build_dataset: bool = True, si=None,
                si_alias: Optional[dict] = None) -> dict:
    organized, paragraph_index, origin, removed, texts, corrections = organize_paragraphs(paragraph_data)
    resolver = NameResolver(organized)

    report: dict = {}
    for field in FILLABLE_FIELDS:
        n = sum(1 for e in organized.get(field, []) or [] if entry_number(e) is not None)
        if n:
            report[field] = {"paragraph": n, "table": 0, "image": 0, "skipped": []}

    tables_data, table_meta, table_decisions = load_tables(tables)
    for field, cands in table_entries(tables_data, table_meta, resolver).items():
        fill_field(organized, field, cands, "table", fill_level, report)

    imgs = images or {}
    if paper_id:
        imgs = {k: v for k, v in imgs.items() if paper_of_image(k) == paper_id}
    if imgs and TUMOUR_MOD is None:
        print(f"  !! {paper_id}: {len(imgs)} figure(s) NOT used for tumour calculations: "
              f"calculate_tumour_reduction.py is missing")
    i_entries, image_log, calcs = image_entries(imgs, resolver, organized, v0)
    for field, cands in i_entries.items():
        fill_field(organized, field, cands, "image", fill_level, report)

    # ---- supplementary information: fills ONLY what the paper left empty ---- si-merge patch v2
    #      si_table > si_paragraph > si_image (see si_sources.py for the four rules)
    priority = ["paragraph", "table", "image"]
    si_report = None
    if si:
        from si_sources import SI_SOURCES, fill_from_si   # lazy: avoids a circular import
        si_report = fill_from_si(organized, resolver, report, fill_level, si,
                                 v0=v0, alias=si_alias)
        priority += list(SI_SOURCES)

    # paragraph-reported tumour reductions: no calculation, say so
    for e in organized.get("tumor_reduction", []) or []:
        if isinstance(e, dict) and e.get("source") == "paragraph":
            e.setdefault("calculation", {"equation": "none: value reported in the text",
                                         "why": "paragraphs have priority over tables and images"})

    flag_counts = flag_entries(organized, texts)
    merged_entries = copy.deepcopy({k: organized[k] for k in FILLABLE_FIELDS if organized.get(k)})
    main = main_formulation(merged_entries, texts)
    summary = explain_and_summarise(merged_entries, main)
    calcs["averages"] = summary
    other = other_fields_provenance(organized, origin, paragraph_index)

    snapshot = copy.deepcopy(dict(organized))          # merged values, before any post-processor
    dataset = None
    if build_dataset:
        from formulation_dataset import build_dataset as _build   # lazy: avoids a circular import
        dataset = _build(snapshot, texts, paper_id, calcs.get("V0"), other,
                         paragraph_data.get("source"))

    dose_notes: List[dict] = []
    overrides = make_post_overrides(summary, dose_notes) if use_overrides else {}
    skip = set(skip_post)
    post_errors = []
    for name in PIPELINE_POST_ORDER:
        if name in skip:
            continue
        try:
            (overrides.get(name) or POST_PROCESSORS[name])(organized)
        except Exception as e:
            post_errors.append({"post_processor": name, "error": f"{type(e).__name__}: {e}"})
    if main.get("name"):
        organized["main_formulation"] = main["name"]
    if dataset is not None:
        apply_resolved_fields(organized, dataset["paper_fields"])

    result = dict(organized)
    result["_merge_report"] = {
        "paper": paper_id, "priority": priority, "fill_level": fill_level, "si": si_report,
        "fields": report, "images": image_log, "tables": table_decisions,
        "removed_at_input": removed, "corrected_at_input": corrections, "dose_group_removed": dose_notes,
        "replaced_post_processors": sorted(overrides), "skipped_post_processors": sorted(skip),
        "post_processor_errors": post_errors, "flags": flag_counts, "missing_modules": MISSING_MODULES,
    }
    if keep_entries:
        result["_merged_entries"] = merged_entries
    result["_provenance"] = {
        "paper": paper_id,
        "inputs": {"paragraphs": len(paragraph_index),
                   "tables": sorted({m.get("name") for m in table_meta.values() if m.get("name")}),
                   "images": sorted(imgs, key=_natural_key)},
        "paragraph_index": paragraph_index,
        "values": merged_entries,
        "other_fields": other,
        "calculations": calcs,
        "tables": table_decisions,
        "removed_at_input": removed,
        "corrected_at_input": corrections,
        "skipped": {f: r["skipped"] for f, r in report.items() if r["skipped"]},
        "images": image_log,
        "paper_fields": dataset["paper_fields"] if dataset else None,
        "si": si_report,
    }
    if dataset is not None:
        result["dataset"] = dataset
    return result


def si_filled(field_report: dict) -> int:
    """How many values of this field came from the supplementary information."""
    return sum(v for k, v in field_report.items()
               if k.startswith("si_") and isinstance(v, int))


def _load_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8")) if path else None


def write_outputs(result: dict, out_path: Path) -> Path:
    prov = result.pop("_provenance", None)
    dataset = result.pop("dataset", None)
    if dataset is not None:
        dataset = dict(dataset)
        trace = dataset.pop("trace", {})
        stem = out_path.stem.replace("_merged", "")
        ds_path = out_path.with_name(stem + "_formulations.json")
        ds_path.write_text(json.dumps(dataset, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
        out_path.with_name(stem + "_trace.json").write_text(
            json.dumps(trace, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    out_path.write_text(json.dumps(result, indent=4, ensure_ascii=False, default=str), encoding="utf-8")
    prov_path = out_path.with_name(out_path.stem.replace("_merged", "") + "_provenance.json")
    if prov is not None:
        prov_path.write_text(json.dumps(prov, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return prov_path


def main() -> None:
    ap = argparse.ArgumentParser(description="Merge paragraph, table and image extractions of one paper.")
    ap.add_argument("--paragraphs", required=True)
    ap.add_argument("--tables")
    ap.add_argument("--images")
    ap.add_argument("--paper-id")
    ap.add_argument("--si-paragraphs", help="results/<paper>__si.json")
    ap.add_argument("--si-tables", help="blocks/<paper>__si_content.json")
    ap.add_argument("--si-images", help="image_results.json of the SI figures")
    ap.add_argument("--si-name", help="name of the SI document (default <paper-id>__si)")
    ap.add_argument("--si-alias", help='JSON {"L3": "LNP-3"}: SI name -> formulation of the paper')
    ap.add_argument("--v0")
    ap.add_argument("--fill-level", choices=["sample", "field"], default="sample")
    ap.add_argument("--skip-post", nargs="*", default=[])
    ap.add_argument("--no-overrides", action="store_true",
                    help="use your original zeta/charge/pdi/dose post-processors")
    ap.add_argument("--keep-entries", action="store_true")
    ap.add_argument("-o", "--output", required=True)
    args = ap.parse_args()
    si_doc = None
    if args.si_paragraphs or args.si_tables or args.si_images:
        si_doc = {"name": args.si_name or (f"{args.paper_id}__si" if args.paper_id else "SI"),
                  "paragraphs": _load_json(args.si_paragraphs), "tables": args.si_tables,
                  "images": _load_json(args.si_images) or {}}
    result = merge_paper(_load_json(args.paragraphs), tables=args.tables, images=_load_json(args.images),
                         v0=_load_json(args.v0), fill_level=args.fill_level, skip_post=args.skip_post,
                         keep_entries=args.keep_entries, paper_id=args.paper_id,
                         use_overrides=not args.no_overrides, si=si_doc,
                         si_alias=_load_json(args.si_alias))
    rep = result["_merge_report"]
    prov_path = write_outputs(result, Path(args.output))
    print(f"Saved {args.output} and {prov_path}")
    for f, r in sorted(rep["fields"].items()):
        print(f"  {f:<30} paragraph={r.get('paragraph', 0):<3} +table={r.get('table', 0):<3} "
              f"+image={r.get('image', 0):<3} +SI={si_filled(r):<3} skipped={len(r['skipped'])}")
    if rep.get("si"):
        from si_sources import si_line
        print(si_line(rep["si"]))


if __name__ == "__main__":
    main()
