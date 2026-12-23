"""
parents_and_lipids.py
=====================
Two things the hand review of 10.1016_j.ijpharm.2023.122822 asked for.

A. derive_parents()  - which formulation is the parent of which, and what the difference is,
                       read from the names themselves.
B. drop_phantom_cholesterol() - stop a lipid appearing in a paper that never mentions it.
"""

import re
from typing import Any, Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# A. parents, from the names
# ---------------------------------------------------------------------------
# The paper names its samples so that the difference is in the name:
#
#     AD-LP          artesunate dimer liposome                 the base
#     HAD-LP         HEMIN + AD-LP                             'adlp' is inside 'hadlp'
#     AD-LP@ALG      AD-LP in ALGINATE hydrogel                'adlp' is inside 'adlpalg'
#     HAD-LP@ALG     HAD-LP in alginate hydrogel               parent is HAD-LP, not AD-LP
#
# So: a formulation whose key CONTAINS another formulation's key has that one as its parent, and
# the leftover text is the difference. The longest containing parent wins, which is what makes
# HAD-LP@ALG a child of HAD-LP rather than of AD-LP.
#
# The leftover is then named where it can be. '@ALG' is a matrix, 'PEG' is a coating, a dye is a
# label, a drug of the paper is a cargo. When it cannot be named - 'H' for hemin is a single
# letter, and only the paper's own text defines it - the leftover is reported as-is rather than
# guessed at, so `differs_by` says 'composition' and `difference_detail` shows the added text.

MATRIX = r"alg|alginate|gel|hydrogel|chitosan|fibrin|collagen|hyaluron|ha\b|pluronic|f127|matrix|scaffold"
COATING = r"peg|pegylat|mpeg|dspe[- ]?peg|poloxamer|silica|lipid\s*shell|membrane|rbc|cm\b"
DYES = (r"FITC|DiR|DiD|DiI|DiO|Cy7|Cy5\.5|Cy5|Cy3|ICG|Rhodamine|Coumarin[\s-]?6|Calcein|"
        r"IR[\s-]?\d{3}|DAPI")
LIGAND = (r"\bFA\b|folate|folic|\bRGD\b|[ci]RGD|transferrin|\bTf\b|aptamer|\bmAb\b|"
          r"antibody|biotin|lactoferrin|\bTAT\b|anti-|\bLHRH\b|\bNGR\b|mannose|galactose")
_CLASSES = [(re.compile(MATRIX, re.I), "matrix", "carried in a matrix / hydrogel"),
            (re.compile(LIGAND, re.I), "targeting_ligand", "a targeting ligand"),
            (re.compile(COATING, re.I), "coating", "surface coating"),
            (re.compile(DYES, re.I), "label", "a fluorescent label")]


