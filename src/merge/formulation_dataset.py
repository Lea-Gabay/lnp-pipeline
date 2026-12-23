"""
formulation_dataset.py
======================
Turns the merged record of ONE paper into a treated dataset with ONE ROW PER FORMULATION.

It runs inside merge_sources.merge_paper() on a copy of the merged values taken
BEFORE the reorganize_pipeline post-processors (so nothing is averaged yet):

    1. collect formulation names
         - from the values (size, PDI, zeta, EE, DL, tumour, biodistribution), the doses and the IC50s
         - from the 'formulations' list only when they pass the noise filters
    2. merge spellings of the same formulation (COMBO NCS = Combo NCs, tNLGs = tNLG (tumor-specific))
    3. give every formulation a role, with the reason:
         reference / control / blank / probe / free_drug / test
    4. pick the main formulation (test role, mentioned in the most paragraphs)
    5. hang every value on its formulation, keeping where it came from
         - every value is parsed ONCE (normalize_values.parse_value): value / sd / operator / min / max;
           '<0.2' stays a bound, '55 to 60%' stays a range, '186.7±5.3' is split
         - units are converted to one canonical unit per field (µm -> nm, µg/kg -> mg/kg, cm³ -> mm³ ...)
         - implausible values and values from sentences that cite other work are FLAGGED, not dropped
         - every value gets an id; the CSV cell points to it (<column>_id) and trace.json explains it
         - size / PDI / zeta / EE / DL without a name -> main formulation, marked "assumed"
         - dose without a name -> the formulation that carries that drug (exactly one)
         - anything else that cannot be placed -> "unassigned" (never silently lost)
    6. doses: one slot per drug (dose_a_*, dose_b_*, dose_c_*), the drug written exactly like in
       therapeutic_molecule_a/b/c (GEM / gemcitabine / Gemcitabine -> Gemcitabine)
    7. paper-level fields resolved to ONE value each (paper_fields.resolve), lipid composition with ratios
    8. one row per formulation, validated against dataset_schema.FormulationRow

Nothing here changes <paper>_merged.json; it is an extra, treated view of the same data.
"""

import re
from collections import Counter, OrderedDict
from typing import Any, Dict, List, Optional

import descriptor_fold as DF
import label_fold as LF
import merge_quality as MQ
import route_parent as RP
import dose_lipid_rules as DLR
import arm_names as AN
import biodist_units as BU
import paper_fields as PF
import parents_and_lipids as PL
from dataset_schema import validate_row
from formulation_dose import (formulation_dose_columns, formulation_dose_flags,
                               split_own_doses)
from name_doses import attach_name_doses, base_name_keeping_dose
from new_fields import attach_new_fields, new_field_columns
from registry_aliases import AliasResolver
from row_cleanup import clean_row, main_sort_key, mark_row_status
from sample_relations import derive_relations
from merge_sources import (CONTROL_RX, as_number, base_name, is_dye, is_unknown_sample,
                           norm_name, time_of, organ_of)
from normalize_values import (ABBR, DYE_LABEL, PDI_BINS, SIZE_BINS, category, time_days, apply_unit, canon_drug, citation_flag, drop_contained_names,
                              drug_label, normalize_unit, parse_value, plausibility_flags, text_of)

# ---------------------------------------------------------------------------
# configuration
# ---------------------------------------------------------------------------

VALUE_FIELDS = ["size_nm", "pdi", "zeta_potential_mv", "encapsulation_efficiency_pct",
                "drug_loading_pct", "tumor_reduction", "tumor_size_or_volume", "biodistribution"]
UNNAMED_TO_MAIN = {"size_nm", "pdi", "zeta_potential_mv", "encapsulation_efficiency_pct", "drug_loading_pct"}
CARGO_NAMED_FIELDS = {"encapsulation_efficiency_pct", "drug_loading_pct"}   # "EE of CRISPR plasmid" = cargo, not formulation
NAME_KEYS = ("sample_code", "drug_name")      # never 'methodology' (it holds "Preparation", "REV methodology" ...)

NOT_A_DRUG_CATEGORIES = {"not_applicable", "not_a_drug", "new_category", "ligand", "imaging_probe",
                         "proteinogenic_amino_acid", "radioactive_element"}

CELL_LINE_RX = re.compile(r"^(MDA[- ]?MB[- ]?\d+|MB[- ]?MDA[- ]?\d+|MCF[- ]?\d+\w*|4T1|HEK[- ]?293\w*|HUVEC|"
                          r"HeLa|A549|SK[- ]?BR[- ]?\d|BT[- ]?\d+|T[- ]?47D|HCC\d+|CT26|B16\w*)$", re.I)
ASSAY_RX = re.compile(r"^(CCK[- ]?8|KIT[- ]?\d+|MTT|SRB|ELISA|q?RT[- ]?PCR|TUNEL|FACS|MILLI[- ]?Q|"
                      r"\d+[- ]?WELL|FITC[- ]?\w+|TABLE\s?\d+|FIG\w*\s?\d+|[A-Z]{1,4}[- ]?\d{2,})$", re.I)
EXCIPIENT_RX = re.compile(r"^(DSPE|DOPC|DSPC|DPPC|DOTAP|DOPE|HSPC|PLGA|PEG|CHOL|TWEEN|SPAN|POLOXAMER|"
                          r"COMPRITOL|SN-GLYCERO)", re.I)
ANAESTHETIC_RX = re.compile(r"^(ketamine|xylazine|isoflurane|pentobarbital|tribromoethanol)$", re.I)
JUNK_RX = [re.compile(r"^\d+([.,]\d+)?[- ]?(h|hr|fold|nm|mv|mg|nt|oh|bp|min|day|week|wk|cycles?)s?$", re.I),
           re.compile(r"^\d+\s*[-–]\s*\d+$"),
           re.compile(r"^(the|after|every|of|to|as|then|and|march|on|in|at|for|than|combo|tween|span|dish)"
                      r"[- ]?\d+(\.\d+)?$", re.I)]
PREFIX_RX = re.compile(r"^(co|anti|non|one|two|cell|dual|semi|pre|post|self|multi|single|half|whole|real|double|"
                       r"triple|high|low|in|pro|re|sub|over|under|lipid|solid|fusion|charge|tumou?r|base|thin|"
                       r"core|proof|drug|fluid|ultra|target|well|time|dose|size|state|dna|ex|long|short)-", re.I)
SUFFIX_RX = re.compile(r"-(loaded|coated|modified|based|mediated|oriented|targeted|free|bearing|negative|positive|"
                       r"tumou?r|h|fold|like|specific|induced|label+ed|dependent|responsive|shell|stranded|"
                       r"barcoded|killing|phase|life|time)$", re.I)
STOPWORD_GLUE = ("of", "the", "and", "to", "as", "in", "on", "at", "for")

