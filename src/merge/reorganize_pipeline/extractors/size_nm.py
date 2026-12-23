from collections import defaultdict
from ..registry import extractor


@extractor
def extract_size_nm(ext: dict, organized: "defaultdict[str, list]") -> None:
    sizes = ext.get("size_nm")
    if not sizes:
        return

    formulations = ext.get("formulations", {})

    # If there is exactly one formulation, use its name to replace
    # "not extractable" drug names in size measurements.
    formulation_name = None
    if isinstance(formulations, dict) and len(formulations) == 1:
        formulation_name = next(iter(formulations.keys()))

    for measurement in sizes:
        measurement = measurement.copy()
        if (
            formulation_name is not None
            and measurement.get("drug_name", "").lower() == "not extractable"
        ):
            measurement["drug_name"] = formulation_name
        organized["size_nm"].append(measurement)
