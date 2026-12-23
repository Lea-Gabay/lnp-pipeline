"""
paper_fields.py
===============
Point 5: resolve contradictions instead of collecting them. Every paper-level field gets ONE value,
the rule that chose it, every value that was seen (with the number of paragraphs) and why the others
were dropped.

    type / subtype / tumor_model   most specific value ('Xenograft Heterotopic' beats 'Xenograft')
    breast_cancer_subtype          subtype of the cell line used IN VIVO; subtypes that only come from
                                   cell lines used in vitro (MCF-7 -> Luminal A) are dropped
    study_strategy                 'Theranostics' only if the imaging agent is inside the therapeutic
                                   formulation (or the paper calls itself theranostic most of the time);
                                   imaging used only to follow biodistribution stays 'Therapy'
    combined_therapy               two drugs in one formulation = combination chemotherapy
    therapy / imaging              every modality seen, most frequent first (one-off background mentions dropped)
    lipid_composition              the full composition WITH ratios (DPPC:DSPC:DSPE-PEG2000 = 75:20:5, molar)
"""

import re
from collections import Counter
from typing import Any, Dict, List, Optional, Set

from dose_lipid_rules import repair_lipid_brackets
import parents_and_lipids as PL
import merge_quality as MQ
from normalize_values import CHEMO_CATEGORIES, canon_drug, is_null

CELL_LINE_SUBTYPE = [
    (re.compile(r"MDA[- ]?MB[- ]?(231|436|468|157)|MB[- ]?MDA[- ]?231|\b4T1\b|BT[- ]?549|HCC\s?(1806|1937|38|70)|"
                r"SUM\s?159|Hs\s?578", re.I), "Triple-Negative (TNBC)"),
    (re.compile(r"\bMCF[- ]?7\b|\bT[- ]?47D\b|\bZR[- ]?75", re.I), "Luminal A"),
    (re.compile(r"\bBT[- ]?474\b|\bMDA[- ]?MB[- ]?361\b", re.I), "Luminal B"),
    (re.compile(r"\bSK[- ]?BR[- ]?3\b|\bHCC\s?1954\b|\bAU565\b", re.I), "HER2+"),
]
MOLECULAR_SUBTYPE_RX = re.compile(r"triple|tnbc|luminal|her2|basal", re.I)
IN_VIVO_RX = re.compile(r"\bmice\b|\bmouse\b|\brats?\b|xenograft|tumou?r[- ]bearing|\bin vivo\b|inoculat|orthotopic|"
                        r"subcutaneous(ly)? (inject|implant)|tail vein|i\.v\.", re.I)
GENERIC_IMAGING = {"others", "other", "none"}


def _counts(other: Dict[str, list], field: str, key: Optional[str] = None):
    """value -> set of paragraphs."""
    out: Dict[Any, Set[int]] = {}
    for row in (other or {}).get(field, []) or []:
        v = row.get("value")
        if key is not None:
            v = v.get(key) if isinstance(v, dict) else None
        if is_null(v) or isinstance(v, (dict, list)):
            continue
        ps = {f.get("paragraph") for f in row.get("from") or [] if f.get("paragraph") is not None}
        out.setdefault(v, set()).update(ps or {-1})
    return out


def _seen(c: Dict[Any, Set[int]]) -> List[dict]:
    return [{"value": v, "paragraphs": len(p)} for v, p in sorted(c.items(), key=lambda kv: -len(kv[1]))]


def _most_frequent(field, c, extra_rule=""):
    if not c:
        return {"value": None, "rule": "not reported", "seen": []}
    best = max(c, key=lambda v: len(c[v]))
    return {"value": best, "rule": "most frequent (paragraphs)" + extra_rule, "seen": _seen(c),
            "dropped": [{"value": v, "why": f"less frequent ({len(p)} vs {len(c[best])} paragraphs)"}
                        for v, p in c.items() if v != best]}


def _tokens(v) -> Set[str]:
    return set(re.split(r"[\s\-/,]+", str(v).lower())) - {""}


