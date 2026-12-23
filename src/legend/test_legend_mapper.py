"""
test_legend_mapper.py
=====================
Runs legend_mapper on the synthetic papers with a MOCK LLM (no API key needed).
The mock answers like a good LLM would (the expected answers), sometimes in a
sloppy format, so the test checks the plumbing around the LLM:
  - image -> figure number (caption / duplicate / gap / lost caption)
  - the right text reaches the prompt (caption, Methods doses, "Fig. 11A" paragraph)
  - JSON parsing of messy answers, validation (2 reference controls, label spelled
    differently, label missing), regex fallback, display names, renaming of the
    image JSON, and that plain legends do NOT call the LLM.

    python make_legend_synthetic.py && python test_legend_mapper.py
"""

import copy
import json
import re
import sys
from pathlib import Path

import legend_mapper as LM
from check_legend_maps import run

SYN = Path("synthetic_legend")
EXPECTED = json.loads((SYN / "expected_legend_maps.json").read_text())
IMAGES = json.loads((SYN / "image_results.json").read_text())


class MockLLM:
    """Answers from expected_legend_maps.json; finds the figure by its labels."""

    def __init__(self, sloppy=False):
        self.calls, self.prompts, self.sloppy = 0, [], sloppy

    def run_single_prompt(self, prompt):
        self.calls += 1
        self.prompts.append(prompt)
        labels = json.loads(re.search(r"LEGEND LABELS: (\[.*\])", prompt).group(1))
        fig = re.search(r"FIGURE: Fig\. (\w+)", prompt).group(1)
        for paper, figs in EXPECTED.items():
            for key, exp in figs.items():
                if key.startswith("_") or key != fig:
                    continue
                exp_labels = [l for l, v in exp["series"].items() if v is not None]
                if sorted(exp_labels) == sorted(labels):
                    return self.answer(paper, key, exp)
        return "Sorry, I cannot tell."                              # -> regex fallback

    def answer(self, paper, key, exp):
        series = {}
        for label, v in exp["series"].items():
            if v is None:
                continue
            series[label] = {**v, "evidence": "mock", "confidence": "high"}
        if self.sloppy and paper == "SYN_G":
            series["4"]["is_reference_control"] = True               # 2 reference controls
            series["Group two"] = series.pop("2")                    # spelled differently -> not matched
            series["3 "] = series.pop("3")                           # whitespace -> norm match
            txt = json.dumps({"figure_number": int(key), "series": series, "notes": None}, indent=1)
            return "Here you go:\n```json\n" + txt.replace("\n}", ",\n}", 1) + "\n```"   # fences + trailing comma
        return json.dumps({"figure_number": int(key), "series": series, "notes": None})


def map_all(llm, always=False):
    maps = {}
    for f in sorted((SYN / "blocks").glob("*_content.json")):
        pid = f.name.replace("_content.json", "")
        maps[pid] = LM.map_paper(f, IMAGES, llm, pid, always_llm=always)
    return maps


