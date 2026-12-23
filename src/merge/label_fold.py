"""
label_fold.py
=============
Fold a dye-labelled twin into the particle it is a copy of.

A paper makes one particle, then makes a fluorescent batch of the SAME particle to follow where it
goes. Both get a row:

    FA-LNPs          size, zeta, EE, tumour reduction
    Cy5.5-FA-LNPs    nothing at all                        <- the tracer batch

Measured across the 654-paper dataset: 56 such rows in 39 papers, and 49 of them are completely
empty. The 7 that are not carry BIODISTRIBUTION, because the labelled batch is what the imaging
experiment used.

So the twin is folded into the parent and three things happen:
  - the biodistribution moves onto the parent. Same particle, so the organ numbers belong there.
  - the dye is written into the parent's `imaging_agent`. It was always known - it is in the
    twin's name - but it never reached a column. `imaging_agent` is filled on 1 % of rows today.
  - the twin's row disappears.

GUARDS, in the same spirit as descriptor_fold:
  - fold only when the stem names a row that EXISTS in the same paper. 'ICG-LPB' in a paper with
    no 'LPB' row is the formulation itself, not a twin, and is left alone.
  - never fold two rows whose measurements disagree. Equal values are fine; a value on one side
    only is the normal case and is exactly what we are moving.
  - a dye twin that carries its own tumour reduction or size is NOT a tracer batch; it is being
    studied in its own right. Those are kept and reported.
"""

import re
from typing import Any, Dict, List, Optional, Tuple

DYES = (r"FITC|DiR|DiD|DiI|DiO|Cy7|Cy5\.5|Cy5|Cy3|ICG|Rhodamine\s*B?|Coumarin[\s-]?6|Calcein|"
        r"IR[\s-]?\d{3}|Nile\s*Red|DAPI|Hoechst|CFSE|Alexa\s*Fluor\s*\d*|RBITC|TRITC|NIR[\s-]?\d*")
JOIN = r"[\s\*\-–—@/:]*"
_ATTACH = r"(?:labell?ed|labeled|tagged|loaded|conjugated|stained|marked)?"

PREFIX_RX = re.compile(rf"^\s*({DYES}){JOIN}{_ATTACH}{JOIN}(?=\S)", re.I)
SUFFIX_RX = re.compile(rf"{JOIN}{_ATTACH}{JOIN}({DYES})\s*$", re.I)

# the dye's printable name
DYE_LABEL = {"dir": "DiR", "did": "DiD", "dii": "DiI", "dio": "DiO", "fitc": "FITC",
             "cy3": "Cy3", "cy5": "Cy5", "cy5.5": "Cy5.5", "cy7": "Cy7", "icg": "ICG",
             "dapi": "DAPI", "cfse": "CFSE", "calcein": "Calcein", "hoechst": "Hoechst",
             "rhodamine": "Rhodamine", "rhodamineb": "Rhodamine B", "nilered": "Nile red",
             "coumarin6": "Coumarin-6", "rbitc": "RBITC", "tritc": "TRITC"}

BIODIST = "biodist"
OWN_STUDY = ("size_nm", "pdi", "zeta_mv", "ee_pct", "dl_pct", "tumour_reduction_pct",
             "final_tumour_volume_mm3", "ic50")
IDENTITY = ("paper", "formulation", "aliases", "role", "role_why", "is_main", "row_status",
            "flags", "n_flags", "paragraph_mentions", "administration_route")


def _empty(v: Any) -> bool:
    return v in (None, "", [], {}) or (isinstance(v, float) and v != v)


def _norm(s: Any) -> str:
    return re.sub(r"[^a-z0-9µ@+]", "", str(s or "").lower())


def dye_and_stem(name: Any) -> Optional[Tuple[str, str]]:
    """('DiD', 'Rh2-lipo') for 'DID-loaded Rh2-lipo', else None."""
    s = str(name or "").strip()
    for rx, cut in ((PREFIX_RX, lambda m: s[m.end():]), (SUFFIX_RX, lambda m: s[:m.start()])):
        m = rx.search(s)
        if not m:
            continue
        stem = cut(m).strip(" -–—*@/:")
        if len(stem) < 2:
            continue
        raw = re.sub(r"[\s-]", "", m.group(1)).lower()
        return DYE_LABEL.get(raw, m.group(1).strip()), stem
    return None


# Only these block a fold. Everything else that differs between a twin and its parent differs
# BECAUSE it is a twin: `therapeutic_molecule_a` is the dye on the probe row and the drug on the
# parent, `combination` is derived from it, and `size_n_values` / `biodistribution_n_values` are
# counts. Blocking on those kept 71 of 84 twins apart on the first run, including every case the
# rule exists for. A real measurement on both sides, disagreeing, is still a genuine conflict.
BLOCKING = ("biodist_tumour_value", "biodist_offtarget_1_value", "biodist_offtarget_2_value",
            "dose_a_mg_kg", "dose_b_mg_kg", "dose_c_mg_kg", "dose_formulation_mg_kg",
            "ligand_density", "peg_lipid_pct", "surfactant_pct", "initial_tumour_volume_mm3")


def _conflict(a: Dict[str, Any], b: Dict[str, Any]) -> List[str]:
    out = []
    for col in BLOCKING:
        va, vb = a.get(col), b.get(col)
        if _empty(va) or _empty(vb):
            continue
        if isinstance(va, float) and isinstance(vb, float):
            if abs(va - vb) > 1e-9 * max(abs(va), abs(vb), 1.0):
                out.append(col)
        elif str(va) != str(vb):
            out.append(col)
    return out


def fold_dye_twins(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[dict]]:
    """Call with every row of ONE paper, after _row()."""
    by_key: Dict[str, Dict[str, Any]] = {}
    for r in rows:
        by_key.setdefault(_norm(r.get("formulation")), r)

    report, drop = [], set()
    for r in rows:
        hit = dye_and_stem(r.get("formulation"))
        if not hit:
            continue
        dye, stem = hit
        parent = by_key.get(_norm(stem))
        if parent is None or parent is r:
            continue
        own = [c for c in OWN_STUDY if not _empty(r.get(c))]
        if own:
            report.append({"action": "kept", "twin": r.get("formulation"),
                           "parent": parent.get("formulation"),
                           "why": f"studied in its own right: it has {', '.join(own)}"})
            continue
        clash = _conflict(r, parent)
        if clash:
            report.append({"action": "kept", "twin": r.get("formulation"),
                           "parent": parent.get("formulation"),
                           "why": f"values disagree in {', '.join(sorted(clash))}"})
            continue

        moved = []
        for col, v in r.items():
            if col in IDENTITY or _empty(v):
                continue
            if _empty(parent.get(col)):
                parent[col] = v
                if col.startswith(BIODIST):
                    moved.append(col)
        prev = str(parent.get("imaging_agent") or "")
        if dye.lower() not in prev.lower():
            parent["imaging_agent"] = "; ".join(x for x in (prev, dye) if x) or dye
        if _empty(parent.get("aliases")):
            parent["aliases"] = str(r.get("formulation"))
        else:
            parent["aliases"] = f"{parent['aliases']}; {r.get('formulation')}"
        drop.add(id(r))
        report.append({"action": "folded", "twin": r.get("formulation"),
                       "parent": parent.get("formulation"), "imaging_agent": dye,
                       "biodistribution_moved": len([c for c in moved if c.endswith("_value")]),
                       "why": "a fluorescent batch of the same particle"})
    return [r for r in rows if id(r) not in drop], report
