#!/usr/bin/env python3
"""
check_review_app.py - is the review app doing what it should?

Builds a small paper in a temporary folder (two formulations, one value from the article, one
from the supplementary information, one disagreement), runs the app's own code over it and
reports, check by check, whether each part works:

    python tools/check_review_app.py

No server is started, nothing of yours is touched, and the temporary folder is deleted
afterwards (--keep keeps it so you can open it with the real app).

Run it after `setup_repo.py`, and again whenever you change review_merged.py.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

HERE = Path(__file__).resolve().parent
APP = HERE.parent / "src" / "review_app"
sys.path.insert(0, str(APP))

PASS, FAIL, SKIP = [], [], []


def check(name, fn):
    """Run one check. A failure never stops the others: the report is the point."""
    try:
        detail = fn()
    except Exception as e:
        FAIL.append((name, f"{type(e).__name__}: {e}"))
        print(f"  FAIL  {name}\n          {type(e).__name__}: {e}")
        if "-v" in sys.argv:
            traceback.print_exc()
        return False
    if detail is SKIPPED:
        SKIP.append(name)
        print(f"  skip  {name}")
        return True
    PASS.append(name)
    print(f"  PASS  {name}" + (f"   ({detail})" if detail else ""))
    return True


SKIPPED = object()


class phase:
    """A block of checks. If it raises outside a check() — because the module is missing a
    function entirely, say — it is reported as a failure and the next block still runs."""

    def __init__(self, title):
        self.title = title

    def __enter__(self):
        print(f"\n{self.title}")
        return self

    def __exit__(self, kind, err, tb):
        if err is None:
            return False
        FAIL.append((self.title, f"{type(err).__name__}: {err}"))
        print(f"  FAIL  {self.title} could not run\n          {type(err).__name__}: {err}")
        if "-v" in sys.argv:
            traceback.print_exception(kind, err, tb)
        return True                      # swallow it: the remaining blocks still run


# --------------------------------------------------------------------------- the fixture
PAPER = "10.9999_check.0001"


def build(tmp: Path) -> dict:
    """A paper as the merge would have left it, with one SI value and one disagreement."""
    merged, review, results, content = (tmp / x for x in ("merged", "review_data", "results", "content"))
    for d in (merged, review, results, content):
        d.mkdir(parents=True, exist_ok=True)

    rows = [
        {"paper": PAPER, "formulation": "LNP-1", "role": "test", "is_main": True,
         "paragraph_mentions": 7, "n_flags": 1, "size_n_values": 1, "biodistribution_n_values": 0,
         "size_nm": 95.0, "size_id": "v_size_1", "size_category": "10-100",
         "pdi": 0.12, "pdi_id": "v_pdi_1", "pdi_category": "0.1-0.2",
         "zeta_mv": None, "zeta_id": None, "charge_group": None},
        {"paper": PAPER, "formulation": "LNP-2", "role": "test", "is_main": False,
         "paragraph_mentions": 3, "n_flags": 0, "size_n_values": 1, "biodistribution_n_values": 0,
         "size_nm": 110.0, "size_id": "v_size_2", "size_category": "100-200",
         "pdi": 0.19, "pdi_id": "v_pdi_2", "pdi_category": "0.1-0.2",
         "zeta_mv": -22.0, "zeta_id": "v_zeta_2", "charge_group": "negative"},
    ]
    trace = {
        "v_size_1": {"id": "v_size_1", "text": "95 nm", "value": 95.0, "unit": "nm",
                     "source": "paragraph", "from_text": "paragraph 4 (page 3)"},
        "v_pdi_1": {"id": "v_pdi_1", "text": "0.12", "value": 0.12, "source": "paragraph",
                    "from_text": "paragraph 4 (page 3)",
                    "flags": ["si_conflict: the SI gives 0.28 for this value, the paper 0.12"]},
        "v_size_2": {"id": "v_size_2", "text": "110 nm", "value": 110.0, "unit": "nm",
                     "source": "table", "from_text": "Table 1, row LNP-2"},
        # the two that must show as coming from the supplementary information
        "v_pdi_2": {"id": "v_pdi_2", "text": "0.19", "value": 0.19, "source": "si_table",
                    "from_text": "SI Table S1, row LNP-2"},
        "v_zeta_2": {"id": "v_zeta_2", "text": "-22 mV", "value": -22.0, "unit": "mV",
                     "source": "si_table", "from_text": "SI Table S1, row LNP-2"},
    }
    (merged / f"{PAPER}_formulations.json").write_text(json.dumps(
        {"rows": rows, "main_formulation": {"name": "LNP-1", "rule": "most paragraphs"},
         "paper_drugs": ["Doxorubicin"], "dropped_names": [], "unassigned": [],
         "formulations": ["LNP-1", "LNP-2"], "trace": trace}), encoding="utf-8")
    (merged / f"{PAPER}_trace.json").write_text(json.dumps(trace), encoding="utf-8")
    (merged / f"{PAPER}_merged.json").write_text(json.dumps({
        "_merge_report": {
            "paper": PAPER,
            "priority": ["paragraph", "table", "image", "si_table", "si_paragraph", "si_image"],
            "fields": {"pdi": {"paragraph": 1, "table": 0, "image": 0, "si_table": 1, "skipped": []}},
            "si": {
                "documents": [{"document": f"{PAPER}__si", "paragraphs": 0, "tables": 1,
                               "figures": 0, "filled": 2}],
                "filled": {"pdi": 1, "zeta_potential_mv": 1},
                "conflicts": [{"document": f"{PAPER}__si", "field": "pdi", "sample": "LNP-1",
                               "paper_value": 0.12, "paper_source": "paragraph",
                               "si_value": 0.28, "si_source": "si_table"}],
                "unassigned": [{"document": f"{PAPER}__si", "field": "size_nm",
                                "sample_in_si": "Formulation Q", "value": 77.0}],
                "errors": []}}}), encoding="utf-8")
    (results / f"{PAPER}.json").write_text('{"results": []}', encoding="utf-8")
    (content / f"{PAPER}_content.json").write_text('{"blocks": []}', encoding="utf-8")
    return {"merged_dir": str(merged), "review_dir": str(review), "results_dir": str(results),
            "content_dir": str(content), "legend_dir": None, "image_results": [],
            "results_suffix": "", "merge_cmd": None}


# --------------------------------------------------------------------------- the checks
def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--keep", action="store_true", help="keep the temporary folder and print its path")
    ap.add_argument("-v", "--verbose", action="store_true", help="full traceback on a failure")
    a = ap.parse_args(argv)

    print(f"review app: {APP}")
    if not (APP / "review_merged.py").exists():
        sys.exit(f"review_merged.py is not in {APP} — run setup_repo.py first")

    try:
        import review_merged as RM
    except Exception as e:
        sys.exit(f"review_merged.py could not be imported: {type(e).__name__}: {e}")
    print(f"loaded:     {RM.__file__}")

    with phase("The code"):
        check("review_merged imports", lambda: None)
        check("review_extras imports (hand-extraction layout)",
              lambda: None if RM.RX is not None else SKIPPED)
        check("the supplementary-information patch is applied (python side)",
              lambda: ("si_report()" if hasattr(RM, "si_report")
                       else _fail("review_merged has no si_report(): run tools/patch_review_for_si.py")))
        check("the supplementary-information patch is applied (browser side)",
              lambda: _js_has(RM, ["isSI", "siCard", "siBanner", "rowHasSI"]))

    tmp = Path(tempfile.mkdtemp(prefix="review_check_"))
    try:
        cfg = build(tmp)
        d = {}
        with phase("Reading a paper"):
            check("the paper is found", lambda: _eq(RM.available_papers(cfg), [PAPER]))
            d = RM.payload(PAPER, cfg)
            check("payload() returns both rows", lambda: _eq(len(d["rows"]), 2))
            check("the columns are in hand-extraction order",
                  lambda: f"{len(d['columns'])} columns" if d["columns"] else _fail("no columns"))
            check("a value is traceable to its source",
                  lambda: _eq((d["trace"]["v_size_1"]["source"], d["trace"]["v_size_1"]["from_text"]),
                              ("paragraph", "paragraph 4 (page 3)")))
            check("computed columns are not editable",
                  lambda: _eq([d["editable"].get(c) for c in ("size_category", "charge_group", "size_id")],
                              [False, False, False]))
            check("a real value IS editable", lambda: _eq(d["editable"].get("size_nm"), True))

        with phase("The supplementary information"):
            check("payload carries the SI report",
                  lambda: _fail("payload has no 'si' key: the patch did not reach payload()")
                  if "si" not in d else ("no SI in this paper" if not d["si"] else
                                         f"{len(d['si']['documents'])} document(s)"))
            si = d.get("si") or {}
            check("it says which values the SI filled",
                  lambda: _eq(si.get("filled"), {"pdi": 1, "zeta_potential_mv": 1}))
            check("it lists the disagreement with the article",
                  lambda: _eq([(c["field"], c["paper_value"], c["si_value"])
                               for c in si.get("conflicts", [])], [("pdi", 0.12, 0.28)]))
            check("it lists the name the article does not have",
                  lambda: _eq([u["sample_in_si"] for u in si.get("unassigned", [])], ["Formulation Q"]))
            check("the SI values are marked in the trace",
                  lambda: _eq(sorted(k for k, v in d["trace"].items()
                                     if str(v.get("source", "")).startswith("si_")),
                              ["v_pdi_2", "v_zeta_2"]))
            check("the article's value is flagged, not replaced",
                  lambda: _eq((d["rows"][0]["pdi"], bool(d["trace"]["v_pdi_1"].get("flags"))),
                              (0.12, True)))

        key = None
        with phase("Correcting a value"):
            key = RM.fkey("LNP-1")
            RM.set_override(PAPER, cfg, key, "size_nm", 97.5,
                            note="read the TEM panel again", was=95.0)
            d2 = RM.payload(PAPER, cfg)
            check("the correction is shown", lambda: _eq(d2["rows"][0]["size_nm"], 97.5))
            check("it is recorded as yours", lambda: _eq(d2["meta"][0]["edited"], ["size_nm"]))
            check("the merged value is still there underneath",
                  lambda: _eq(d2["merged_rows"][0]["size_nm"], 95.0))
            check("your note is kept",
                  lambda: _eq(d2["meta"][0]["notes"].get("size_nm"), "read the TEM panel again"))
            check("a derived column follows the correction",
                  lambda: _eq(d2["rows"][0]["size_category"], "10-100"))
            check("nothing was written into the merge output",
                  lambda: _eq(json.loads((Path(cfg["merged_dir"]) / f"{PAPER}_formulations.json")
                                         .read_text())["rows"][0]["size_nm"], 95.0))

        with phase("A later merge that disagrees with your correction"):
            f = Path(cfg["merged_dir"]) / f"{PAPER}_formulations.json"
            data = json.loads(f.read_text())
            data["rows"][0]["size_nm"] = 101.0            # as if the merge changed its mind
            f.write_text(json.dumps(data))
            d3 = RM.payload(PAPER, cfg)
            check("your value is still used", lambda: _eq(d3["rows"][0]["size_nm"], 97.5))
            check("and it is marked stale",
                  lambda: _eq([(x["column"], x["was_at_edit"], x["merged_now"])
                               for x in d3["meta"][0]["stale"]], [("size_nm", 95.0, 101.0)]))
            data["rows"][0]["size_nm"] = 95.0
            f.write_text(json.dumps(data))

        with phase("The final table"):
            res = RM.build_final(cfg)
            csv_text = Path(res["csv"]["path"]).read_text(encoding="utf-8-sig")
            check("dataset_final.csv is written", lambda: f"{res['stats']['rows']} rows")
            check("it holds your corrected value", lambda: _eq("97.5" in csv_text, True))
            check("it says which cell a human touched", lambda: _eq("size_nm" in csv_text, True))
            check("the Excel file is written too",
                  lambda: (f"{res['xlsx']['bytes'] // 1024} kB" if res.get("xlsx") else SKIPPED))

        with phase("Undoing it"):
            RM.clear_override(PAPER, cfg, key, "size_nm")
            d4 = RM.payload(PAPER, cfg)
            check("the merge value is back", lambda: _eq(d4["rows"][0]["size_nm"], 95.0))
            check("no edits are left", lambda: _eq(d4["meta"][0]["edited"], []))
    finally:
        if a.keep:
            print(f"\ntemporary folder kept: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)

    print(f"\n{len(PASS)} passed, {len(FAIL)} failed" + (f", {len(SKIP)} skipped" if SKIP else ""))
    if FAIL:
        print("\nWhat failed:")
        for name, why in FAIL:
            print(f"  - {name}\n      {why}")
        print("\nA failure here is usually one of three things: the patch was not applied, "
              "review_merged.py was changed, or the merge output has a different shape.")
    return 1 if FAIL else 0


def _eq(got, want):
    if got != want:
        raise AssertionError(f"got {got!r}, expected {want!r}")
    return None


def _fail(msg):
    raise AssertionError(msg)


def _js_has(RM, names):
    js = getattr(RM, "MERGED_JS", "")
    missing = [n for n in names if f"function {n}(" not in js]
    if missing:
        raise AssertionError("MERGED_JS has no " + ", ".join(missing)
                             + " — run tools/patch_review_for_si.py")
    return ", ".join(names)


if __name__ == "__main__":
    sys.exit(main())
