from ..registry import post_processor
from ..config import NUMERIC_FIELDS
from ..normalize import normalize_numeric_value


@post_processor
def average_zeta_potential(organized: "defaultdict[str, list]") -> None:
    """Average all zeta potential measurements."""

    if "zeta_potential_mv" not in organized:
        return

    values = [
        entry["value"]
        for entry in organized["zeta_potential_mv"]
        if isinstance(entry, dict)
        and isinstance(entry.get("value"), (int, float))
    ]

    if not values:
        return

    average = sum(values) / len(values)

    organized["zeta_potential_mv"] = [{
        "value": average,
        "unit": "mV"
    }]

@post_processor
def charge_group(organized: "defaultdict[str, list]") -> None:
    """Convert the raw "cargo" list into the "cargos LLM" shape."""
    if "zeta_potential_mv" not in organized:
        return
    

    for zeta_potential in organized["zeta_potential_mv"]:
        zeta = zeta_potential.get("value")
        if zeta < -10:
            organized["charge_group"] = "negative"
        elif zeta < 10:
            organized["charge_group"] = "neutral"
        else:
            organized["charge_group"] = "positive"

    organized["charge_group"] = organized["charge_group"]

