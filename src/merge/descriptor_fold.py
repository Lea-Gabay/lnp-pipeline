"""
descriptor_fold.py
==================
Fold the rows where ONE sample was written two ways - 'PAC-loaded liposome' and 'PAC liposome'.

Today they are two rows, and that costs the pairing the schema is built for: in 10.7150_thno.80857
the text reduction (56.8 %) and the figure reduction (49.06 %) of the same arm sit in two rows
instead of tumour_reduction_reported_pct and tumour_reduction_calculated_pct of one.

THE FOLD IS GUARDED, because the naive version destroys real data. Measured on the 654-paper
dataset, 14 name pairs collapse when the descriptor is stripped, and TWO of them are not the same
sample at all:

    Ad-hTERT  vs  encapsulated Ad-hTERT      45.45 % / 300 mm³  vs  100 % / 0 mm³
        the free adenovirus and the liposome-encapsulated one - two arms, two curves
    ILp-entrapped pcDNA3.1-CSF1-mES  vs  Ilp/pcdna3.1-csf1-mes (free pcDNA3.1-CSF1-mES)
        roles 'test' and 'free_drug' - the carried plasmid and the naked one

So three guards, and all three must pass:

  1. SAME ROLE. 'test' never folds into 'free_drug', 'blank' or 'control'.
  2. THE DESCRIPTOR IS NOT AT THE START of either name. 'encapsulated X' vs 'X' is the
     encapsulated-versus-free distinction, which is the whole point of many of these papers.
     'X-loaded Y' vs 'X-Y' names the same carrier twice, and that is what we fold.
  3. NO CONFLICTING VALUE. If both rows carry a size, a reduction, a dose or any other measured
     number and the numbers differ, they are not the same sample. Equal values are fine
     (121.7 and 121.7), and a value present in only one row is fine - that is the normal case.

With the guards: 12 folds, 2 refusals. Without them: 14 folds, 2 of which are wrong.
"""

import re
import unicodedata
from typing import Any, Dict, List, Optional, Tuple

from arm_names import DESCRIPTOR_RX, strip_descriptor

LEADING_DESCRIPTOR_RX = re.compile(
    r"^\s*(loaded|encapsulated|entrapped|containing|bearing|conjugated|labell?ed|incorporated)\b", re.I)

# columns that are bookkeeping, not measurements - they may differ without blocking a fold
BOOKKEEPING = {
    "paper", "formulation", "aliases", "role_why", "is_main", "paragraph_mentions",
    "flags", "n_flags", "size_n_values", "biodistribution_n_values", "row_status",
    "administration_route",
    # labels DERIVED from other columns, not measurements of their own. They differ for
    # labelling reasons and must not block a fold: in 10.1038_s41598-025-90107-y the two
    # C-peptide-SLN-PTX rows disagree only on `combination` ('Monotherapy' vs 'Combination
    # therapy (Paclitaxel + C-peptide)'), because C-peptide was read as a molecule in one of
    # them - while the measurements (size 362 nm, reduction 82 / 80.7 %) do not clash at all.
    "combination", "load", "imaging_agent",
    "size_category", "pdi_category", "charge_group",   # derived from size / pdi / zeta
}
# therapeutic_molecule_a/b/c deliberately stay blockers: a different drug is a different sample.
_SUFFIX = ("_id", "_text", "_attached", "_source", "_how", "_why", "_all_times", "_rule", "_when")


def _is_measurement(col: str) -> bool:
    return col not in BOOKKEEPING and not col.startswith("paper_") and not col.endswith(_SUFFIX)


def _norm(s: Any) -> str:
    """Exactly merge_sources.norm_name, applied after the brackets are stripped.

    The NFKC step is NOT optional. Without it the subscripts of 'BPNp\u2081+L' and 'BPNp\u2082+L' are
    simply deleted by the character class, both become 'bpnp+l', and two different formulations
    look like one. NFKC turns \u2081 into 1 and \u2082 into 2 first, so they stay apart.
    """
    t = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", str(s or "")).strip()
    t = unicodedata.normalize("NFKC", t).lower().replace("\u03bc", "\u00b5")
    t = re.sub(r"[^a-z0-9\u00b5@+]", "", t)
    return t[:-1] if len(t) > 3 and t.endswith("s") else t


def fold_key(name: Any) -> str:
    return _norm(strip_descriptor(name))