REFERENCE_RX = re.compile(r"lipofectamine|ultracruz|jetpei|invivofectamine|rnaimax|doxil|caelyx|abraxane|"
                          r"onivyde|myocet|marqibo", re.I)
NP_WORDS_RX = re.compile(r"nlg|nlp|\bnps?\b|\bncs?\b|lipo|cls?\b|sln|particle|some|micelle|vesicle|carrier", re.I)
BLANK_RX = re.compile(r"\bblank|\bempty\b|placebo|\bblk\b|unloaded|drug[- ]free|scrambl|\bscr\b", re.I)
FREE_RX = re.compile(r"^free\b|\bsolution\b|\bsuspension\b|^raw\b|\bfree\s+drug", re.I)

ROLE_ORDER = {"test": 0, "free_drug": 1, "probe": 2, "blank": 3, "control": 4, "reference": 5}
SOURCE_ORDER = {"paragraph": 0, "table": 1, "image": 2}
DLS_RX = re.compile(r"dls|hydrodynamic|z[- ]?ave|dynamic light", re.I)
TEM_RX = re.compile(r"\btem\b|\bsem\b|microscop|cryo", re.I)
NOT_FRESH_RX = re.compile(r"after|lyophil|freeze|stor|day\s*\d|week|month|serum|incubat", re.I)
SLOTS = ("a", "b", "c")


# ---------------------------------------------------------------------------
# small helpers
# ---------------------------------------------------------------------------

def name_of(entry: dict) -> Optional[str]:
    for k in NAME_KEYS:
        v = entry.get(k)
        if isinstance(v, str) and not is_unknown_sample(v):
            return v.strip()
    return None


def _plain_fkey(name: str) -> str:
    """base_name() drops a bracketed qualifier - 'tNLG (tumor-specific)' -> 'tNLG' - which is right,
    but it also dropped a bracketed DOSE, and that merged two arms of a dose-response experiment into
    one row: 'Free PTX (0.85 mg/Kg)' and 'Free PTX (8.54 mg/Kg)' became one row with
    dose_a = "0.85; 8.54" and a single tumour reduction, so the second arm's outcome was lost.
    These names come from the legend of a figure series; each is its own arm. The dose bracket is
    kept here, so the arms stay separate rows, and sample_relations gives each one
    parent_formulation + differs_by = 'dose'. merge_sources.base_name() is unchanged."""
    return norm_name(base_name_keeping_dose(name))


# Set by build_dataset() for the paper it is working on, from source.formulation_spellings.
# It is a module-level value because fkey() is called from eight places inside this file; it is
# overwritten at the top of every build_dataset() call, so one paper's map can never be used for
# another. merge_sources.py calls build_dataset() for one paper at a time.
_RESOLVER = None


def fkey(name: str) -> str:
    """norm_name(base_name(name)), with the paper's own spelling map folded in.

    norm_name keeps '+' but drops '-', so 'HIFU+PLip' and 'HIFU-PLip' used to be two rows. The
    extraction now writes the paper's alias map into source.formulation_spellings, built by regex
    over the paper's own text, so it is there even when the per-paper registry call fails."""
    # The route is part of the identity: 'AD-LP (iv.)' and 'AD-LP (it.)' are two arms with
    # two tumour curves. Neither path below can see it - the alias resolver and _plain_fkey both
    # strip brackets - so the tag is appended once, here, where the two paths converge. Every
    # other bracket (Pt(IV), (pH 5.0), (n=5)) still disappears: route_key() returns '' for them.
    base = _RESOLVER(name) if _RESOLVER is not None else _plain_fkey(name)
    return base + AN.route_key(name)


def is_cargo_name(n: str, drugs: Dict[str, str]) -> bool:
    return canon_drug(n) in drugs or bool(re.search(r"plasmid|sirna|mrna|\bdna\b|oligo", n, re.I))


def _from_text(entry: dict) -> str:
    """Short 'where from' for a CSV cell."""
    frm = entry.get("from")
    items = frm if isinstance(frm, list) else [frm] if frm else []
    parts = []
    for f in items:
        if not isinstance(f, dict):
            continue
        if "paragraph" in f:
            parts.append(f"paragraph {f['paragraph']} (p.{f.get('page')})")
        elif "table" in f:
            parts.append(f"Table {f.get('number') or f.get('table')}" + (f" row {f['row']}" if f.get("row") is not None else ""))
        elif "image" in f:
            parts.append(f"{f['image']}" + (f" / {f['series']}" if f.get("series") else ""))
    src = entry.get("source") or ""
    return "; ".join(parts) or src


def _paragraph_texts(entry: dict, texts: List[str]) -> List[str]:
    frm = entry.get("from")
    items = frm if isinstance(frm, list) else [frm] if frm else []
    out = []
    for f in items:
        if isinstance(f, dict) and isinstance(f.get("paragraph"), int) and 1 <= f["paragraph"] <= len(texts):
            out.append(texts[f["paragraph"] - 1])
    return out


def _mentions(name: str, texts: List[str]) -> int:
    b = base_name(name)
    if len(b) < 2:
        return 0
    pat = r"[\s\-/]*".join(re.escape(p) for p in re.split(r"[\s\-/]+", b) if p)
    rx = re.compile(r"(?<![A-Za-z0-9])" + pat + r"s?(?![A-Za-z0-9])", re.I)
    return sum(1 for t in texts if rx.search(t or ""))


def _spellings_in_text(name: str, texts: List[str]) -> List[str]:
    pat = r"[\s\-/]*".join(re.escape(p) for p in re.split(r"[\s\-/]+", name) if p)
    rx = re.compile(r"(?<![A-Za-z0-9])(" + pat + r")(?![A-Za-z0-9])", re.I)
    found = []
    for t in texts:
        found += rx.findall(t or "")
    return found


def _clean_spelling(s: str) -> str:
    """'TSL- LUP05' (PDF line break) -> 'TSL-LUP05'."""
    return re.sub(r"(?<=\w)-\s+(?=\w)", "-", s).strip()


def charge_of(z: float) -> str:
    return "negative" if z < -10 else "neutral" if z < 10 else "positive"


# ---------------------------------------------------------------------------
# 1. the drug set of the paper
# ---------------------------------------------------------------------------

def paper_drugs(snap: dict) -> Dict[str, str]:
    """canonical name -> display name of every real drug (cargo DB + LLM drugs, no dyes)."""
    drugs: Dict[str, str] = {}
    for c in snap.get("cargo") or []:
        if isinstance(c, dict) and c.get("cargo_name") and not is_dye(c["cargo_name"]):
            drugs.setdefault(canon_drug(c["cargo_name"]), c["cargo_name"])
    for entry in snap.get("cargos LLM") or []:
        if not isinstance(entry, dict):
            continue
        for name, info in entry.items():
            if not isinstance(info, dict) or is_dye(name):
                continue
            ok = info.get("source") == "CARGO_DB" or (info.get("is_drug") and info.get("category") not in NOT_A_DRUG_CATEGORIES)
            if ok and info.get("is_drug", True):
                for part in str(name).split(","):
                    if part.strip():
                        drugs.setdefault(canon_drug(part), part.strip())
    return drugs


