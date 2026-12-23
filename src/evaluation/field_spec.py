"""
field_spec.py
=============
How each column of the extraction is compared.  Built against the real
`hand_extraction.xlsx` header, not against an idealised schema.

Four things in here are specific to this dataset and are the ones to edit:
  COLUMN_ALIASES   hand-file name  <->  pipeline name
  SYNONYMS         'Negative' == 'anionic', 'DOX' == 'doxorubicin', ...
  PAPER_LEVEL      columns that describe the paper, not the formulation
  SPECS            kind + tolerance + weight per column
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

NUMERIC, CATEGORY, TEXT, SET, IGNORED = "numeric", "category", "text", "set", "ignored"

# --------------------------------------------------------------------------- #
# nulls, and the annotator's open questions
# --------------------------------------------------------------------------- #

NULL_STRINGS = {
    "", "none", "null", "n/a", "na", "nan", "-", "--",
    "not extractable", "not_extractable", "not applicable", "not_applicable",
    "not reported", "not specified", "not available", "unknown", "unspecified",
}

# Cells where the annotator left a question rather than a value, e.g.
# "podemos assumir o do parent?".  These are NOT gold and NOT empty: scoring them
# would invent errors either way, so they are excluded and counted separately.
UNRESOLVED_RX = re.compile(
    r"\?\s*$|^\s*(podemos|assumir|confirmar|ver |rever|check|tbd|todo|\?\?)", re.I)


def is_unresolved(value: Any) -> bool:
    if value is None or isinstance(value, (int, float, bool)):
        return False
    s = str(value).strip()
    return bool(s) and bool(UNRESOLVED_RX.search(s))


def is_null(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, float) and value != value:
        return True
    if isinstance(value, bool):          # stray Excel FALSE in a text column
        return value is False
    if isinstance(value, str):
        return value.strip().lower() in NULL_STRINGS
    if isinstance(value, (list, tuple, set, dict)):
        return len(value) == 0
    return False


# --------------------------------------------------------------------------- #
# normalisation
# --------------------------------------------------------------------------- #

_GREEK = {"μ": "u", "µ": "u", "α": "alpha", "β": "beta", "γ": "gamma"}
_PUNCT = re.compile(r"[\s\-_·•/\\(),;:'\"\[\]@]+")


def norm_text(value: Any) -> str:
    if is_null(value):
        return ""
    s = unicodedata.normalize("NFKD", str(value)).strip().lower()
    for g, r in _GREEK.items():
        s = s.replace(g, r)
    s = "".join(c for c in s if not unicodedata.combining(c))
    return re.sub(r"\s+", " ", _PUNCT.sub(" ", s)).strip()


def norm_col(name: Any) -> str:
    """'tumour_volume (t)' -> 'tumour_volume_t'; used to line the two files up."""
    s = re.sub(r"[^a-z0-9]+", "_", str(name or "").strip().lower())
    return s.strip("_")


def as_float(value: Any) -> Optional[float]:
    if is_null(value) or is_unresolved(value):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    m = re.search(r"[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?", str(value).replace(",", "."))
    return float(m.group()) if m else None


def split_set(value: Any) -> List[str]:
    if is_null(value):
        return []
    parts = list(value) if isinstance(value, (list, tuple, set)) \
        else re.split(r"[;|+]|,(?!\d)", str(value))
    return [p for p in (norm_text(x) for x in parts) if p]


# --------------------------------------------------------------------------- #
# synonyms  — edit freely
# --------------------------------------------------------------------------- #

SYNONYMS: Dict[str, str] = {
    # charge: the hand file says Negative/Neutral, the pipeline says anionic/neutral
    "negative": "anionic", "negatively charged": "anionic", "anionic": "anionic",
    "positive": "cationic", "positively charged": "cationic", "cationic": "cationic",
    "neutral": "neutral", "near neutral": "neutral", "slightly negative": "anionic",
    # drugs
    "dox": "doxorubicin", "adriamycin": "doxorubicin",
    "doxorubicin hydrochloride": "doxorubicin", "dox hcl": "doxorubicin",
    "ptx": "paclitaxel", "taxol": "paclitaxel", "gem": "gemcitabine",
    "dtx": "docetaxel", "5 fu": "fluorouracil", "5fu": "fluorouracil",
    "art": "artesunate", "as": "artesunate",
    # lipids
    "chol": "cholesterol", "dlin mc3 dma": "mc3", "d lin mc3 dma": "mc3",
    "dspe peg 2000": "dspe peg2000", "dspe mpeg2000": "dspe peg2000",
    "dmg peg 2000": "dmg peg2000", "gpc": "glycerophosphocholine",
    # carriers
    "lnp": "lipid nanoparticle", "lnps": "lipid nanoparticle",
    "sln": "solid lipid nanoparticle", "slns": "solid lipid nanoparticle",
    "nlc": "nanostructured lipid carrier", "lipo": "liposome", "liposomes": "liposome",
    # routes
    "iv": "intravenous", "i v": "intravenous", "it": "intratumoral",
    "ip": "intraperitoneal", "sc": "subcutaneous", "po": "oral",
    # organs / misc
    "kidneys": "kidney", "lungs": "lung", "tumour": "tumor",
    "saline": "untreated control", "sham": "untreated control",
    "0 9 nacl": "untreated control", "pbs": "untreated control",
}


def canon(value: Any) -> str:
    s = norm_text(value)
    return SYNONYMS.get(s, s)


def canon_set(value: Any) -> set:
    return {SYNONYMS.get(p, p) for p in split_set(value)}


# --------------------------------------------------------------------------- #
# column harmonisation: hand file  <->  pipeline dataset
# --------------------------------------------------------------------------- #

COLUMN_ALIASES: Dict[str, str] = {
    # hand-file name           : canonical name used by the evaluation
    "peg_coat": "paper_peg_coat",
    "route": "paper_route",
    "subroute": "paper_route_subtype",
    "targeting_type": "paper_targeting_type",
    "study_strategy": "paper_study_strategy",
    "therapy": "paper_therapy",
    "tumour_volume_t": "final_tumour_volume_mm3",
    "tumor_volume_t": "final_tumour_volume_mm3",
    # pipeline-side spellings that mean the same thing
    "paper_route_subtype": "paper_route_subtype",
    "final_tumour_volume_mm3": "final_tumour_volume_mm3",
    "tumour_reduction_reported_pct": "tumour_reduction_pct",
    "size": "size_nm",
    "zeta_potential_mv": "zeta_mv",
    "encapsulation_efficiency_pct": "ee_pct",
    "drug_loading_pct": "dl_pct",
    "lamellarity": "lamellarity",
}


def canon_col(name: Any) -> str:
    c = norm_col(name)
    return COLUMN_ALIASES.get(c, c)


# Columns that describe the PAPER, not the formulation.  They repeat identically on
# every row of a paper, so scoring them per row multiplies their weight by the number
# of formulations (7x for the ijpharm paper).  They are scored once per paper instead.
PAPER_LEVEL = {
    "paper_type", "paper_subtype", "paper_lipid_composition", "paper_lipid_ratio",
    "paper_lipid_ratio_type", "paper_lipid_composition_pct", "paper_peg_coat",
    "paper_targeting_type", "paper_route", "paper_route_subtype", "paper_tumor_model",
    "paper_immune_status", "paper_cancer_type", "paper_breast_cancer_subtype",
    "paper_study_strategy", "paper_therapy", "paper_combined_therapy",
    "imaging_a", "imaging_b", "imaging_c",
}

# Never scored: provenance, raw prose, counters.  The user asked for ids to be left out.
IGNORE_SUFFIXES = ("_id", "_text", "_why", "_how", "_raw", "_rule", "_attached",
                   "_source", "_all_times", "_n_values")
IGNORE_EXACT = {"paper", "aliases", "flags", "n_flags", "paragraph_mentions",
                "biodistribution_n_values", "dose_a_schedule", "dose_b_schedule",
                "dose_c_schedule", "difference_detail", "role_why"}


@dataclass
class FieldSpec:
    name: str
    kind: str = TEXT
    rel_tol: float = 0.05
    abs_tol: float = 0.0
    weight: float = 1.0
    vocab: List[str] = field(default_factory=list)


def _n(name, rel=0.05, abs_=0.0, w=1.0): return FieldSpec(name, NUMERIC, rel, abs_, w)
def _c(name, w=1.0, vocab=None):         return FieldSpec(name, CATEGORY, weight=w, vocab=vocab or [])
def _t(name, w=1.0):                     return FieldSpec(name, TEXT, weight=w)
def _s(name, w=1.0):                     return FieldSpec(name, SET, weight=w)


SPECS: List[FieldSpec] = [
    # identity -------------------------------------------------------------
    _t("formulation", w=2.0),
    # NB: in hand_extraction.xlsx `role` holds free prose ("dual DLL4+DR5 functionalised
    # SLN; best in vitro and in vivo performance"), not a label.  Scored as loose text
    # with a low weight; as a closed category it would read 0 % for every paper.
    _t("role", w=0.5),
    _t("parent_formulation", w=1.0),
    _c("differs_by", w=1.0),
    # cargo ----------------------------------------------------------------
    _t("imaging_agent", w=1.0),
    # physicochemical ------------------------------------------------------
    _n("size_nm", rel=0.02, abs_=1.0, w=2.0),
    _n("size_sd", rel=0.10, abs_=0.5, w=0.5),
    _c("size_category", w=1.0, vocab=["<10", "10-100", "100-200", ">200"]),
    _n("size_tem_nm", rel=0.05, abs_=1.0, w=0.5),
    _n("pdi", rel=0.0, abs_=0.01, w=2.0),
    _c("pdi_category", w=1.0, vocab=["0-0.1", "0.1-0.2", "0.2-0.3", ">0.3"]),
    _n("pdi_max", rel=0.0, abs_=0.01, w=0.5),
    _n("zeta_mv", rel=0.0, abs_=1.0, w=2.0),
    _n("zeta_sd", rel=0.10, abs_=0.5, w=0.5),
    _c("charge_group", w=1.0, vocab=["anionic", "cationic", "neutral"]),
    _n("ee_pct", rel=0.0, abs_=1.0, w=2.0),
    _n("ee_min", rel=0.0, abs_=1.0, w=0.5),
    _n("ee_max", rel=0.0, abs_=1.0, w=0.5),
    _n("dl_pct", rel=0.0, abs_=0.5, w=1.5),
    # composition that tells samples apart ---------------------------------
    _t("surfactant", w=1.0),
    _n("surfactant_pct", rel=0.02, abs_=0.01, w=0.5),
    _c("surfactant_unit", w=0.5),
    _t("ionizable_lipid", w=1.5),
    _c("ionizable_lipid_role", w=0.5, vocab=["formulation", "comparator"]),
    _n("peg_lipid_pct", rel=0.02, abs_=0.05, w=1.0),
    _c("peg_lipid_unit", w=0.5, vocab=["mol%", "wt%"]),
    _t("peg_lipid_name", w=1.0),
    _n("ligand_density", rel=0.05, abs_=0.0, w=1.0),
    _c("ligand_density_unit", w=0.5),
    _t("ligand_name", w=1.0),
    _t("bioconjugation", w=1.0),
    _c("lamellarity", w=0.5),
    # efficacy -------------------------------------------------------------
    _n("tumour_reduction_pct", rel=0.0, abs_=5.0, w=2.0),
    _n("tumour_reduction_calculated_pct", rel=0.0, abs_=5.0, w=1.0),
    _n("initial_tumour_volume_mm3", rel=0.05, abs_=5.0, w=1.0),
    _n("final_tumour_volume_mm3", rel=0.05, abs_=10.0, w=1.5),
    _t("tumour_volume_change_text", w=0.5),
    _n("ic50", rel=0.05, abs_=0.0, w=1.5),
    _c("ic50_unit", w=0.5),
    _t("ic50_cell_line", w=1.0),
    # biodistribution tumour slot (off-targets go through the group comparator)
    _n("biodist_tumour_value", rel=0.05, abs_=0.1, w=1.5),
    _c("biodist_tumour_unit", w=0.5, vocab=["%ID/g", "%ID"]),
    _n("biodist_tumour_time_h", rel=0.0, abs_=0.5, w=0.5),
    # paper level ----------------------------------------------------------
    _c("paper_type", w=1.0),
    _c("paper_subtype", w=1.0),
    _s("paper_lipid_composition", w=2.0),
    _t("paper_lipid_ratio", w=1.0),
    _c("paper_lipid_ratio_type", w=0.5),
    _t("paper_lipid_composition_pct", w=0.5),
    _c("paper_peg_coat", w=1.0),
    _c("paper_targeting_type", w=1.0),
    _c("paper_route", w=1.0),
    _c("paper_route_subtype", w=1.0),
    _c("paper_tumor_model", w=1.5),
    _c("paper_immune_status", w=1.0),
    _c("paper_cancer_type", w=1.5),
    _c("paper_breast_cancer_subtype", w=1.0),
    _c("paper_study_strategy", w=1.0),
    _c("paper_therapy", w=1.5),
    _c("paper_combined_therapy", w=1.0),
    _s("imaging_a", w=1.0), _s("imaging_b", w=0.5), _s("imaging_c", w=0.5),
]

SPEC_BY_NAME: Dict[str, FieldSpec] = {s.name: s for s in SPECS}

CARGO_DRUG_SLOTS = ["therapeutic_molecule_a", "therapeutic_molecule_b", "therapeutic_molecule_c"]
CARGO_DOSE_SLOTS = ["dose_a_mg_kg", "dose_b_mg_kg", "dose_c_mg_kg"]
GROUPED_COLUMNS = set(CARGO_DRUG_SLOTS) | set(CARGO_DOSE_SLOTS) | {"dose_other"} | {
    f"biodist_offtarget_{i}_{s}" for i in range(1, 9)
    for s in ("organ", "value", "unit", "time_h", "all_times", "id")
} | {"biodist_offtarget_other"}


def is_scorable(col: str) -> bool:
    if col in IGNORE_EXACT or col in GROUPED_COLUMNS:
        return False
    return not any(col.endswith(s) for s in IGNORE_SUFFIXES)


def spec_for(column: str) -> FieldSpec:
    return SPEC_BY_NAME.get(column, FieldSpec(column, TEXT))
