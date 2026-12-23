"""
row_cleanup.py
==============
Three row-level corrections, each measured on the 6,246-row dataset of 654 papers before being written.

1. mark_row_status - 1,087 rows (17.4%) carry NO value at all: no size, PDI, zeta, EE, DL, dose,
   IC50, tumour reduction, tumour volume or biodistribution. 1,035 of them have role "test", so they
   look like real samples in the dataset and they are not.

   They are NOT all the same thing, so they are not treated the same way:
       an in-vitro concentration only -> 'in_vitro_only': the paper treated cells with it but never
                                        dosed an animal. Kept as a sample, because it is one.
       mentioned in 0-1 paragraphs  ->  487 rows: a name that was never a sample. 'TAM-colored',
                                        'siRNA-treated', 'G', 'S-DSPC LNPs, S-DOPC LNPs, S-SOPC LNPs'
                                        (one cell of a list read as one sample). Marked 'phantom'.
       mentioned in 2+ paragraphs   ->  581 rows across 288 papers. Marked 'no_value_mentioned_often'.
                                        This group is MIXED and is deliberately not called a merge
                                        bug: 'PPL@LOx', 'PPa-PEG', 'MET-PA' do look like samples whose
                                        values were lost, but 'TAM' (23 paragraphs), 'Ce6',
                                        'Her-2 antibody' and 'SN-38 and' are a drug, a photosensitiser,
                                        a targeting ligand and a truncated phrase - they are mentioned
                                        often because the paper discusses them, not because they are
                                        formulations. The rows are kept and marked so they can be read
                                        by hand; which of the two they are cannot be decided from the
                                        row alone.
   Nothing is deleted. row_status is a column, so a row can always be looked at again.

2. blank_paper_composition - 991 rows across 494 papers give a PBS / saline / free-drug row the
   paper's lipid composition, PEG coat and targeting type. "the dataset is about lipid nanoparticles,
   it doesn't make sense to have free drug data". A control has no lipid, no PEG and no ligand.
   role 'blank' is deliberately NOT included: an empty liposome is a liposome and does have the
   composition - only its cargo is missing.

3b. treatment_not_a_formulation - 16 rows whose whole name is 'Laser', 'X-ray', 'HIFU' or 'NIR only'.
   "Laser only should be removed of course". They all carry efficacy values, so the row and its data
   are kept and marked rather than dropped.

3c. dose_label_not_a_formulation - 3 rows across 2 papers whose whole name is '300mg/kg' or
   '75mg/kg'. Same family as 'Laser': a figure legend that labels its groups by dose only.

4. no_empty_main - 24 rows are the is_main row of their paper while carrying no value at all. main is
   chosen by max(mentions, n_values), so a name mentioned often but never measured can win over the
   sample the paper actually characterised. Fixed where it is unarguable (main has NO value and
   another test formulation has one). The softer case - main has 1 value, another test row has 3,
   214 papers - is left alone and flagged: whether 'mentioned most' or 'measured most' should win is
   a judgement call, not a bug.
"""

import re
from typing import Any, Dict, List, Optional

from name_doses import is_pure_dose
from sample_relations import is_pure_treatment

# A row is a sample if the paper measured something about it.
EVIDENCE_COLUMNS: List[str] = [
    "size_nm", "size_tem_nm", "pdi", "zeta_mv", "ee_pct", "dl_pct",
    "dose_a_mg_kg", "dose_b_mg_kg", "dose_c_mg_kg",
    # dose_other is NOT here: it holds whatever did not fit a slot, including volumes (5 mL) and
    # concentrations (1.8 mM), and those made excipients look like samples. dose_other_kind()
    # below decides whether what is in it is actually a dose.
    "tumour_reduction_pct", "tumour_reduction_reported_pct", "tumour_reduction_calculated_pct",
    "final_tumour_volume_mm3", "tumour_volume_change_text",
    "ic50", "biodist_tumour_value", "biodist_offtarget_1_value", "bioconjugation",
    "dose_formulation_mg_kg",
    # a titration series is defined BY its ligand density, so that is a measured property of the
    # sample. surfactant_pct, peg_lipid_pct and ionizable_lipid are deliberately NOT here: they
    # usually arrive with sample_code "all" and would then be on every row of the paper, which would
    # make every row look measured and switch the phantom check off for that paper.
    "ligand_density",
]