def drugs_in_name(name: str, drugs: Dict[str, str]) -> List[str]:
    toks = [t for t in re.split(r"[\s\-/+()]+", name.lower()) if t]
    out = []
    for t in toks:
        c = ABBR.get(t, t)
        if c in drugs and c not in out:
            out.append(c)
    return out


# ---------------------------------------------------------------------------
# 2. candidate names + noise filters
# ---------------------------------------------------------------------------

def _list_only_reject(name: str, info: dict, drugs: Dict[str, str], texts: List[str],
                      value_keys: set, joined_text: str) -> Optional[str]:
    """Reason to reject a name that is ONLY in the 'formulations' list (None = keep)."""
    k = fkey(name)
    tms = [canon_drug(t) for t in (info.get("therapeutic_molecule") or []) if isinstance(t, str)]
    if PREFIX_RX.search(name):
        return "starts like an ordinary hyphenated word (co-, anti-, non-, ...)"
    if SUFFIX_RX.search(name):
        return "ends like an adjective (-loaded, -coated, -based, ...), not a formulation name"
    if any(rx.search(name) for rx in JUNK_RX):
        return "number with a unit or a word glued to a number (PDF artefact)"
    if EXCIPIENT_RX.search(name):
        return "lipid / excipient, not a formulation"
    for g in STOPWORD_GLUE:
        if k.startswith(g) and k[len(g):] in value_keys:
            return f"'{g}' glued to the formulation name {k[len(g):]}"
    # route-free comparison: 'adlp' is a prefix of 'adlpiv' but they are the same particle,
    # so the route variant must not make the plain name look like a fragment.
    longer = [v for v in value_keys if AN.route_free_key(v) != AN.route_free_key(k)
              and len(k) >= 3 and k in v]
    if longer:
        return f"fragment of a longer formulation name ({', '.join(sorted(longer))})"
    if tms and all(norm_name(t) == k for t in tms if t):
        return "the name is the cargo itself, not a formulation"
    spell = _spellings_in_text(name, texts)
    if not spell:
        return "not found in any paragraph"
    if all(re.fullmatch(r"[A-Z]?[a-z\-\s/]+", s) for s in spell):
        return "only written as an ordinary lower-case word in the text, not a formulation code"
    real = [t for t in tms if t in drugs]
    if not real:
        return "no real drug inside (only 'not extractable', excipients or dyes)"
    return None


def collect_candidates(snap: dict, texts: List[str], drugs: Dict[str, str]):
    """Returns (forms: key -> record, dropped: list)."""
    forms: "OrderedDict[str, dict]" = OrderedDict()
    dropped: List[dict] = []
    joined = "\n".join(texts)

    def add(name: str, origin: str):
        k = fkey(name)
        if not k:
            return None
        f = forms.setdefault(k, {"key": k, "spellings": Counter(), "origins": set(),
                                 "therapeutic_molecules": [], "load": []})
        f["spellings"][name] += 1
        f["origins"].add(origin)
        return f

    def reject_always(name: str) -> Optional[str]:
        if CELL_LINE_RX.match(name.replace(" ", "") if " " in name and "-" in name else name):
            return "cell line"
        if ANAESTHETIC_RX.match(name):
            return "anaesthetic, not a formulation"
        m = re.fullmatch(r"([A-Za-z]+)-([a-z]+)", name)
        if m and re.search(re.escape(m.group(1)) + r"-\s+" + re.escape(m.group(2)), joined, re.I):
            return "word split by a line break in the PDF"
        return None

    # names from values, doses, IC50
    for field in VALUE_FIELDS + ["dose_group", "ic50"]:
        for e in snap.get(field) or []:
            if not isinstance(e, dict):
                continue
            n = name_of(e) if field != "ic50" else (e.get("cargo/formulation") or name_of(e))
            if not isinstance(n, str) or is_unknown_sample(n):
                continue
            n = n.strip()
            if field in CARGO_NAMED_FIELDS and is_cargo_name(n, drugs):
                continue                                    # 'EE of siRNA' -> the cargo, handled when attaching
            why = reject_always(n)
            if why:
                dropped.append({"name": n, "found_in": field, "reason": why})
                continue
            f = add(n, field)
            raw = e.get("sample_raw")
            if f is not None and isinstance(raw, str) and raw.strip() and raw.strip() != n:
                f["spellings"][raw.strip()] += 0             # table spelling kept as an alias

    value_keys = set(forms)
    # names only from the 'formulations' list
    for group in snap.get("formulations") or []:
        if not isinstance(group, dict):
            continue
        for name, info in group.items():
            info = info if isinstance(info, dict) else {}
            k = fkey(name)
            if k in forms:
                f = forms[k]
            else:
                why = reject_always(name) or _list_only_reject(name, info, drugs, texts, value_keys, joined)
                if why:
                    if not any(d["name"] == name for d in dropped):
                        dropped.append({"name": name, "found_in": "formulations", "reason": why})
                    continue
                f = add(name, "formulations")
            f["spellings"][name] += 0                       # list spelling (UPPER CASE) only as fallback
            for t in info.get("therapeutic_molecule") or []:
                c = canon_drug(t)
                if c and c not in f["therapeutic_molecules"] and (c in drugs or is_dye(c)):
                    f["therapeutic_molecules"].append(c)
            if info.get("load") and info["load"] not in f["load"]:
                f["load"].append(info["load"])
    return forms, dropped


# ---------------------------------------------------------------------------
# 3. names, roles, main
# ---------------------------------------------------------------------------

def display_name(f: dict, texts: List[str]) -> str:
    sp = [s for s, n in f["spellings"].most_common() if n > 0] or list(f["spellings"])
    sp = [_clean_spelling(s) for s in sp]
    best = sp[0]
    if best.isupper():
        found = Counter(_spellings_in_text(best, texts))
        if found:
            best = found.most_common(1)[0][0]
    return _clean_spelling(best)


