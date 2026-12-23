from ..registry import post_processor
from ..config import NUMERIC_FIELDS
from ..normalize import normalize_numeric_value


@post_processor
def deduplicate_lipid_composition(organized: "defaultdict[str, list]") -> None:
    if "lipid_composition" not in organized:
        return organized

    grouped = {}

    for entry in organized["lipid_composition"]:
        # Chave baseada apenas nos lípidos (a ordem não importa)
        key = tuple(sorted(c["lipid"] for c in entry["components"]))

        has_ratios = any(c["ratio"] is not None for c in entry["components"])

        if key not in grouped:
            grouped[key] = entry
        else:
            existing_has_ratios = any(
                c["ratio"] is not None for c in grouped[key]["components"]
            )

            # Se a nova entrada tem rácios e a existente não, substitui
            if has_ratios and not existing_has_ratios:
                grouped[key] = entry

    organized["lipid_composition"] = list(grouped.values())

    return organized

