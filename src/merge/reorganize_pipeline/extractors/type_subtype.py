from collections import defaultdict
from ..registry import extractor


@extractor
def extract_type(ext: dict, organized: "defaultdict[str, list]") -> None:
    t = ext.get("type")
    st = ext.get("subtype")
    if t or st:
        obj = {"type": t, "subtype": st}
        if obj not in organized["type"]:
            organized["type"].append(obj)
