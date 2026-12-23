"""
Importing this package registers every post-processor with
`registry.POST_PROCESSORS`.

To add a new cleanup step that should run once at the end (not per
paragraph):
  1. Create a new file here, e.g. `my_cleanup.py`.
  2. Write a function decorated with `@post_processor`.
  3. Add an `import` line for it below.
  4. Add its function name to PIPELINE_POST_ORDER in `pipeline.py`, in
     the position where you want it to run (order matters!).
"""

from . import cargo_llm
from . import formulations
from . import normalize_numeric
from . import size
from . import charge_group
from . import pdi
from . import dose_group
from . import lipid_composition
from . import ic50
from . import tumor_model
from . import study