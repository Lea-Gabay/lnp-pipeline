"""
Registries used to wire up extractors and post-processors without a
central file having to know about every one of them individually.

- Extractor files call `@extractor` on their function.
- Post-processor files call `@post_processor` on their function.
- `pipeline.py` just imports the packages (which triggers registration)
  and then runs whatever ended up in these lists/dicts.
"""

from typing import Callable, Dict, List, DefaultDict

Extractor = Callable[[dict, "DefaultDict[str, list]"], None]
PostProcessor = Callable[["DefaultDict[str, list]"], None]

EXTRACTORS: List[Extractor] = []
POST_PROCESSORS: Dict[str, PostProcessor] = {}


def extractor(func: Extractor) -> Extractor:
    """Register a function to run once per paragraph item."""
    EXTRACTORS.append(func)
    return func


def post_processor(func: PostProcessor) -> PostProcessor:
    """Register a function to run once, after all paragraphs are processed."""
    POST_PROCESSORS[func.__name__] = func
    return func