def main():
    fails = 0

    print("== 1. mock LLM, clean answers ==")
    llm = MockLLM()
    maps = map_all(llm)
    fails += run(maps, EXPECTED, verbose=False)

    print("\n== 2. the right text is in the prompt ==")
    for paper, figs in EXPECTED.items():
        for key, exp in figs.items():
            if key.startswith("_"):
                continue
            prompt = next((p for p in llm.prompts if f"FIGURE: Fig. {key}" in p and
                           all(l in p for l, v in exp["series"].items() if v is not None)), "")
            missing = [s for s in exp["must_be_in_prompt"] if s not in prompt]
            ok = not missing and (bool(prompt) == exp["llm_called"])
            fails += 0 if ok else 1
            print(f"{'PASS' if ok else 'FAIL'} {paper} Fig {key} prompt"
                  + (f"  missing: {missing}" if missing else "")
                  + ("" if bool(prompt) == exp["llm_called"] else f"  (prompt sent: {bool(prompt)})"))

    print("\n== 3. regex only (--llm none) on the label-carrying legend ==")
    rmaps = map_all(None)
    fails += run(rmaps, EXPECTED, regex_only=True)

    print("\n== 4. sloppy LLM answer (fences, trailing comma, 2 reference controls, label spelled 'Group two') ==")
    smaps = map_all(MockLLM(sloppy=True))
    fig = smaps["SYN_G"]["figures"]["6"]
    checks = {
        "JSON parsed despite fences / trailing comma": fig["legend"]["1"]["source"] == "llm",
        "one reference control kept ('1', not '4' with ultrasound)": fig["reference_control_label"] == "1",
        "'3 ' matched to '3'": fig["legend"]["3"]["source"] == "llm",
        "'Group two' not matched -> regex fallback + warning": fig["legend"]["2"]["source"] == "regex"
        and any("'2'" in w for w in fig["warnings"]),
        "display names unique (PTX-Lip / PTX-Lip + ultrasound)":
            {fig["legend"]["3"]["display_name"], fig["legend"]["4"]["display_name"]}
            == {"PTX-Lip", "PTX-Lip + ultrasound"},
    }
    for name, ok in checks.items():
        fails += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'} {name}")

    print("\n== 5. apply_legend_maps renames the image JSON ==")
    ren = LM.apply_legend_maps(IMAGES, maps.values())
    b1 = ren["SYN_B_Figure_21.png"]["SYN_B_Figure_21.png"]
    b2 = ren["SYN_B_Figure_22.png"]["SYN_B_Figure_22.png"]
    c = ren["SYN_C_Figure_32.png"]["SYN_C_Figure_32.png"]
    checks = {
        "G1..G6 series renamed": {k for k in b1 if not k.startswith("_") and k not in ("x_axis", "y_axis")}
        == {"PBS", "RSL3", "Blank@RSL3 NPs", "PD-1 NVs", "aPD-L1 + RSL3 NPs", "PD-1@RSL3 NPs"},
        "bar x labels renamed, measure series kept": [p[0] for p in b2["Tumor weight"]][:2] == ["PBS", "RSL3"],
        "reference control stored": b1["_reference_control"] == "PBS",
        "roman labels -> unique names incl. co-treatment":
            {"R/I@PSANs", "R/I@PSANs + laser", "R/I@PSANs + laser + clodronate liposomes"} <= set(c),
        "legend details kept": c["_legend"]["R/I@PSANs + laser"]["co_treatment"] == ["laser"],
        "plain biodistribution names kept": ren["SYN_F_Figure_7.png"]["SYN_F_Figure_7.png"]["free DiR"]
        == IMAGES["SYN_F_Figure_7.png"]["SYN_F_Figure_7.png"]["free DiR"],
    }
    for name, ok in checks.items():
        fails += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'} {name}")

    print("\n== 6. merge_sources control rule picks the reference control after renaming ==")
    CONTROL_RX = re.compile(r"\b(pbs|control|saline|vehicle|sham|untreated|nacl)\b", re.I)

    def find_control(names):                          # same rule as calculate_tumour_reduction.py
        return next((n for n in names if CONTROL_RX.search(n)), None)

    trick = copy.deepcopy(IMAGES)
    inner = trick["SYN_D_Figure_12.png"]["SYN_D_Figure_12.png"]
    inner["PBS + laser"] = inner["PBS"]                # control-looking series BEFORE PBS
    trick["SYN_D_Figure_12.png"]["SYN_D_Figure_12.png"] = {"x_axis": inner["x_axis"], "y_axis": inner["y_axis"],
        "PBS + laser": inner["PBS"], **{k: v for k, v in inner.items() if k not in ("x_axis", "y_axis", "PBS + laser")}}
    pmD = LM.map_paper(SYN / "blocks" / "SYN_D_content.json", trick, None, "SYN_D")
    before = [k for k in trick["SYN_D_Figure_12.png"]["SYN_D_Figure_12.png"] if k not in ("x_axis", "y_axis")]
    after_fig = LM.apply_legend_maps(trick, [pmD])["SYN_D_Figure_12.png"]["SYN_D_Figure_12.png"]
    after = [k for k, v in after_fig.items() if isinstance(v, list)]
    bar = ren["SYN_G_Figure_15.png"]["SYN_G_Figure_15.png"]["Day 21"]
    checks = {
        f"before: find_control picks {find_control(before)!r} (wrong)": find_control(before) == "PBS + laser",
        f"after:  find_control picks {find_control(after)!r}": find_control(after) == "PBS",
        "bar chart: control bar first": bar[0][0] == "PBS",
    }
    for name, ok in checks.items():
        fails += 0 if ok else 1
        print(f"{'PASS' if ok else 'FAIL'} {name}")

    print(f"\nLLM calls: {llm.calls} (7 figures; SYN_F plain biodistribution legend must not call it)")
    out = SYN / "test_output"
    out.mkdir(exist_ok=True)
    for pid, pm in maps.items():
        (out / f"{pid}_legend.json").write_text(json.dumps(pm, indent=2, ensure_ascii=False))
    (out / "image_results_renamed.json").write_text(json.dumps(ren, indent=2, ensure_ascii=False))
    print(f"\n{'ALL PASSED' if not fails else f'{fails} FAILURES'}  (outputs in {out})")
    return fails


if __name__ == "__main__":
    sys.exit(1 if main() else 0)
