"""
arm_names.py
============
Two name patterns that decide whether two figure series are the SAME experimental arm.

1. A ROUTE in a bracket - 'AD-LP (iv.)' vs 'AD-LP (it.)'
   Different arms. merge_sources.NameResolver.resolve() falls back to base_name(), which strips the
   bracket, so both become 'AD-LP'; coverage_key() then calls the second a duplicate and fill_field()
   DROPS it. In 10.1016_j.ijpharm.2023.122822 that silently deleted two of the paper's six treatment
   arms - AD-LP (it.) at 1500 mm³ / 21.05 % and HAD-LP (it.) at 1250 mm³ / 34.21 % - and they appear
   nowhere in the dataset, not even in `aliases`. Only _merge_report.skipped records them.

   THE DANGEROUS PART: most bracket-after-name hits in the 6,246-row dataset are OXIDATION STATES,
   not routes - 'OXA(IV)-C8LIP', 'Lipo@Nir/Pt(IV)C18'. Platinum(IV) is not intravenous. So a route
   is recognised only when it carries dots (i.v., iv., i.t., s.c., p.o.) or is a whole word
   (oral, intravenous, intratumoral, subcutaneous, intraperitoneal, topical). A bare roman numeral
   in brackets is NEVER a route.

2. A LOADING DESCRIPTOR - 'DOX-loaded PEG-lipo' vs 'DOX-PEG-lipo'
   The SAME arm, written two ways, and today two rows. Measured: 14 rows across 11 papers
   ('PAC liposome'/'PAC-loaded liposome', 'Gd-liposomes'/'Gd-loaded liposomes'). It costs the pairing
   the schema is built for: in 10.7150_thno.80857 the text reduction (56.8 %) and the figure
   reduction (49.06 %) for the same sample land in two different rows instead of
   tumour_reduction_reported_pct and tumour_reduction_calculated_pct of one.

So: routes SPLIT a name into two arms, descriptors JOIN two names into one.
"""

import re
from typing import Any, List, Optional, Tuple

# A route abbreviation must carry AT LEAST ONE DOT - that single requirement is what keeps a bare
# roman numeral out. Two shapes are allowed:
#   trailing dot      iv.  it.  i.v.  i.t.  sc.  s.c.  po.  p.o.
#   internal dot only i.v  i.t  s.c  p.o
# 'IV' has no dot in either position, so Pt(IV) and OXA(IV) can never match.
_ROUTE_ABBREV = (r"(?:i\s*\.?\s*[vtpm]|s\s*\.?\s*c|p\s*\.?\s*o)\s*\."
                 r"|(?:i\s*\.\s*[vtpm]|s\s*\.\s*c|p\s*\.\s*o)\s*\.?")
# ... or it is spelled out, in which case no dot is needed
_ROUTE_WORD = (r"oral(?:ly)?|intravenous(?:ly)?|intratumou?ral(?:ly)?|subcutaneous(?:ly)?|"
               r"intraperitoneal(?:ly)?|intramuscular(?:ly)?|topical(?:ly)?|inhalation|per\s*os")
ROUTE_IN_BRACKET_RX = re.compile(r"[\(\[]\s*(?:" + _ROUTE_ABBREV + r"|" + _ROUTE_WORD + r")\s*[\)\]]", re.I)

# 'DOX-loaded PEG-lipo' -> 'DOX-PEG-lipo';  'ICG-labeled LPB' -> 'ICG-LPB'
DESCRIPTOR_RX = re.compile(r"[\s\-]*(loaded|encapsulated|entrapped|containing|bearing|conjugated|"
                           r"labell?ed|incorporated)[\s\-]+", re.I)

ROUTE_LABEL = [
    # Applied only to text ALREADY matched as a route bracket, so the dots may be loose here.
    (re.compile(r"i\s*\.?\s*v\s*\.?|intravenous", re.I), "intravenous"),
    (re.compile(r"i\s*\.?\s*t\s*\.?|intratumou?ral", re.I), "intratumoral"),
    (re.compile(r"i\s*\.?\s*p\s*\.?|intraperitoneal", re.I), "intraperitoneal"),
    (re.compile(r"i\s*\.?\s*m\s*\.?|intramuscular", re.I), "intramuscular"),
    (re.compile(r"s\s*\.?\s*c\s*\.?|subcutaneous", re.I), "subcutaneous"),
    (re.compile(r"p\s*\.?\s*o\s*\.?|oral|per\s*os", re.I), "oral"),
    (re.compile(r"topical", re.I), "topical"),
    (re.compile(r"inhalation", re.I), "inhalation"),
]


