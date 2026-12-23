"""
compare.py
==========
One cell -> one verdict, and the row matcher that must run before any cell is compared.

Five outcomes per cell:
    TN     gold empty,  pred empty        correct silence (not in P/R)
    TP     gold value,  pred equal        hit
    WRONG  gold value,  pred different    wrong value (counts against P *and* R)
    FN     gold value,  pred empty        miss
    FP     gold empty,  pred value        invented value
plus SKIP for a gold cell where the annotator left a question, not an answer.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from difflib import SequenceMatcher
from typing import Any, Dict, List, Optional, Tuple

from field_spec import (CARGO_DOSE_SLOTS, CARGO_DRUG_SLOTS, CATEGORY, NUMERIC, SET,
                        FieldSpec, as_float, canon, canon_set, is_null, is_unresolved,
                        norm_text, spec_for)

TP, FP, FN, TN, WRONG, SKIP = "TP", "FP", "FN", "TN", "WRONG", "SKIP"

FUZZY_THRESHOLD = 0.90     # text cells
NAME_FUZZY_MIN = 0.80      # row matching: character similarity
NAME_TOKEN_MIN = 0.60      # row matching: token overlap, blocks AD-LP(iv) vs AD-LP(it)
AMBIGUITY_MARGIN = 0.05


@dataclass
class Cell:
    column: str
    outcome: str
    gold: Any = None
    pred: Any = None
    weight: float = 1.0
    detail: str = ""
    abs_err: Optional[float] = None
    rel_err: Optional[float] = None


def fuzzy(a: str, b: str) -> float:
    return SequenceMatcher(None, a, b).ratio() if a and b else 0.0


# --------------------------------------------------------------------------- #
# cells
# --------------------------------------------------------------------------- #

def numeric_equal(g, p, spec) -> Tuple[bool, Optional[float], Optional[float]]:
    gv, pv = as_float(g), as_float(p)
    if gv is None or pv is None:
        return False, None, None
    abs_err = abs(gv - pv)
    tol = max(spec.abs_tol, abs(gv) * spec.rel_tol)
    return abs_err <= tol, abs_err, (abs_err / abs(gv) if gv else None)


def values_equal(g, p, spec) -> Tuple[bool, str, Optional[float], Optional[float]]:
    if spec.kind == NUMERIC:
        ok, a, r = numeric_equal(g, p, spec)
        return ok, (f"|d|={a:.4g}" if a is not None else "not a number"), a, r
    if spec.kind == SET:
        gs, ps = canon_set(g), canon_set(p)
        if gs == ps:
            return True, "", None, None
        # a set is also "right" when the pipeline found everything and nothing extra
        return False, f"missing={sorted(gs - ps)} extra={sorted(ps - gs)}", None, None
    if spec.kind == CATEGORY:
        return canon(g) == canon(p), "", None, None
    cg, cp = canon(g), canon(p)
    if cg == cp:
        return True, "", None, None
    r = fuzzy(cg, cp)
    return (r >= FUZZY_THRESHOLD), f"fuzzy {r:.2f}", None, None


def compare_cell(column: str, gold: Any, pred: Any, spec: Optional[FieldSpec] = None) -> Cell:
    spec = spec or spec_for(column)
    # the annotator wrote a question, not a value: not gold, so not scored either way
    if is_unresolved(gold):
        return Cell(column, SKIP, gold, pred, spec.weight, "gold cell unresolved")
    g_null, p_null = is_null(gold), is_null(pred)
    if g_null and p_null:
        return Cell(column, TN, gold, pred, spec.weight)
    if g_null:
        return Cell(column, FP, gold, pred, spec.weight, "value invented")
    if p_null:
        return Cell(column, FN, gold, pred, spec.weight, "value missed")
    ok, why, a, r = values_equal(gold, pred, spec)
    return Cell(column, TP if ok else WRONG, gold, pred, spec.weight, why, a, r)


# --------------------------------------------------------------------------- #
# group comparators: the slot number is not a claim about the paper
# --------------------------------------------------------------------------- #

_DOSE_SPEC = FieldSpec("dose_mg_kg", NUMERIC, rel_tol=0.02, abs_tol=0.01, weight=1.5)
_DRUG_W = 2.0


def _abbrev_of(short: str, long: str) -> bool:
    a, b = short.split(), long.split()
    if not a or len(a) != len(b) or short == long:
        return False
    return all(y.startswith(x[0]) and len(x) <= len(y) for x, y in zip(a, b)) and \
        any(len(x) < len(y) for x, y in zip(a, b))


def _cargo_map(row: Dict[str, Any]) -> Dict[str, set]:
    out: Dict[str, set] = {}
    for drug_col, dose_col in zip(CARGO_DRUG_SLOTS, CARGO_DOSE_SLOTS):
        drug = row.get(drug_col)
        if is_null(drug) or is_unresolved(drug):
            continue
        doses = set()
        raw = row.get(dose_col)
        if not is_null(raw) and not is_unresolved(raw):
            for part in str(raw).split(";"):
                v = as_float(part)
                if v is not None:
                    doses.add(round(v, 6))
        out.setdefault(canon(drug), set()).update(doses)
    return out


def compare_cargo(gold_row, pred_row) -> List[Cell]:
    g, p = _cargo_map(gold_row), _cargo_map(pred_row)
    # rename a predicted drug that is clearly the same molecule under another name
    for gd in list(g):
        if gd in p:
            continue
        cand = [(fuzzy(gd, pd_), pd_) for pd_ in p if pd_ not in g]
        if cand:
            score, best = max(cand)
            if score >= FUZZY_THRESHOLD or _abbrev_of(best, gd) or _abbrev_of(gd, best):
                p[gd] = p.pop(best)

    cells: List[Cell] = []
    for drug in set(g) | set(p):
        in_g, in_p = drug in g, drug in p
        if in_g and in_p:
            cells.append(Cell("therapeutic_molecule", TP, drug, drug, _DRUG_W))
            gd, pd_ = g[drug], p[drug]
            if not gd and not pd_:
                cells.append(Cell("dose_mg_kg", TN, None, None, _DOSE_SPEC.weight))
            elif not gd:
                cells.append(Cell("dose_mg_kg", FP, None, sorted(pd_), _DOSE_SPEC.weight, drug))
            elif not pd_:
                cells.append(Cell("dose_mg_kg", FN, sorted(gd), None, _DOSE_SPEC.weight, drug))
            else:
                def hit(x):
                    return any(abs(x - y) <= max(_DOSE_SPEC.abs_tol, abs(x) * _DOSE_SPEC.rel_tol)
                               for y in pd_)
                ok = len(gd) == len(pd_) and all(hit(x) for x in gd)
                cells.append(Cell("dose_mg_kg", TP if ok else WRONG, sorted(gd), sorted(pd_),
                                  _DOSE_SPEC.weight, drug))
        elif in_g:
            cells.append(Cell("therapeutic_molecule", FN, drug, None, _DRUG_W))
            if g[drug]:
                cells.append(Cell("dose_mg_kg", FN, sorted(g[drug]), None, _DOSE_SPEC.weight, drug))
        else:
            cells.append(Cell("therapeutic_molecule", FP, None, drug, _DRUG_W))
            if p[drug]:
                cells.append(Cell("dose_mg_kg", FP, None, sorted(p[drug]), _DOSE_SPEC.weight, drug))
    return cells


_BIO_VAL = FieldSpec("biodist_value", NUMERIC, rel_tol=0.05, abs_tol=0.1, weight=1.0)
_BIO_UNIT = FieldSpec("biodist_unit", CATEGORY, weight=0.5)


def _biodist_map(row) -> Dict[str, Dict[str, Any]]:
    out = {}
    for i in range(1, 9):
        organ = row.get(f"biodist_offtarget_{i}_organ")
        if is_null(organ):
            continue
        out[canon(organ)] = {"value": row.get(f"biodist_offtarget_{i}_value"),
                             "unit": row.get(f"biodist_offtarget_{i}_unit"),
                             "time_h": row.get(f"biodist_offtarget_{i}_time_h")}
    return out


def compare_biodist(gold_row, pred_row) -> List[Cell]:
    g, p = _biodist_map(gold_row), _biodist_map(pred_row)
    cells = []
    for organ in set(g) | set(p):
        if organ in g and organ in p:
            cells.append(Cell("biodist_offtarget_organ", TP, organ, organ, 1.0))
            cells.append(compare_cell("biodist_offtarget_value",
                                      g[organ]["value"], p[organ]["value"], _BIO_VAL))
            cells.append(compare_cell("biodist_offtarget_unit",
                                      g[organ]["unit"], p[organ]["unit"], _BIO_UNIT))
        elif organ in g:
            cells.append(Cell("biodist_offtarget_organ", FN, organ, None, 1.0))
        else:
            cells.append(Cell("biodist_offtarget_organ", FP, None, organ, 1.0))
    return cells


# --------------------------------------------------------------------------- #
# row matching
# --------------------------------------------------------------------------- #

_ROUTE_FIX = [(re.compile(r"\bi\s*\.?\s*v\s*\.?\b"), "iv"),
              (re.compile(r"\bi\s*\.?\s*t\s*\.?\b"), "it"),
              (re.compile(r"\bi\s*\.?\s*p\s*\.?\b"), "ip"),
              (re.compile(r"\bs\s*\.?\s*c\s*\.?\b"), "sc")]


def norm_name(value: Any) -> str:
    s = str(value or "").lower()
    for rx, rep in _ROUTE_FIX:
        s = rx.sub(rep, s)
    return norm_text(s)


def _digits(name: str) -> tuple:
    """('l ppdl1 24k') -> ('1','24').  Different numbers mean different samples."""
    return tuple(sorted(re.findall(r"\d+", name)))


def _tokens(name: str) -> set:
    return set(name.split())


# Words that only qualify a sample instead of identifying it.  'Saline' and
# 'Saline (disease control)' are one row; 'CNC' and 'PC/CNC' are two, because 'pc' is a
# component name and not in this list.  Add to it, never loosen the containment rule.
QUALIFIER_WORDS = {
    "control", "controls", "disease", "group", "groups", "untreated", "reference",
    "free", "drug", "blank", "empty", "vehicle", "sham", "model", "treated",
    "mice", "mouse", "rat", "in", "vivo", "vitro", "only", "alone", "negative",
    "positive", "normal", "healthy", "naive", "baseline", "placebo", "unformulated",
}


def name_score(a: str, b: str) -> Optional[float]:
    """Similarity of two formulation names, or None when they cannot be the same sample.

    The hard blocks matter more than the score here.  This corpus is full of names that
    differ by one character but are different samples:
        AD-LP (iv.) / AD-LP (it.)        - route
        L-pPDL1-9k / L-pPDL1-24k         - ligand density
        DLL4-DAPT@SLNs / DR5-DAPT@SLNs   - antibody
    A plain fuzzy ratio puts all of those above 0.85 and would silently pair the wrong
    rows, which corrupts every cell metric downstream.  So: the numbers in the two names
    must be identical, and the token overlap must clear NAME_TOKEN_MIN.
    """
    if not a or not b:
        return None
    if _digits(a) != _digits(b):
        return None
    ta, tb = _tokens(a), _tokens(b)
    if a == b:
        return 1.0
    jac = len(ta & tb) / len(ta | tb) if (ta | tb) else 0.0
    rat = fuzzy(a, b)

    # one name inside the other, the rest being qualifiers only -> same sample,
    # but scored below a real match so exact pairs are assigned first
    if ta <= tb or tb <= ta:
        if (ta ^ tb) <= QUALIFIER_WORDS:
            return 0.75

    # last resort: the SYNONYMS table says these are the same thing
    # ('Saline' / 'Sham' / 'PBS' all map to 'untreated control')
    if canon(a) and canon(a) == canon(b):
        return 0.70

    if rat < NAME_FUZZY_MIN or jac < NAME_TOKEN_MIN:
        return None
    return 0.5 * rat + 0.5 * jac


def _alias_names(row: Dict[str, Any], shared: set = frozenset()) -> List[str]:
    """The names this row can be matched on.

    An alias that several rows of the same paper carry is a description of the paper
    ('artesunate dimer glycerophosphocholine liposome'), not an alias of one sample, and
    matching on it would make every row of that paper a candidate for every other.
    Those are dropped by the caller and passed in as `shared`.
    """
    primary = norm_name(row.get("formulation"))
    al = row.get("aliases")
    extra = [] if is_null(al) else [norm_name(x) for x in str(al).split(";")]
    # the formulation's own name is always kept, even when the aliases column repeats it
    return [n for n in [primary] + [x for x in extra if x not in shared] if n]


def match_rows(gold_rows: List[Dict[str, Any]], pred_rows: List[Dict[str, Any]]):
    """Align the formulations of ONE paper.

    Returns (pairs, unmatched_gold_idx, unmatched_pred_idx, warnings).
    Optimal assignment when scipy is available, greedy best-first otherwise; the two agree
    on every case in this corpus but the optimal one is safer with near-duplicate names.
    """
    n_g, n_p = len(gold_rows), len(pred_rows)

    # aliases carried by more than one row of this paper identify the paper, not a sample
    from collections import Counter as _C
    def _als(row):
        al = row.get("aliases")
        return [] if is_null(al) else [norm_name(x) for x in str(al).split(";")]
    counts = _C(a for rows in (gold_rows, pred_rows) for r in rows for a in set(_als(r)) if a)
    shared = {a for a, n in counts.items() if n > 1}

    score = [[None] * n_p for _ in range(n_g)]
    for gi, grow in enumerate(gold_rows):
        gn = _alias_names(grow, shared)
        for pi, prow in enumerate(pred_rows):
            pn = _alias_names(prow, shared)
            best = None
            for a in gn:
                for b in pn:
                    s = name_score(a, b)
                    if s is not None and (best is None or s > best):
                        best = s
            score[gi][pi] = best

    pairs: List[Tuple[int, int, float]] = []
    try:
        from scipy.optimize import linear_sum_assignment  # type: ignore
        import numpy as np
        if n_g and n_p:
            cost = np.array([[(1.0 - (s if s is not None else -1.0)) for s in row]
                             for row in score], dtype=float)
            for gi, pi in zip(*linear_sum_assignment(cost)):
                if score[gi][pi] is not None:
                    pairs.append((int(gi), int(pi), float(score[gi][pi])))
    except Exception:
        flat = sorted(((score[gi][pi], gi, pi) for gi in range(n_g) for pi in range(n_p)
                       if score[gi][pi] is not None), reverse=True)
        ug, up = set(), set()
        for s, gi, pi in flat:
            if gi in ug or pi in up:
                continue
            ug.add(gi); up.add(pi); pairs.append((gi, pi, s))

    used_g = {gi for gi, _, _ in pairs}
    used_p = {pi for _, pi, _ in pairs}

    # a pair is ambiguous when some other candidate scored almost as well
    warnings = []
    for gi, pi, s in pairs:
        if s >= 1.0:
            continue                      # the names are identical: nothing to doubt
        rivals = [x for j, x in enumerate(score[gi]) if x is not None and j != pi]
        if rivals and max(rivals) >= s - AMBIGUITY_MARGIN:
            warnings.append(f"'{gold_rows[gi].get('formulation')}' matched "
                            f"'{pred_rows[pi].get('formulation')}' but another row scored "
                            f"within {AMBIGUITY_MARGIN}: check it")
    return (pairs,
            [i for i in range(n_g) if i not in used_g],
            [i for i in range(n_p) if i not in used_p],
            warnings)
