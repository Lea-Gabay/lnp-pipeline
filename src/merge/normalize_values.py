"""
normalize_values.py
===================
One place for the rules that turn an extracted cell into a clean number (points 6, 7, 8):

    parse_value("186.7±5.3")  -> value 186.7, sd 5.3
    parse_value("<0.2")       -> operator "<", max 0.2, value None   (a bound is never averaged)
    parse_value("55 to 60%")  -> operator "range", min 55, max 60
    normalize_unit("size_nm", 0.12, "µm") -> 120 nm, note "µm -> nm (x1000)"
    plausibility_flags(...)   -> ["outside 0-1 (PDI)"]  (flag, never drop)
    citation_flag(...)        -> "the sentence cites other work (et al. / [n])"

Also the drug labels shared by the dataset and the merged JSON (GEM -> Gemcitabine, DiR -> DiR).
"""

import re
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# 7. nulls: every spelling of "nothing" becomes None, once, at the start
# ---------------------------------------------------------------------------

NULL_STRINGS = {"null", "none", "not extractable", "not_extractable", "not extracted", "n/a", "na", "nan", "",
                "-", "--", "unknown", "not reported", "not available", "not specified", "unspecified"}


def is_null(v: Any) -> bool:
    if v is None:
        return True
    if isinstance(v, float) and v != v:
        return True
    return isinstance(v, str) and v.strip().lower() in NULL_STRINGS


def normalize_nulls(obj: Any) -> Any:
    """'null', 'not_extractable', 'unknown', 'N/A', '' ... -> None everywhere. None items are removed from
    lists and keys that are themselves a null word ('not_extractable': {...}) are removed from dicts."""
    if isinstance(obj, str):
        return None if is_null(obj) else obj
    if isinstance(obj, list):
        return [v for v in (normalize_nulls(x) for x in obj) if v is not None]
    if isinstance(obj, dict):
        return {k: normalize_nulls(v) for k, v in obj.items() if not (isinstance(k, str) and is_null(k))}
    return obj


# ---------------------------------------------------------------------------
# 6. numbers
# ---------------------------------------------------------------------------

_NUM = r"-?\d+(?:\.\d+)?"
_UNIT_STRIP = re.compile(r"(%\s*id\s*/\s*g|%\s*id|nm|mv|%|mg\s*/\s*kg|[µμu]g\s*/\s*kg|[µμu]g\s*/\s*ml|mg\s*/\s*ml|"
                         r"[µμu]m|mm\s*\^?\s*3|mm³|cm\s*\^?\s*3|cm³|ml|[µμu]l|nM|[µμu]M|h)\b|%|³", re.I)


