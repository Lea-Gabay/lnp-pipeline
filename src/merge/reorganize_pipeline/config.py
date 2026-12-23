"""
Shared configuration and small helper functions used across extractors
and post-processors.
"""
NUMERIC_FIELDS = {
    "pdi",
    "size_nm",
    "zeta_potential_mv",
    "encapsulation_efficiency_pct",
    "tumor_size_or_volume",
    "ic50",
}
# Fields that should just collect a list of unique, non-empty values.
# To add a new "collect unique values" field, just add its name here.
UNIQUE_FIELDS = {
    "lamellarity",
    "route",
    "route_subtype",
    "immune_status",
    "bioconjugation_nature",
    "peg_coat",
    "charge_group",
    "cancer_type",
    "breast_cancer_subtype",
    "tumor_model",
    "study_strategy",
}

# Raw keys on `ext` that are consumed by a dedicated extractor and must NOT
# be picked up again by the generic "everything else" extractor.
HANDLED_KEYS = {
    "type",
    "subtype",
    "cargos",
    "categories_cargos",
    "lipid_composition",
    "lipid_composition_ratio",
    "size_nm",
    "imaging_a",
    "imaging_b",
    "imaging_c",
    "therapy_a",
    "therapy_b",
    "therapy_c",
    "combined_therapy_grouped",
} | UNIQUE_FIELDS 




def is_empty(value) -> bool:
    """Treat None/False/""/[]/{} as "no value" (matches original script)."""
    return value in [None, False,True, "", [], {}]


def unique_append(lst: list, value) -> None:
    """Append value only if it is non-empty and not already present."""
    if is_empty(value):
        return
    if value not in lst:
        lst.append(value)
