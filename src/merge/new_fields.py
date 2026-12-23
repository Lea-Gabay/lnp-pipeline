"""
new_fields.py
=============
December 2026: the five extraction fields that tell samples of the SAME paper apart, hung on the
formulations of formulation_dataset.py and written into the dataset row.

    surfactant          Tween 80 0.5% (w/v), Brij-58 1% w/v + Pluronic F-68 2% w/v, TPGS, Triton X-100
    ionizable_lipid     VEBIL (formulation) vs Dlin-MC3-DMA (comparator), DOTAP, SM-102
    peg_lipid_pct       6 mol% DSPE-PEG2000
    ligand_density      the 9000 / 24000 / 39000 / 53000 peptides/um2 titration series
    sample_difference   'PLip differs from Lip by coating: platelet membrane'

Why this is a separate module: dataset_schema.FormulationRow uses extra="forbid", so a row that does
not carry these columns is rejected, and a row that carries them with no code to fill them is five
empty columns. Everything that knows about the new fields lives here; formulation_dataset.py only
calls attach_new_fields() once and spreads new_field_columns() into the row.

Three things the extraction really does, which this module has to survive
------------------------------------------------------------------------
1. A bare `True` instead of a list. The screening step answers "does the paper use a surfactant?"
   with True and the detail step is meant to overwrite it; when the detail step returns nothing
   parseable the True is what gets written. Measured on the 15-paper run of 15 December 2026:
   surfactant 24 of 32, ionizable_lipid 9 of 23, ligand_density 8 of 22, sample_difference 29 of 78.
   A bare True is NOT data and never becomes a value; it is recorded as a flag so the paper can be
   found again, and it never raises (the same shape crashed the extraction 62 times in that run).
2. sample_code "all" - the normal answer for a surfactant, because one surfactant is usually used for
   every batch. "all" means every nanoparticle formulation of the paper, NOT the controls: PBS and
   free drug have no lipid, no PEG and no ligand.
3. The same quantity written in four unit spellings: peptides/ um^2, peptides/um2, peptide/um^2,
   peptides/liposome. normalize_new_field_units in the reorganize_pipeline cannot help here, because
   build_dataset runs on a snapshot taken BEFORE the post-processors; the units are canonicalised here.
"""

import re
from collections import OrderedDict
from typing import Any, Callable, Dict, List, Optional, Tuple

# formulations that a paper-wide ("all") property applies to: a nanoparticle, not a control.
# A blank/empty liposome IS a nanoparticle and does carry the surfactant and the PEG-lipid.
NP_ROLES = {"test", "blank", "probe", "reference"}

NOT_A_VALUE = {None, "", "null", "none", "unknown", "n/a", "na", "nan",
               "not extractable", "not_extractable", "notextractable", "-"}

ALL_SAMPLES = {"all", "all samples", "all formulations", "every sample", "both", "all groups"}


def _nullish(v: Any) -> bool:
    return v is None or (isinstance(v, str) and v.strip().lower() in NOT_A_VALUE)


def _num(v: Any) -> Optional[float]:
    """First number in the value: 0.5% (w / w) -> 0.5, '1%w / v' -> 1, '20' -> 20."""
    if isinstance(v, bool) or _nullish(v):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d+(?:[.,]\d+)?", str(v).replace("−", "-"))
    return float(m.group(0).replace(",", ".")) if m else None


# ---------------------------------------------------------------------------
# units
# ---------------------------------------------------------------------------

def _squash(u: Any) -> str:
    """'%w / v' -> '%w/v', 'peptides/ um^2' -> 'peptides/um^2' (PDF spacing)."""
    return re.sub(r"\s+", "", str(u or "")).lower().replace("μ", "u").replace("µ", "u")


def canon_surfactant_unit(unit: Any, amount: Any = None) -> Optional[str]:
    """% w/v, % v/v, % w/w, wt%, mg/mL. The w/v/w/w marker is often in the AMOUNT, not the unit
    ('0.5% (w / w)' with unit '%'), so both are looked at."""
    s = _squash(unit) + " " + _squash(amount)
    if re.search(r"mg/?ml", s):
        return "mg/mL"
    if re.search(r"w/w|wt%|%w/w|weight", s):
        return "% w/w"
    if re.search(r"w/v|%w/v", s):
        return "% w/v"
    if re.search(r"v/v|%v/v", s):
        return "% v/v"
    if "%" in s:
        return "%"
    return None if _nullish(unit) else str(unit).strip()


def canon_peg_unit(unit: Any) -> Optional[str]:
    s = _squash(unit)
    if "mol" in s:
        return "mol%"
    if "wt" in s or "w/w" in s:
        return "wt%"
    if "%" in s:
        return "%"
    return None if _nullish(unit) else str(unit).strip()


