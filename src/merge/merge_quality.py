"""
merge_quality.py
================
Three corrections, each measured on the 654-paper dataset and on the hand extraction of
10.1016_j.ijpharm.2023.122822 / 10.1016_j.ijpharm.2024.125142.

1. drop_invented_rows()      223 rows in 138 papers  - rows the pipeline makes up
2. flag_impossible_lipids()   48 papers              - a composition that cannot be a formulation
3. tumour_model_from_text()   16 papers              - the model contradicting the immune status

(1) and (2) are row post-passes: call them on one paper's rows after _row(). (3) replaces one
line of paper_fields.resolve(), because it needs the paragraph text.
"""

import re
from typing import Any, Dict, List, Optional, Set, Tuple

# ---------------------------------------------------------------------------
# 1. rows the pipeline invents
# ---------------------------------------------------------------------------
# attach_values() meets a dose with no sample name whose drug no formulation carries, and creates
# a formulation to hang it on. Measured across the dataset: 223 such rows in 138 papers, and NOT
# ONE of them carries a size, a zeta, an EE, a tumour reduction, a volume or an IC50 - only the
# dose that created it. 193 survive into the clean sheet today, because a dose counts as evidence.
#
# What they actually are: 'Cck-8 (free)' is an assay kit. 'Peg-fa-lip (free)' and 'Dox-lp (free)'
# are liposomes relabelled as free drug. 'Erastin (free)' is a 10 µM cell-culture concentration.
#
# The dose itself is not lost - it stays in the trace, and the row's own report line records it.
# A created row that DOES carry a measurement is kept: that one earned its place.

CREATED_RX = re.compile(r"created: a dose of the drug", re.I)
MEASUREMENTS = ("size_nm", "size_tem_nm", "pdi", "zeta_mv", "ee_pct", "dl_pct",
                "tumour_reduction_pct", "tumour_reduction_reported_pct",
                "tumour_reduction_calculated_pct", "final_tumour_volume_mm3",
                "tumour_volume_change_text", "ic50", "biodist_tumour_value",
                "biodist_offtarget_1_value", "ligand_density", "bioconjugation")


def _empty(v: Any) -> bool:
    return v in (None, "", [], {}) or (isinstance(v, float) and v != v)


def has_measurement(row: Dict[str, Any]) -> bool:
    return any(not _empty(row.get(c)) for c in MEASUREMENTS)


def drop_invented_rows(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[dict]]:
    """Call with every row of ONE paper.

    A paper whose rows are ALL invented keeps them, flagged. 10.1016_j.ceca.2021.102435 is in that
    state: 'Ad-hgpc (free)' and 'Tranilast (free)', nothing else. Dropping both would delete the
    paper from the dataset without a word, and a paper that failed completely is exactly the one
    worth seeing. Same reasoning as paper_has_no_values.
    """
    invented = [r for r in rows
                if CREATED_RX.search(str(r.get("role_why") or "")) and not has_measurement(r)]
    if invented and len(invented) == len(rows):
        for r in rows:
            _add_flag(r, "no formulation was extracted from this paper at all: every row here was "
                         "invented from a dose with no sample name - check the PDF")
        return rows, [{"action": "kept, paper would be empty", "formulation": r.get("formulation"),
                       "why": "every row of this paper is invented; dropping them would delete "
                              "the paper silently"} for r in rows]

    keep, report = [], []
    for r in rows:
        if r in invented:
            dose = next((r.get(c) for c in ("dose_formulation_mg_kg", "dose_a_mg_kg", "dose_other")
                         if not _empty(r.get(c))), None)
            report.append({"action": "dropped", "formulation": r.get("formulation"),
                           "dose": dose,
                           "why": "invented from a dose with no sample name; carries no measurement"})
        else:
            keep.append(r)
    return keep, report


# ---------------------------------------------------------------------------
# 2. a composition that cannot be a formulation
# ---------------------------------------------------------------------------
# A bilayer needs a bulk phospholipid. Cholesterol, a PEG-lipid, a surfactant or a cationic helper
# ALONE is not a composition - it is what survived when the real lipids were lost. 48 papers:
# cholesterol 36, DOTAP 4, DSPE-PEG2000 4, DSPE-PEG 2, Span 2.
#
# In 10.1016_j.ijpharm.2023.122822 the composition reads 'Cholesterol' while the hand extraction
# says glycerophosphocholine - the paper never used cholesterol at all. This is the visible end of
# the 'Ch' collision, where an abbreviation picked up from somewhere else became a lipid.
#
# The value is NOT changed. There is no way to know from the merged record what the real
# composition was, so the row is flagged and a human decides.

