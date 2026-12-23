from collections import defaultdict
from ..registry import extractor
from ..config import unique_append


@extractor
def extract_imaging(ext: dict, organized: "defaultdict[str, list]") -> None:
    for key in ["imaging_a", "imaging_b", "imaging_c"]:
        unique_append(organized["imaging"], ext.get(key))