def canon_ligand_unit(unit: Any) -> Optional[str]:
    """peptides/um2 | peptides/nm2 | peptides/particle. A mol% is a lipid fraction, not a density."""
    s = _squash(unit)
    if not s:
        return None
    if re.search(r"(um|μm)\^?2|um2", s):
        return "peptides/um2"
    if re.search(r"nm\^?2|nm2", s):
        return "peptides/nm2"
    if re.search(r"liposome|particle|np\b|vesicle", s):
        return "peptides/particle"
    if "mol" in s or s == "%":
        return None                 # not a density: rejected by _read_ligand
    return str(unit).strip()


# ---------------------------------------------------------------------------
# one reader per field: entry dict -> (columns, text_for_the_list) or None to reject
# ---------------------------------------------------------------------------

def _subst_key(name: Any) -> str:
    """Grouping key for a substance NAME: 'Tween-80' and 'Tween 80' are one surfactant, 'Brij-58' and
    'Pluronic F-68' are two. Taken from the entry's own name field - deriving it back out of the
    display text ('Tween 80 1%') mis-split the name at the first digit."""
    return re.sub(r"[^a-z0-9]", "", str(name or "").lower())


def _read_surfactant(e: dict) -> Optional[Tuple[dict, str, Optional[str]]]:
    name = e.get("name")
    if _nullish(name):
        return None
    amount, unit = e.get("amount"), canon_surfactant_unit(e.get("unit"), e.get("amount"))
    pct = _num(amount)
    text = str(name).strip() + (f" {pct:g}{'' if unit in (None, '%') else ' '}{unit or ''}".rstrip()
                                if pct is not None else "")
    return {"surfactant_pct": pct, "surfactant_unit": unit}, text.strip(), _subst_key(name)


def _read_ionizable(e: dict) -> Optional[Tuple[dict, str, Optional[str]]]:
    name = e.get("lipid_name")
    if _nullish(name):
        return None
    role = e.get("role")
    role = None if _nullish(role) else str(role).strip().lower()
    if role not in (None, "formulation", "comparator"):
        role = None
    return {"ionizable_lipid_role": role}, str(name).strip(), _subst_key(name)


def _read_peg(e: dict) -> Optional[Tuple[dict, str, Optional[str]]]:
    v, unit = _num(e.get("value")), canon_peg_unit(e.get("unit"))
    if v is None:
        return None
    name = e.get("peg_lipid_name")
    return ({"peg_lipid_pct": v, "peg_lipid_unit": unit,
             "peg_lipid_name": None if _nullish(name) else str(name).strip()},
            f"{v:g} {unit or ''}".strip(), None)


def _read_ligand(e: dict) -> Optional[Tuple[dict, str, Optional[str]]]:
    v, unit = _num(e.get("value")), canon_ligand_unit(e.get("unit"))
    if v is None or unit is None:
        return None                 # 'mol%' with value null is a lipid fraction, not a ligand density
    name = e.get("ligand_name")
    return ({"ligand_density": v, "ligand_density_unit": unit,
             "ligand_name": None if _nullish(name) else str(name).strip()},
            f"{v:g} {unit}", None)


def _read_difference(e: dict) -> Optional[Tuple[dict, str, Optional[str]]]:
    """'PLip vs Lip, coating, platelet membrane'. A row with neither a comparator nor a detail says
    nothing ('Control vs nothing, feature null, detail null') and is rejected."""
    parent, feature, detail = e.get("compared_with"), e.get("feature"), e.get("detail")
    if _nullish(parent) and _nullish(detail):
        return None
    return ({"parent_formulation": None if _nullish(parent) else str(parent).strip(),
             "differs_by": None if _nullish(feature) else str(feature).strip().lower(),
             "difference_detail": None if _nullish(detail) else str(detail).strip()},
            f"{'' if _nullish(feature) else feature}"
            f"{'' if _nullish(parent) else ' vs ' + str(parent)}".strip(" :vs"), None)


class Spec:
    """One new field: how to read an entry, which columns it fills, and how to resolve a paper that
    reports the same thing twice.

    group_by  'unit' - the same quantity in two units (24000 peptides/um2 AND 244 molecules/liposome
                       for the same sample: both correct, one has to be chosen)
              'name' - genuinely different substances (Brij-58 1% w/v AND Pluronic F-68 2% w/v: both
                       are in the formulation, so no single number can be given)
    unit_pref  the canonical unit to keep when a sample has more than one, best first.
    """

    def __init__(self, field, reader, text_col, id_col, cols, num_col=None, unit_col=None,
                 group_by=None, unit_pref=(), who="sample_code"):
        self.field, self.reader, self.text_col, self.id_col, self.cols = field, reader, text_col, id_col, cols
        self.num_col, self.unit_col, self.group_by, self.unit_pref = num_col, unit_col, group_by, unit_pref
        self.who = who


