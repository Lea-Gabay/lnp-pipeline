#!/usr/bin/env python3
"""Pull MERGED_JS out of app/review_merged.py into tests/si_ui.js, so node can check it.

Syntax-checks it, and exports the supplementary-information helpers so test_si_ui.js can
call them. The trace lookup is taken from the file itself, not reimplemented.
"""
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src" / "review_app" / "review_merged.py"
OUT = HERE / "si_ui.js"
EXPORTS = ["isSI", "siKind", "siConflict", "rowHasSI", "siCells", "siCard", "siBanner"]

if not SRC.exists():
    sys.exit(f"{SRC} is not here yet: run setup_repo.py first")
m = re.search(r'MERGED_JS = r"""(.*)"""\s*$', SRC.read_text(encoding="utf-8"), re.S)
if not m:
    sys.exit("MERGED_JS not found in review_merged.py")
js = m.group(1)
if "function isSI(" not in js:
    sys.exit("this review_merged.py has no SI support yet: run tools/patch_review_for_si.py")
js = js.replace("(function () {", "", 1).rsplit("})();", 1)[0]
js += "\nmodule.exports = {" + ", ".join(EXPORTS) + "};\n"
OUT.write_text(js, encoding="utf-8")
print(f"wrote {OUT} ({len(js)} chars)")
if subprocess.run(["node", "--check", str(OUT)]).returncode == 0:
    print("JavaScript syntax OK — now: node tests/test_si_ui.js")