def _key(name: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _leftover(child: Any, parent: Any) -> str:
    """The text of the child's name that the parent does not account for."""
    c, p = str(child or ""), str(parent or "")
    ck, pk = _key(c), _key(p)
    i = ck.find(pk)
    if i < 0:
        return c
    # walk the original string, skipping the characters that matched the parent
    keep, seen, start, end = [], 0, i, i + len(pk)
    for ch in c:
        if re.match(r"[a-z0-9]", ch, re.I):
            inside = start <= seen < end
            seen += 1
            if inside:
                continue
        keep.append(ch)
    return re.sub(r"\s{2,}", " ", "".join(keep)).strip(" -–—@/:+,.")


def classify_difference(extra: str, drugs=()) -> Tuple[str, str]:
    """(differs_by, detail) for the text a child adds to its parent."""
    e = (extra or "").strip()
    if not e:
        return "unknown", "the names are the same once punctuation is removed"
    for rx, label, detail in _CLASSES:
        if rx.search(e):
            return label, f"adds '{e}': {detail}"
    for d in drugs or ():
        if d and re.search(re.escape(str(d)), e, re.I):
            return "cargo", f"adds '{e}': the paper's {d}"
    return "composition", (f"adds '{e}' to the parent's name; the paper's own text defines what "
                           f"it stands for")


def derive_parents(rows: List[Dict[str, Any]], drugs=()) -> List[dict]:
    """Fill parent_formulation / differs_by / difference_detail where they are empty."""
    named = [(r, _key(r.get("formulation"))) for r in rows
             if str(r.get("role") or "") not in ("control",) and _key(r.get("formulation"))]
    report = []
    for r, k in named:
        if r.get("parent_formulation"):
            continue
        cands = [(other, ok) for other, ok in named
                 if other is not r and ok and ok != k and ok in k]
        if not cands:
            continue
        # HAD-LP@ALG contains BOTH 'AD-LP@ALG' (adds 'H') and 'HAD-LP' (adds 'ALG'), and both
        # comparisons are real - the paper makes both. One parent column can hold one of them, so
        # prefer the parent whose difference can be NAMED: 'adds ALG, a hydrogel' says something,
        # 'adds H' does not. Longest containment decides among equals.
        scored = []
        for other, ok in cands:
            ex = _leftover(r.get("formulation"), other.get("formulation"))
            kd, dt = classify_difference(ex, drugs)
            scored.append((kd not in ("composition", "unknown"), len(ok), other, ex, kd, dt))
        _, _, parent, extra, kind, detail = max(scored, key=lambda t: (t[0], t[1]))
        others = [f"{o.get('formulation')} (adds '{e}')" for ok_, _, o, e, _, _ in
                  sorted(scored, key=lambda t: (-t[0], -t[1])) if o is not parent]
        if others:
            detail += f"; also compares with {', '.join(others[:2])}"
        r["parent_formulation"] = parent.get("formulation")
        r["differs_by"] = kind
        r["difference_detail"] = detail
        report.append({"formulation": r.get("formulation"), "parent": parent.get("formulation"),
                       "adds": extra, "differs_by": kind})
    return report


# ---------------------------------------------------------------------------
# B. a lipid the paper never mentions
# ---------------------------------------------------------------------------
# 10.1016_j.ijpharm.2023.122822 reports 'Cholesterol' as its whole composition. The paper uses no
# cholesterol: its only lipid is artesunate dimer glycerophosphoCHOLine, and a substring search
# for 'chol' lands inside that word. 'Ac-DEVD-CHO', a peptide inhibitor in the same materials
# paragraph, is a second false match. 36 papers end up with cholesterol as their entire
# composition, which no liposome can be.
#
# The guard: if the component is cholesterol and the paper's text never says 'cholesterol',
# 'chol' or 'CHOL' with a word boundary on both sides, it is not in the paper. Narrow on purpose -
# it only removes a component whose own name is absent from the text, and only for the handful of
# lipid names with a known substring hazard.

_HAZARD = {
    "cholesterol": re.compile(r"(?<![a-z])(cholesterol|cholesteryl|chol|cholest)(?![a-z])", re.I),
    "choline":     re.compile(r"(?<![a-z])cholines?(?![a-z])", re.I),
}


def drop_phantom_lipids(components: List[dict], texts: List[str]) -> Tuple[List[dict], List[dict]]:
    """(kept, removed). `components` is the list of {'lipid': ..., 'ratio': ...}."""
    joined = "\n".join(t or "" for t in texts or [])
    if not joined:
        return components, []
    kept, removed = [], []
    for c in components or []:
        name = str((c or {}).get("lipid") or "").strip().lower()
        rx = _HAZARD.get(name)
        if rx is not None and not rx.search(joined):
            removed.append({"lipid": c.get("lipid"),
                            "why": f"the paper's text never names '{name}' as a word - the match "
                                   f"came from a longer word such as phosphocholine, or from an "
                                   f"abbreviation like Ac-DEVD-CHO"})
            continue
        kept.append(c)
    return kept, removed
