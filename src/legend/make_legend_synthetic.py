"""
make_legend_synthetic.py
========================
Synthetic papers for testing legend_mapper.py. Each one copies a legend style
seen in real papers:

  SYN_A  actbio-2017 style: caption of the tumour figure LOST (images only have
         "A", "B", "D"), groups + doses only in Methods, text says "Fig. 11A".
  SYN_B  G1..G6 legend, mapping + doses in the caption, caption on the LAST of
         three images; tumour curve + categorical tumour-weight bars.
  SYN_C  I..VI legend, "(-)NIR", laser and clodronate co-treatments; the caption
         of Fig. 8 failed (caption gap 7 -> 9); mapping only in a Results paragraph.
  SYN_D  Wiley "Figure 3." captions, two controls (PBS and TCPP-MCLs without laser),
         + the same caption copied onto the next image (really Figure 4).
  SYN_E  dose / route / magnet / MSC written inside the legend labels.
  SYN_F  plain legend (PBS, Free DOX, LNP-DOX): no LLM call needed.
  SYN_G  numbers 1..4 in the legend, "+ US" (ultrasound), bar chart with x labels.

Writes into synthetic_legend/:
  blocks/<paper>_content.json    parsed-PDF style blocks
  image_results.json             image2datanano style output (all papers)
  expected_legend_maps.json      what legend_mapper should produce (also the
                                 answers the mock LLM gives in the tests)
Run:  python make_legend_synthetic.py [out_dir]
"""

import json
import sys
from pathlib import Path

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "synthetic_legend")


class Paper:
    def __init__(self, pid):
        self.pid, self.blocks, self.page = pid, [], 1

    def para(self, text, page=None):
        self.blocks.append({"type": "paragraph", "content": text, "page": page or self.page})

    def header(self, text, page=None):
        self.blocks.append({"type": "section_header", "content": text, "page": page or self.page})

    def fig(self, number, caption="", page=None):
        self.blocks.append({"type": "Figure", "number": number, "caption": caption, "footnotes": None,
                            "page": page or self.page,
                            "filepath": f"{self.pid}_images/{self.pid}_Figure_{number}.png"})
        return f"{self.pid}_Figure_{number}.png"


def curve(names, days, start=100.0, growth=None):
    growth = growth or {n: 1.0 for n in names}
    return {n: [[d, round(start * (1 + growth[n] * 0.08) ** d, 1)] for d in days] for n in names}


images, expected = {}, {}


def add_image(file, x_axis, y_axis, series):
    images[file] = {file: {"x_axis": x_axis, "y_axis": y_axis, **series}}


def S(sample_code, is_control=False, ref=False, doses=(), route=None, schedule=None,
      co=(), details=None):
    return {"sample_code": sample_code, "is_control": is_control, "is_reference_control": ref,
            "doses": [{"molecule": m, "value": v, "unit": u} for m, v, u in doses],
            "route": route, "schedule": schedule, "co_treatment": list(co),
            "co_treatment_details": details}


# ---------------------------------------------------------------------------
# SYN_A - caption of Fig. 11 lost, doses in Methods
# ---------------------------------------------------------------------------
A = Paper("SYN_A")
A.header("2.7.2. In vivo anti-tumor efficacy", 5)
A.para("After 10 days of inoculation and tumor volume growth to approximately 200 mm^3, MDA-MB-231-bearing "
       "mice were randomly divided into 4 groups (n = 5) and treated with PBS, free GEM, free Combo and "
       "Combo NCs. The mice were treated every 3 days at a dose of 24 mg/kg for GEM and 18 mg/kg GEM + "
       "6 mg/kg DTX for free Combo and Combo NCs via tail vein injection. Every 3 days, the tumor volume "
       "was measured.", 5)
A.para("The fixed organs (heart, lung, liver, spleen and kidney) were embedded in paraffin, sectioned and "
       "stained with hematoxylin and eosin.", 5)
A.page = 13
A.para("As shown in Fig. 10A, a visible DiR signal was detected in the tumor foci at 4 h post-administration "
       "of HA/DiR-CLs NCs and maintained up to 24 h.")
A.fig(40, "")
A.fig(41, "Fig. 10. (A) In vivo fluorescence images of MDA-MB-231 xenograft nude mice after intravenous "
          "injection of free DiR, DiR-CLs and HA/DiR-CLs NCs. (B) Ex vivo distribution.")
A.para("The tumor shrunk in free Combo and dramatically in Combo NCs (Fig. 11A3, A4), and the tumor volume "
       "of mice treated with free Combo increased only 220 mm^3 compared with free GEM (increase of 952 mm^3), "
       "exhibiting extreme significance (Fig. 11A).")
