from collections import defaultdict
from ..registry import post_processor


@post_processor
def normalize_cargo_to_llm(organized: "defaultdict[str, list]") -> None:
    """Convert the raw "cargo" list into the "cargos LLM" shape."""
    if "cargo" not in organized:
        return

    cargos_llm = organized.get("cargos LLM", [])
    for cargo in organized["cargo"]:
        name = cargo.get("cargo_name")
        category = cargo.get("category")
        if not name:
            continue
        cargos_llm.append(
            {name: {"is_drug": True, "category": category, "source": "CARGO_DB"}}
        )
    organized["cargos LLM"] = cargos_llm


@post_processor
def enrich_cargo_categories_from_llm(organized: "defaultdict[str, list]") -> None:
    """
    Backfill missing categories on raw "cargo" entries using "cargos LLM".

    NOTE: in the original script this step ran AFTER `del organized["cargo"]`
    had already removed the "cargo" key, so it was dead code and never
    executed. It's kept here, running BEFORE `drop_raw_cargo_field` (see
    pipeline.py ordering), so it now actually has an effect. If you want to
    preserve the original (no-op) behavior instead, just remove this
    function's name from PIPELINE_POST_ORDER in pipeline.py.
    """
    if "cargo" not in organized or "cargos LLM" not in organized:
        return

    llm_lookup = {}
    for entry in organized["cargos LLM"]:
        for name, info in entry.items():
            llm_lookup[name.lower()] = info

    for cargo in organized["cargo"]:
        cargo_name = cargo.get("cargo_name", "").lower()
        if cargo_name in llm_lookup:
            llm_info = llm_lookup[cargo_name]
            if cargo.get("category") is None and llm_info.get("category") is not None:
                cargo["category"] = llm_info["category"]


@post_processor
def drop_raw_cargo_field(organized: "defaultdict[str, list]") -> None:
    """Remove the intermediate "cargo" key now that "cargos LLM" exists."""
    if "cargo" in organized:
        del organized["cargo"]


@post_processor
def dedupe_cargos_llm(organized: "defaultdict[str, list]") -> None:
    if "cargos LLM" not in organized:
        return

    merged = {}
    for entry in organized["cargos LLM"]:
        for cargo_name, info in entry.items():
            key = cargo_name.lower()

            if key not in merged:
                merged[key] = (cargo_name, info)
                continue

            current_name, current_info = merged[key]

            if current_info.get("category") is None and info.get("category") is not None:
                merged[key] = (cargo_name, info)
                continue

            if (
                current_info.get("category") is not None
                and info.get("category") is not None
                and current_info.get("source") != "CARGO_DB"
                and info.get("source") == "CARGO_DB"
            ):
                merged[key] = (cargo_name, info)

    organized["cargos LLM"] = [{name: info} for name, info in merged.values()]


@post_processor
def remove_non_drug_cargos(organized: "defaultdict[str, list]") -> None:
    if "cargos LLM" not in organized:
        return

    filtered_cargos = []
    for entry in organized["cargos LLM"]:
        new_entry = {name: info for name, info in entry.items() if info.get("is_drug", True)}
        if new_entry:
            filtered_cargos.append(new_entry)

    organized["cargos LLM"] = filtered_cargos