NEVER_ALONE_RX = re.compile(
    r"^(cholesterol|chol|ch|chems|dc[- ]?chol|"
    r"(m)?peg\d*|dspe[- ]?peg\w*|dmg[- ]?peg\w*|dppe[- ]?peg\w*|dsg[- ]?peg\w*|peg\d+[- ]?\w*|"
    r"tween\s*\d*|span\s*\d*|poloxamer\s*\d*|pluronic\s*[\w-]*|tpgs|brij\s*\w*|solutol\s*\w*|"
    r"dotap|dotma|ddab|stearylamine|dspe|oleic acid|stearic acid)$", re.I)


def impossible_composition(value: Any) -> Optional[str]:
    """The reason this composition cannot stand alone, or None."""
    parts = [p.strip() for p in str(value or "").split(":") if p.strip()]
    if len(parts) != 1 or not NEVER_ALONE_RX.match(parts[0]):
        return None
    return (f"lipid composition is '{parts[0]}' and nothing else: that is a helper, not a bilayer - "
            f"the bulk phospholipid was lost or never extracted, so the composition is not usable")


def flag_impossible_lipids(rows: List[Dict[str, Any]]) -> List[dict]:
    out = []
    for r in rows:
        why = impossible_composition(r.get("paper_lipid_composition"))
        if why:
            _add_flag(r, why)
            out.append({"formulation": r.get("formulation"),
                        "composition": r.get("paper_lipid_composition"), "why": why})
    return out


def _add_flag(row: Dict[str, Any], text: str) -> None:
    old = row.get("flags")
    parts = [p for p in (old.split(" | ") if isinstance(old, str) and old else []) if p]
    if text not in parts:
        parts.append(text)
    row["flags"] = " | ".join(parts) or None
    row["n_flags"] = len(parts)


# ---------------------------------------------------------------------------
# 3. the tumour model, from the line that was actually implanted
# ---------------------------------------------------------------------------
# 10.1016_j.ijpharm.2024.125142 comes out as 'Xenograft Orthotopic' + 'Immunocompetent', which
# cannot both be true. The sentence is
#     "MDA-MB-231 cells and orthotopic 4 T1 tumor bearing mice"
# MDA-MB-231 is human and 4T1 is mouse; the human line wins because it is read first, but the line
# that was implanted is the one next to "tumor bearing". 16 papers have this contradiction.
#
# So: among the cell lines named in the in-vivo paragraphs, take the one CLOSEST to an implantation
# word. A mouse line in a mouse is an allograft; a human line is a xenograft. When no line is near
# an implantation word, nothing is changed.

def _flex(name: str) -> str:
    """'4T1' -> '4[\\s-]*T[\\s-]*1'. MinerU writes '4 T1' and 'CT - 26', because the PDF does."""
    return r"[\s\-]*".join(re.escape(t) for t in re.findall(r"\d+|[A-Za-z]+", name))


def _lines(*names) -> "re.Pattern":
    return re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(_flex(n) for n in names) +
                      r")(?![A-Za-z0-9])", re.I)


# syngeneic lines: a mouse line in a mouse is an ALLOGRAFT
MOUSE_LINES = _lines("4T1", "4T07", "67NR", "EMT6", "E0771", "CT26", "B16F10", "B16F1", "B16",
                     "LLC", "MC38", "Pan02", "RM1", "Renca", "Hepa1-6", "TC1", "ID8", "AT3",
                     "Neuro2a", "N2a", "S180", "H22", "EL4", "A20", "CT-2A", "GL261")
# human lines: a human line in a mouse is a XENOGRAFT
HUMAN_LINES = _lines("MDA-MB-231", "MDA-MB-468", "MDA-MB-436", "MDA-MB-453", "MDA-MB-361",
                     "MCF-7", "MCF7", "SKBR3", "SK-BR-3", "BT474", "BT549", "T47D", "HCC1806",
                     "HCC1937", "HCC70", "SUM159", "Hs578T", "ZR-75-1", "A549", "HeLa", "HepG2",
                     "HT29", "U87", "PC3", "SKOV3", "A375", "HCT116", "MDA-MB-157")
