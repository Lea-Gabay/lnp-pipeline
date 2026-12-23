from collections import defaultdict
from ..registry import extractor
from ..config import UNIQUE_FIELDS, unique_append


@extractor
def extract_unique_fields(ext: dict, organized: "defaultdict[str, list]") -> None:
    for field in UNIQUE_FIELDS:
        value = ext.get(field)
        if isinstance(value, list):
            for v in value:
                unique_append(organized[field], v)
        else:
            unique_append(organized[field], value)