# A reduction written in the TEXT on one row and read from the FIGURE on the other is not a
# disagreement - it is the reported/calculated pair the schema exists for. thno.80857 has
# 'DOX-loaded CB[7]-lipo' at 91.4 % (paragraph 21) and 'DOX-CB[7]-lipo' at 90.24 % (Figure), and
# blocking on that kept the two rows apart, which is the exact thing the fold is for.
_TR = ("tumour_reduction_pct", "tumour_reduction_reported_pct", "tumour_reduction_calculated_pct")


def _is_reported_calculated_pair(a: dict, b: dict) -> bool:
    for x, y in ((a, b), (b, a)):
        if (x.get("tumour_reduction_reported_pct") is not None
                and x.get("tumour_reduction_calculated_pct") is None
                and y.get("tumour_reduction_calculated_pct") is not None
                and y.get("tumour_reduction_reported_pct") is None):
            return True
    return False


def _conflict(a: dict, b: dict) -> List[str]:
    pair = _is_reported_calculated_pair(a, b)
    out = []
    for col in a:
        if not _is_measurement(col):
            continue
        if pair and col in _TR:
            continue
        va, vb = a.get(col), b.get(col)
        if va in (None, "", [], {}) or vb in (None, "", [], {}):
            continue
        if isinstance(va, float) and isinstance(vb, float):
            if abs(va - vb) > 1e-9 * max(abs(va), abs(vb), 1.0):
                out.append(col)
        elif str(va) != str(vb):
            out.append(col)
    return out


def _why_not(rows: List[dict]) -> Optional[str]:
    if len({r.get("role") for r in rows}) > 1:
        return f"different roles ({', '.join(sorted(str(r.get('role')) for r in rows))})"
    names = [str(r.get("formulation") or "") for r in rows]
    if any(LEADING_DESCRIPTOR_RX.match(n) for n in names):
        return "the descriptor starts the name: this is the free form versus the carried form"
    for i in range(len(rows)):
        for j in range(i + 1, len(rows)):
            c = _conflict(rows[i], rows[j])
            if c:
                return f"different values in {', '.join(sorted(c))}"
    return None


def _merge(rows: List[dict]) -> dict:
    """Longest name wins; every non-null cell is taken from whichever row has it."""
    rows = sorted(rows, key=lambda r: (-len(str(r.get("formulation") or "")),
                                       str(r.get("formulation") or "")))
    out = dict(rows[0])
    for r in rows[1:]:
        for col, v in r.items():
            if out.get(col) in (None, "", [], {}) and v not in (None, "", [], {}):
                out[col] = v
    alias = []
    for r in rows:
        n = str(r.get("formulation") or "")
        if n and n != out.get("formulation"):
            alias.append(n)
        for a in str(r.get("aliases") or "").split(";"):
            if a.strip() and a.strip() != out.get("formulation"):
                alias.append(a.strip())
    out["aliases"] = "; ".join(dict.fromkeys(alias)) or None
    for col in ("size_n_values", "biodistribution_n_values", "n_flags"):
        if col in out:
            out[col] = max(int(r.get(col) or 0) for r in rows)
    out["paragraph_mentions"] = max(int(r.get("paragraph_mentions") or 0) for r in rows)
    # the merged row now holds both: the headline follows the pipeline's paragraph-over-figure
    # priority, so it takes the reported value
    rep = out.get("tumour_reduction_reported_pct")
    if rep is not None:
        out["tumour_reduction_pct"] = rep
    out["is_main"] = any(bool(r.get("is_main")) for r in rows)
    flags = [str(r["flags"]) for r in rows if r.get("flags")]
    out["flags"] = " | ".join(dict.fromkeys(" | ".join(flags).split(" | "))) or None
    return out


def fold_descriptor_rows(rows: List[dict]) -> Tuple[List[dict], List[dict]]:
    """Returns (rows, report). `report` records every fold AND every refusal, with the reason."""
    groups: Dict[str, List[dict]] = {}
    for r in rows:
        groups.setdefault(fold_key(r.get("formulation")), []).append(r)

    out, report = [], []
    done = set()
    for r in rows:
        k = fold_key(r.get("formulation"))
        if k in done:
            continue
        group = groups[k]
        spellings = {_norm(x.get("formulation")) for x in group}
        if len(group) < 2 or len(spellings) < 2:
            out.extend(group)          # the WHOLE group: appending only `r` silently deleted rows
            done.add(k)
            continue
        why = _why_not(group)
        names = sorted(str(x.get("formulation")) for x in group)
        if why:
            report.append({"action": "kept apart", "names": names, "why": why})
            out.extend(group)
        else:
            merged = _merge(group)
            report.append({"action": "folded", "names": names, "into": merged.get("formulation"),
                           "why": "same role, same values, the descriptor is not at the start"})
            out.append(merged)
        done.add(k)
    return out, report