# paper-level properties a PBS / saline / free-drug arm cannot have
COMPOSITION_COLUMNS: List[str] = [
    "paper_lipid_composition", "paper_lipid_ratio", "paper_lipid_ratio_type",
    "paper_lipid_composition_pct", "paper_lipid_composition_confidence",
    "paper_peg_coat", "paper_targeting_type",
    "surfactant", "surfactant_pct", "surfactant_unit", "surfactant_id",
    "ionizable_lipid", "ionizable_lipid_role", "ionizable_lipid_id",
    "peg_lipid_pct", "peg_lipid_unit", "peg_lipid_name", "peg_lipid_id",
    "ligand_density", "ligand_density_unit", "ligand_name", "ligand_density_id",
]
NO_COMPOSITION_ROLES = {"control", "free_drug"}

PHANTOM_MAX_MENTIONS = 1

# What is written in dose_other. Only the first of these says "an animal was given this".
_PER_WEIGHT = re.compile(r"\d[\d.]*\s*(mg|µg|μg|ug|ng|g|nmol|µmol|μmol|mmol)\s*[/·\s]\s*kg"
                         r"|\d[\d.]*\s*(mg|µg|μg|ug|ng|g)\s*(?:per|/)\s*(mouse|mice|animal|rat|kg)"
                         r"|\d[\d.]*\s*(mg|µg|μg|ug|ng|g)\s*/\s*(a\s+)?(mouse|mice|animal|rat)"
                         r"|\bkg\s*\^?\s*-\s*1", re.I)
_CONCENTRATION = re.compile(r"\d[\d.]*\s*(n|µ|μ|u|m|p)?M\b"
                            r"|\d[\d.]*\s*(mg|µg|μg|ug|ng|g)\s*[/·]\s*m?L"
                            r"|\d[\d.]*\s*(mg|µg|μg|ug|ng|g)\s*m?L\s*\^?\s*-\s*1"
                            r"|\d[\d.]*\s*%\s*(w/v|v/v|w/w)?", re.I)


def dose_other_kind(text: Any) -> Optional[str]:
    """'dose'          - a real in-vivo dose (per kg, or per animal)
       'concentration' - an in-vitro concentration (10 µM, 1 mg/mL, 5 mM)
       None            - a volume (5 mL), or nothing usable

    A volume and a concentration are not doses. Treating them as evidence is what let 'ALG' (the
    hydrogel matrix, 5 mL) and 'Ca^2 +' (the crosslinker, 1.8 mM) sit in the dataset as role 'test'
    in 10.1016_j.ijpharm.2023.122822. 53 rows across 31 papers are in that state."""
    if not _present(text):
        return None
    t = str(text)
    if _PER_WEIGHT.search(t):
        return "dose"
    if _CONCENTRATION.search(t):
        return "concentration"
    return None


def _present(v: Any) -> bool:
    """None, '', and a float NaN all mean 'no value'. NaN is checked explicitly because a row that
    has been through pandas (dataset.csv read back, review_app.py) carries NaN, not None, and
    `NaN is not None` is True - which would make every empty row look like a measured sample."""
    if v is None or v == "":
        return False
    return not (isinstance(v, float) and v != v)


def row_has_evidence(row: Dict[str, Any]) -> bool:
    if any(_present(row.get(c)) for c in EVIDENCE_COLUMNS):
        return True
    return dose_other_kind(row.get("dose_other")) == "dose"


def row_status(row: Dict[str, Any]) -> Optional[str]:
    """None when the paper measured something about this row."""
    if row_has_evidence(row):
        return None
    if (row.get("paragraph_mentions") or 0) <= PHANTOM_MAX_MENTIONS:
        return "phantom"
    return "no_value_mentioned_often"