A.para("The body weights of the mice decreased in GEM (5.3%) and in the free Combo (17.3%) groups (Fig. 11B).")
A.page = 14
A.para("In conclusion, Combo NCs had the most advanced in vivo anti-proliferative efficacy against "
       "MDA-MB-231 carcinoma cells.")
fA = A.fig(42, "A")
fA2 = A.fig(43, "B")
A.fig(44, "D")
names = ["PBS", "free GEM", "free Combo", "Combo NCs"]
add_image(fA, "Days after inoculation", "Tumor volume increment (mm³)",
          curve(names, [10, 13, 16, 19, 22, 25], 0.5, {"PBS": 1.3, "free GEM": 1.2, "free Combo": 0.7,
                                                         "Combo NCs": 0.1}))
add_image(fA2, "Days after inoculation", "Body weight (g)",
          {n: [[d, 18 - i * 0.3] for d in [10, 15, 20, 25]] for i, n in enumerate(names)})
sched = "every 3 days, 5 injections"
expected["SYN_A"] = {"11": {
    "figure_number": 11, "how": ["inferred_after_last"], "llm_called": True,
    "images": [fA, fA2], "reference_control_label": "PBS",
    "must_be_in_prompt": ["24 mg/kg for GEM", "Fig. 11A3", "PANEL LABELS"],
    "series": {
        "PBS": S("PBS", True, True, route="intravenous", schedule=sched),
        "free GEM": S("free GEM", doses=[("gemcitabine", 24, "mg/kg")], route="intravenous", schedule=sched),
        "free Combo": S("free Combo", doses=[("gemcitabine", 18, "mg/kg"), ("docetaxel", 6, "mg/kg")],
                        route="intravenous", schedule=sched),
        "Combo NCs": S("Combo NCs", doses=[("gemcitabine", 18, "mg/kg"), ("docetaxel", 6, "mg/kg")],
                       route="intravenous", schedule=sched)}}}

# ---------------------------------------------------------------------------
# SYN_B - G1..G6, mapping in caption, caption on last image
# ---------------------------------------------------------------------------
B = Paper("SYN_B")
B.page = 10
B.para("The mice were randomly divided into six groups on the seventh day after tumor inoculation and "
       "received five doses of i.v. injection every 3 days. The tumor volume and body weight were monitored.")
B.para("PD-1@RSL3 NPs and Blank@RSL3 NPs slightly delayed tumor growth after five treatments, while the two "
       "combined treatment groups demonstrated remarkable tumor growth suppression (Fig. 5b, d).")
B.fig(20, "a")
fB1 = B.fig(21, "")
fB2 = B.fig(22, "")
B.fig(23, "Fig. 5 In vivo antitumor analysis of PD-1@RSL3 NPs. a Schedule of treatment in 4T1 tumor-bearing "
          "mice. PBS, RSL3 (5 mg/kg), Blank@RSL3 NPs (NVs: 25 mg/kg, protein mass; RSL3: 5 mg/kg), PD-1 NVs "
          "(NVs: 25 mg/kg, protein mass), aPD-L1 + RSL3 NPs (aPD-L1: 2.0 mg/kg; RSL3: 5 mg/kg), or PD-1@RSL3 "
          "NPs (NVs: 25 mg/kg, protein mass; RSL3: 5 mg/kg). b Tumor growth curves (n >= 5). d Excised tumor "
          "weight in different groups. G1, PBS; G2, RSL3; G3, Blank@RSL3; G4, PD-1 NVs; G5, aPD-L1 + RSL3 "
          "NPs; G6, PD-1@RSL3. Data were shown as mean ± SD.")
B.para("Tumor tissue staining showed that PD-1@RSL3 NPs inhibited tumor growth (Fig. 6).")
g = ["G1", "G2", "G3", "G4", "G5", "G6"]
add_image(fB1, "Time (days)", "Tumor volume (mm3)",
          curve(g, [0, 3, 6, 9, 12, 15], 50, dict(zip(g, [1.4, 1.2, 1.1, 1.0, 0.5, 0.4]))))