NEW_FIELD_SPECS: List[Spec] = [
    Spec("surfactant", _read_surfactant, "surfactant", "surfactant_id",
         ["surfactant_pct", "surfactant_unit"],
         num_col="surfactant_pct", unit_col="surfactant_unit", group_by="name",
         unit_pref=("% w/v", "% w/w", "% v/v", "%", "mg/mL")),
    Spec("ionizable_lipid", _read_ionizable, "ionizable_lipid", "ionizable_lipid_id",
         ["ionizable_lipid_role"], group_by="name"),
    Spec("peg_lipid_pct", _read_peg, None, "peg_lipid_id",
         ["peg_lipid_pct", "peg_lipid_unit", "peg_lipid_name"],
         num_col="peg_lipid_pct", unit_col="peg_lipid_unit", group_by="unit",
         unit_pref=("mol%", "wt%", "%")),
    Spec("ligand_density", _read_ligand, None, "ligand_density_id",
         ["ligand_density", "ligand_density_unit", "ligand_name"],
         num_col="ligand_density", unit_col="ligand_density_unit", group_by="unit",
         unit_pref=("peptides/um2", "peptides/nm2", "peptides/particle")),
    Spec("sample_difference", _read_difference, None, "difference_id",
         ["parent_formulation", "differs_by", "difference_detail"]),
]

ALL_NEW_COLUMNS: List[str] = []
for _s in NEW_FIELD_SPECS:
    ALL_NEW_COLUMNS += ([_s.text_col] if _s.text_col else []) + _s.cols + [_s.id_col]


# ---------------------------------------------------------------------------
# attaching
# ---------------------------------------------------------------------------

def _entries(snap: dict, field: str) -> Tuple[List[dict], bool]:
    """(the real entries, the paper screened True for this field).

    organized[field] is whatever extract_everything_else appended: a list that can hold dicts,
    a bare True, a bare False, and nested lists."""
    out: List[dict] = []
    screened = False
    raw = snap.get(field)
    stack = list(raw) if isinstance(raw, list) else [raw]
    while stack:
        v = stack.pop(0)
        if v is True:
            screened = True
        elif isinstance(v, dict):
            out.append(v)
        elif isinstance(v, list):
            stack = list(v) + stack
    return out, screened


def _pick(values: List[Any]) -> Any:
    """Most frequent non-null value; ties go to the one seen first."""
    vals = [v for v in values if v is not None]
    if not vals:
        return None
    counts: Dict[Any, int] = OrderedDict()
    for v in vals:
        counts[v] = counts.get(v, 0) + 1
    return max(counts, key=lambda v: counts[v])


def _resolve(spec: Spec, cands: List[Tuple[dict, str, Optional[str]]]) -> Tuple[Dict[str, Any], List[str], List[str]]:
    """(columns, texts, flags) for ONE formulation and ONE field."""
    texts: List[str] = []
    for _, t, _k in cands:
        if t and t not in texts:
            texts.append(t)
    flags: List[str] = []
    cols: Dict[str, Any] = {}

    groups: "OrderedDict[Any, List[dict]]" = OrderedDict()
    if spec.group_by == "unit" and spec.unit_col:
        for c, t, _k in cands:
            groups.setdefault(c.get(spec.unit_col), []).append(c)
        if len(groups) > 1:
            order = {u: i for i, u in enumerate(spec.unit_pref)}
            best = min(groups, key=lambda u: (order.get(u, len(order)), -len(groups[u])))
            others = [f"{_pick([c.get(spec.num_col) for c in g])} {u}"
                      for u, g in groups.items() if u != best]
            flags.append(f"{spec.field}: the paper reports this sample in more than one unit; "
                         f"kept {best}, also reported as {', '.join(others)}")
            groups = OrderedDict([(best, groups[best])])
    elif spec.group_by == "name":
        for c, t, k in cands:
            groups.setdefault(k, []).append(c)
    else:
        groups[None] = [c for c, _t, _k in cands]

    chosen = list(groups.values())[0] if len(groups) == 1 else None
    for col in spec.cols:
        if chosen is not None:
            picked = [c.get(col) for c in chosen]
            if spec.num_col == col and len({v for v in picked if v is not None}) > 1:
                cols[col] = None
                flags.append(f"{spec.field}: the paper gives more than one value for {col} "
                             f"({', '.join(f'{v:g}' for v in sorted({v for v in picked if v is not None}))}); "
                             f"the number is left empty and every value is in the text column")
            else:
                cols[col] = _pick(picked)
        elif spec.num_col == col or (spec.unit_col == col):
            cols[col] = None            # several substances: no single number and no single unit
        else:
            cols[col] = _pick([c.get(col) for g in groups.values() for c in g])
    if chosen is None and spec.num_col:
        flags.append(f"{spec.field}: the formulation contains {len(groups)} of them "
                     f"({'; '.join(texts)}); no single number can be given, so every one is in the "
                     f"text column")
    return cols, texts, flags


