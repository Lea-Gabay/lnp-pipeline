"""Stand-in for the real merge_sources.py: fill_field, coverage_key and the name helpers are
copied VERBATIM from merge_v5/merge_sources.py; the heavy extractors are stubs fed by the test."""
import re, unicodedata, json
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

FILLABLE_FIELDS = {"size_nm", "pdi", "zeta_potential_mv", "encapsulation_efficiency_pct",
                   "drug_loading_pct", "biodistribution", "tumor_reduction", "tumor_size_or_volume"}
SAMPLE_KEYS = ("sample_code", "drug_name", "methodology")
UNKNOWN_SAMPLES = {"", "unknown", "not extractable", "not_extractable", "none", "n/a", "na", "null", "-"}
METHOD_WORDS = {"dls", "tem", "sem", "zaverage", "hydrodynamic", "nta", "afm",
                "dynamiclightscattering", "malvern", "zetasizer", "preparation"}
SAME_VALUE_RTOL = 0.02
IMAGE_PAPER_RX = re.compile(r"^(?P<paper>.+?)_(?:Figure|Fig|Table|Scheme)_?\d+$", re.I)


def norm_name(s):
    if s is None:
        return ""
    t = unicodedata.normalize("NFKC", str(s)).lower().replace("μ", "µ")
    t = re.sub(r"[^a-z0-9µ@+]", "", t)
    if len(t) > 3 and t.endswith("s"):
        t = t[:-1]
    return t


def base_name(s):
    return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", str(s or "")).strip()


def is_unknown_sample(s):
    if s is None:
        return True
    return str(s).strip().lower() in UNKNOWN_SAMPLES or norm_name(s) in METHOD_WORDS


def sample_of(entry):
    for k in SAMPLE_KEYS:
        v = entry.get(k)
        if isinstance(v, str) and not is_unknown_sample(v):
            return v
    return None


def as_number(value):
    try:
        return float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return None


def entry_number(entry):
    return as_number(entry.get("value")) if isinstance(entry, dict) else as_number(entry)


def organ_of(entry):
    for key in ("organ", "condition", "organ_raw"):
        t = entry.get(key)
        if isinstance(t, str):
            for name in ("liver", "spleen", "kidney", "lung", "heart", "tumour", "blood"):
                if re.search(rf"\b{name}s?\b", t, re.I):
                    return name
    return None


def time_of(entry):
    th = entry.get("time_hours")
    return float(th) if isinstance(th, (int, float)) and not isinstance(th, bool) else None


def paper_of_image(name):
    m = IMAGE_PAPER_RX.match(Path(name).stem)
    return m.group("paper") if m else None


def _natural_key(s):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


class _NV:
    @staticmethod
    def time_days(e):
        return e.get("time")


NV = _NV()


def coverage_key(field, entry):
    s = norm_name(sample_of(entry)) or None
    if field == "biodistribution":
        return (s, organ_of(entry))
    return (s,)


def _vol_kind(e):
    return "change" if str(e.get("comparasion") or "").lower() in ("increase", "decrease", "change") else "absolute"


def fill_field(organized, field, candidates, source, fill_level, report) -> None:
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
    covered = defaultdict(list)
    for e in dicts:
        covered[coverage_key(field, e)].append(e)
    known_values = [(entry_number(e), sample_of(e) is None, coverage_key(field, e), e) for e in dicts]
    known_values += [(entry_number(v), True, None, None) for v in plain]

    def blocking(key, c):
        if key[0] is None or key not in covered:
            return None
        if field == "tumor_reduction" and c.get("source") == "image":
            return next((e for e in covered[key] if e.get("source") == "image"
                         and e.get("figure") == c.get("figure")), None)
        if field == "tumor_size_or_volume":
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
        label = {"source": source, "sample": c.get("sample_code"), "value": c.get("value"), "from": c.get("from")}
        if field == "biodistribution":
            label["organ"] = c.get("organ")
            label["time"] = c.get("time")
        kept = blocking(key, c)
        if kept is not None:
            rep["skipped"].append({**label, "reason": "sample already reported by higher-priority source",
                                   "kept": {"source": kept.get("source"), "value": kept.get("value"),
                                            "from": kept.get("from")}})
            continue
        dup = None if (field == "tumor_reduction" and c.get("source") == "image" and key[0] is not None) else next(
            (kv for kv in known_values if kv[0] is not None and num is not None
             and abs(kv[0] - num) <= SAME_VALUE_RTOL * max(abs(kv[0]), abs(num), 1e-9)
             and (kv[1] or key[0] is None)
             and (field != "biodistribution" or kv[2] is None or kv[2][1] == key[1])), None)
        if dup:
            k = dup[3] or {}
            rep["skipped"].append({**label, "reason": "same value already present (unnamed sample)",
                                   "kept": {"source": k.get("source"), "value": k.get("value"), "from": k.get("from")}})
            continue
        if key[0] is None and field_has_values and field != "biodistribution":
            rep["skipped"].append({**label, "reason": "no sample name and field already has values"})
            continue
        organized[field].append(c)
        covered[key].append(c)
        known_values.append((num, key[0] is None, key, c))
        field_has_values = True
        rep[source] = rep.get(source, 0) + 1          # <-- edit 1 of the patch


class NameResolver:
    def __init__(self, organized):
        self.known, self.known_base = {}, {}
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

    def resolve(self, name):
        if name is None or is_unknown_sample(name):
            return None
        n = norm_name(name)
        if n in self.known:
            return self.known[n]
        b = norm_name(base_name(name))
        if b and b in self.known_base:
            return self.known_base[b]
        return str(name).strip()


# ---- stubs the test feeds -------------------------------------------------------------
STUB = {"tables": ({}, {}, []), "table_entries": {}, "paragraphs": None, "images": ({}, [], {})}


def load_tables(path_or_data):
    return STUB["tables"]


def table_entries(tables, meta, resolver):
    return STUB["table_entries"]


def organize_paragraphs(data):
    return STUB["paragraphs"]


def image_entries(images_raw, resolver, organized, v0=None):
    return STUB["images"]