def parse_value(raw: Any) -> Dict[str, Any]:
    """value / sd / operator / min / max. operator: None (exact), '~', '<', '<=', '>', '>=', 'range'."""
    out = {"raw": raw, "value": None, "sd": None, "operator": None, "min": None, "max": None}
    if isinstance(raw, bool):
        return out
    if isinstance(raw, (int, float)):
        if raw == raw:
            out["value"] = float(raw)
        return out
    if not isinstance(raw, str):
        return out
    t = (raw.replace("−", "-").replace("–", "-").replace("—", "-").replace("∼", "~").replace("≈", "~")
            .replace("+/-", "±").replace("+-", "±"))
    t = re.sub(r"(?<=\d),(?=\d{3}\b)", "", t)              # 1,100 -> 1100
    t = t.replace(",", ".")
    t = _UNIT_STRIP.sub("", t).strip().rstrip(".").strip()
    m = re.fullmatch(rf"({_NUM})\s*±\s*({_NUM})", t)
    if m:
        out.update(value=float(m.group(1)), sd=abs(float(m.group(2))))
        return out
    # '~' BETWEEN two numbers is a range separator ('300~600 nm'), not an approximation.
    # A leading '~' cannot reach here - this pattern needs a number first - so '~190' still
    # falls through to the approximation branch below.
    m = re.fullmatch(rf"({_NUM})\s*(?:-|to|and|~)\s*({_NUM})", t, re.I)
    if m:
        a, b = float(m.group(1)), float(m.group(2))
        out.update(operator="range", min=min(a, b), max=max(a, b))
        return out
    # 'approx\\w*' so that 'approximately 85%' matches, not only 'approx. 85'; plus 'ca.'
    # (the dot is required - bare 'Ca' is calcium), 'circa', 'roughly', 'nearly', 'almost'.
    m = re.fullmatch(rf"(<=|>=|≤|≥|<|>|~|approx\w*\.?|about|around|ca\.|circa|roughly|nearly|almost)"
                     rf"\s*({_NUM})", t, re.I)
    if m:
        op = {"≤": "<=", "≥": ">="}.get(m.group(1), m.group(1)).lower()
        if op not in ("<", "<=", ">", ">="):      # anything that is not a comparison is '~'
            out.update(value=float(m.group(2)), operator="~")
        else:
            v = float(m.group(2))
            out.update(operator=op, min=v if op.startswith(">") else None, max=v if op.startswith("<") else None)
        return out
    m = re.fullmatch(rf"({_NUM})\s*(<|>)", t)                # '4<' / '3>' (written after the number)
    if m:
        v = float(m.group(1))
        op = ">" if m.group(2) == "<" else "<"
        out.update(operator=op, min=v if op == ">" else None, max=v if op == "<" else None)
        return out
    m = re.fullmatch(_NUM, t)
    if m:
        out["value"] = float(t)
    return out


def number_for_mean(raw: Any) -> Tuple[Optional[float], str]:
    """(number, how). Bounds give None: '<0.2' says nothing about the mean. A range gives its midpoint."""
    p = parse_value(raw)
    if p["value"] is not None:
        return p["value"], "exact" if p["operator"] is None else "approximate"
    if p["operator"] == "range":
        return (p["min"] + p["max"]) / 2, f"midpoint of {p['min']:g}-{p['max']:g}"
    if p["operator"]:
        return None, f"bound {p['operator']}{(p['max'] if p['max'] is not None else p['min']):g}: not averaged"
    return None, "not a number"


def text_of(p: Dict[str, Any]) -> Optional[str]:
    if p.get("value") is not None:
        s = f"{p['value']:g}" + (f" ± {p['sd']:g}" if p.get("sd") is not None else "")
        return ("~" + s) if p.get("operator") == "~" else s
    if p.get("operator") == "range":
        return f"{p['min']:g}-{p['max']:g}"
    if p.get("operator"):
        return f"{p['operator']}{(p['max'] if p['max'] is not None else p['min']):g}"
    return None if p.get("raw") is None else str(p["raw"])


# ---------------------------------------------------------------------------
# 6. units: one canonical unit per field, never mix %ID/g with %ID
# ---------------------------------------------------------------------------

CANONICAL_UNIT = {"size_nm": "nm", "zeta_potential_mv": "mV", "pdi": None, "encapsulation_efficiency_pct": "%",
                  "drug_loading_pct": "%", "tumor_reduction": "%", "tumor_size_or_volume": "mm³", "dose_group": "mg/kg"}

