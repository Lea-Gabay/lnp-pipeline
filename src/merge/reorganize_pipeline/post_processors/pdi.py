from ..registry import post_processor
from ..config import NUMERIC_FIELDS
from ..normalize import normalize_numeric_value


@post_processor
def average_pdi(organized: "defaultdict[str, list]") -> None:
    """Average all PDI measurements."""

    if "pdi" not in organized:
        return

    values = [
        entry["value"]
        for entry in organized["pdi"]
        if isinstance(entry, dict)
        and isinstance(entry.get("value"), (int, float))
    ]

    if not values:
        return

    average = sum(values) / len(values)

    if average<= 0.1:
        organized["pdi"] = "0-0.1"
    elif average <= 0.2:
        organized["pdi"] = "0.1-0.2"
    elif average <= 0.3:
        organized["pdi"] = "0.2-0.3"
    else:
        organized["pdi"] = ">0.3"


