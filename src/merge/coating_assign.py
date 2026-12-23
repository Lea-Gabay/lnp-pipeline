"""Give each formulation its own coating, instead of one coating for the whole paper.

The extraction reads coatings off a paragraph, the same shape as targeting_type. paper_fields
resolves that kind of field with _most_frequent, which would make it `paper_coating`: one value
per paper. That is the one thing coating must NOT be, because the reason to have the column is
that a paper compares a coated particle with an uncoated one.

So the paper-level value says what coatings the paper uses, and this says which formulation has
which, by reading the formulation's own name:

    paper coatings: ["PEG", "cancer cell membrane"]
    PEG-Lipo    -> PEG
    CM@Lipo     -> cancer cell membrane
    Lipo        -> (empty: the bare comparator)

Anything inferred rather than read is flagged, as everywhere else.
"""
from __future__ import annotations

import re
from typing import Dict, Iterable, List, Optional, Sequence

# name token -> coating. Checked against the formulation name with word-ish boundaries.
NAME_TOKENS: List[tuple] = [
    (r"PEGylat\w*|(?<![A-Za-z])PEG(?![A-Za-z])",          "PEG"),
    (r"(?<![A-Za-z])CCM(?![A-Za-z])|cancer\s*cell\s*membrane|"
     r"(?<![A-Za-z])CM(?![A-Za-z])|tumou?r\s*cell\s*membrane",  "cancer cell membrane"),
    (r"(?<![A-Za-z])RBCM?(?![A-Za-z])|erythrocyte",        "red blood cell membrane"),
    (r"(?<![A-Za-z])PM(?![A-Za-z])|platelet",              "platelet membrane"),
    (r"(?<![A-Za-z])MM(?![A-Za-z])|macrophage|neutrophil|leu[ck]ocyte",  "leukocyte membrane"),
    (r"(?<![A-Za-z])HM(?![A-Za-z])|hybrid\s*membrane",     "hybrid cell membrane"),
    (r"(?<![A-Za-z])PC(?![A-Za-z])|protein\s*corona",      "protein corona"),
    (r"(?<![A-Za-z])CS(?![A-Za-z])|chitosan",              "chitosan"),
    (r"(?<![A-Za-z])HA(?![A-Za-z])|hyaluron\w+",           "hyaluronic acid"),
    (r"(?<![A-Za-z])ALG(?![A-Za-z])|alginate",             "alginate"),
    (r"(?<![A-Za-z])PDA(?![A-Za-z])|polydopamine",         "polydopamine"),
    (r"(?<![A-Za-z])SiO2(?![A-Za-z])|silica",              "silica"),
    (r"(?<![A-Za-z])PSA(?![A-Za-z])|polysialic",           "polysialic acid"),
    (r"albumin|(?<![A-Za-z])BSA(?![A-Za-z])|(?<![A-Za-z])HSA(?![A-Za-z])", "albumin"),
    (r"poloxamer|pluronic|(?<![A-Za-z])F127(?![A-Za-z])|(?<![A-Za-z])F68(?![A-Za-z])", "poloxamer"),
]
_NAME_RX = [(re.compile(p, re.I), c) for p, c in NAME_TOKENS]

BARE_RX = re.compile(r"\b(blank|empty|bare|naked|plain|uncoated|undecorated|conventional|"
                     r"control|saline|pbs|free)\b", re.I)
SKIP_ROLES = {"control", "free_drug", "vehicle", "blank"}


def coating_from_name(name: str, allowed: Optional[Iterable[str]] = None) -> List[str]:
    """Coatings the formulation's own name implies, kept to `allowed` when given."""
    ok = {str(a).lower() for a in allowed} if allowed is not None else None
    out: List[str] = []
    for rx, coat in _NAME_RX:
        if coat in out:
            continue
        if ok is not None and coat.lower() not in ok:
            continue            # the paper never mentions this coating: a two-letter token is
                                # far too thin to claim it on its own
        if rx.search(str(name or "")):
            out.append(coat)
    return out


def coating_from_difference(f: dict, allowed: Optional[Iterable[str]] = None) -> List[str]:
    """The coating named in this sample's own sample_difference record.

    The LLM already answers "what makes these two samples different?", and when it answers
    `coating` the detail text says which one. That is per-sample evidence by construction, and it
    reaches rows whose name carries nothing: only 5% of formulation names hold a coating token.
    """
    out: List[str] = []
    for rec in f.get("sample_difference") or f.get("differences") or []:
        if not isinstance(rec, dict):
            continue
        feature = str(rec.get("feature") or rec.get("differs_by") or "").lower()
        if "coating" not in feature and "surface" not in feature:
            continue
        detail = str(rec.get("detail") or rec.get("difference_detail") or rec.get("text") or "")
        for coat in coating_from_name(detail, allowed) or coatings_in_text(detail, allowed):
            if coat not in out:
                out.append(coat)
    return out


def coatings_in_text(text: str, allowed: Optional[Iterable[str]] = None) -> List[str]:
    """Spelled-out coatings in a free-text detail, e.g. 'coated with hyaluronic acid'."""
    ok = {str(a).lower() for a in allowed} if allowed is not None else None
    out: List[str] = []
    for rx, coat in _NAME_RX:
        if coat in out or (ok is not None and coat.lower() not in ok):
            continue
        if re.search(rx.pattern, str(text or ""), re.I):
            out.append(coat)
    return out


def assign_coating(forms: Dict[str, dict], paper_coatings: Sequence[str] = (),
                   flag: bool = True) -> List[dict]:
    """Fill each formulation's `coating`. Returns what it did.

    Three sources, strongest first: the sample_difference record the LLM wrote, the formulation's
    own name, and -- only when the paper names exactly one coating -- that one, flagged.
    """
    notes: List[dict] = []
    paper_coatings = [c for c in paper_coatings if c]

    for key, f in forms.items():
        if f.get("coating"):
            continue                                        # read directly: never overwritten
        name = str(f.get("name") or "")
        if str(f.get("role") or "").lower() in SKIP_ROLES:
            continue

        hits = coating_from_difference(f, paper_coatings)
        if hits:
            f["coating"] = "; ".join(hits)
            if flag:
                f.setdefault("flags", []).append(
                    f"coating_from_difference: {', '.join(hits)}")
            notes.append({"formulation": name, "rule": "difference", "coating": hits})
            continue

        hits = coating_from_name(name, paper_coatings)
        if hits:
            f["coating"] = "; ".join(hits)
            if flag:
                f.setdefault("flags", []).append(
                    f"coating_from_name: '{name}' -> {', '.join(hits)}")
            notes.append({"formulation": name, "rule": "name", "coating": hits})
            continue

        # The paper names exactly one coating and this formulation does not say it is the bare
        # one. Weak evidence, so it is flagged and easy to filter out of a comparison.
        if len(paper_coatings) == 1 and not BARE_RX.search(name):
            f["coating"] = paper_coatings[0]
            if flag:
                f.setdefault("flags", []).append(
                    f"coating_inferred (paper names only {paper_coatings[0]}): {paper_coatings[0]}")
            notes.append({"formulation": name, "rule": "paper", "coating": [paper_coatings[0]]})
    return notes
