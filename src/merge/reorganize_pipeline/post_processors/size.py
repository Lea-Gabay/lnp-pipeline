from ..registry import post_processor
from ..config import NUMERIC_FIELDS
from ..normalize import normalize_numeric_value


@post_processor
def normalize_size_type(organized: "defaultdict[str, list]") -> None:
    """Convert the raw "cargo" list into the "cargos LLM" shape."""
    if "size_nm" not in organized:
        return

    for size_nm in organized["size_nm"]:
        size_type = size_nm.get("size_type")
        if not size_type:
            continue
        if size_type == "not extractable":
            size_nm["size_type"] = None
        if size_type == "TEM":
            continue
        if size_nm.get("sample_condition") == "not extractable":
            size_nm["sample_condition"] = None
    organized["size_nm"] = organized["size_nm"]

from collections import defaultdict

@post_processor
def normalize_size_category(organized: "defaultdict[str, list]") -> None:
    """Merge size measurements by drug_name, average the values and assign a size category."""

    if "size_nm" not in organized:
        return

    grouped = defaultdict(list)

    # Group by drug_name
    for entry in organized["size_nm"]:
        drug = entry.get("drug_name", "unknown")
        grouped[drug].append(entry)

    new_sizes = []

    for drug_name, entries in grouped.items():

        values = [
            e["value"]
            for e in entries
            if isinstance(e.get("value"), (int, float))
        ]
        print(values)

        if not values:
            continue

        avg = sum(values) / len(values)

        if avg <= 10:
            category = "0-10"
        elif avg <= 100:
            category = "10-100"
        elif avg <= 200:
            category = "100-200"
        else:
            category = ">200"

        representative = entries[0].copy()
        representative["value"] = avg
        representative["size_category"] = category

        new_sizes.append(representative)

    organized["size_nm"] = new_sizes