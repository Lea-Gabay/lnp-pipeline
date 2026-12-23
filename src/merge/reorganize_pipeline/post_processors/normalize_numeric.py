from ..registry import post_processor
from ..config import NUMERIC_FIELDS
from ..normalize import normalize_numeric_value, parse_range


@post_processor
def normalize_numeric_fields(organized: "defaultdict[str, list]") -> None:
    """
    Runs once, after every extractor has already populated `organized`
    (e.g. "size_nm" via its own dedicated extractor, "pdi" via the
    generic catch-all). This just normalizes the "value" of every entry
    already sitting in organized[field], for each field in NUMERIC_FIELDS.

    Handles both shapes in place:
      - plain values:  organized["pdi"] = ["0.2-0.3", ">0.5"]
      - dict entries:  organized["size_nm"] = [{"value": "10-15", "drug_name": ...}, ...]
    In the dict case, only "value" is normalized; the rest of the dict
    (e.g. "drug_name", "method") is left untouched.
    """
    for field in NUMERIC_FIELDS:
        entries = organized.get(field)
        if not entries:
            continue

        for i, entry in enumerate(entries):
            if isinstance(entry, dict):
                rng = parse_range(entry.get("value")) if field == "size_nm" else None
                if rng:
                    entry["value"] = f"{rng[0]:g}-{rng[1]:g}"   # keep the range as text
                    entry["min"], entry["max"] = rng
                elif "value" in entry:
                    entry["value"] = normalize_numeric_value(entry["value"])
            else:
                entries[i] = normalize_numeric_value(entry)