def assign_role(f: dict, drugs: Dict[str, str]) -> None:
    names = list(f["spellings"])
    name = f["name"]
    all_text = " | ".join(names)
    real = [d for d in f["therapeutic_molecules"] if d in drugs]
    dyes = [d for d in f["therapeutic_molecules"] if is_dye(d)]
    tokens = [t for t in re.split(r"[\s\-/+()]+", name.lower()) if t]
    if REFERENCE_RX.search(all_text):
        f["role"], f["role_why"] = "reference", "commercial / clinical reference product"
    elif CONTROL_RX.search(all_text) and not NP_WORDS_RX.search(all_text):
        f["role"], f["role_why"] = "control", "control word (PBS / saline / control / vehicle ...) and no nanoparticle word"
    elif BLANK_RX.search(all_text) or "unloaded" in f["load"]:
        f["role"], f["role_why"] = "blank", "blank / empty / placebo / unloaded / scrambled payload"
    elif dyes and not real and not drugs_in_name(name, drugs):
        f["role"], f["role_why"] = "probe", f"only a dye inside ({', '.join(dyes)}): imaging / biodistribution formulation"
    elif FREE_RX.search(name) or (tokens and all(ABBR.get(t, t) in drugs or t in ("raw", "free") for t in tokens)):
        f["role"], f["role_why"] = "free_drug", "'free' / solution / suspension, or the name is only the drug"
    else:
        f["role"], f["role_why"] = "test", "nanoparticle formulation (no control / blank / free-drug / reference word)"
    for d in drugs_in_name(name, drugs):
        if d not in f["therapeutic_molecules"]:
            f["therapeutic_molecules"].append(d)


def merge_free_drugs(forms: "OrderedDict[str, dict]") -> None:
    """'BN', 'raw BN', 'BN suspension' -> one free_drug formulation."""
    by_drug: Dict[str, str] = {}
    for k in list(forms):
        f = forms[k]
        tm = [d for d in f["therapeutic_molecules"] if not is_dye(d)]
        if f["role"] != "free_drug" or len(tm) != 1:
            continue
        if tm[0] in by_drug:
            keep = forms[by_drug[tm[0]]]
            keep["spellings"].update(f["spellings"])
            keep["origins"] |= f["origins"]
            keep.setdefault("merged_keys", []).append(k)
            del forms[k]
        else:
            by_drug[tm[0]] = k


def paper_categories(snap: dict) -> Dict[str, str]:
    """canonical drug -> category (antimetabolite, taxane ...), for 'combination chemotherapy'."""
    cats: Dict[str, str] = {}
    for c in snap.get("cargo") or []:
        if isinstance(c, dict) and c.get("cargo_name") and c.get("category"):
            cats.setdefault(canon_drug(c["cargo_name"]), c["category"])
    for entry in snap.get("cargos LLM") or []:
        if isinstance(entry, dict):
            for name, info in entry.items():
                if isinstance(info, dict) and info.get("category"):
                    cats.setdefault(canon_drug(name), info["category"])
    return cats


# ---------------------------------------------------------------------------
# 4. attach values (parsed once, unit-converted, flagged, with an id)
# ---------------------------------------------------------------------------

def _value_record(field: str, e: dict, how: str, texts: List[str]) -> dict:
    raw = e.get("value", e.get("percent"))
    p = parse_value(raw)
    if p["sd"] is None and as_number(e.get("sd")) is not None:
        p["sd"] = abs(as_number(e.get("sd")))
    if e.get("min") is not None and e.get("max") is not None and p["value"] is None:
        p.update(operator="range", min=float(e["min"]), max=float(e["max"]))
    unit_field = "ic50" if field == "ic50" else field
    unit, factor, unit_note = normalize_unit(unit_field, e.get("unit"))
    p = apply_unit(p, factor)
    flags = list(e.get("flags") or [])
    for fl in plausibility_flags(field, p, unit):
        if fl not in flags:
            flags.append(fl)
    if e.get("source", "paragraph") == "paragraph":
        cf = citation_flag(p, _paragraph_texts(e, texts))
        if cf and cf not in flags:
            flags.append(cf)
    for w in e.get("warnings") or []:
        if w not in flags:
            flags.append(w)
    rec = {"id": None, "field": field, **p, "text": text_of(p), "unit": unit, "unit_raw": e.get("unit"),
           "unit_note": unit_note, "source": e.get("source"), "from": e.get("from"), "from_text": _from_text(e),
           "attached": how, "flags": flags}
    for k in ("size_type", "condition", "state", "comparasion", "organ", "time", "sample_condition",
              "row_context", "calculation", "therapeutic_molecule", "schedule", "cell_line", "nature", "is_control"):
        if e.get(k) not in (None, "", [], {}):
            rec[k] = e[k]
    if e.get("context") and not rec.get("row_context"):
        rec["row_context"] = e["context"]
    if field == "biodistribution":
        rec["organ"] = organ_of(e) or e.get("organ")
        t = time_of(e)
        if t is not None:
            rec["time_h"] = t
    return rec


def attach_values(snap: dict, forms: "OrderedDict[str, dict]", main_key: Optional[str],
                  drugs: Dict[str, str], texts: List[str], paper_id: Optional[str]) -> List[dict]:
    unassigned: List[dict] = []
    alias = {}
    for k, f in forms.items():
        alias[k] = k
        for mk in f.get("merged_keys", []):
            alias[mk] = k
        f["values"] = {}
    counter = Counter()

    def put(k, field, rec):
        counter[(k, field)] += 1
        rec["id"] = f"{paper_id}::{k}::{field}::{counter[(k, field)]}"
        forms[k]["values"].setdefault(field, []).append(rec)

    def lose(rec):
        counter[("unassigned", rec["field"])] += 1
        rec["id"] = f"{paper_id}::unassigned::{rec['field']}::{counter[('unassigned', rec['field'])]}"
        unassigned.append(rec)

    for field in VALUE_FIELDS + ["ic50", "bioconjugation_nature"]:
        for e in snap.get(field) or []:
            if not isinstance(e, dict):
                continue
            n = e.get("cargo/formulation") if field == "ic50" else name_of(e)
            n = n.strip() if isinstance(n, str) and not is_unknown_sample(n) else None
            k = alias.get(fkey(n)) if n else None
            if field == "bioconjugation_nature" and not e.get("nature"):
                continue
            rec = _value_record(field, e, "by name" if k else "", texts)
            if k:
                put(k, field, rec)
            elif field in UNNAMED_TO_MAIN and main_key and (n is None or (field in CARGO_NAMED_FIELDS
                                                                          and is_cargo_name(n, drugs))):
                rec["attached"] = ("assumed: main formulation (no formulation name in the text)" if n is None else
                                   f"assumed: main formulation ('{n}' is the cargo, not a formulation)")
                put(main_key, field, rec)
            else:
                rec["reason"] = ("no formulation name" if n is None else f"'{n}' is not a kept formulation")
                rec["sample_code"] = n
                lose(rec)

    # doses
    for e in snap.get("dose_group") or []:
        if not isinstance(e, dict):
            continue
        rec = _value_record("dose_group", e, "by name", texts)
        rec["drug"] = canon_drug(e.get("therapeutic_molecule"))
        if e.get("converted") and "/kg" not in str(e.get("original_unit") or "/kg"):
            rec["reason"] = f"in-vitro amount ({e.get('original_value')} {e.get('original_unit')}) converted to mg/kg: not an animal dose"
            lose(rec)
            continue
        n = name_of(e)
        k = alias.get(fkey(n)) if n else None
        if k:
            put(k, "dose_group", rec)
            continue
        drug = rec["drug"]
        if n is None and drug:
            frees = [kk for kk, f in forms.items() if f["role"] == "free_drug"
                     and [d for d in f["therapeutic_molecules"] if not is_dye(d)] == [drug]]
            carriers = [kk for kk, f in forms.items() if drug in f["therapeutic_molecules"]]
            if len(frees) == 1:
                rec["attached"] = f"by drug: the only free-drug group with {drug}"
                put(frees[0], "dose_group", rec)
                continue
            if len(carriers) == 1:
                rec["attached"] = f"by drug: the only formulation that carries {drug}"
                put(carriers[0], "dose_group", rec)
                continue
            if not carriers:
                name = f"{drug_label(drug, drugs)} (free)"
                k = fkey(name)
                forms[k] = {"key": k, "spellings": Counter({name: 1}), "origins": {"dose_group"}, "name": name,
                            "therapeutic_molecules": [drug], "load": [], "values": {}, "role": "free_drug",
                            "role_why": "created: a dose of the drug with no formulation name, and no formulation "
                                        "of the paper carries it, so it was given on its own"}
                rec["attached"] = "by drug: new free-drug group"
                put(k, "dose_group", rec)
                continue
            rec["reason"] = f"no formulation name and {len(carriers)} formulations carry {drug}"
        else:
            rec["reason"] = "no formulation name and no drug" if n is None else f"'{n}' is not a kept formulation"
        rec["sample_code"] = n
        lose(rec)

    # the drugs a formulation is dosed with are drugs it carries ('free Combo' 18 mg/kg GEM + 6 mg/kg DTX)
    for f in forms.values():
        for r in f["values"].get("dose_group", []):
            d = r.get("drug")
            if d and d in drugs and d not in f["therapeutic_molecules"] and f["role"] in ("test", "free_drug"):
                f["therapeutic_molecules"].append(d)
        f["therapeutic_molecules"] = drop_contained_names(f["therapeutic_molecules"])
    return unassigned


