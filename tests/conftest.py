"""Make the SI source importable without the rest of the pipeline.

si_sources imports `merge_sources` lazily. The real one needs numpy, pydantic and the
reorganize_pipeline package; the tests only need its fill logic, so a stand-in carrying the
REAL fill_field / coverage_key / name helpers (copied verbatim) is registered under that name.
"""
import importlib.util
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parent

spec = importlib.util.spec_from_file_location("merge_sources", HERE / "fake_merge_sources.py")
_fake = importlib.util.module_from_spec(spec)
sys.modules["merge_sources"] = _fake            # before exec: @dataclass looks itself up here
spec.loader.exec_module(_fake)

sys.path.insert(0, str(REPO / "src" / "merge"))
sys.path.insert(0, str(REPO / "src" / "supplementary"))
