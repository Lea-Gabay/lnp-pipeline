"""
Wires everything together: importing `extractors` and `post_processors`
triggers every `@extractor` / `@post_processor` in those packages to
register itself. This file just decides WHEN each one runs.
"""

from collections import defaultdict
from typing import DefaultDict

from . import extractors  # noqa: F401  (import triggers registration)
from . import post_processors  # noqa: F401  (import triggers registration)
from .registry import EXTRACTORS, POST_PROCESSORS

# Explicit execution order for post-processors (order matters!).
# Extractors don't need an explicit order list like this because they
# each write to different keys of `organized` and don't depend on each
# other -- but post-processors do depend on each other's output, so the
# order here is meaningful and intentional.
PIPELINE_POST_ORDER = [
    "normalize_numeric_fields",
    "normalize_cargo_to_llm",
    "enrich_cargo_categories_from_llm",
    "drop_raw_cargo_field",
    "dedupe_cargos_llm",
    "filter_formulations_non_drug",
    "merge_duplicate_formulations",
    "remove_non_drug_cargos",
    "normalize_size_type",
    "normalize_size_category",
    "average_zeta_potential",
    "charge_group",
    "average_pdi",
    "normalize_dose_group",
    "deduplicate_lipid_composition",
    "normalize_ic",
    "remove_duplicates_tumor_model", 
    "study_theragnosis",
]


def run_pipeline(data: dict) -> DefaultDict[str, list]:
    organized: DefaultDict[str, list] = defaultdict(list)

    for item in data.get("results", []):
        if item.get("type") != "paragraph":
            continue

        ext = item.get("extraction", {})
        for extract in EXTRACTORS:
            extract(ext, organized)

    for name in PIPELINE_POST_ORDER:
        POST_PROCESSORS[name](organized)

    return organized