def route_in_name(name: Any) -> Optional[str]:
    """The route this name declares in a bracket, or None.

    >>> route_in_name("AD-LP (iv.)")      -> 'intravenous'
    >>> route_in_name("PBS (i.t.)+laser") -> 'intratumoral'
    >>> route_in_name("Erastin (Oral)")   -> 'oral'
    >>> route_in_name("OXA(IV)-C8LIP")    -> None      # oxidation state, not a route
    >>> route_in_name("Lipo@Nir/Pt(IV)C18") -> None
    """
    m = ROUTE_IN_BRACKET_RX.search(str(name or ""))
    if not m:
        return None
    inner = m.group(0)
    for rx, label in ROUTE_LABEL:
        if rx.search(inner):
            return label
    return None


def strip_descriptor(name: Any) -> str:
    """'DOX-loaded PEG-lipo' -> 'DOX-PEG-lipo'. A no-op when there is no descriptor."""
    s = str(name or "")
    if not DESCRIPTOR_RX.search(s):
        return s
    out = DESCRIPTOR_RX.sub("-", s)
    return re.sub(r"[-\s]{2,}", "-", out).strip(" -")


def bracket_payloads(name: Any) -> List[str]:
    """What is inside each bracket of the name, for the audit report."""
    return [m.strip("()[] ") for m in re.findall(r"[\(\[][^\)\]]*[\)\]]", str(name or ""))]


def same_arm(a: Any, b: Any, fkey) -> bool:
    """True when two names are the same experimental arm.

    Two names with DIFFERENT routes are never the same arm, whatever else matches.
    """
    ra, rb = route_in_name(a), route_in_name(b)
    if ra and rb and ra != rb:
        return False
    if (ra is None) != (rb is None):
        return False
    return fkey(strip_descriptor(a)) == fkey(strip_descriptor(b))


# --- helpers the merge_v5 patch calls -------------------------------------

_ROUTE_CODE = {"intravenous": "iv", "intratumoral": "it", "intraperitoneal": "ip",
               "intramuscular": "im", "subcutaneous": "sc", "oral": "po",
               "topical": "top", "inhalation": "inh"}


def route_key(name: Any) -> str:
    """'' or a route tag appended to fkey(): 'AD-LP (iv.)' -> '@iv'.

    The '@' matters. norm_name() keeps '@' and strips '-', so '@iv' cannot be produced by an
    ordinary name, while a bare 'iv' could: 'Lip' normalises to 'lip', which ENDS in a bare 'ip'
    tag, and route_free_key would then saw it down to 'l'. With '@' the tag is unambiguous.
    """
    r = route_in_name(name)
    return ("@" + _ROUTE_CODE[r]) if r and r in _ROUTE_CODE else ""


def route_free_key(key: Any) -> str:
    """A key with its route tag taken off again, for 'is this a fragment?' tests."""
    k = str(key or "")
    for tag in _ROUTE_CODE.values():
        if k.endswith("@" + tag):
            return k[: -len(tag) - 1]
    return k


def keep_route(resolved: Any, original: Any) -> str:
    """Give the resolved paragraph spelling the ROUTE the original name carried.

    resolve() maps 'AD-LP (it.)' onto the paragraph spelling 'AD-LP'. Returning that bare name
    merges the i.t. arm into the i.v. one. This puts the route back:
        keep_route('AD-LP', 'AD-LP (it.)')        -> 'AD-LP (it.)'
        keep_route('AD-LP (iv.)', 'AD-LP (it.)')  -> 'AD-LP (it.)'   (the ORIGINAL's route wins)
        keep_route('AD-LP', 'AD-LP')              -> 'AD-LP'
        keep_route('Pt(IV)C18', 'Pt(IV)C18')      -> 'Pt(IV)C18'     (not a route: untouched)
    """
    res, orig = str(resolved or "").strip(), str(original or "").strip()
    if not route_in_name(orig):
        return res
    m = ROUTE_IN_BRACKET_RX.search(orig)
    tag = m.group(0) if m else ""
    res = ROUTE_IN_BRACKET_RX.sub("", res).strip()        # drop a route the resolved name had
    res = re.sub(r"\s{2,}", " ", res).strip(" -")
    return f"{res} {tag}".strip()