def most_specific(field: str, c: Dict[Any, Set[int]]) -> dict:
    """A value 'covers' every value whose words it contains ('Xenograft Heterotopic' covers 'Xenograft').
    Score = paragraphs supporting the value or anything it covers; ties -> more words (more specific)."""
    if not c:
        return {"value": None, "rule": "not reported", "seen": []}
    def support(v):
        tv = _tokens(v)
        return len(set().union(*[p for w, p in c.items() if _tokens(w) <= tv]))
    best = max(c, key=lambda v: (support(v), len(_tokens(v)), len(c[v])))
    dropped = []
    for v in c:
        if v == best:
            continue
        why = (f"less specific than '{best}' (contained in it)" if _tokens(v) < _tokens(best)
               else f"contradicts '{best}', which has more support ({support(best)} vs {support(v)} paragraphs)")
        dropped.append({"value": v, "why": why})
    return {"value": best, "rule": "most specific value; support = paragraphs of the value and of the values it contains",
            "seen": _seen(c), "dropped": dropped}


# ---------------------------------------------------------------------------

def _in_vivo_paragraphs(other, texts) -> Set[int]:
    iv = set()
    for f in ("tumor_model", "immune_status", "tumor_size_or_volume"):
        for ps in _counts(other, f).values():
            iv |= ps
    iv |= {i + 1 for i, t in enumerate(texts) if IN_VIVO_RX.search(t or "")}
    return iv


def _cell_lines(text: str) -> List[tuple]:
    out = []
    for rx, sub in CELL_LINE_SUBTYPE:
        for m in rx.finditer(text or ""):
            out.append((re.sub(r"\s+", "", m.group(0)).upper(), sub))
    return out


def breast_subtype(other, texts) -> dict:
    c = _counts(other, "breast_cancer_subtype")
    if not c:
        return {"value": None, "rule": "not reported", "seen": []}
    iv = _in_vivo_paragraphs(other, texts)
    iv_lines = Counter()
    for p in iv:
        if 1 <= p <= len(texts):
            for line, sub in _cell_lines(texts[p - 1]):
                iv_lines[(line, sub)] += 1
    molecular = {v: p for v, p in c.items() if MOLECULAR_SUBTYPE_RX.search(str(v))}
    notes = [{"value": v, "why": "not a molecular subtype (kept as a note, not as the subtype)"}
             for v in c if v not in molecular]
    if iv_lines:
        sub_votes = Counter()
        for (line, sub), n in iv_lines.items():
            sub_votes[sub] += n
        target = sub_votes.most_common(1)[0][0]
        best = next((v for v in molecular if _same_subtype(v, target)), target)
        lines = sorted({l for (l, s) in iv_lines if s == target})
        rule = f"subtype of the cell line used in vivo ({', '.join(lines)})"
    else:
        weighted = {v: len(p) + 2 * len(p & iv) for v, p in (molecular or c).items()}
        best = max(weighted, key=weighted.get)
        rule = "most frequent, paragraphs about in-vivo work count x3"
    dropped = list(notes)
    for v, ps in molecular.items():
        if _same_subtype(v, best):
            continue
        lines = {l for p in ps if 1 <= p <= len(texts) for l, s in _cell_lines(texts[p - 1]) if _same_subtype(s, v)}
        iv_only = {l for (l, s) in iv_lines}
        if lines and not (lines & iv_only):
            why = f"only from cell lines used in vitro ({', '.join(sorted(lines))})"
        else:
            why = f"contradicts the in-vivo model subtype '{best}'"
        dropped.append({"value": v, "why": why})
    return {"value": best, "rule": rule, "seen": _seen(c), "dropped": dropped}


def _same_subtype(a, b) -> bool:
    ka = "tnbc" if re.search(r"triple|tnbc", str(a), re.I) else str(a).lower()
    kb = "tnbc" if re.search(r"triple|tnbc", str(b), re.I) else str(b).lower()
    return ka == kb


def study_strategy(other, forms: List[dict], drugs: Dict[str, str]) -> dict:
    c = _counts(other, "study_strategy")
    if not c:
        return {"value": None, "rule": "not reported", "seen": []}
    n = {k: len(c.get(k, ())) for k in ("Therapy", "Diagnosis", "Theranostics")}
    from normalize_values import DYE_LABEL
    co_loaded = [f["name"] for f in forms if f.get("role") == "test"
                 and any(d in drugs for d in f.get("therapeutic_molecules", []))
                 and any(d in DYE_LABEL for d in f.get("therapeutic_molecules", []))]
    if co_loaded:
        value, rule = "Theranostics", f"the therapeutic formulation also carries the imaging agent ({', '.join(co_loaded)})"
    elif n["Theranostics"] and n["Theranostics"] >= n["Therapy"]:
        value, rule = "Theranostics", "the paper calls its system theranostic in most paragraphs"
    elif n["Therapy"]:
        value = "Therapy"
        rule = ("therapy paper; imaging / 'Diagnosis' paragraphs only follow the biodistribution of separate probe "
                "formulations, so they do not make it theranostic" if (n["Diagnosis"] or n["Theranostics"]) else
                "most frequent")
    else:
        value, rule = max(c, key=lambda v: len(c[v])), "most frequent"
    return {"value": value, "rule": rule, "seen": _seen(c),
            "dropped": [{"value": v, "why": rule} for v in c if v != value]}