# ---------------------------------------------------------------------------
# 5. primary values
# ---------------------------------------------------------------------------

def _rank(rec: dict, field: str):
    ctx = " ".join(str(rec.get(k) or "") for k in ("size_type", "condition", "state", "sample_condition", "row_context"))
    exact = rec["value"] is not None and rec["operator"] in (None, "~")
    dls = bool(DLS_RX.search(ctx)) if field == "size_nm" else False
    tem = bool(TEM_RX.search(ctx)) if field == "size_nm" else False
    fresh = not NOT_FRESH_RX.search(ctx)
    return (bool(rec.get("flags")), tem, not dls, not fresh, not exact, rec["attached"].startswith("assumed"),
            rec["sd"] is None, SOURCE_ORDER.get(rec["source"], 3))


def primary(recs: List[dict], field: str) -> Optional[dict]:
    if not recs:
        return None
    return sorted(recs, key=lambda r: _rank(r, field))[0]


def _slot_molecules(f: dict) -> List[str]:
    """Molecules of the a/b/c slots: the drugs; for a probe (only a dye inside) the dye."""
    real = [d for d in f["therapeutic_molecules"] if not is_dye(d)]
    return real or [d for d in f["therapeutic_molecules"] if is_dye(d)]


def _num_text(x: float) -> str:
    return f"{x:g}"


def _dose_slots(f: dict, drugs: Dict[str, str]) -> Dict[str, Any]:
    """dose_a_mg_kg is the dose of therapeutic_molecule_a (same slot = same drug); dose levels '5; 10'."""
    real = [d for d in f["therapeutic_molecules"] if not is_dye(d)]
    dyes = [d for d in f["therapeutic_molecules"] if is_dye(d)]
    slot_mols = _slot_molecules(f)
    groups: "OrderedDict[str, List[dict]]" = OrderedDict((d, []) for d in slot_mols)
    def tok(x):
        return set(re.split(r"[\s\-/]+", x.lower()))
    for r in DLR.keep_doses(f, drugs):     # a control/blank cannot carry a drug dose
        d = r.get("drug")
        if d and d not in groups:      # 'crispr plasmid' is the formulation's 'lcn2 crispr knockout plasmid'
            wider = [m for m in real + dyes if tok(d) < tok(m)]
            if len(wider) == 1:
                r["drug_matched"] = f"'{d}' read as '{wider[0]}' (same cargo, shorter name)"
                d = wider[0]
        if not d:
            d = real[0] if len(real) == 1 else dyes[0] if (not real and len(dyes) == 1) else "unspecified"
            r.setdefault("flags", [])
            if d != "unspecified":
                r["drug_assumed"] = f"no drug written: the formulation carries only {drug_label(d, drugs)}"
        groups.setdefault(d, []).append(r)
    out: Dict[str, Any] = {}
    others = []
    for d, rs in groups.items():
        if not rs:
            continue
        i = slot_mols.index(d) if d in slot_mols else 99
        # same value written twice (once with schedule, once without) -> one dose
        seen: "OrderedDict[tuple, dict]" = OrderedDict()
        for r in rs:
            key = (r.get("value"), r.get("min"), r.get("max"), r.get("unit"))
            if key in seen:
                if not seen[key].get("schedule") and r.get("schedule"):
                    seen[key] = r
                continue
            seen[key] = r
        uniq = list(seen.values())
        label = drug_label(d, drugs) if d != "unspecified" else "unspecified"
        text = "; ".join(f"{r['text']} {r.get('unit') or ''}".strip() + (f" ({r['schedule']})" if r.get("schedule") else "")
                         for r in uniq)
        nums = {r["value"] for r in uniq if r.get("value") is not None and r.get("unit") == "mg/kg"}
        mgkg = [r for r in uniq if r.get("unit") == "mg/kg" and (r.get("value") is not None or r.get("operator"))]
        if i < len(SLOTS) and len(mgkg) == len(uniq):
            s = SLOTS[i]
            out[f"dose_{s}_mg_kg"] = "; ".join(r["text"] for r in uniq)
            out[f"dose_{s}_schedule"] = "; ".join(dict.fromkeys(r["schedule"] for r in uniq if r.get("schedule"))) or None
            out[f"dose_{s}_id"] = "; ".join(r["id"] for r in uniq)
        else:
            others.append(f"{label}: {text}")       # drug not in the a/b/c slots, or not in mg/kg
    out["dose_other"] = " | ".join(others) or None
    return out


ORGAN_ORDER = ["liver", "spleen", "kidney", "lung", "heart", "blood", "brain", "intestine", "stomach", "muscle",
               "bone", "skin", "thyroid", "pancreas", "lymph node"]


