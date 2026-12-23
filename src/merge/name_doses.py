"""
name_doses.py
=============
A dose written into the sample's own name - 'DOX (10 mg/kg)', 'GTX-5mg/kg', '5 mg/kg LPHNs' - is a
dose the paper is stating, usually in a figure legend where the group label IS the dose.

Today it is thrown away twice over:
    1. base_name() strips the brackets before fkey(), so 'DOX (10 mg/kg)' folds with 'DOX' - right
       for merging - but the 10 mg/kg is never read, and a dose written as a SUFFIX
       ('Honokiol FD 40 mg/kg') is not even stripped, so it makes its own row.
    2. the row therefore has an empty dose_a_mg_kg while the dose is sitting in its name.

These names come from the LEGEND OF A FIGURE SERIES, so each one is its own experimental arm with
its own outcome: 'GTX-5mg/kg' and 'GTX-10mg/kg' have different tumour reductions. They therefore
STAY IN SEPARATE ROWS - merging them into one row with dose_a_mg_kg = "5; 10" would throw away the
dose-response, which is the result the experiment exists to show. Everything else about them is the
same formulation, and that is what parent_formulation / differs_by = 'dose' records.

Measured on the 6,246-row dataset:
    40 rows / 15 papers   a dose in the name and NO dose column filled
     2 rows /  2 papers   dose arms ALREADY wrongly merged today, because base_name() strips the
                          bracket before fkey(): 'Free PTX (0.85 mg/Kg)' + 'Free PTX (8.54 mg/Kg)'
                          are one row with dose_a = "0.85; 8.54" and ONE tumour_reduction of 24.24%
                          - the second arm's outcome is gone. base_name_keeping_dose() below stops
                          that, so those rows split back apart.
     3 rows /  2 papers   the whole name is a dose ('300mg/kg', '75mg/kg') - a dose label, not a sample

Two rules that keep this safe
-----------------------------
* ONLY a dose per body weight counts: mg/kg, µg/kg, mg·kg-1, µmol/kg. An in-vitro concentration
  (1 mg/mL, 10 mM, 50 nM) is never a dose, and there are real examples in the dataset
  ('membrane materials treated with ... 1mg*mL^-1') that must not become one.
* The name is the WEAKEST source. A dose from a paragraph, a table or a figure axis always wins; a
  dose from a name is only added when that formulation has no dose for that drug yet. Doses are
  injected as normal dose_group records, so _dose_slots() does the slotting, the unit handling and
  the de-duplication exactly as it does for every other dose - a µmol/kg dose cannot be put in
  dose_a_mg_kg without a molecular weight, and _dose_slots() already sends it to dose_other.
"""

import re
from typing import Any, Callable, Dict, List, Optional, Tuple

# a dose per body weight; the unit may be split by a PDF line break ('mg/ kg', 'mg kg-1')
_AMOUNT = r"(\d+(?:[.,]\d+)?)"
_MASS = r"(mg|µg|μg|ug|ng|g|nmol|µmol|μmol|mmol)"
_PERKG = r"\s*[/·\s]\s*kg\s*(?:\^?\s*-\s*1|-1)?"
DOSE_RX = re.compile(_AMOUNT + r"\s*" + _MASS + _PERKG, re.I)

# the same, with whatever glue holds it to the name: 'GTX-5mg/kg', 'DOX (10 mg/kg)', '5 mg/kg LPHNs'
DOSE_IN_NAME_RX = re.compile(r"[\s\-_/(\[,;]*" + _AMOUNT + r"\s*" + _MASS + _PERKG + r"[\s\)\],;]*", re.I)
PURE_DOSE_RX = re.compile(r"^[\s\-_/(\[]*" + _AMOUNT + r"\s*" + _MASS + _PERKG + r"[\s\)\]]*$", re.I)

# a drug named next to its own dose inside the bracket: '(DOX 5 mg/kg, ITZ 2.5 mg/kg)'
DRUG_THEN_DOSE_RX = re.compile(r"([A-Za-z][A-Za-z0-9\-]{1,24}?)\s*[:\s]\s*" + _AMOUNT + r"\s*" + _MASS + _PERKG,
                               re.I)

UNIT_CANON = {"mg": "mg/kg", "µg": "µg/kg", "μg": "µg/kg", "ug": "µg/kg", "ng": "ng/kg", "g": "g/kg",
              "nmol": "nmol/kg", "µmol": "µmol/kg", "μmol": "µmol/kg", "mmol": "mmol/kg"}


def is_pure_dose(name: Any) -> bool:
    """'300mg/kg' as a whole formulation name: a dose label, not a sample."""
    return bool(PURE_DOSE_RX.match(str(name or "").strip()))