def therapy(other, threshold=0.25) -> dict:
    c: Dict[str, Set[int]] = {}
    for row in (other or {}).get("therapy", []) or []:
        v = row.get("value") or {}
        ps = {f.get("paragraph") for f in row.get("from") or []}
        for t in v.get("therapies") or []:
            c.setdefault(t, set()).update(ps)
    if not c:
        return {"value": None, "all": [], "rule": "not reported", "seen": []}
    top = max(len(p) for p in c.values())
    keep = [v for v, p in sorted(c.items(), key=lambda kv: -len(kv[1])) if len(p) >= max(2, threshold * top) or len(p) == top]
    return {"value": keep[0], "all": keep, "rule": f"modalities in >= max(2, {threshold:.0%} of the top) paragraphs",
            "seen": _seen(c), "dropped": [{"value": v, "why": "mentioned too rarely (background / introduction)"}
                                          for v in c if v not in keep]}


def combination_of(f: dict, drugs: Dict[str, str], categories: Dict[str, str]) -> Optional[str]:
    real = [d for d in f.get("therapeutic_molecules", []) if d in drugs]
    if len(real) >= 2:
        chemo = all(categories.get(d) in CHEMO_CATEGORIES for d in real)
        return ("Combination chemotherapy" if chemo else "Combination therapy") + f" ({' + '.join(drugs[d] for d in real)})"
    if len(real) == 1:
        return "Monotherapy"
    return None


def combined_therapy(other, main: Optional[dict], drugs, categories) -> dict:
    c = _counts(other, "therapy", key="combined")
    base = _most_frequent("combined_therapy", c)
    if main is not None:
        comb = combination_of(main, drugs, categories)
        if comb and comb.startswith("Combination"):
            return {"value": comb.split(" (")[0], "detail": comb, "seen": base.get("seen", []),
                    "rule": f"the main formulation '{main['name']}' carries {comb.split('(')[1].rstrip(')')} in one particle",
                    "dropped": [{"value": v, "why": "two drugs in one formulation = combination"} for v in c
                                if not str(v).startswith("Combination")]}
    return base


def imaging(other) -> dict:
    c = {v: p for v, p in _counts(other, "imaging").items() if str(v).strip().lower() not in GENERIC_IMAGING}
    if not c:
        return {"value": None, "all": [], "rule": "not reported", "seen": []}
    order = sorted(c, key=lambda v: -len(c[v]))
    return {"value": order[0], "all": order, "rule": "every modality, most frequent first ('Others' dropped)",
            "seen": _seen(_counts(other, "imaging"))}


# ---------------------------------------------------------------------------
# lipid composition with ratios
# ---------------------------------------------------------------------------

RATIO_TYPE = [(re.compile(r"mol", re.I), "molar"), (re.compile(r"w\s*/\s*w|weight|mass|wt", re.I), "mass"),
              (re.compile(r"v\s*/\s*v|vol", re.I), "volume")]
LIPID_LABEL = {"cholesterol": "Cholesterol", "chol": "Cholesterol"}


def _lipid_name(n: str) -> str:
    n = re.sub(r"\s+", " ", str(n)).strip()
    n = repair_lipid_brackets(n)     # 'DSPE-PEG-CB[7' -> 'DSPE-PEG-CB[7]'; '...choline (20' -> cut
    n = re.sub(r"PEG[_\s]*\[?\s*(\d+)\s*\]?", r"PEG\1", n)
    return LIPID_LABEL.get(n.lower(), n)


def _ratio_type(qt) -> Optional[str]:
    for rx, name in RATIO_TYPE:
        if qt and rx.search(str(qt)):
            return name
    return None if is_null(qt) else str(qt)


