"""
sample_relations.py
===================
Say what makes a sample different from another sample of the SAME paper, from the names, when the
extraction's own `sample_difference` did not say it.

"Apart from the sample name the dataset didn't really show the difference between the samples."

The extraction answers this for some papers (11 of 15 on the run of 15 December 2026, and 4 of those
only with the bare screening answer `True`). What it misses systematically is IRRADIATION, because
light, ultrasound or X-ray is a treatment applied TO a sample, not a property OF the particle - so a
prompt about how formulations differ does not ask about it, while the paper writes it into the group
name: 'BCGN@L' and 'BCGN@L+NIR' are the same particle with and without the laser.

The rows stay separate: they are genuinely different experiments and merging them would destroy the
comparison the paper is making. Each one now carries what it differs by.

Three rules, measured on the 6,246-row dataset
----------------------------------------------
1. dose arm                 40 rows / 15 papers    'GTX-5mg/kg' -> parent 'GTX', differs_by 'dose'
                                                   These come from the legend of a figure series, so
                                                   each is its own arm with its own outcome: they stay
                                                   separate rows and say what they differ by. Merging
                                                   them would throw away the dose-response.
2. irradiation adjunct     176 rows / 80 papers    'PMFN + US' -> parent 'PMFN', differs_by 'irradiation'
                                                   98 of them find the un-irradiated row in the same
                                                   paper; the other 78 name a base that was never
                                                   extracted, which is itself worth seeing.
3. dye label                37 rows / 27 papers    'DiD-PLip' + 'PLip' -> differs_by 'label'
4. treatment, not a sample  16 rows / 15 papers    'Laser', 'X-ray', 'HIFU' as a whole formulation
                                                   name. All 16 carry efficacy values, so they are a
                                                   real treatment arm and are NOT deleted - they are
                                                   marked, because a dataset of lipid nanoparticles
                                                   should not list 'Laser' as one of them.

The extraction's answer always wins: a rule only fills a column the LLM left empty. A rule never
invents a parent that is not a formulation of the paper or the base name written in the sample's own
name, and it never changes a value.
"""

import re
import unicodedata
from typing import Any, Callable, Dict, List, Optional, Tuple

from name_doses import DOSE_RX, is_pure_dose, strip_dose

# A treatment applied to a sample. '\bus\b' is deliberately word-bounded: 'US' is ultrasound,
# but 'SUS' or 'USPIO' is not.
_ADJUNCT = (r"(laser|irradiat\w*|nir|ultrasound|\bus\b|\blight\b|x-?ray|\brt\b|radiation|hifu|"
            r"microwave|\bmw\b|ultraviolet|\buv\b|sonicat\w*|hyperthermia|photothermal|\bpdt\b|\bptt\b)")

# '... + NIR', '...+laser', '... + X-ray x2'
ADJUNCT_SUFFIX_RX = re.compile(r"[\s\-+/()]*\+?\s*" + _ADJUNCT + r"\s*((×|x)\s*\d+)?\s*$", re.I)
# the whole name IS the treatment
PURE_TREATMENT_RX = re.compile(r"^[\s\-+/()]*\+?\s*" + _ADJUNCT +
                               r"\s*(only|alone|group|treatment)?\s*((×|x)\s*\d+)?\s*$", re.I)
REPEAT_RX = re.compile(r"\s*(×|x)\s*(\d+)\s*$", re.I)

# fluorescent / imaging labels used as a name prefix
_DYE = (r"(dir|did|dii|dio|cy3|cy5\.?5?|cy7|fitc|rhodamine|rhob|coumarin-?6|icg|ir780|ir820|dapi|"
        r"calcein|af\d{3}|alexa\s?fluor\s?\d*|dylight\d*)")
DYE_PREFIX_RX = re.compile(r"^" + _DYE + r"[\s\-@/]+", re.I)
DYE_SUFFIX_RX = re.compile(r"[\s\-@/]+" + _DYE + r"$", re.I)

# ICG, IR780 and IR820 absorb in the near infrared and are used to HEAT the tumour, so a sample that
# carries one differs from its twin by its cargo, not merely by a tracking label. DiR, DiD, Cy5 and
# FITC only report where the particle went.
THERAPEUTIC_DYES = {"icg", "ir780", "ir820"}


def _norm(s: Any) -> str:
    t = unicodedata.normalize("NFKC", str(s or "")).lower().replace("μ", "µ")
    t = re.sub(r"[^a-z0-9µ@+]", "", t)
    return t[:-1] if len(t) > 3 and t.endswith("s") else t


def is_pure_treatment(name: Any) -> bool:
    """'Laser', 'NIR only', 'X-ray' - a treatment arm, not a formulation."""
    return bool(PURE_TREATMENT_RX.match(str(name or "").strip()))


def split_adjunct(name: Any) -> Tuple[str, List[str]]:
    """'BCGN@L+NIR x2' -> ('BCGN@L', ['NIR', 'x2']). Up to three adjuncts ('US + tumor US')."""
    s = str(name or "").strip()
    found: List[str] = []
    for _ in range(3):
        m = ADJUNCT_SUFFIX_RX.search(s)
        if not m or m.start() == 0:
            break
        found.append(m.group(0).strip(" -+/()"))
        s = s[:m.start()]
    m = REPEAT_RX.search(s)
    if m:
        found.append(m.group(0).strip())
        s = s[:m.start()]
    return s.strip(" -+/@"), list(reversed(found))


