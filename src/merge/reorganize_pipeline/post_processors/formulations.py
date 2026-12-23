from collections import defaultdict
from typing import Dict
from ..registry import post_processor

def _flatten_strings(value):
    """Convert strings and nested lists into a flat list of strings."""
    if isinstance(value, str):
        return [value]

    if isinstance(value, list):
        result = []
        for item in value:
            result.extend(_flatten_strings(item))
        return result

    return []


@post_processor
def filter_formulations_non_drug(organized: "defaultdict[str, list]") -> None:
    if "formulations" not in organized or "cargos LLM" not in organized:
        return

    not_drugs = {
        cargo_name.lower()
        for entry in organized["cargos LLM"]
        for cargo_name, info in entry.items()
        if info.get("is_drug") is False
    }

    filtered_formulations = []
    for formulation_group in organized["formulations"]:
        new_group = {}

        for formulation_name, formulation_info in formulation_group.items():
            drug_names = formulation_info.get("therapeutic_molecule", [])

            if isinstance(drug_names, str):
                drug_names = [drug_names]

            drug_names = [
                drug.lower().strip()
                for drug in drug_names
                if isinstance(drug, str)
            ]

            if any(drug not in not_drugs for drug in drug_names):
                new_group[formulation_name] = formulation_info

        if new_group:
            filtered_formulations.append(new_group)

    organized["formulations"] = filtered_formulations


@post_processor
def merge_duplicate_formulations(organized: "defaultdict[str, list]") -> None:
    if "formulations" not in organized:
        return

    merged: Dict[str, dict] = {}

    for formulation_group in organized["formulations"]:
        for formulation_name, info in formulation_group.items():

            new_drugs = _flatten_strings(
                info.get("therapeutic_molecule")
            )
            new_load = info.get("load")

            if formulation_name not in merged:
                merged[formulation_name] = {
                    "therapeutic_molecule": new_drugs,
                    "load": new_load,
                }
                continue

            existing = merged[formulation_name]

            # Merge therapeutic molecules without duplicates.
            existing_drugs = _flatten_strings(
                existing.get("therapeutic_molecule")
            )

            for drug in new_drugs:
                if drug not in existing_drugs:
                    existing_drugs.append(drug)

            existing["therapeutic_molecule"] = (
                existing_drugs[0]
                if len(existing_drugs) == 1
                else existing_drugs
            )

            # Merge distinct loads.
            existing_load = existing.get("load")

            if existing_load != new_load:
                loads = (
                    existing_load
                    if isinstance(existing_load, list)
                    else [existing_load]
                )

                if new_load not in loads:
                    loads.append(new_load)

                existing["load"] = loads

    organized["formulations"] = merged