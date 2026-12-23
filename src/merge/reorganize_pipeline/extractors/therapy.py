from collections import defaultdict
from ..registry import extractor


@extractor
def extract_therapy(ext: dict, organized: "defaultdict[str, list]") -> None:
    therapies = [ext[key] for key in ("therapy_a", "therapy_b", "therapy_c") if ext.get(key)]
    combined = ext.get("combined_therapy_grouped")

    if therapies or combined:
        obj = {"therapies": sorted(set(therapies)), "combined": combined}
        if obj not in organized["therapy"]:
            organized["therapy"].append(obj)