add_image(fB2, "Group", "Tumor weight (g)", {"Tumor weight": [[x, w] for x, w in zip(g, [1.2, 1.0, 0.9, 0.8, 0.4, 0.3])]})
sB = "every 3 days, 5 doses"
expected["SYN_B"] = {"5": {
    "figure_number": 5, "how": ["caption"], "llm_called": True, "images": [fB1, fB2],
    "reference_control_label": "G1", "must_be_in_prompt": ["G1, PBS; G2, RSL3", "five doses of i.v."],
    "series": {
        "G1": S("PBS", True, True, route="intravenous", schedule=sB),
        "G2": S("RSL3", doses=[("RSL3", 5, "mg/kg")], route="intravenous", schedule=sB),
        "G3": S("Blank@RSL3 NPs", doses=[("NVs", 25, "mg/kg"), ("RSL3", 5, "mg/kg")], route="intravenous", schedule=sB),
        "G4": S("PD-1 NVs", doses=[("NVs", 25, "mg/kg")], route="intravenous", schedule=sB),
        "G5": S("aPD-L1 + RSL3 NPs", doses=[("aPD-L1", 2.0, "mg/kg"), ("RSL3", 5, "mg/kg")],
                route="intravenous", schedule=sB),
        "G6": S("PD-1@RSL3 NPs", doses=[("NVs", 25, "mg/kg"), ("RSL3", 5, "mg/kg")], route="intravenous", schedule=sB),
}}}

# ---------------------------------------------------------------------------
# SYN_C - I..VI, laser / (-)NIR / clodronate, Fig. 8 caption failed
# ---------------------------------------------------------------------------
C = Paper("SYN_C")
C.page = 9
C.fig(30, "Fig. 7. In vivo biodistribution and photothermal imaging of free and PSANs-entrapped IR780.")
C.para("The tumor temperature of mice receiving R/I@PSANs reached 48 °C after 2 min of NIR irradiation (Fig. 7F).")
C.page = 10
C.fig(31, "A")
fC = C.fig(32, "B")
C.fig(33, "C")
C.para("3.7. Evaluation of tumor suppression efficacy. Mice were divided into six groups: (I) control (saline), "
       "(II) R@PSANs + NIR, (III) I@PSANs + NIR, (IV) R/I@PSANs without NIR, (V) R/I@PSANs + NIR and (VI) "
       "LipoClodronate + R/I@PSANs + NIR. Intravenous injections were given every three days (R837: 5 mg/kg; "
       "IR780: 2.5 mg/kg), followed by NIR irradiation (808 nm, 2.0 W/cm², 2 min) 8 h post-injection. The "
       "tumor volume of group V was the smallest (Fig. 8B, C).")
C.para("Clodronate liposomes (50 mg/kg) were given once before treatment to deplete macrophages (Fig. 8B).")
C.page = 11
C.fig(34, "Fig. 9. Histological analysis of major organs after the different treatments.")
r = ["I", "II", "III", "IV", "V", "VI"]
add_image(fC, "Days", "Tumor volume (mm³)",
          curve(r, [0, 2, 4, 6, 8, 10, 12], 180, dict(zip(r, [1.3, 1.0, 1.0, 0.9, 0.2, 0.6]))))
las = "808 nm, 2.0 W/cm², 2 min, 8 h post-injection"
sC = "every three days"
expected["SYN_C"] = {"8": {
    "figure_number": 8, "how": ["caption_gap"], "llm_called": True, "images": [fC],
    "reference_control_label": "I", "must_be_in_prompt": ["(IV) R/I@PSANs without NIR", "Fig. 8"],
    "series": {
        "I": S("control (saline)", True, True, route="intravenous", schedule=sC),
        "II": S("R@PSANs", doses=[("R837", 5, "mg/kg")], route="intravenous", schedule=sC, co=["laser"], details=las),
        "III": S("I@PSANs", doses=[("IR780", 2.5, "mg/kg")], route="intravenous", schedule=sC, co=["laser"], details=las),
        "IV": S("R/I@PSANs", True, doses=[("R837", 5, "mg/kg"), ("IR780", 2.5, "mg/kg")], route="intravenous", schedule=sC),
        "V": S("R/I@PSANs", doses=[("R837", 5, "mg/kg"), ("IR780", 2.5, "mg/kg")], route="intravenous",
               schedule=sC, co=["laser"], details=las),
        "VI": S("R/I@PSANs", doses=[("R837", 5, "mg/kg"), ("IR780", 2.5, "mg/kg")], route="intravenous",
                schedule=sC, co=["laser", "clodronate liposomes"], details=las)}}}

# ---------------------------------------------------------------------------
# SYN_D - two controls + duplicated caption
# ---------------------------------------------------------------------------
D = Paper("SYN_D")
D.page = 5
D.para("To evaluate photodynamic therapy, mice bearing 4T1 tumors were intravenously injected with TCPP-MCLs "
       "(200 µL, 2 mg/mL). At 24 h p.i., the combination group was exposed to a 660 nm laser at 50 mW/cm2 "
       "for 40 min. After 14 d, the combination group showed remarkable tumor inhibition (Figure 3E).")