def attach_new_fields(snap: dict, forms: "OrderedDict[str, dict]", main_key: Optional[str],
                      paper_id: Optional[str], fkey: Callable[[Any], str]) -> List[dict]:
    """Hang the five new fields on the formulations. Returns the entries that could not be placed.

    Placement, in this order:
        named sample_code   -> that formulation (fkey already folds the paper's own spellings)
        'all'               -> every nanoparticle formulation (NP_ROLES), never a control or free drug
        no sample_code      -> the main formulation, marked assumed, and ONLY when no entry of that
                               field named a sample: in the ligand-density titration paper the
                               code-less entries are the same series written again without codes,
                               and giving them to the main formulation would invent a value.
    """
    for f in forms.values():
        f["new"] = {}
        f["new_flags"] = []
    unplaced: List[dict] = []
    np_keys = [k for k, f in forms.items() if f.get("role") in NP_ROLES]
    collect: Dict[Tuple[str, str], List[Tuple[dict, str]]] = {}

    def give(k: str, spec: Spec, cols: dict, text: str, gkey: Optional[str]) -> bool:
        if k not in forms:
            return False
        collect.setdefault((k, spec.field), []).append((cols, text, gkey))
        return True

    for spec in NEW_FIELD_SPECS:
        entries, screened = _entries(snap, spec.field)
        read: List[Tuple[Optional[str], dict, str, Optional[str]]] = []
        for e in entries:
            got = spec.reader(e)
            if got is None:
                unplaced.append({"field": spec.field, "entry": e,
                                 "reason": "no usable value in the entry"})
                continue
            c, text, gkey = got
            code = e.get(spec.who)
            code = None if _nullish(code) else str(code).strip()
            read.append((code, c, text, gkey))

        named = [r for r in read if r[0] and r[0].strip().lower() not in ALL_SAMPLES]
        every = [r for r in read if r[0] and r[0].strip().lower() in ALL_SAMPLES]
        anon = [r for r in read if not r[0]]

        if screened and not read:
            # ONE flag per paper, on the main formulation: this used to be added to every
            # nanoparticle formulation, which put 213 identical flags on a 15-paper run.
            target = main_key if main_key in forms else (np_keys[0] if np_keys else None)
            if target:
                forms[target]["new_flags"].append(
                    f"{spec.field}: the paper reports one, but the extraction returned only the "
                    f"screening answer (True) with no detail - check this paper by hand")

        for code, c, text, gkey in named:
            if not give(fkey(code), spec, c, text, gkey):
                unplaced.append({"field": spec.field, "sample_code": code, "value": text,
                                 "reason": f"'{code}' is not a kept formulation of this paper"})
        for code, c, text, gkey in every:
            if np_keys:
                for k in np_keys:
                    give(k, spec, c, text, gkey)
            else:
                unplaced.append({"field": spec.field, "sample_code": code, "value": text,
                                 "reason": "'all' but the paper has no nanoparticle formulation"})
        if anon and not named:
            if len(anon) == 1 and main_key:
                give(main_key, spec, anon[0][1], anon[0][2], anon[0][3])
            else:
                for _, c, text, _g in anon:
                    unplaced.append({"field": spec.field, "sample_code": None, "value": text,
                                     "reason": f"{len(anon)} values with no sample name: cannot tell "
                                               f"which formulation each belongs to"})
        elif anon:
            for _, c, text, _g in anon:
                unplaced.append({"field": spec.field, "sample_code": None, "value": text,
                                 "reason": "no sample name, and other entries of this field name one"})

    for (k, field), cands in collect.items():
        spec = next(s for s in NEW_FIELD_SPECS if s.field == field)
        cols, texts, flags = _resolve(spec, cands)
        forms[k]["new"][field] = {"cols": cols, "texts": texts, "id": f"{paper_id}::{k}::{field}"}
        forms[k]["new_flags"] += flags
    return unplaced


def new_field_columns(f: dict) -> Dict[str, Any]:
    """The new columns of ONE row. Every column is always present, so a paper that reports none of
    them still validates against dataset_schema.FormulationRow."""
    row: Dict[str, Any] = {c: None for c in ALL_NEW_COLUMNS}
    for spec in NEW_FIELD_SPECS:
        b = (f.get("new") or {}).get(spec.field)
        if not b:
            continue
        if spec.text_col:
            row[spec.text_col] = "; ".join(b["texts"]) or None
        for c in spec.cols:
            if b["cols"].get(c) is not None:
                row[c] = b["cols"][c]
        row[spec.id_col] = b.get("id")
    return row