def _bio_unit_pref(recs):
    # the unit covering the MOST ORGANS, %ID/g then %ID winning ties. One unit per formulation,
    # never mixed - that invariant is unchanged; what changes is that an instrument unit is now
    # allowed to be the one, instead of the columns being left empty.
    return BU.choose_biodist_unit(recs)


def _latest(rs: List[dict]) -> dict:
    """LATEST time point (no time = oldest); ties: paragraph > table > image."""
    return max(rs, key=lambda r: (r["time_h"] if r.get("time_h") is not None else -1, -SOURCE_ORDER.get(r["source"], 3)))


def _times(rs: List[dict]) -> str:
    return "; ".join(f"{('%gh' % r['time_h']) if r.get('time_h') is not None else 'time?'}: {r['text']}"
                     for r in sorted(rs, key=lambda r: r.get("time_h") if r.get("time_h") is not None else -1))


def _bio_slots(recs: List[dict]) -> Dict[str, Any]:
    """Tumour + off-target organs, ONE unit for the whole formulation (%ID/g if reported, else %ID; never mixed),
    the value at the LATEST time point (1h: 8.12; 2h: 11.33; 4h: 11.52 -> 11.52), every time in *_all_times."""
    # instrument units are allowed here; _bio_unit_pref picks which single one is used
    ok = [r for r in recs if r.get("value") is not None and not r.get("flags")
          and r.get("unit") and r.get("organ")]
    unit = _bio_unit_pref(ok)
    ok = [r for r in ok if r.get("unit") == unit]
    out: Dict[str, Any] = {}
    tum = [r for r in ok if str(r["organ"]).lower().startswith("tum")]
    if tum:
        t = _latest(tum)
        out.update(biodist_tumour_value=t["value"], biodist_tumour_unit=unit, biodist_tumour_time_h=t.get("time_h"),
                   biodist_tumour_all_times=_times(tum), biodist_tumour_id=t["id"])
    organs: "OrderedDict[str, List[dict]]" = OrderedDict()
    for r in sorted((r for r in ok if not str(r["organ"]).lower().startswith("tum")),
                    key=lambda r: (ORGAN_ORDER.index(r["organ"]) if r["organ"] in ORGAN_ORDER else 99, r["organ"])):
        organs.setdefault(r["organ"], []).append(r)
    other = []
    for i, (organ, rs) in enumerate(organs.items(), start=1):
        pick = _latest(rs)
        if i <= 8:
            out.update({f"biodist_offtarget_{i}_organ": organ, f"biodist_offtarget_{i}_value": pick["value"],
                        f"biodist_offtarget_{i}_unit": unit, f"biodist_offtarget_{i}_time_h": pick.get("time_h"),
                        f"biodist_offtarget_{i}_all_times": _times(rs), f"biodist_offtarget_{i}_id": pick["id"]})
        else:
            other.append(f"{organ}: {_times(rs)} {unit}")
    out["biodist_offtarget_other"] = " | ".join(other) or None
    return out


def _latest_volume(recs: List[dict]) -> Optional[dict]:
    """LATEST absolute tumour volume in mm³ (text, table or figure, incl. volumes calculated with V0).
    Ties: paragraph > table > image."""
    vols = [r for r in recs if r.get("unit") == "mm³" and r.get("value") is not None
            and str(r.get("comparasion") or "absolute").lower() == "absolute"]
    if not vols:
        return None
    return max(vols, key=lambda r: (time_days(r) if time_days(r) is not None else -1, -SOURCE_ORDER.get(r["source"], 3)))


def _calc_text(r: Optional[dict]) -> Optional[str]:
    if not r:
        return None
    c = r.get("calculation")
    if isinstance(c, dict):
        return " ; ".join(str(x) for x in (c.get("equation"), c.get("with_numbers")) if x)
    return str(c) if c else None