IMPLANT_RX = re.compile(
    r"tumou?r[- ]bearing|inoculat\w*|implant\w*|engraft\w*|xenograft\w*|allograft\w*|"
    r"injected\s+(?:subcutaneous\w*|orthotop\w*|into\s+the\s+(?:mammary|fat\s*pad|flank))|"
    r"established\s+tumou?r|mammary\s+fat\s*pad|tumou?r\s+model", re.I)
POSITION_RX = re.compile(r"orthotopic|heterotopic|subcutaneous", re.I)
NEAR = 150          # characters


def implanted_line(texts: List[str], in_vivo: Optional[Set[int]] = None) -> Optional[dict]:
    """The cell line nearest an implantation word, with its species."""
    best = None
    for i, text in enumerate(texts or [], start=1):
        if in_vivo is not None and i not in in_vivo:
            continue
        t = text or ""
        implants = [m.start() for m in IMPLANT_RX.finditer(t)]
        if not implants:
            continue
        for rx, species in ((MOUSE_LINES, "mouse"), (HUMAN_LINES, "human")):
            for m in rx.finditer(t):
                d = min(abs(m.start() - p) for p in implants)
                if d <= NEAR and (best is None or d < best["distance"]):
                    best = {"line": m.group(0), "species": species, "distance": d,
                            "paragraph": i, "sentence": t[max(0, m.start() - 80): m.start() + 120]}
    return best


def tumour_model_from_text(current: Any, texts: List[str],
                           in_vivo: Optional[Set[int]] = None) -> Tuple[Any, Optional[str]]:
    """(model, why). Returns the current value unchanged when the text does not settle it."""
    hit = implanted_line(texts, in_vivo)
    if hit is None:
        return current, None
    kind = "Allograft" if hit["species"] == "mouse" else "Xenograft"
    cur = str(current or "")
    pos = POSITION_RX.search(cur)
    position = pos.group(0).capitalize() if pos else None
    new = f"{kind} {position}".strip() if position else kind
    if new == cur:
        return current, None
    why = (f"'{hit['line']}' is a {hit['species']} line and is the one implanted "
           f"(paragraph {hit['paragraph']}, {hit['distance']} characters from an implantation "
           f"word), so the model is {kind}")
    return new, why


IMMUNE_FOR = {"Allograft": "Immunocompetent", "Xenograft": "Immunocompromised"}


def model_contradiction(model: Any, immune: Any) -> Optional[str]:
    m = str(model or "")
    kind = "Xenograft" if re.search(r"xenograft|pdx", m, re.I) else (
        "Allograft" if re.search(r"allograft|syngeneic", m, re.I) else None)
    if not kind or not immune:
        return None
    want = IMMUNE_FOR[kind]
    if str(immune).strip().lower() == want.lower():
        return None
    return (f"tumour model '{m}' and immune status '{immune}' cannot both be right: "
            f"a {kind.lower()} needs a {want.lower()} host")


def flag_model_contradiction(rows: List[Dict[str, Any]]) -> List[dict]:
    out = []
    for r in rows:
        why = model_contradiction(r.get("paper_tumor_model"), r.get("paper_immune_status"))
        if why:
            _add_flag(r, why)
            out.append({"formulation": r.get("formulation"), "why": why})
    return out


# ---------------------------------------------------------------------------
# 4. a row that carries nothing
# ---------------------------------------------------------------------------
# A row with no size, PDI, zeta, EE, DL, dose, tumour reduction, volume, IC50, biodistribution or
# ligand density is not a record of anything. Flagging it still leaves it in the way, so it goes.
#
# This is stricter than row_status, and deliberately so: in the 11-paper run three such rows
# ('CNC', 'DiD-labeled CNC', 'FITC*DLL4-DAPT@SLNs') had NO status at all and would have survived.
#
# The guard from drop_invented_rows applies here too: a paper whose rows are ALL empty keeps them,
# flagged, because a paper that produced nothing is exactly the one worth seeing.

