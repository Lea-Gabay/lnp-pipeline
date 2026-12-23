"""
Importing this package registers every extractor with `registry.EXTRACTORS`.

To add a new field with custom parsing logic:
  1. Create a new file here, e.g. `my_field.py`.
  2. Write a function decorated with `@extractor` (see any existing file
     for the pattern).
  3. Add an `import` line for it below.
  4. Add its raw key(s) to HANDLED_KEYS in `config.py` so the catch-all
     `extract_everything_else` doesn't also grab it.
"""

from . import type_subtype
from . import cargo
from . import lipid_composition
from . import size_nm
from . import imaging
from . import therapy
from . import unique_fields
from . import everything_else  # must stay last: it's the catch-all