def mark_row_status(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Paper-level pass: call once with every row of ONE paper, after the rows are built.

    'phantom' says "this name is not a sample of a paper that does report samples". When the paper
    reports no value for ANY row that statement cannot be made, so every row gets
    'paper_has_no_values' instead: one paper of the 654 is in that state and marking its rows
    phantom would make the paper disappear from any filtered view without saying why.
    """
    if not rows:
        return rows
    paper_has_values = any(row_has_evidence(r) for r in rows)
    for row in rows:
        if is_pure_dose(row.get("formulation")):
            # '300mg/kg', '75mg/kg' as a whole formulation name: a dose label from a figure legend.
            row["row_status"] = "dose_label_not_a_formulation"
            _add_flag(row, f"'{row.get('formulation')}' is a dose, not a formulation: the figure "
                           f"legend labelled the group by its dose and the sample name was lost")
            continue
        if is_pure_treatment(row.get("formulation")):
            # 'Laser', 'X-ray', 'HIFU' as a whole formulation name. All 16 in the dataset carry
            # efficacy values, so this is a real treatment arm and the row is kept with its data -
            # but a dataset of lipid nanoparticles must not list 'Laser' as one of them.
            row["row_status"] = "treatment_not_a_formulation"
            _add_flag(row, f"'{row.get('formulation')}' is a treatment applied to the samples, not a "
                           f"formulation: the row keeps its values but is not a nanoparticle")
            continue
        st = row_status(row)
        if st is not None and dose_other_kind(row.get("dose_other")) == "concentration":
            # no in-vivo measurement, but the paper did treat cells with it. 'Erastin (free)' at
            # 10 µM and 'Mt (free)' at 5 µM ARE samples; calling them phantoms would be wrong.
            st = "in_vitro_only"
        if st is not None and st != "in_vitro_only" and not paper_has_values:
            st = "paper_has_no_values"
        row["row_status"] = st
        if st == "no_value_mentioned_often":
            n = row.get("paragraph_mentions") or 0
            _add_flag(row, f"no value anywhere, but '{row.get('formulation')}' appears in {n} "
                           f"paragraphs: either a sample whose values were lost at merge, or a "
                           f"molecule / ligand / cell type that is not a formulation - read by hand")
        elif st == "phantom":
            _add_flag(row, f"no value anywhere and mentioned in at most {PHANTOM_MAX_MENTIONS} "
                           f"paragraph(s): probably not a sample of this paper")
        elif st == "in_vitro_only":
            _add_flag(row, "no in-vivo measurement: the only amount reported for this row is an "
                           "in-vitro concentration, so it is a cell-experiment arm, not an animal one")
        elif st == "paper_has_no_values":
            _add_flag(row, "no value was extracted for ANY sample of this paper: check the extraction, "
                           "not this row")
    return rows


def blank_paper_composition(row: Dict[str, Any]) -> Dict[str, Any]:
    if row.get("role") not in NO_COMPOSITION_ROLES:
        return row
    removed = [c for c in COMPOSITION_COLUMNS if _present(row.get(c))]
    for c in removed:
        row[c] = None
    return row


def _add_flag(row: Dict[str, Any], text: str) -> None:
    old = row.get("flags") if _present(row.get("flags")) else None
    parts = [p for p in (old.split(" | ") if isinstance(old, str) and old else []) if p]
    if text not in parts:
        parts.append(text)
    row["flags"] = " | ".join(parts) or None
    row["n_flags"] = len(parts)


def clean_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """Per-row hook: formulation_dataset._row calls this before validate_row()."""
    blank_paper_composition(row)
    row.setdefault("row_status", None)
    return row


# ---------------------------------------------------------------------------
# choosing the main formulation
# ---------------------------------------------------------------------------

def main_sort_key(f: dict, nvals: Dict[str, int]):
    """Replacement for   max(tests, key=lambda f: (f['mentions'], nvals.get(f['key'], 0)))

    'has at least one measured value' comes FIRST, so a name that is mentioned a lot but never
    measured can no longer be the main formulation of the paper (24 rows). Within the formulations
    that do have values the old order is kept, so nothing else moves.
    """
    n = nvals.get(f["key"], 0)
    return (n > 0, f.get("mentions", 0), n)


def main_row_warning(forms_in_order: List[dict], main_key: Optional[str],
                     core_counts: Dict[str, int]) -> Optional[str]:
    """The softer case, reported and not changed: another test formulation is better characterised
    than the one chosen as main."""
    if not main_key:
        return None
    best = max((f for f in forms_in_order if f.get("role") == "test"),
               key=lambda f: core_counts.get(f["key"], 0), default=None)
    if best is None or best["key"] == main_key:
        return None
    if core_counts.get(best["key"], 0) > core_counts.get(main_key, 0):
        return (f"'{best['name']}' has more measured values ({core_counts[best['key']]}) than the main "
                f"formulation ({core_counts.get(main_key, 0)}); main is the most-mentioned test "
                f"formulation, which is not always the best characterised one")
    return None
