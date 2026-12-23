from collections import defaultdict
from ..registry import extractor
from ..config import HANDLED_KEYS, is_empty


@extractor
def extract_everything_else(ext: dict, organized: "defaultdict[str, list]") -> None:
    """Catch-all for any field not claimed by a dedicated extractor."""
    for key, value in ext.items():
        if key in HANDLED_KEYS or is_empty(value):
            continue

        if isinstance(value, list):
            for v in value:
                if v not in organized[key]:
                    organized[key].append(v)
        else:
            if value not in organized[key]:
                organized[key].append(value)