def split_dye_label(name: Any) -> Tuple[str, Optional[str]]:
    """'DiD-PLip' -> ('PLip', 'DiD');  'MC@L-Cy5' -> ('MC@L', 'Cy5')."""
    s = str(name or "").strip()
    m = DYE_PREFIX_RX.match(s)
    if m:
        return s[m.end():].strip(" -@/"), m.group(1)
    m = DYE_SUFFIX_RX.search(s)
    if m:
        return s[:m.start()].strip(" -@/"), m.group(1)
    return s, None


def _already_said(f: dict) -> bool:
    """True when the extraction already said how this sample differs."""
    b = (f.get("new") or {}).get("sample_difference")
    if not b:
        return False
    c = b.get("cols") or {}
    return bool(c.get("parent_formulation") or c.get("differs_by"))


def _write(f: dict, parent: Optional[str], feature: str, detail: Optional[str], paper_id, key) -> None:
    b = f.setdefault("new", {}).setdefault(
        "sample_difference", {"cols": {}, "texts": [], "id": f"{paper_id}::{key}::sample_difference"})
    c = b["cols"]
    c["parent_formulation"] = parent
    c["differs_by"] = feature
    c["difference_detail"] = detail
    label = f"{feature}" + (f" vs {parent}" if parent else "")
    if label not in b["texts"]:
        b["texts"].append(label)


def derive_relations(forms: "Dict[str, dict]", paper_id: Optional[str],
                     fkey: Callable[[Any], str]) -> List[dict]:
    """Fill parent_formulation / differs_by / difference_detail from the names.

    Returns one record per relation derived, for the report. Only ever fills what the extraction
    left empty, and only points at a formulation of this paper or at the base name written inside
    the sample's own name.
    """
    derived: List[dict] = []
    by_key = {k: f for k, f in forms.items()}
    name_of = {fkey(f.get("name")): k for k, f in forms.items()}
    for k, f in forms.items():
        name = f.get("name")
        f.setdefault("new", {})
        f.setdefault("new_flags", [])

        if is_pure_treatment(name):
            f["is_treatment_only"] = True
            continue

        if _already_said(f):
            continue

        # a dose written into the name: one arm of a dose-response series
        if DOSE_RX.search(str(name or "")) and not is_pure_dose(name):
            dose_free = strip_dose(name)
            if dose_free and dose_free != str(name).strip():
                parent_key = name_of.get(fkey(dose_free))
                raw = DOSE_RX.search(str(name)).group(0).strip()
                if parent_key and parent_key != k:
                    _write(f, by_key[parent_key].get("name"), "dose", raw, paper_id, k)
                    derived.append({"formulation": name, "parent": by_key[parent_key].get("name"),
                                    "differs_by": "dose", "detail": raw,
                                    "rule": "dose in the name, the same formulation without a dose "
                                            "is also a row of this paper"})
                else:
                    _write(f, dose_free, "dose", raw, paper_id, k)
                    derived.append({"formulation": name, "parent": dose_free, "differs_by": "dose",
                                    "detail": raw,
                                    "rule": "dose in the name; the other dose arms are the siblings"})
                continue

        base, adjuncts = split_adjunct(name)
        if adjuncts and base:
            bk = fkey(base)
            parent_key = name_of.get(bk, bk if bk in by_key else None)
            detail = " + ".join(adjuncts)
            if parent_key:
                _write(f, by_key[parent_key].get("name"), "irradiation", detail, paper_id, k)
                derived.append({"formulation": name, "parent": by_key[parent_key].get("name"),
                                "differs_by": "irradiation", "detail": detail, "rule": "adjunct in the name"})
            else:
                _write(f, base, "irradiation", detail, paper_id, k)
                derived.append({"formulation": name, "parent": base, "differs_by": "irradiation",
                                "detail": detail, "rule": "adjunct in the name; the un-treated arm "
                                                          "has no row of its own"})
                f["new_flags"].append(
                    f"differs from '{base}' by {detail}, but '{base}' was not extracted as a "
                    f"formulation of this paper: the untreated arm is missing")
            continue

        base, dye = split_dye_label(name)
        if dye and base:
            parent_key = name_of.get(fkey(base))
            if parent_key and parent_key != k:
                feature = ("cargo" if re.sub(r"[^a-z0-9]", "", dye.lower()) in THERAPEUTIC_DYES
                           else "label")
                _write(f, by_key[parent_key].get("name"), feature, dye, paper_id, k)
                derived.append({"formulation": name, "parent": by_key[parent_key].get("name"),
                                "differs_by": feature, "detail": dye,
                                "rule": ("near-infrared agent in the name (heats the tumour, so it is "
                                         "a cargo), twin without it in the same paper"
                                         if feature == "cargo" else
                                         "imaging label in the name, unlabelled twin in the same paper")})
    return derived