fD1 = D.fig(12, "Figure 3. Tumor targeting and in vivo antitumor therapy of 89Zr-Df-MCLs. E) Tumor growth "
                "profiles of 4T1 tumors after each treatment. For the combination treatment group, mice injected "
                "with TCPP-MCLs were irradiated with 660 nm laser (50 mW cm−2, 40 min) at 24 h p.i. Two groups of "
                "mice were used as controls: untreated (PBS) (n = 5); and TCPP-MCLs only without laser "
                "treatment (n = 6).")
fD2 = D.fig(13, "Figure 3. Tumor targeting and in vivo antitumor therapy of 89Zr-Df-MCLs. E) Tumor growth "
                "profiles of 4T1 tumors after each treatment. For the combination treatment group, mice injected "
                "with TCPP-MCLs were irradiated with 660 nm laser (50 mW cm−2, 40 min) at 24 h p.i. Two groups of "
                "mice were used as controls: untreated (PBS) (n = 5); and TCPP-MCLs only without laser "
                "treatment (n = 6).")
D.para("No distinct change in body weights was observed for each group (Figure 4A), and H&E staining of the "
       "major organs showed no damage (Figure 4B).")
D.page = 6
D.fig(14, "Figure 5. Long-term toxicity of MCLs.")
dn = ["PBS", "TCPP-MCLs", "TCPP-MCLs + Laser"]
add_image(fD1, "Days", "Relative tumor volume (V/V0)",
          {n: [[d, round(1 + d * k, 2)] for d in [0, 2, 4, 6, 8, 10, 12, 14]] for n, k in zip(dn, [0.5, 0.45, 0.05])})
add_image(fD2, "Days", "Body weight (g)", {n: [[d, 20.0] for d in [0, 7, 14]] for n in dn})
laser_d = "660 nm, 50 mW/cm2, 40 min, 24 h p.i."
dser = {
    "PBS": S("PBS", True, True, route="intravenous"),
    "TCPP-MCLs": S("TCPP-MCLs", True, route="intravenous"),
    "TCPP-MCLs + Laser": S("TCPP-MCLs", route="intravenous", co=["laser"], details=laser_d)}
expected["SYN_D"] = {
    "3": {"figure_number": 3, "how": ["caption"], "llm_called": True, "images": [fD1],
          "reference_control_label": "PBS", "must_be_in_prompt": ["Two groups of mice were used as controls"],
          "series": dser},
    "4": {"figure_number": 4, "how": ["duplicate_caption"], "llm_called": True, "images": [fD2],
          "reference_control_label": "PBS", "must_be_in_prompt": ["Figure 4A"], "series": dser}}

# ---------------------------------------------------------------------------
# SYN_E - dose / route / co-treatment written in the labels
# ---------------------------------------------------------------------------
E = Paper("SYN_E")
E.page = 7
E.para("Tumor-bearing mice received LNP-DOX intravenously or intratumorally; a magnet was placed over the "
       "tumor for 1 h after injection in the magnet group, and MSCs (1 × 10^6 cells) were co-injected in the "
       "MSC group (Fig. 4A).")
fE = E.fig(9, "Fig. 4. (A) Tumor growth curves of mice treated with the different formulations (n = 6).")
en = ["Saline", "LNP-DOX 5 mg/kg i.v.", "LNP-DOX 5 mg/kg + magnet", "LNP-DOX 2 mg/kg_IT", "MSC-LNP", "LNP + MSC_IV"]
add_image(fE, "Day", "Tumor volume (mm3)", curve(en, [0, 4, 8, 12], 100, dict(zip(en, [1.2, 0.8, 0.5, 0.7, 0.9, 0.6]))))
expected["SYN_E"] = {"4": {
    "figure_number": 4, "how": ["caption"], "llm_called": True, "images": [fE],
    "reference_control_label": "Saline", "must_be_in_prompt": ["a magnet was placed over the tumor"],
    "series": {
        "Saline": S("Saline", True, True),
        "LNP-DOX 5 mg/kg i.v.": S("LNP-DOX", doses=[("doxorubicin", 5, "mg/kg")], route="intravenous"),
        "LNP-DOX 5 mg/kg + magnet": S("LNP-DOX", doses=[("doxorubicin", 5, "mg/kg")], route="intravenous",
                                      co=["magnetic field"], details="magnet over the tumor for 1 h"),
        "LNP-DOX 2 mg/kg_IT": S("LNP-DOX", doses=[("doxorubicin", 2, "mg/kg")], route="intratumoral"),
        "MSC-LNP": S("MSC-LNP"),
        "LNP + MSC_IV": S("LNP", route="intravenous", co=["MSC"], details="1 × 10^6 MSCs co-injected")}},
    # what the REGEX ALONE must give (run with --llm none)
    "_regex_only": {"4": {"reference_control_label": "Saline", "series": {
        "Saline": S("Saline", True, True),
        "LNP-DOX 5 mg/kg i.v.": S("LNP-DOX", doses=[(None, 5, "mg/kg")], route="intravenous"),
        "LNP-DOX 5 mg/kg + magnet": S("LNP-DOX", doses=[(None, 5, "mg/kg")], co=["magnetic field"]),
        "LNP-DOX 2 mg/kg_IT": S("LNP-DOX", doses=[(None, 2, "mg/kg")], route="intratumoral"),
        "MSC-LNP": S("MSC-LNP"),
        "LNP + MSC_IV": S("LNP", route="intravenous", co=["MSC"])}}}}

