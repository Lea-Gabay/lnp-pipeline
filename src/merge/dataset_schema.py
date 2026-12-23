"""
dataset_schema.py
=================
Point 9: the dataset has ONE fixed schema. Every paper produces exactly these columns, in this order,
with these types (pydantic validates every row; an unknown or mistyped column is an error, not a
silent new column).

Every value column `<x>` has a `<x>_id` partner: the id of the value record in trace.json, which holds
the raw text, the paragraph / table / image it came from, the formula, unit conversions and flags.

Drugs and doses use fixed slots a / b / c (like therapy_a / therapy_b / therapy_c in the extraction):
dose_a_mg_kg is ALWAYS the dose of therapeutic_molecule_a, dose_b_mg_kg of therapeutic_molecule_b ...
    therapeutic_molecule_a = "Gemcitabine"   dose_a_mg_kg = "18"
    therapeutic_molecule_b = "Docetaxel"     dose_b_mg_kg = "6"
Several dose levels of the same drug are written together: dose_a_mg_kg = "5; 10".
A probe formulation (only a dye inside, e.g. DiR-CLs) has the dye in therapeutic_molecule_a.
"""

from typing import List, Optional

from pydantic import BaseModel, ConfigDict


class FormulationRow(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # identity
    paper: str
    formulation: str
    aliases: Optional[str] = None
    role: str
    role_why: Optional[str] = None
    administration_route: Optional[str] = None   # intravenous / intratumoral / ... when the
                                                 # sample name carries it, else None
    is_main: bool = False
    paragraph_mentions: int = 0
    load: Optional[str] = None
    # cargo
    therapeutic_molecule_a: Optional[str] = None
    therapeutic_molecule_b: Optional[str] = None
    therapeutic_molecule_c: Optional[str] = None
    imaging_agent: Optional[str] = None
    combination: Optional[str] = None
    # physicochemical
    size_nm: Optional[float] = None
    size_sd: Optional[float] = None
    size_operator: Optional[str] = None
    size_min: Optional[float] = None
    size_max: Optional[float] = None
    size_text: Optional[str] = None
    size_type: Optional[str] = None
    size_n_values: int = 0
    size_attached: Optional[str] = None
    size_id: Optional[str] = None
    size_category: Optional[str] = None          # <10 / 10-100 / 100-200 / >200 (a bound spanning bins lists them)
    size_tem_nm: Optional[float] = None
    size_tem_text: Optional[str] = None
    size_tem_id: Optional[str] = None
    pdi: Optional[float] = None
    pdi_operator: Optional[str] = None
    pdi_max: Optional[float] = None
    pdi_text: Optional[str] = None
    pdi_category: Optional[str] = None           # 0-0.1 / 0.1-0.2 / 0.2-0.3 / >0.3
    pdi_attached: Optional[str] = None
    pdi_id: Optional[str] = None
    zeta_mv: Optional[float] = None
    zeta_sd: Optional[float] = None
    zeta_text: Optional[str] = None
    zeta_attached: Optional[str] = None
    zeta_id: Optional[str] = None
    charge_group: Optional[str] = None
    ee_pct: Optional[float] = None
    ee_min: Optional[float] = None
    ee_max: Optional[float] = None
    ee_text: Optional[str] = None
    ee_attached: Optional[str] = None
    ee_id: Optional[str] = None
    dl_pct: Optional[float] = None
    dl_text: Optional[str] = None
    dl_attached: Optional[str] = None
    dl_id: Optional[str] = None
    # --- composition that tells samples apart (December 2026) ---
    # surfactant / stabiliser: Pluronic F-68, Brij-58, Tween 80, TPGS.
    # Two surfactants with different amounts cannot share one number, so
    # surfactant_pct / surfactant_unit are filled only when the paper names one;
    # the `surfactant` text column always carries each name with its own amount.
    surfactant: Optional[str] = None
    surfactant_pct: Optional[float] = None
    surfactant_unit: Optional[str] = None        # % w/v, % v/v, wt%, mg/mL
    surfactant_id: Optional[str] = None
    # ionizable / cationic lipid: VEBIL, Dlin-MC3-DMA, SM-102, DOTAP
    ionizable_lipid: Optional[str] = None
    ionizable_lipid_role: Optional[str] = None   # formulation | comparator
    ionizable_lipid_id: Optional[str] = None
    # how much PEG-lipid is in the formulation
    peg_lipid_pct: Optional[float] = None
    peg_lipid_unit: Optional[str] = None         # mol% | wt%
    peg_lipid_name: Optional[str] = None         # DSPE-PEG2000, DMG-PEG2000
    peg_lipid_id: Optional[str] = None
    # targeting-ligand density: the peptides/um2 series of a titration study
    ligand_density: Optional[float] = None
    ligand_density_unit: Optional[str] = None    # peptides/um2 | peptides/nm2 | peptides/particle
    ligand_name: Optional[str] = None
    ligand_density_id: Optional[str] = None
    # what is on the OUTSIDE of this particle: "PEG", "cancer cell membrane", "protein corona".
    # Per formulation on purpose -- a paper that compares a coated particle with a bare one needs
    # them to differ here, which a paper-level column could never show.
    coating: Optional[str] = None
    # what the targeting ligand binds: DLL4, HER2, CD44. The ligand itself goes in ligand_name.
    ligand_target: Optional[str] = None
    # what makes this sample different from another one of the same paper
    parent_formulation: Optional[str] = None     # the sample it is compared with
    differs_by: Optional[str] = None             # lipid_composition | coating | targeting_ligand | cargo | dose | irradiation ...
    difference_detail: Optional[str] = None      # in the paper's own words
    difference_id: Optional[str] = None
    bioconjugation: Optional[str] = None
    # dosing (one slot per drug)
    dose_a_mg_kg: Optional[str] = None          # dose of therapeutic_molecule_a; "5; 10" = two dose levels
    dose_a_schedule: Optional[str] = None
    dose_a_id: Optional[str] = None
    dose_b_mg_kg: Optional[str] = None          # dose of therapeutic_molecule_b; "5; 10" = two dose levels
    dose_b_schedule: Optional[str] = None
    dose_b_id: Optional[str] = None
    dose_c_mg_kg: Optional[str] = None          # dose of therapeutic_molecule_c; "5; 10" = two dose levels
    dose_c_schedule: Optional[str] = None
    dose_c_id: Optional[str] = None
    dose_other: Optional[str] = None             # doses of a drug that is not in the a/b/c slots
    # The dose of the FORMULATION, not of a drug: the paper writes "HAD-LP, 30 mg/kg". Kept apart
    # from dose_a/b/c_mg_kg on purpose - those are an amount of therapeutic_molecule_a/b/c, this is
    # an amount of particle, and one column holding both would be uncomparable across papers.
    # Several dose levels are written together, like the slots: "5; 10".
    dose_formulation_mg_kg: Optional[str] = None
    dose_formulation_unit: Optional[str] = None   # mg/kg unless the paper used something else
    dose_formulation_schedule: Optional[str] = None
    dose_formulation_id: Optional[str] = None
    # efficacy
    tumour_reduction_pct: Optional[float] = None
    tumour_reduction_text: Optional[str] = None
    tumour_reduction_source: Optional[str] = None
    tumour_reduction_id: Optional[str] = None
    tumour_reduction_reported_pct: Optional[float] = None      # written in the text / a table
    tumour_reduction_reported_id: Optional[str] = None
    tumour_reduction_calculated_pct: Optional[float] = None    # calculated from a figure (with V0 if needed)
    tumour_reduction_calculated_how: Optional[str] = None
    tumour_reduction_calculated_id: Optional[str] = None
    initial_tumour_volume_mm3: Optional[float] = None          # V0 of the paper (volume when treatment starts)
    initial_tumour_volume_rule: Optional[str] = None
    final_tumour_volume_mm3: Optional[float] = None            # the LATEST absolute volume (text, table or figure)
    final_tumour_volume_text: Optional[str] = None
    final_tumour_volume_when: Optional[str] = None
    final_tumour_volume_time_days: Optional[float] = None
    final_tumour_volume_source: Optional[str] = None
    final_tumour_volume_how: Optional[str] = None
    final_tumour_volume_id: Optional[str] = None
    tumour_volume_change_text: Optional[str] = None            # 'increase of 220 mm³' (not a volume)
    ic50: Optional[float] = None
    ic50_unit: Optional[str] = None
    ic50_cell_line: Optional[str] = None
    ic50_id: Optional[str] = None
    # biodistribution (never mix %ID/g with %ID)
    biodistribution_n_values: int = 0
    biodist_tumour_value: Optional[float] = None          # value at the LATEST time point
    biodist_tumour_unit: Optional[str] = None             # %ID/g or %ID, the same unit as the off-target slots
    biodist_tumour_time_h: Optional[float] = None
    biodist_tumour_id: Optional[str] = None
    biodist_tumour_all_times: Optional[str] = None
    # off-target organs: one slot per organ (liver, spleen, kidney, lung, heart, blood, brain ...),
    # value at the LATEST time point, every time point in *_all_times
    biodist_offtarget_1_organ: Optional[str] = None
    biodist_offtarget_1_value: Optional[float] = None
    biodist_offtarget_1_unit: Optional[str] = None
    biodist_offtarget_1_time_h: Optional[float] = None
    biodist_offtarget_1_all_times: Optional[str] = None
    biodist_offtarget_1_id: Optional[str] = None
    biodist_offtarget_2_organ: Optional[str] = None
    biodist_offtarget_2_value: Optional[float] = None
    biodist_offtarget_2_unit: Optional[str] = None
    biodist_offtarget_2_time_h: Optional[float] = None
    biodist_offtarget_2_all_times: Optional[str] = None
    biodist_offtarget_2_id: Optional[str] = None
    biodist_offtarget_3_organ: Optional[str] = None
    biodist_offtarget_3_value: Optional[float] = None
    biodist_offtarget_3_unit: Optional[str] = None
    biodist_offtarget_3_time_h: Optional[float] = None
    biodist_offtarget_3_all_times: Optional[str] = None
    biodist_offtarget_3_id: Optional[str] = None
    biodist_offtarget_4_organ: Optional[str] = None
    biodist_offtarget_4_value: Optional[float] = None
    biodist_offtarget_4_unit: Optional[str] = None
    biodist_offtarget_4_time_h: Optional[float] = None
    biodist_offtarget_4_all_times: Optional[str] = None
    biodist_offtarget_4_id: Optional[str] = None
    biodist_offtarget_5_organ: Optional[str] = None
    biodist_offtarget_5_value: Optional[float] = None
    biodist_offtarget_5_unit: Optional[str] = None
    biodist_offtarget_5_time_h: Optional[float] = None
    biodist_offtarget_5_all_times: Optional[str] = None
    biodist_offtarget_5_id: Optional[str] = None
    biodist_offtarget_6_organ: Optional[str] = None
    biodist_offtarget_6_value: Optional[float] = None
    biodist_offtarget_6_unit: Optional[str] = None
    biodist_offtarget_6_time_h: Optional[float] = None
    biodist_offtarget_6_all_times: Optional[str] = None
    biodist_offtarget_6_id: Optional[str] = None
    biodist_offtarget_7_organ: Optional[str] = None
    biodist_offtarget_7_value: Optional[float] = None
    biodist_offtarget_7_unit: Optional[str] = None
    biodist_offtarget_7_time_h: Optional[float] = None
    biodist_offtarget_7_all_times: Optional[str] = None
    biodist_offtarget_7_id: Optional[str] = None
    biodist_offtarget_8_organ: Optional[str] = None
    biodist_offtarget_8_value: Optional[float] = None
    biodist_offtarget_8_unit: Optional[str] = None
    biodist_offtarget_8_time_h: Optional[float] = None
    biodist_offtarget_8_all_times: Optional[str] = None
    biodist_offtarget_8_id: Optional[str] = None
    biodist_offtarget_other: Optional[str] = None
    # quality
    # None                 the paper measured something about this formulation
    # 'phantom'            no value anywhere and mentioned in <=1 paragraph: not a sample
    # 'no_value_mentioned_often' no value, but in 2+ paragraphs: either a lost value or a
    #                      molecule / ligand that is not a formulation - mixed, read by hand
    # 'treatment_not_a_formulation'  the name IS the treatment ('Laser', 'X-ray')
    # 'dose_label_not_a_formulation' the name IS a dose ('300mg/kg')
    # 'paper_has_no_values' no value was extracted for ANY sample of this paper
    row_status: Optional[str] = None
    flags: Optional[str] = None
    n_flags: int = 0
    # paper level (one resolved value per field)
    paper_type: Optional[str] = None
    paper_subtype: Optional[str] = None
    paper_lipid_composition: Optional[str] = None
    paper_lipid_ratio: Optional[str] = None
    paper_lipid_ratio_type: Optional[str] = None
    paper_lipid_composition_pct: Optional[str] = None
    paper_lipid_composition_confidence: Optional[str] = None
    paper_peg_coat: Optional[str] = None
    paper_coating: Optional[str] = None            # every coating the paper mentions
    paper_targeting_ligand: Optional[str] = None   # every ligand the paper attaches
    paper_ligand_target: Optional[str] = None      # what those ligands bind
    paper_targeting_type: Optional[str] = None
    paper_route: Optional[str] = None
    paper_route_subtype: Optional[str] = None
    paper_tumor_model: Optional[str] = None
    paper_immune_status: Optional[str] = None
    paper_cancer_type: Optional[str] = None
    paper_breast_cancer_subtype: Optional[str] = None
    paper_study_strategy: Optional[str] = None
    paper_therapy: Optional[str] = None
    paper_therapy_all: Optional[str] = None
    paper_combined_therapy: Optional[str] = None
    imaging_a: Optional[str] = None              # every imaging modality of the paper, most frequent first
    imaging_b: Optional[str] = None
    imaging_c: Optional[str] = None


COLUMNS: List[str] = list(FormulationRow.model_fields)

# the clean sheet of dataset.xlsx: the main information only
MAIN_COLUMNS: List[str] = [
    "paper", "formulation", "role", "administration_route", "is_main", "therapeutic_molecule_a", "therapeutic_molecule_b",
    "therapeutic_molecule_c", "imaging_agent", "combination", "load",
    "size_nm", "size_sd", "size_category", "pdi", "pdi_text", "pdi_category", "zeta_mv", "charge_group",
    "ee_pct", "dl_pct", "bioconjugation",
    "surfactant", "surfactant_pct", "surfactant_unit",
    "ionizable_lipid", "ionizable_lipid_role",
    "peg_lipid_pct", "peg_lipid_unit", "peg_lipid_name",
    "ligand_density", "ligand_density_unit", "ligand_name", "ligand_target", "coating",
    "parent_formulation", "differs_by", "difference_detail",
    "dose_a_mg_kg", "dose_b_mg_kg", "dose_c_mg_kg", "dose_a_schedule",
    "dose_formulation_mg_kg", "dose_formulation_unit",
    "dose_other",
    "initial_tumour_volume_mm3", "final_tumour_volume_mm3", "final_tumour_volume_when",
    "tumour_reduction_reported_pct", "tumour_reduction_calculated_pct", "ic50", "ic50_unit",
    "biodist_tumour_value", "biodist_tumour_unit", "biodist_tumour_time_h",
    "biodist_offtarget_1_organ", "biodist_offtarget_1_value", "biodist_offtarget_1_unit",
    "biodist_offtarget_2_organ", "biodist_offtarget_2_value", "biodist_offtarget_2_unit",
    "biodist_offtarget_3_organ", "biodist_offtarget_3_value", "biodist_offtarget_3_unit",
    "biodist_offtarget_4_organ", "biodist_offtarget_4_value", "biodist_offtarget_4_unit",
    "biodist_offtarget_5_organ", "biodist_offtarget_5_value", "biodist_offtarget_5_unit",

    "paper_type", "paper_subtype", "paper_lipid_composition", "paper_lipid_ratio", "paper_lipid_ratio_type",
    "paper_peg_coat", "paper_coating", "paper_targeting_type", "paper_targeting_ligand",
    "paper_ligand_target", "paper_route_subtype", "paper_tumor_model", "paper_immune_status",
    "paper_breast_cancer_subtype", "paper_study_strategy", "paper_therapy", "paper_combined_therapy",
    "imaging_a", "imaging_b", "imaging_c", "row_status", "n_flags",
]
assert set(MAIN_COLUMNS) <= set(COLUMNS)


def validate_row(row: dict) -> dict:
    """Coerce + check one row; returns it in COLUMNS order."""
    return FormulationRow(**row).model_dump()
