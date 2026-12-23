"""
check_legend_maps.py
====================
Compare legend_mapper output with synthetic_legend/expected_legend_maps.json.
Works for the mock LLM (tests) and for a REAL LLM run on the synthetic papers:

    python legend_mapper.py --blocks synthetic_legend/blocks --images synthetic_legend/image_results.json \
        --llm openai --model gpt-5.2 -o synthetic_legend/out --dump-prompts synthetic_legend/prompts
    python check_legend_maps.py synthetic_legend/out synthetic_legend/expected_legend_maps.json

Checked per figure: figure number, how it was found, reference control, LLM called or not;
per label: sample_code, is_control, co_treatment, route, dose values+units
(dose molecule names and schedule are reported but only as 'soft' checks: an LLM may
write 'GEM' or 'gemcitabine').
"""

import json
import re
import sys
from pathlib import Path


def nk(s):
    return re.sub(r"[^a-z0-9@+/]", "", str(s or "").lower())


def _doses(ds):
    return sorted((round(float(d["value"]), 3), nk(d.get("unit")).replace("mgkg1", "mg/kg"))
                  for d in ds or [] if d.get("value") is not None)


def check_figure(got: dict, exp: dict, regex_only=False):
    """Returns (hard_errors, soft_notes)."""
    errs, soft = [], []
    if not regex_only:
        if got.get("figure_number") != exp["figure_number"]:
            errs.append(f"figure_number {got.get('figure_number')} != {exp['figure_number']}")
        if sorted(got.get("figure_number_how", [])) != sorted(exp["how"]):
            errs.append(f"how {got.get('figure_number_how')} != {exp['how']}")
        if bool(got.get("llm_called")) != exp["llm_called"]:
            errs.append(f"llm_called {got.get('llm_called')} != {exp['llm_called']}")
    if got.get("reference_control_label") != exp["reference_control_label"]:
        errs.append(f"reference control {got.get('reference_control_label')!r} != {exp['reference_control_label']!r}")
    legend = got.get("legend", {})
    for label, e in exp["series"].items():
        if e is None:
            continue
        g = legend.get(label)
        if g is None:
            errs.append(f"label {label!r} missing")
            continue
        if nk(g["sample_code"]) != nk(e["sample_code"]):
            errs.append(f"{label}: sample_code {g['sample_code']!r} != {e['sample_code']!r}")
        if bool(g["is_control"]) != bool(e["is_control"]):
            errs.append(f"{label}: is_control {g['is_control']} != {e['is_control']}")
        if sorted(nk(c) for c in g["co_treatment"]) != sorted(nk(c) for c in e["co_treatment"]):
            errs.append(f"{label}: co_treatment {g['co_treatment']} != {e['co_treatment']}")
        if (g.get("route") or None) != (e.get("route") or None):
            (soft if regex_only is False and e.get("route") is None else errs).append(
                f"{label}: route {g.get('route')!r} != {e.get('route')!r}")
        if _doses(g["doses"]) != _doses(e["doses"]):
            errs.append(f"{label}: doses {_doses(g['doses'])} != {_doses(e['doses'])}")
        gm = sorted(nk(d.get("molecule")) for d in g["doses"])
        em = sorted(nk(d.get("molecule")) for d in e["doses"])
        if gm != em and not regex_only:
            soft.append(f"{label}: dose molecules {gm} vs {em}")
        if not regex_only and nk(g.get("schedule")) != nk(e.get("schedule")):
            soft.append(f"{label}: schedule {g.get('schedule')!r} vs {e.get('schedule')!r}")
    return errs, soft


def load_maps(path: Path) -> dict:
    if path.is_dir():
        return {json.loads(f.read_text())["paper"]: json.loads(f.read_text()) for f in path.glob("*_legend.json")}
    d = json.loads(path.read_text())
    return {d["paper"]: d}


def run(maps: dict, expected: dict, regex_only=False, verbose=True) -> int:
    n_err = 0
    for paper, figs in expected.items():
        exp_figs = figs.get("_regex_only") if regex_only else {k: v for k, v in figs.items() if not k.startswith("_")}
        if not exp_figs:
            continue
        pm = maps.get(paper)
        for key, exp in exp_figs.items():
            got = (pm or {}).get("figures", {}).get(key)
            if got is None:
                print(f"FAIL {paper} Fig {key}: not produced")
                n_err += 1
                continue
            if regex_only:
                exp = {**exp, "figure_number": None, "how": [], "llm_called": False}
            errs, soft = check_figure(got, exp, regex_only)
            n_err += len(errs)
            print(f"{'PASS' if not errs else 'FAIL'} {paper} Fig {key}"
                  f"{'' if not soft else f'  ({len(soft)} soft differences)'}")
            for e in errs:
                print(f"     x {e}")
            if verbose:
                for s in soft:
                    print(f"     ~ {s}")
            for w in got.get("warnings", []):
                print(f"     ! {w}")
    return n_err


if __name__ == "__main__":
    if len(sys.argv) < 3:
        raise SystemExit("usage: python check_legend_maps.py <maps file or folder> <expected.json> [--regex-only]")
    n = run(load_maps(Path(sys.argv[1])), json.loads(Path(sys.argv[2]).read_text()), "--regex-only" in sys.argv)
    print(f"\n{n} hard errors")
    sys.exit(1 if n else 0)