# (pattern, canonical unit, factor)
_UNIT_RULES = {
    "size_nm": [(r"^(d\.?\s*)?nm$", "nm", 1.0), (r"^[µμu]m$", "nm", 1000.0)],
    "zeta_potential_mv": [(r"^mv$", "mV", 1.0), (r"^v$", "mV", 1000.0)],
    "encapsulation_efficiency_pct": [(r"^%$|^percent$|^wt\s*%$", "%", 1.0)],
    "drug_loading_pct": [(r"^%$|^percent$|^wt\s*%$|^w/w\s*%$", "%", 1.0)],
    "tumor_reduction": [(r"^%$", "%", 1.0)],
    "tumor_size_or_volume": [(r"^mm\s*\^?\s*3$|^mm³$|^mm3$|^cubic\s*mm$", "mm³", 1.0),
                             (r"^cm\s*\^?\s*3$|^cm³$|^cm3$|^ml$|^cc$", "mm³", 1000.0),
                             (r"^[µμu]l$", "mm³", 1.0), (r"^mm$", "mm", 1.0), (r"^(mg)$", "mg", 1.0), (r"^g$", "mg", 1000.0)],
    "dose_group": [(r"^mg\s*/\s*kg$|^mgkg\^?-1$|^mg\s*kg\^?-1$", "mg/kg", 1.0),
                   (r"^[µμu]g\s*/\s*kg$|^[µμu]gkg\^?-1$", "mg/kg", 0.001),
                   (r"^g\s*/\s*kg$", "mg/kg", 1000.0), (r"^ng\s*/\s*kg$", "mg/kg", 1e-6)],
    "biodistribution": [(r"^%\s*id\s*/\s*g(\s*of\s*(organ|tissue))?$|^%\s*id\s*g\^?-1$|^%\s*injected\s*dose\s*(per|/)\s*g(ram)?$",
                         "%ID/g", 1.0),
                        (r"^%\s*id(\s*/\s*organ)?$|^%\s*injected\s*dose$", "%ID", 1.0),
                        (r"^%$", "%ID", 1.0)],
    "ic50": [(r"^[µμu]m$", "µM", 1.0), (r"^nm$", "nM", 1.0), (r"^[µμu]g\s*/\s*ml$", "µg/mL", 1.0),
             (r"^mg\s*/\s*ml$", "µg/mL", 1000.0), (r"^ng\s*/\s*ml$", "µg/mL", 0.001)],
}


def normalize_unit(field: str, unit: Any) -> Tuple[Optional[str], float, Optional[str]]:
    """(canonical unit, factor, note). Unknown units are kept as written (factor 1) and noted."""
    canon = CANONICAL_UNIT.get(field)
    if is_null(unit):
        return canon, 1.0, (f"no unit written: {canon} assumed" if canon else None)
    u = str(unit).strip().replace("^", "^").replace(" ", " ")
    low = re.sub(r"\s+", " ", u.lower())
    for rx, cu, factor in _UNIT_RULES.get(field, []):
        if re.search(rx, low):
            note = None
            if factor != 1.0:
                note = f"{u} -> {cu} (x{factor:g})"
            elif u != cu:
                note = f"{u} -> {cu}"
            if field == "biodistribution" and low.strip() == "%":
                note = "'%' read as %ID (percent of injected dose)"
            return cu, factor, note
    return u, 1.0, f"unit '{u}' not recognised for {field}: kept as written"


def apply_unit(p: Dict[str, Any], factor: float) -> Dict[str, Any]:
    if factor == 1.0:
        return p
    q = dict(p)
    for k in ("value", "sd", "min", "max"):
        if q.get(k) is not None:
            q[k] = q[k] * factor
    return q


# ---------------------------------------------------------------------------
# 8. plausibility + citations (flag, never drop)
# ---------------------------------------------------------------------------

PLAUSIBLE = {"size_nm": (1, 5000, "nm"), "pdi": (0, 1, ""), "zeta_potential_mv": (-100, 100, "mV"),
             "encapsulation_efficiency_pct": (0, 100, "%"), "drug_loading_pct": (0, 100, "%"),
             "dose_group": (0.01, 500, "mg/kg"), "tumor_reduction": (-100, 100, "%")}