def strip_dose(name: Any) -> str:
    """'GTX-5mg/kg' -> 'GTX';  'DOX (10 mg/kg)' -> 'DOX';  '5 mg/kg LPHNs' -> 'LPHNs'.

    This is used to find the PARENT formulation of a dose arm, never to key a row: two dose arms are
    two rows.

    A no-op when the name holds no dose. Without that guard the tidying below also rewrote names
    that have nothing to do with a dose ('-DOX/Cypate-L' -> 'DOX/Cypate-L', 'B   R-HLS' ->
    'B R-HLS', 'Control -' -> 'Control'): harmless for fkey, which drops punctuation anyway, but it
    made this function do two unrelated things and that is how a surprise merge gets in later."""
    text = str(name or "")
    if not DOSE_RX.search(text):
        return text
    s = DOSE_IN_NAME_RX.sub(" ", text)
    s = re.sub(r"\s*[\(\[]\s*[\)\]]", "", s)          # an emptied bracket
    return re.sub(r"\s{2,}", " ", s).strip(" -_/,;")


BRACKET_RX = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")


def base_name_keeping_dose(name: Any) -> str:
    """merge_sources.base_name(), except that a bracket holding a DOSE is kept.

    base_name() exists to drop a qualifier - 'tNLG (tumor-specific)' -> 'tNLG' - and that is right.
    But '(0.85 mg/Kg)' is not a qualifier, it is which arm of a dose-response experiment this is, and
    dropping it merges two arms that have different outcomes into one row. Only the dataset's own
    keying uses this; merge_sources keeps its base_name() unchanged, so table and figure name
    resolution is untouched."""
    return BRACKET_RX.sub(lambda m: m.group(0) if DOSE_RX.search(m.group(0)) else "",
                          str(name or "")).strip()


def doses_in_name(name: Any) -> List[Dict[str, Any]]:
    """Every per-body-weight dose written in the name, with the drug when the name pairs one with it.

    '(DOX 5 mg/kg, ITZ 2.5 mg/kg)' -> two doses, each with its drug
    'Honokiol FD 40 mg/kg'         -> one dose, drug None (the caller knows the formulation's drugs)
    """
    text = str(name or "")
    out: List[Dict[str, Any]] = []
    paired: Dict[Tuple[float, str], str] = {}
    for m in DRUG_THEN_DOSE_RX.finditer(text):
        drug, amount, unit = m.group(1), m.group(2), m.group(3)
        if re.fullmatch(r"(mg|µg|μg|ug|ng|g|n?mol|and|at|of|the|with|free|dose)", drug, re.I):
            continue
        paired[(float(amount.replace(",", ".")), UNIT_CANON.get(unit.lower(), unit))] = drug
    for m in DOSE_RX.finditer(text):
        value = float(m.group(1).replace(",", "."))
        unit = UNIT_CANON.get(m.group(2).lower(), m.group(2))
        rec = {"value": value, "unit": unit, "raw": m.group(0).strip(),
               "drug_in_name": paired.get((value, unit))}
        if rec not in out:
            out.append(rec)
    return out


def attach_name_doses(forms: "Dict[str, dict]", drugs: Dict[str, str], paper_id: Optional[str],
                      canon_drug: Callable[[Any], str], drug_label: Callable[..., str]) -> List[dict]:
    """Add a dose_group record for every dose written in a formulation's own names.

    Added only when that formulation has no dose for that drug yet: a paragraph, a table or a figure
    always beats a name. Returns one record per dose added, for the report.
    """
    added: List[dict] = []
    for key, f in forms.items():
        spellings = [s for s in (f.get("spellings") or {})]
        if f.get("name") and f["name"] not in spellings:
            spellings = [f["name"]] + spellings
        found: List[Dict[str, Any]] = []
        for s in spellings:
            for d in doses_in_name(s):
                if d not in found:
                    found.append(d)
        if not found:
            continue

        recs = f.setdefault("values", {}).setdefault("dose_group", [])
        real = [d for d in f.get("therapeutic_molecules") or [] if d in drugs]

        for i, d in enumerate(found, start=1):
            drug = canon_drug(d["drug_in_name"]) if d["drug_in_name"] else None
            how = f"from the sample name '{d['raw']}'"
            if drug and drug not in drugs:
                drug = None
            if drug is None:
                if len(real) == 1:
                    drug = real[0]
                    how += f": the formulation carries only {drug_label(drug, drugs)}"
                elif len(real) > 1 and len(found) == len(real):
                    drug = real[i - 1]
                    how += (f": {len(found)} doses and {len(real)} drugs in the name, paired in the "
                            f"order the name writes them")
                else:
                    how += ": no drug could be paired with it"
            # never overwrite: a dose for this drug from any other source wins
            if any(r.get("drug") == drug and r.get("value") is not None for r in recs if isinstance(r, dict)):
                continue
            if any(isinstance(r, dict) and r.get("value") == d["value"] and r.get("unit") == d["unit"]
                   for r in recs):
                continue
            rec = {
                "id": f"{paper_id}::{key}::dose_group::name{i}",
                "field": "dose_group", "value": d["value"], "sd": None, "operator": None,
                "min": None, "max": None, "text": f"{d['value']:g}", "unit": d["unit"],
                "unit_raw": d["raw"], "unit_note": None, "schedule": None,
                "source": "name", "from": None, "from_text": f"sample name: '{d['raw']}'",
                "attached": how, "drug": drug,
                "flags": ["dose read from the sample name, not from a sentence, a table or an axis"],
            }
            recs.append(rec)
            added.append({"formulation": f.get("name"), "value": d["value"], "unit": d["unit"],
                          "drug": drug, "raw": d["raw"], "attached": how})
    return added
