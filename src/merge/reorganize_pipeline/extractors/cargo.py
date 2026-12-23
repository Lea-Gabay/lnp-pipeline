from collections import defaultdict
from ..registry import extractor


@extractor
def extract_cargo(ext: dict, organized: "defaultdict[str, list]") -> None:
    cargos = ext.get("cargos") or []
    categories = ext.get("categories_cargos") or []
    for cargo, cat in zip(cargos, categories):
        obj = {"cargo_name": cargo, "category": cat}
        if obj not in organized["cargo"]:
            organized["cargo"].append(obj)
