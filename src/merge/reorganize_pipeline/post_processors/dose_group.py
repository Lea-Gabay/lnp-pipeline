from ..registry import post_processor
from ..config import NUMERIC_FIELDS
from ..normalize import normalize_numeric_value


@post_processor
def normalize_dose_group(organized: "defaultdict[str, list]") -> None:
    if "dose_group" not in organized:
        return

    filtered = []
    formulations = organized.get("formulations", {})

    for dose in organized["dose_group"]:
        unit = dose.get("unit")
        schedule = dose.get("schedule")

        if unit in {"μg/mL", "not extractable"}:
            continue

        if schedule in {"unknown", "not extractable"}:
            continue

        if dose.get("therapeutic_molecule") == "null":
            sample_code = dose.get("sample_code")
            formulation = formulations.get(sample_code)

            if formulation:
                dose["therapeutic_molecule"] = formulation.get(
                    "therapeutic_molecule"
                )

        filtered.append(dose)

    organized["dose_group"] = filtered