# ---------------------------------------------------------------------------
# SYN_F - plain legend on a NON-tumour figure (biodistribution): no LLM
# ---------------------------------------------------------------------------
F = Paper("SYN_F")
F.page = 6
F.para("HA/DiR-CLs NCs accumulated more in the tumor than free DiR (Fig. 3C).")
fF = F.fig(7, "Fig. 3. (C) Ex vivo fluorescence of organs 24 h after injection of free DiR, DiR-CLs or HA/DiR-CLs NCs.")
fn = ["free DiR", "DiR-CLs", "HA/DiR-CLs NCs"]
add_image(fF, "Organ", "Fluorescence efficiency (%ID/g)",
          {n: [[o, v * k] for o, v in zip(["Heart", "Liver", "Spleen", "Lung", "Kidney", "Tumor"],
                                          [1, 9, 4, 2, 3, 2])] for n, k in zip(fn, [1.0, 0.8, 1.5])})
expected["SYN_F"] = {"3": {
    "figure_number": 3, "how": ["caption"], "llm_called": False, "images": [fF],
    "reference_control_label": None, "must_be_in_prompt": [],
    "series": {"free DiR": S("free DiR"), "DiR-CLs": S("DiR-CLs"), "HA/DiR-CLs NCs": S("HA/DiR-CLs NCs")}}}

# ---------------------------------------------------------------------------
# SYN_G - numbers 1..4, + US, bar chart with x labels (sloppy LLM answer in the test)
# ---------------------------------------------------------------------------
G = Paper("SYN_G")
G.page = 8
fG = G.fig(15, "Fig. 6. Tumor volume on day 21. (1) PBS, (2) free PTX (10 mg/kg), (3) PTX-Lip (10 mg/kg PTX) and "
               "(4) PTX-Lip + US (1 MHz, 2 W/cm², 1 min), all injected i.v. on days 0, 3 and 6.")
G.para("Ultrasound further enhanced the effect of PTX-Lip (Fig. 6).")
add_image(fG, "Group", "Tumor volume (mm3)", {"Day 21": [["1", 900], ["2", 700], ["3", 450], ["4", 200]]})
sG = "days 0, 3 and 6"
expected["SYN_G"] = {"6": {
    "figure_number": 6, "how": ["caption"], "llm_called": True, "images": [fG],
    "reference_control_label": "1", "must_be_in_prompt": ["(4) PTX-Lip + US"],
    "series": {
        "1": S("PBS", True, True, route="intravenous", schedule=sG),
        "2": S("free PTX", doses=[("paclitaxel", 10, "mg/kg")], route="intravenous", schedule=sG),
        "3": S("PTX-Lip", doses=[("paclitaxel", 10, "mg/kg")], route="intravenous", schedule=sG),
        "4": S("PTX-Lip", doses=[("paclitaxel", 10, "mg/kg")], route="intravenous", schedule=sG,
               co=["ultrasound"], details="1 MHz, 2 W/cm², 1 min")}}}


def main():
    (OUT / "blocks").mkdir(parents=True, exist_ok=True)
    for p in (A, B, C, D, E, F, G):
        (OUT / "blocks" / f"{p.pid}_content.json").write_text(
            json.dumps({"blocks": p.blocks}, indent=2, ensure_ascii=False), encoding="utf-8")
    (OUT / "image_results.json").write_text(json.dumps(images, indent=2, ensure_ascii=False), encoding="utf-8")
    (OUT / "expected_legend_maps.json").write_text(json.dumps(expected, indent=2, ensure_ascii=False),
                                                   encoding="utf-8")
    print(f"wrote {OUT}/blocks (7 papers), image_results.json ({len(images)} images), expected_legend_maps.json")


if __name__ == "__main__":
    main()