def _row(paper, f, main_key, pf, v0, drugs) -> dict:
    vals = f["values"]
    real = [d for d in f["therapeutic_molecules"] if not is_dye(d)]
    dyes = [d for d in f["therapeutic_molecules"] if is_dye(d)]
    labels = [drug_label(d, drugs) for d in _slot_molecules(f)]
    size = primary([r for r in vals.get("size_nm", []) if not TEM_RX.search(str(r.get("size_type") or ""))]
                   or vals.get("size_nm", []), "size_nm")
    tem = next((r for r in vals.get("size_nm", []) if TEM_RX.search(str(r.get("size_type") or ""))), None)
    pdi = primary(vals.get("pdi", []), "pdi")
    zeta = primary(vals.get("zeta_potential_mv", []), "zeta_potential_mv")
    ee = primary(vals.get("encapsulation_efficiency_pct", []), "encapsulation_efficiency_pct")
    dl = primary(vals.get("drug_loading_pct", []), "drug_loading_pct")
    tr = primary(vals.get("tumor_reduction", []), "tumor_reduction")
    tr_rep = primary([r for r in vals.get("tumor_reduction", []) if r.get("source") in ("paragraph", "table")], "tumor_reduction")
    tr_calc = primary([r for r in vals.get("tumor_reduction", []) if r.get("source") == "image"], "tumor_reduction")
    last_vol = _latest_volume(vals.get("tumor_size_or_volume", []))
    changes = [r for r in vals.get("tumor_size_or_volume", []) if str(r.get("comparasion") or "").lower() in ("increase", "decrease")]
    ic = primary(vals.get("ic50", []), "ic50")
    bio = vals.get("biodistribution", [])

    def g(r, k):
        return r.get(k) if r else None

    def top(field, key="value"):
        x = pf.get(field) or {}
        return x.get(key)

    dose_columns = _dose_slots(f, drugs)   # before `flags`: it records the doses it removed
    flags = [f"{r['field']} {r.get('text')}: {fl}" for recs in vals.values() for r in recs for fl in r.get("flags") or []]
    flags += list(f.get("dose_dropped") or [])
    flags += [x for x in (f.get("new_flags") or []) if x not in flags]
    flags += [x for x in formulation_dose_flags(f.get("own_doses") or []) if x not in flags]
    row = {
        **new_field_columns(f),
        **formulation_dose_columns(f.get("own_doses") or []),
        "paper": paper, "formulation": f["name"],
        "aliases": "; ".join(s for s in f["spellings"] if _clean_spelling(s) != f["name"]) or None,
        "role": f["role"], "role_why": f["role_why"], "is_main": f["key"] == main_key,
        "administration_route": AN.route_in_name(f["name"]),
        "paragraph_mentions": f.get("mentions", 0), "load": "; ".join(map(str, f["load"])) or None,
        "imaging_agent": "; ".join(drug_label(d) for d in dyes) or None,
        "combination": PF.combination_of(f, drugs, f.get("_categories", {})),
        "size_nm": g(size, "value"), "size_sd": g(size, "sd"), "size_operator": g(size, "operator"),
        "size_min": g(size, "min"), "size_max": g(size, "max"), "size_text": g(size, "text"),
        "size_type": g(size, "size_type"), "size_n_values": len(vals.get("size_nm", [])),
        "size_attached": g(size, "attached"), "size_id": g(size, "id"),
        "size_category": category(size, SIZE_BINS) if size else None,
        "pdi_category": category(pdi, PDI_BINS) if pdi else None,
        "size_tem_nm": g(tem, "value"), "size_tem_text": g(tem, "text"), "size_tem_id": g(tem, "id"),
        "pdi": g(pdi, "value"), "pdi_operator": g(pdi, "operator"), "pdi_max": g(pdi, "max"), "pdi_text": g(pdi, "text"),
        "pdi_attached": g(pdi, "attached"), "pdi_id": g(pdi, "id"),
        "zeta_mv": g(zeta, "value"), "zeta_sd": g(zeta, "sd"), "zeta_text": g(zeta, "text"),
        "zeta_attached": g(zeta, "attached"), "zeta_id": g(zeta, "id"),
        "charge_group": charge_of(zeta["value"]) if zeta and zeta.get("value") is not None else None,
        "ee_pct": g(ee, "value"), "ee_min": g(ee, "min"), "ee_max": g(ee, "max"), "ee_text": g(ee, "text"),
        "ee_attached": g(ee, "attached"), "ee_id": g(ee, "id"),
        "dl_pct": g(dl, "value"), "dl_text": g(dl, "text"), "dl_attached": g(dl, "attached"), "dl_id": g(dl, "id"),
        "bioconjugation": "; ".join(sorted({str(r.get("nature")) for r in vals.get("bioconjugation_nature", []) if r.get("nature")})) or None,
        # set by coating_assign.assign_coating() from the formulation's own name; see that module
        # for why this is per formulation and not a paper field.
        "coating": f.get("coating"),
        "ligand_target": f.get("ligand_target"),
        "tumour_reduction_pct": g(tr, "value"), "tumour_reduction_text": g(tr, "text"),
        "tumour_reduction_source": g(tr, "from_text"), "tumour_reduction_id": g(tr, "id"),
        "tumour_reduction_reported_pct": g(tr_rep, "value"), "tumour_reduction_reported_id": g(tr_rep, "id"),
        "tumour_reduction_calculated_pct": g(tr_calc, "value"), "tumour_reduction_calculated_how": _calc_text(tr_calc),
        "tumour_reduction_calculated_id": g(tr_calc, "id"),
        "final_tumour_volume_mm3": g(last_vol, "value"),
        "final_tumour_volume_text": (f"{last_vol['text']} mm³" if last_vol else None),
        "final_tumour_volume_when": (str(last_vol.get("time") if last_vol.get("time") is not None else last_vol.get("state") or "")
                                     or None) if last_vol else None,
        "final_tumour_volume_time_days": time_days(last_vol) if last_vol else None,
        "final_tumour_volume_source": g(last_vol, "from_text"),
        "final_tumour_volume_how": (_calc_text(last_vol) or "measured value") if last_vol else None,
        "final_tumour_volume_id": g(last_vol, "id"),
        "tumour_volume_change_text": "; ".join(f"{r['comparasion']} of {r['text']} {r.get('unit') or ''}".strip()
                                               for r in changes) or None,
        "ic50": g(ic, "value"), "ic50_unit": g(ic, "unit"), "ic50_cell_line": g(ic, "cell_line"), "ic50_id": g(ic, "id"),
        "biodistribution_n_values": len(bio),
        "flags": " | ".join(dict.fromkeys(flags)) or None, "n_flags": len(flags),
        "paper_type": top("type"), "paper_subtype": top("subtype"),
        "paper_lipid_composition": top("lipid_composition"), "paper_lipid_ratio": top("lipid_composition", "ratio"),
        "paper_lipid_ratio_type": top("lipid_composition", "ratio_type"),
        "paper_lipid_composition_pct": top("lipid_composition", "pct_text"),
        "paper_lipid_composition_confidence": top("lipid_composition", "confidence"),
        "paper_peg_coat": top("peg_coat"), "paper_targeting_type": top("targeting_type"),
        "paper_route": top("route"), "paper_route_subtype": top("route_subtype"),
        "paper_tumor_model": top("tumor_model"), "paper_immune_status": top("immune_status"),
        "paper_cancer_type": top("cancer_type"), "paper_breast_cancer_subtype": top("breast_cancer_subtype"),
        "paper_study_strategy": top("study_strategy"), "paper_therapy": top("therapy"),
        "paper_therapy_all": "; ".join(top("therapy", "all") or []) or None,
        "paper_combined_therapy": top("combined_therapy"),
    }
    for i, s in enumerate(SLOTS):
        row[f"therapeutic_molecule_{s}"] = labels[i] if i < len(labels) else None
    row.update(dose_columns)
    row.update(_bio_slots(bio))
    for i, m in enumerate((top("imaging", "all") or [])[:len(SLOTS)]):
        row[f"imaging_{SLOTS[i]}"] = m
    if v0 and v0.get("value") is not None:
        u, factor, _ = normalize_unit("tumor_size_or_volume", v0.get("unit"))
        row["initial_tumour_volume_mm3"] = v0["value"] * factor if u == "mm³" else None
        rules = {1: "text: initial volume of all groups", 2: "figure: first point of the control curve",
                 3: "text: control group volume"}
        row["initial_tumour_volume_rule"] = rules.get(v0.get("rule"), f"rule {v0.get('rule')}")
    return validate_row(clean_row(row))


# ---------------------------------------------------------------------------
# main entry
# ---------------------------------------------------------------------------