def drop_empty_rows(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[dict]]:
    """Call with every row of ONE paper, after mark_row_status so the reason can be recorded."""
    empty_rows = [r for r in rows if not has_measurement(r)]
    if not empty_rows:
        return rows, []
    if len(empty_rows) == len(rows):
        for r in rows:
            _add_flag(r, "no measured value anywhere in this paper's rows - check the PDF")
        return rows, [{"action": "kept, paper would be empty",
                       "formulation": r.get("formulation"),
                       "why": "every row of this paper is empty"} for r in rows]
    keep, report = [], []
    for r in rows:
        if r in empty_rows:
            report.append({"action": "dropped", "formulation": r.get("formulation"),
                           "role": r.get("role"), "row_status": r.get("row_status"),
                           "why": "carries no measured value of any kind"})
        else:
            keep.append(r)
    return keep, report


# ---------------------------------------------------------------------------
# 5. one control per paper
# ---------------------------------------------------------------------------
# A paper names its control group three ways and gets three rows: 'control' (2506 mm3),
# 'Disease Control' (2550 mm3), 'Saline'. 50 papers, 56 rows beyond the first control.
#
# BLANKS ARE NOT CONTROLS and are never touched: 'blank SLNs' and 'blank CB[7]-lipo' are empty
# nanoparticles, a different experiment from the vehicle.
#
# Where two controls disagree on a value the merged row is FLAGGED with both numbers, because
# 2506 against 2550 may be one group read from two figures or may be two real arms, and that is
# not decidable here.

def merge_controls(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[dict]]:
    ctrls = [r for r in rows if str(r.get("role") or "").lower() == "control"]
    if len(ctrls) < 2:
        return rows, []
    base = max(ctrls, key=lambda r: sum(1 for c in MEASUREMENTS if not _empty(r.get(c))))
    others = [r for r in ctrls if r is not base]
    disagree, names = [], []
    for r in others:
        names.append(str(r.get("formulation")))
        for col, v in r.items():
            if col in ("paper", "formulation", "aliases", "role", "role_why", "is_main",
                       "row_status", "flags", "n_flags") or _empty(v):
                continue
            if _empty(base.get(col)):
                base[col] = v
            elif str(base[col]) != str(v) and col in MEASUREMENTS:
                disagree.append(f"{col}: {base[col]} vs {v}")
    alias = [a for a in [base.get("aliases")] + names if a]
    base["aliases"] = "; ".join(dict.fromkeys("; ".join(alias).split("; "))) or None
    if disagree:
        _add_flag(base, "the paper's control groups were merged and disagree on "
                        + "; ".join(disagree[:4]) + " - check which is the reference arm")
    report = [{"action": "merged into the control", "formulation": n,
               "into": base.get("formulation"),
               "why": "a paper has one control group, however many names it uses"} for n in names]
    if disagree:
        report.append({"action": "flagged", "formulation": base.get("formulation"),
                       "why": "merged controls disagree: " + "; ".join(disagree[:4])})
    drop = {id(r) for r in others}
    return [r for r in rows if id(r) not in drop], report


# ---------------------------------------------------------------------------
# 6. a name that is a description, not a sample code
# ---------------------------------------------------------------------------
# 'liposomes', 'undecorated liposome', 'conventional undecorated liposome', 'dual antibodies',
# 'plain liposomes', 'standard liposomes'. 52 rows in 49 papers, and 37 of them carry a value -
# so these are NOT dropped. A generic name is an unnamed value: the pipeline's own convention for
# an unnamed value is that it belongs to the main formulation, so that is where it goes.
#
# The test is that EVERY token is an ordinary descriptive word. 'blank SLNs' survives because
# SLNs is not one; so do 'free Dox', 'PTX liposomes' and 'DOX-loaded CB[7]-lipo'.
# A generic row that IS the main formulation keeps its row: a paper with one liposome may simply
# call it 'liposomes' throughout.

# Two different problems, two rules, because one rule gets them both wrong.
#
# (a) A name with NO discriminating content - 'liposomes', 'vesicle', 'liposome formulations'.
#     It names no particular sample, so it is an unnamed value, and the pipeline's convention for
#     an unnamed value is that it belongs to the main formulation.
# (b) Two descriptive names that mean the SAME thing - 'undecorated liposome' and 'conventional
#     undecorated liposome'. Those merge with each other, not into main.
#
# 'targeted liposomes' is in NEITHER. It carries a discriminating adjective, and in a paper that
# compares targeted against non-targeted it is a real arm. An earlier version of this rule
# swallowed it, which would have merged one arm of such a paper into the other.