ET_AL_RX = re.compile(r"\bet\s*al\b", re.I)
REF_RX = re.compile(r"\[\s*\d+(?:\s*[,–-]\s*\d+)*\s*\]|\(\s*\d+(?:\s*[,–-]\s*\d+)*\s*\)")
REPORTING_RX = re.compile(r"\breported\b|\bprevious(ly)?\b|\bliterature\b|\bother (studies|works|authors)\b|"
                          r"\bsimilar (data|results|values)\b|\bfound by\b|\baccording to\b|\bin accordance with\b|"
                          r"\bconsistent with\b|\bstudies (have )?(shown|demonstrated)\b", re.I)
_SENT_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z(\[])")


def plausibility_flags(field: str, p: Dict[str, Any], unit: Optional[str]) -> List[str]:
    rng = PLAUSIBLE.get(field)
    if not rng:
        return []
    lo, hi, u = rng
    if field == "dose_group" and unit != "mg/kg":
        return [f"dose unit '{unit}' is not mg/kg: not comparable"]
    nums = [x for x in (p.get("value"), p.get("min"), p.get("max")) if x is not None]
    bad = [x for x in nums if not (lo <= x <= hi)]
    if bad:
        return [f"outside plausible range {lo:g} to {hi:g} {u}".strip() + f" ({', '.join(f'{b:g}' for b in bad)})"]
    return []


def _num_patterns(p: Dict[str, Any]) -> List[str]:
    out = []
    for x in (p.get("value"), p.get("min"), p.get("max")):
        if x is None:
            continue
        s = f"{abs(x):g}"
        out.append(r"(?<![\d.])" + re.escape(s) + r"(?:\.0+)?(?![\d])")
    return out


def citation_flag(p: Dict[str, Any], paragraph_texts: List[str]) -> Optional[str]:
    """Flag when EVERY sentence that contains the number cites other work (et al. / [n] / (n))."""
    pats = _num_patterns(p)
    if not pats or not paragraph_texts:
        return None
    hits = []
    for text in paragraph_texts:
        for s in _SENT_SPLIT.split(text or ""):
            if any(re.search(px, s) for px in pats):
                hits.append(s)
    def cites(s):   # 'et al.', or a reference number together with 'reported / previous / similar data ...'
        return bool(ET_AL_RX.search(s) or (REF_RX.search(s) and REPORTING_RX.search(s)))
    if hits and all(cites(s) for s in hits):
        return f"the sentence cites other work (et al. / [n]): '{hits[0][:160]}'"
    return None


# ---------------------------------------------------------------------------
# drug labels (same name everywhere: therapeutic_molecule_a == dose_a_molecule)
# ---------------------------------------------------------------------------

ABBR = {"gem": "gemcitabine", "dfdc": "gemcitabine", "gemzar": "gemcitabine", "dtx": "docetaxel", "dox": "doxorubicin",
        "adr": "doxorubicin", "adriamycin": "doxorubicin", "cis": "cisplatin", "cddp": "cisplatin", "ptx": "paclitaxel",
        "5fu": "5-fluorouracil", "5-fu": "5-fluorouracil", "oxa": "oxaliplatin", "bn": "betulin", "lup": "lupeol",
        "mtx": "methotrexate", "cur": "curcumin", "icg": "indocyanine green", "sirna": "small interfering rna"}
DYE_LABEL = {"dir": "DiR", "dii": "DiI", "did": "DiD", "dio": "DiO", "c6": "Coumarin-6", "coumarin-6": "Coumarin-6",
             "coumarin 6": "Coumarin-6", "coumarin6": "Coumarin-6", "courmarin-6": "Coumarin-6", "cy3": "Cy3",
             "cy5": "Cy5", "cy5.5": "Cy5.5", "cy7": "Cy7", "fitc": "FITC", "rhodamine": "Rhodamine",
             "rhodamine b": "Rhodamine B", "rhodamine-dextran": "Rhodamine-dextran", "dapi": "DAPI",
             "hoechst": "Hoechst", "calcein": "Calcein", "nile red": "Nile red", "propidium iodide": "PI", "pi": "PI",
             "cfse": "CFSE"}