def _mass_from_text(lipids: List[str], texts: List[str], paragraphs: Set[int]):
    """'2.5 mg DOTAP, 2.5mg cholesterol' -> mass ratio, when every lipid has an amount in one paragraph."""
    for p in sorted(paragraphs):
        t = texts[p - 1] if 1 <= p <= len(texts) else ""
        amounts = {}
        for l in lipids:
            m = re.search(r"(\d+(?:\.\d+)?)\s*(mg|µg|μg|g)\s*(?:of\s+)?" + re.escape(l), t, re.I)
            if m:
                f = {"g": 1000.0, "mg": 1.0}.get(m.group(2).lower(), 0.001)
                amounts[l] = (float(m.group(1)) * f, m.group(0))
        if len(amounts) == len(lipids) and len(lipids) >= 2:
            return [amounts[l][0] for l in lipids], p, "; ".join(a[1] for a in amounts.values())
    return None


def lipid_composition(other, texts) -> dict:
    cands = []
    for row in (other or {}).get("lipid_composition", []) or []:
        v = row.get("value") or {}
        comps = [c for c in v.get("components") or [] if not is_null(c.get("lipid"))]
        # 'Cholesterol' in a paper whose only lipid is glycerophosphoCHOLine, and whose materials
        # list has Ac-DEVD-CHO: the match came from inside a longer word. If the text never names
        # the component as a word, it is not in the paper.
        comps, _phantom_lipids = PL.drop_phantom_lipids(comps, texts)
        if not comps:
            continue
        ps = {f.get("paragraph") for f in row.get("from") or []}
        names = [_lipid_name(c["lipid"]) for c in comps]
        ratios = [c.get("ratio") for c in comps]
        full = len(comps) >= 2 and all(isinstance(r, (int, float)) and r > 0 for r in ratios)
        cands.append({"lipids": names, "ratios": ratios if full else None, "ratio_type": _ratio_type(v.get("quantification_type")),
                      "paragraphs": ps, "single_lipid_ratio": len(comps) == 1 and ratios[0] is not None})
    if not cands:
        return {"value": None, "rule": "not reported", "seen": []}
    # merge identical lipid sets (paragraph support adds up)
    merged: Dict[tuple, dict] = {}
    for c in cands:
        k = tuple(sorted(l.lower() for l in c["lipids"]))
        m = merged.setdefault(k, {**c, "paragraphs": set()})
        m["paragraphs"] |= c["paragraphs"]
        if c["ratios"] and not m["ratios"]:
            m.update(lipids=c["lipids"], ratios=c["ratios"], ratio_type=c["ratio_type"])
    sets = list(merged.values())
    with_ratio = [s for s in sets if s["ratios"]]
    if with_ratio:
        best = max(with_ratio, key=lambda s: (len(s["paragraphs"]), len(s["lipids"])))
        rule = "lipid set reported with a ratio for every lipid"
    else:
        best = max(sets, key=lambda s: (len(s["paragraphs"]), len(s["lipids"])))
        rule = "lipid set reported in the most paragraphs (no ratio extracted)"
        parsed = _mass_from_text(best["lipids"], texts, best["paragraphs"])
        if parsed:
            best = {**best, "ratios": parsed[0], "ratio_type": "mass"}
            rule += f"; mass ratio parsed from paragraph {parsed[1]}: '{parsed[2]}'"
    comps = []
    total = sum(best["ratios"]) if best.get("ratios") else None
    for i, l in enumerate(best["lipids"]):
        r = best["ratios"][i] if best.get("ratios") else None
        comps.append({"lipid": l, "ratio": r, "pct": round(100 * r / total, 2) if total else None})
    text = ":".join(c["lipid"] for c in comps)
    ratio_text = ":".join(f"{c['ratio']:g}" for c in comps) if total else None
    pct_text = "; ".join(f"{c['lipid']} {c['pct']:g}%" for c in comps) if total else None
    confidence = "high" if total and len(best["paragraphs"]) >= 1 and best in with_ratio else (
        "medium" if total or len(best["paragraphs"]) >= 2 else "low (one paragraph, no ratio)")
    dropped = []
    for s in sets:
        if s is best or tuple(sorted(l.lower() for l in s["lipids"])) == tuple(sorted(l.lower() for l in best["lipids"])):
            continue
        why = ("a ratio for a single lipid is not a composition (e.g. drug:lipid ratio)" if s["single_lipid_ratio"]
               else "subset of the chosen composition" if {l.lower() for l in s["lipids"]} < {l.lower() for l in best["lipids"]}
               else "less support than the chosen composition")
        dropped.append({"value": ":".join(s["lipids"]), "why": why})
    return {"value": text, "components": comps, "ratio": ratio_text, "ratio_type": best.get("ratio_type"),
            "pct_text": pct_text, "confidence": confidence, "rule": rule,
            "paragraphs": sorted(p for p in best["paragraphs"] if p is not None and p > 0), "dropped": dropped,
            "seen": [{"value": ":".join(s["lipids"]), "ratios": s["ratios"], "paragraphs": len(s["paragraphs"])} for s in sets]}