def build_dataset(snapshot: dict, texts: List[str], paper_id: Optional[str], v0: Optional[dict] = None,
                  other_fields: Optional[dict] = None, source: Optional[dict] = None) -> dict:
    global _RESOLVER
    _RESOLVER = AliasResolver(source, _plain_fkey)
    snap = snapshot
    drugs = paper_drugs(snap)
    cats = paper_categories(snap)
    forms, dropped = collect_candidates(snap, texts, drugs)
    for f in forms.values():
        f["name"] = display_name(f, texts)
        assign_role(f, drugs)
    merge_free_drugs(forms)
    for f in forms.values():
        f["mentions"] = max(_mentions(s, texts) for s in f["spellings"])
        if f["role"] == "free_drug" and not FREE_RX.search(f["name"]):     # 'GEM' + 'free GEM' -> 'free GEM'
            free = [_clean_spelling(s) for s in f["spellings"] if FREE_RX.search(s)]
            if free:
                f["name"] = free[0]

    tests = [f for f in forms.values() if f["role"] == "test"]
    nvals = {k: sum(1 for fld in VALUE_FIELDS for e in snap.get(fld) or []
                    if isinstance(e, dict) and name_of(e) and fkey(name_of(e)) == k) for k in forms}
    main = max(tests, key=lambda f: main_sort_key(f, nvals), default=None)
    main_key = main["key"] if main else None
    unassigned = attach_values(snap, forms, main_key, drugs, texts, paper_id)
    unplaced_new = attach_new_fields(snap, forms, main_key, paper_id, fkey)
    derived_relations = derive_relations(forms, paper_id, fkey)
    name_doses_added = attach_name_doses(forms, drugs, paper_id, canon_drug, drug_label)
    # A dose whose "drug" is a formulation of this paper is an amount of particle, not of a drug.
    # Runs AFTER attach_name_doses so a dose read out of a sample name is considered too.
    _form_names = [x.get("name") for x in forms.values() if x.get("name")]
    for _f in forms.values():
        _f["own_doses"] = split_own_doses(_f, _form_names, drugs)
    for f in forms.values():
        f.setdefault("mentions", max(_mentions(s, texts) for s in f["spellings"]))
        f["_categories"] = cats

    ordered = sorted(forms.values(), key=lambda f: (f["key"] != main_key, ROLE_ORDER.get(f["role"], 9), -f["mentions"]))
    pf = PF.resolve(other_fields or {}, texts, ordered, main, drugs, cats)

    # Each formulation's own coating, from its name and its sample_difference record, kept to the
    # coatings this paper actually mentions. Must run before _row(), which reads f["coating"].
    try:
        from coating_assign import assign_coating
        _pc = pf.get("coating") if isinstance(pf, dict) else None
        if isinstance(_pc, dict):
            _pc = _pc.get("value")
        assign_coating({f["key"]: f for f in ordered},
                       [c.strip() for c in str(_pc or "").split(";") if c.strip()])
    except ImportError:
        pass

    # 'PAC-loaded liposome' + 'PAC liposome' -> one row, but only when role, name shape and
    # every measured value agree. `folded_rows` records the refusals too, with the reason.
    # The fold runs BEFORE the status pass on purpose: a row that gains a tumour reduction from
    # its twin must have its status computed against the merged cells, once. Folding afterwards
    # would leave the old 'no value anywhere' flag text sitting on a row that now has values.
    rows, folded_rows = DF.fold_descriptor_rows(
        [_row(paper_id, f, main_key, pf, v0, drugs) for f in ordered])
    # A route arm is the same particle as its bare parent, so it inherits the parent's
    # characterisation and the parent row goes away. Then the rows invented from a nameless
    # dose go, and the status pass runs on what is left - so 'paper_has_no_values' is decided
    # against the real rows. The two flag passes run last; they only add text.
    rows, route_parents = RP.fill_route_arms(rows)
    # A fluorescent batch of a particle that already has its own row: the biodistribution and
    # the dye move onto the parent and the twin goes. After fill_route_arms so an arm is already
    # whole, before drop_invented_rows so a folded twin is not judged separately.
    rows, dye_twins = LF.fold_dye_twins(rows)
    # 'conventional undecorated liposome' is 'undecorated liposome'; 'liposomes' and 'dual
    # antibodies' name no particular sample, so their values go to the main formulation the way
    # any unnamed value does; and a paper has one control group however many names it uses.
    rows, filler_dupes = MQ.merge_filler_duplicates(rows)
    rows, generic_names = MQ.absorb_generic_names(rows)
    rows, merged_controls = MQ.merge_controls(rows)
    rows, invented_rows = MQ.drop_invented_rows(rows)
    # 'adlp' is inside 'hadlp' and inside 'adlpalg': the paper puts the difference in the
    # name, so the parent and the difference can be read from it. Only fills these three columns
    # where they are still empty, so anything the extraction found itself wins.
    parent_links = PL.derive_parents(rows, list(drugs or ()))
    rows = mark_row_status(rows)
    # A row with no size, PDI, zeta, EE, dose, reduction, volume, IC50, biodistribution or ligand
    # density records nothing. After mark_row_status so each dropped row's status is reported
    # with it; a paper whose rows are ALL empty keeps them, flagged, rather than disappearing.
    rows, empty_rows = MQ.drop_empty_rows(rows)
    quality_flags = (MQ.flag_impossible_lipids(rows) + MQ.flag_model_contradiction(rows)
                     + BU.flag_instrument_biodist_unit(rows))
    formulations, trace = [], {}
    for f in ordered:
        for recs in f["values"].values():
            for r in recs:
                trace[r["id"]] = {"formulation": f["name"], **r}
        formulations.append({
            "name": f["name"], "aliases": [s for s in f["spellings"] if _clean_spelling(s) != f["name"]], "role": f["role"],
            "role_why": f["role_why"], "is_main": f["key"] == main_key, "paragraph_mentions": f["mentions"],
            "found_in": sorted(f["origins"]),
            "therapeutic_molecules": [drug_label(d, drugs) for d in f["therapeutic_molecules"]],
            "combination": PF.combination_of(f, drugs, cats), "load": f["load"],
            "new_fields": {k: v["cols"] for k, v in (f.get("new") or {}).items()},
            "values": f["values"],
            "primary": {fld: (primary(f["values"].get(fld, []), fld) or {}).get("id") for fld in VALUE_FIELDS + ["ic50"]
                        if f["values"].get(fld)},
        })
    for r in unassigned:
        trace[r["id"]] = {"formulation": None, **r}
    return {
        "paper": paper_id,
        "main_formulation": {"name": main["name"] if main else None,
                             "rule": "test-role formulation mentioned in the most paragraphs (tie: most values)"},
        "paper_drugs": [drug_label(d, drugs) for d in drugs],
        "paper_fields": pf,
        "V0": v0,
        "formulations": formulations,
        "rows": rows,
        "trace": trace,
        "dropped_names": dropped,
        "route_parents": route_parents,
        "invented_rows": invented_rows,
        "filler_dupes": filler_dupes,
        "generic_names": generic_names,
        "merged_controls": merged_controls,
        "empty_rows": empty_rows,
        "dye_twins": dye_twins,
        "quality_flags": quality_flags,
        "folded_rows": folded_rows,
        "unassigned": unassigned,
        "unplaced_new_fields": unplaced_new,
        "derived_relations": derived_relations,
        "doses_from_names": name_doses_added,
        "formulation_doses": [{"formulation": x.get("name"),
                               "doses": [{"value": r.get("value"), "unit": r.get("unit"),
                                          "named": r.get("_formulation_dosed")}
                                         for r in (x.get("own_doses") or [])]}
                              for x in forms.values() if x.get("own_doses")],
        "folded_spellings": _RESOLVER.merged_pairs() if _RESOLVER else [],
        "ambiguous_spellings": _RESOLVER.ambiguous if _RESOLVER else [],
    }