CHEMO_CATEGORIES = {"antimetabolite", "taxane", "anthracycline", "platinum_prodrug", "platinum", "alkylating_agent",
                    "vinca_alkaloid", "topoisomerase_inhibitor", "natural_product", "kinase_inhibitor", "chemotherapeutic"}


def canon_drug(name: Any) -> Optional[str]:
    if not isinstance(name, str) or is_null(name):
        return None
    n = re.sub(r"^(free|raw)\s+", "", name.strip().lower())
    n = re.sub(r"\s+(solution|suspension)$", "", n)
    return ABBR.get(n, n)


def drug_label(canon: Optional[str], display: Optional[Dict[str, str]] = None) -> Optional[str]:
    """One printable name per canonical drug (Gemcitabine, DiR, Lcn2 CRISPR knockout plasmid)."""
    if not canon:
        return None
    if canon in DYE_LABEL:
        return DYE_LABEL[canon]
    if display and display.get(canon):
        d = display[canon]
        return d[0].upper() + d[1:] if d.islower() else d
    return canon[0].upper() + canon[1:]


def drop_contained_names(names: List[str]) -> List[str]:
    """'crispr plasmid' is the same cargo as 'lcn2 crispr knockout plasmid': keep the longer, more specific one."""
    toks = {n: set(re.split(r"[\s\-/]+", n.lower())) for n in names}
    keep = []
    for n in names:
        if len(toks[n]) > 1 and any(m != n and toks[n] < toks[m] for m in names):
            continue
        keep.append(n)
    return keep


# ---------------------------------------------------------------------------
# time of a tumour measurement (to pick the LATEST one) and size / PDI categories
# ---------------------------------------------------------------------------

def time_days(e: dict) -> Optional[float]:
    """Image points carry a number (x axis, days); paragraphs carry '3rd week', 'day 21', '24 h'."""
    t = e.get("time")
    if isinstance(t, (int, float)) and not isinstance(t, bool):
        return float(t)
    for txt in (t, e.get("state")):
        if not isinstance(txt, str):
            continue
        m = re.search(r"(\d+(?:\.\d+)?)\s*(?:\^?\s*(?:st|nd|rd|th))?\s*(weeks?|wk|days?|d\b|h(?:ours?|rs?)?\b)", txt, re.I)
        if not m:
            m2 = re.search(r"(?:week|day)\s*(\d+(?:\.\d+)?)", txt, re.I)
            if m2:
                return float(m2.group(1)) * (7 if "week" in txt.lower() else 1)
            continue
        v, u = float(m.group(1)), m.group(2).lower()
        return v * 7 if u.startswith("w") else v / 24 if u.startswith("h") else v
    return None


SIZE_BINS = [(10, "<10"), (100, "10-100"), (200, "100-200"), (float("inf"), ">200")]
PDI_BINS = [(0.1, "0-0.1"), (0.2, "0.1-0.2"), (0.3, "0.2-0.3"), (float("inf"), ">0.3")]


def category(p: Dict[str, Any], bins) -> Optional[str]:
    """Bin of a value (upper edges inclusive, like the pipeline). A bound or range that spans several bins
    gives all of them ('0-0.1 or 0.1-0.2' for PDI <0.2): never a made-up single bin."""
    def bin_of(x):
        return next(lbl for edge, lbl in bins if x <= edge)
    if p.get("value") is not None:
        return bin_of(p["value"])
    lo = p.get("min") if p.get("min") is not None else 0.0
    hi = p.get("max")
    if p.get("operator") in ("<", "<="):
        hi = p["max"] - (1e-9 if p["operator"] == "<" else 0)
    elif p.get("operator") in (">", ">="):
        lo, hi = p["min"] + 1e-9, float("inf")
    if hi is None:
        return None
    labels = [lbl for i, (edge, lbl) in enumerate(bins) if edge >= lo and (i == 0 or bins[i - 1][0] < hi)]
    return " or ".join(labels) if labels else None
