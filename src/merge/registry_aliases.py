"""
registry_aliases.py
===================
The paper's own spelling map, used to stop ONE treatment group becoming several dataset rows.

Measured on the 6,246-row dataset: 504 of 654 papers have at least one treatment group split across
rows, 1,307 rows in total. It is the biggest structural error in the dataset, and it is also the
complaint from the hand-check: "dosing - extracao plena corretissima, nao aparece no merge porque o
nome do sample code nao esta exatamente igual".

Why it happens
--------------
formulation_dataset.fkey() is norm_name(base_name(name)), and norm_name keeps only [a-z0-9u@+]:

    norm_name("HIFU+PLip") = "hifu+plip"
    norm_name("HIFU-PLip") = "hifuplip"        <- the '-' is dropped, the '+' is kept

so the two spellings of one sample land in two rows. Plurals already fold (the trailing 's' is
stripped when the name is longer than three characters), which is why 'Dox@CDsomes'/'Dox@CDsome' are
one row today and 'HIFU+PLip'/'HIFU-PLip' are two.

What this module uses
---------------------
nano2data now writes the paper's own alias map into the source block:

    "formulation_spellings": {"HIFU-PLip": ["HIFU+PLip", "HIFU-PLip"], "Lip": ["Lip"], ...}

It is built by fold_code_spellings() in nanoparticle_paragraph.py - by regex over the paper's own
text, NOT by the LLM - so it is there even when the per-paper registry call fails. On the 15-paper
run of 15 December 2026 the registry was missing for 3 papers and formulation_spellings was present
for all 15. That is the reason this module keys on the spellings and not on the registry.

Safety
------
This only ever MERGES spellings the paper itself folded together. Two different registry entries are
never merged: 'Lip', 'PLip' and 'TLip' are separate keys in the map and stay three rows. A spelling
that two different canonical names both claim is dropped from the map (ambiguous_aliases) rather than
guessed at, so the worst case is today's behaviour.
"""

import re
from typing import Any, Callable, Dict, List, Optional

_PLURAL_RX = re.compile(r"(?<=[A-Za-z])s$")


def code_key(code: Any) -> str:
    """The same canonicalisation nano2data uses: DAPT@SLN / DAPT@SLNs / dapt-sln -> daptsln.
    Kept here so the merge can fold a spelling the paper used only in a table."""
    t = re.sub(r"[^A-Za-z0-9]", "", _PLURAL_RX.sub("", str(code or "").strip()))
    return t.lower()


def alias_map(source: Optional[dict], fkey: Callable[[Any], str]) -> Dict[str, str]:
    """{fkey(any spelling) -> fkey(the paper's canonical spelling)}.

    fkey is passed in (formulation_dataset.fkey) so the keys are in exactly the space the merge
    looks them up in, and this module needs no import from merge_sources.
    """
    spellings = (source or {}).get("formulation_spellings")
    if not isinstance(spellings, dict):
        return {}
    out: Dict[str, str] = {}
    claimed: Dict[str, set] = {}
    for canonical, variants in spellings.items():
        ck = fkey(canonical)
        if not ck:
            continue
        names = [canonical] + list(variants or [])
        for name in names:
            k = fkey(name)
            if k:
                claimed.setdefault(k, set()).add(ck)
    for k, owners in claimed.items():
        if len(owners) == 1:
            ck = next(iter(owners))
            if ck != k:
                out[k] = ck
    # a canonical key must never point away from itself (A->B and B->C chains)
    for k in list(out):
        seen = {k}
        while out.get(k) in out and out[k] not in seen:
            seen.add(out[k])
            out[k] = out[out[k]]
    return out


def ambiguous_aliases(source: Optional[dict], fkey: Callable[[Any], str]) -> List[dict]:
    """Spellings that two canonical names both claim; left unmerged and reported, never guessed."""
    spellings = (source or {}).get("formulation_spellings")
    if not isinstance(spellings, dict):
        return []
    claimed: Dict[str, set] = {}
    for canonical, variants in spellings.items():
        ck = fkey(canonical)
        for name in [canonical] + list(variants or []):
            k = fkey(name)
            if k and ck:
                claimed.setdefault(k, set()).add(ck)
    return [{"spelling_key": k, "claimed_by": sorted(o)} for k, o in claimed.items() if len(o) > 1]


class AliasResolver:
    """fkey with the paper's own spelling map folded in.

    build_dataset() sets one of these per paper; it is deliberately NOT a module-level global, so two
    papers can never share a map. Call it exactly like fkey:

        rk = AliasResolver(source, fkey)
        rk("HIFU+PLip") == rk("HIFU-PLip")      # -> 'hifuplip'
    """

    def __init__(self, source: Optional[dict], fkey: Callable[[Any], str]):
        self._fkey = fkey
        self.map = alias_map(source, fkey)
        self.ambiguous = ambiguous_aliases(source, fkey)
        self.registry = (source or {}).get("formulation_registry") or {}
        self._by_code_key: Dict[str, str] = {}
        for canonical in ((source or {}).get("formulation_spellings") or {}):
            ck = code_key(canonical)
            k = fkey(canonical)
            if ck and k:
                self._by_code_key.setdefault(ck, k)

    def __call__(self, name: Any) -> str:
        k = self._fkey(name)
        if k in self.map:
            return self.map[k]
        # a spelling the paper used only in a table / figure: fold it the way nano2data folds codes
        ck = code_key(name)
        if ck and ck in self._by_code_key:
            target = self._by_code_key[ck]
            return self.map.get(target, target)
        return k

    def merged_pairs(self) -> List[dict]:
        """For the report: which keys this resolver folds into which."""
        return [{"from": k, "into": v} for k, v in sorted(self.map.items())]