# ---------------------------------------------------------------------------

def resolve(other: Dict[str, list], texts: List[str], forms: List[dict], main: Optional[dict],
            drugs: Dict[str, str], categories: Dict[str, str]) -> Dict[str, dict]:
    out: Dict[str, dict] = {}
    out["type"] = _most_frequent("type", _counts(other, "type", key="type"))
    out["subtype"] = most_specific("subtype", _counts(other, "type", key="subtype"))
    out["tumor_model"] = most_specific("tumor_model", _counts(other, "tumor_model"))
    # 'MDA-MB-231 cells and orthotopic 4 T1 tumor bearing mice' gave Xenograft, because the human
    # line is named first. The model is decided by the line that was IMPLANTED - the one nearest
    # an implantation word in an in-vivo paragraph - so here it is 4T1, a mouse line: Allograft.
    _tm, _tm_why = MQ.tumour_model_from_text(out["tumor_model"].get("value"), texts,
                                             _in_vivo_paragraphs(other, texts))
    if _tm_why:
        out["tumor_model"]["dropped"] = list(out["tumor_model"].get("dropped") or []) + [
            {"value": out["tumor_model"].get("value"), "why": _tm_why}]
        out["tumor_model"]["value"] = _tm
        out["tumor_model"]["rule"] = _tm_why
    im = _most_frequent("immune_status", _counts(other, "immune_status"))
    tm = str(out["tumor_model"].get("value") or "")
    expected = ("Immunocompromised" if re.search(r"xenograft|pdx", tm, re.I) else
                "Immunocompetent" if re.search(r"syngeneic|allograft", tm, re.I) else None)
    if expected and im.get("value") and im["value"] != expected:
        im["warning"] = f"tumour model '{tm}' usually means {expected}"
    out["immune_status"] = im
    out["cancer_type"] = _most_frequent("cancer_type", _counts(other, "cancer_type"))
    out["breast_cancer_subtype"] = breast_subtype(other, texts)
    out["study_strategy"] = study_strategy(other, forms, drugs)
    out["therapy"] = therapy(other)
    out["combined_therapy"] = combined_therapy(other, main, drugs, categories)
    out["imaging"] = imaging(other)
    for f in ("route", "route_subtype", "targeting_type", "lamellarity"):
        out[f] = _most_frequent(f, _counts(other, f))
    # coating, ligand and target are lists, not a single winner: a paper that compares a
    # PEGylated particle with a membrane-coated one uses both, and _most_frequent would throw
    # one away. The per-formulation `coating` column says which sample has which.
    for f in ("coating", "targeting_ligand", "ligand_target"):
        c = _counts(other, f)
        vals = []
        for v in c:
            for part in str(v).split(";"):
                part = part.strip()
                if part and part not in vals:
                    vals.append(part)
        out[f] = ({"value": "; ".join(vals), "rule": "every value named in the paper",
                   "seen": _seen(c)} if vals else
                  {"value": None, "rule": "not reported", "seen": []})
    pc = _counts(other, "peg_coat")
    out["peg_coat"] = ({"value": "PEGylated", "rule": "reported at least once", "seen": _seen(pc)} if pc else
                       {"value": None, "rule": "not reported", "seen": []})
    out["lipid_composition"] = lipid_composition(other, texts)
    lc = out["lipid_composition"].get("value") or ""
    if not out["peg_coat"]["value"] and re.search(r"PEG", lc):
        out["peg_coat"] = {"value": "PEGylated", "rule": f"PEG-lipid in the composition ({lc})", "seen": []}
    return out
