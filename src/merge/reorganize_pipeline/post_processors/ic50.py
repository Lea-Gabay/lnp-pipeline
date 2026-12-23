from ..registry import post_processor
from ..config import NUMERIC_FIELDS
from ..normalize import normalize_numeric_value


@post_processor
def normalize_ic(organized: "defaultdict[str, list]") -> None:
    if "ic50" not in organized:
        print("sem ic50")
        return

    filtered = []

    for ic50 in organized["ic50"]:
        print(ic50)

        value = ic50.get("value")

        if value is None:
            print("value is none")
            continue

        filtered.append(ic50)

    organized["ic50"] = filtered