CARRIER_WORDS = {
    "liposome", "liposomes", "lipoplex", "lipoplexes", "nanoparticle", "nanoparticles",
    "micelle", "micelles", "vesicle", "vesicles", "carrier", "carriers", "nanocarrier",
    "nanocarriers", "formulation", "formulations", "sample", "samples", "system", "systems",
    "antibody", "antibodies", "the", "a", "an", "and", "or", "of",
}
COUNT_WORDS = {"dual", "single", "triple", "double", "one", "two", "three", "both"}
# words that add nothing when comparing two names
FILLER_ADJECTIVES = {"conventional", "standard", "ordinary", "classical", "traditional",
                     "simple", "basic", "normal", "typical", "plain", "common", "regular"}


def _tokens(name: Any) -> List[str]:
    return [t.lower().strip("()[],.") for t in re.split(r"[\s\-/]+", str(name or "").strip()) if t]


def is_generic_name(name: Any) -> bool:
    """True only when NOTHING in the name picks out a particular sample."""
    toks = _tokens(name)
    return bool(toks) and all(t in CARRIER_WORDS or t in COUNT_WORDS or t in FILLER_ADJECTIVES
                              for t in toks)


def _compare_key(name: Any) -> str:
    """Token set with the filler adjectives removed, for (b)."""
    toks = sorted(set(_tokens(name)) - FILLER_ADJECTIVES)
    return " ".join(toks)


def merge_filler_duplicates(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[dict]]:
    """'conventional undecorated liposome' and 'undecorated liposome' are one sample."""
    groups: Dict[str, List[Dict[str, Any]]] = {}
    for r in rows:
        toks = _tokens(r.get("formulation"))
        # only for names built of ordinary words; a code like 'AD-LP' never enters here
        if toks and all(re.fullmatch(r"[a-z]+", t) for t in toks) and len(toks) > 1:
            groups.setdefault(_compare_key(r.get("formulation")), []).append(r)
    report, drop = [], set()
    for key, g in groups.items():
        if len(g) < 2:
            continue
        base = max(g, key=lambda r: sum(1 for c in MEASUREMENTS if not _empty(r.get(c))))
        for r in g:
            if r is base:
                continue
            dropped_vals = []
            for col, v in r.items():
                if col in ("paper", "formulation", "aliases", "is_main", "row_status",
                           "flags", "n_flags") or _empty(v):
                    continue
                if _empty(base.get(col)):
                    base[col] = v
                elif col in MEASUREMENTS and str(base[col]) != str(v):
                    dropped_vals.append(f"{col} {v}")
            if dropped_vals:
                _add_flag(base, f"merged with '{r.get('formulation')}', whose "
                                + ", ".join(dropped_vals[:4]) + " did not fit")
            base["aliases"] = "; ".join(x for x in (base.get("aliases"),
                                                    str(r.get("formulation"))) if x)
            drop.add(id(r))
            report.append({"action": "merged", "formulation": r.get("formulation"),
                           "into": base.get("formulation"),
                           "why": "the same name with a filler adjective in front"})
    return [r for r in rows if id(r) not in drop], report


def absorb_generic_names(rows: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[dict]]:
    main = next((r for r in rows if r.get("is_main")), None)
    report, drop = [], set()
    for r in rows:
        if r is main or not is_generic_name(r.get("formulation")):
            continue
        if main is None:
            report.append({"action": "kept", "formulation": r.get("formulation"),
                           "why": "a generic name, but this paper has no main formulation to "
                                  "attach it to, so its values would be lost"})
            continue
        taken, discarded = [], []
        for col, v in r.items():
            if col in ("paper", "formulation", "aliases", "role", "role_why", "is_main",
                       "row_status", "flags", "n_flags") or _empty(v):
                continue
            if _empty(main.get(col)):
                main[col] = v
                if col in MEASUREMENTS:
                    taken.append(col)
            elif col in MEASUREMENTS and str(main[col]) != str(v):
                discarded.append(f"{col} {v}")
        if discarded:
            _add_flag(main, f"'{r.get('formulation')}' was absorbed here and its "
                            + ", ".join(discarded[:4]) + " did not fit: this row's own named "
                            "value was kept")
        drop.add(id(r))
        report.append({"action": "absorbed into the main formulation",
                       "formulation": r.get("formulation"), "into": main.get("formulation"),
                       "values_moved": taken,
                       "why": "every word of the name is an ordinary description, so it names no "
                              "particular sample - the pipeline treats an unnamed value as the "
                              "main formulation's"})
    return [r for r in rows if id(r) not in drop], report
