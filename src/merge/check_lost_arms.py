#!/usr/bin/env python3
"""
check_lost_arms.py - READ-ONLY audit. Changes nothing, writes two CSVs.

Counts the figure series that merge_sources dropped as duplicates when they were really a separate
experimental arm, and splits them into what a route-aware fix would recover and what it must not touch.

    python3 check_lost_arms.py /path/to/merged_folder [--out .]

Reads   <folder>/**/*_merged.json      -> _merge_report.fields.<field>.skipped[]
        <folder>/**/*_formulations.json -> rows, for the 'loaded/encapsulated' duplicates
Writes  lost_arms.csv        one row per dropped series, with a verdict
        loaded_duplicates.csv one row per pair of rows that are the same arm written two ways

VERDICTS
  route            the two names differ by a ROUTE in brackets - 'AD-LP (it.)' dropped for
                   'AD-LP (iv.)'. A real arm, with its own tumour curve, deleted. The fix recovers it.
  bracket_other    they differ inside brackets but it is NOT a route - 'Pt(IV)' vs 'Pt(II)',
                   '(pH 5.0)' vs '(pH 7.4)', '(n=5)'. Each needs its own judgement; the route fix
                   deliberately leaves every one of these alone. REVIEW THESE BY HAND.
  same_name        identical names - a genuine duplicate, correctly dropped. Nothing to do.
  other            the names differ outside brackets. Not this bug; the resolver matched them for
                   another reason (a spelling alias). Worth a glance.
"""
import csv, json, os, re, sys, unicodedata
from collections import Counter, defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from arm_names import route_in_name, strip_descriptor, bracket_payloads

BRACKET = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")


def _norm(s):
    t = unicodedata.normalize("NFKC", str(s or "")).lower().replace("\u03bc", "\u00b5")
    t = re.sub(r"[^a-z0-9\u00b5@+]", "", t)
    return t[:-1] if len(t) > 3 and t.endswith("s") else t


def _fkey(n):
    return _norm(BRACKET.sub("", str(n or "")).strip())


def _series(entry):
    if not isinstance(entry, dict):
        return None
    frm = entry.get("from")
    if isinstance(frm, dict):
        return frm.get("series") or frm.get("sample") or frm.get("name")
    return entry.get("series")


def classify(lost, kept):
    if str(lost).strip() == str(kept).strip():
        return "same_name", ""
    rl, rk = route_in_name(lost), route_in_name(kept)
    if (rl or rk) and rl != rk:
        return "route", f"{rl or '-'} vs {rk or '-'}"
    if BRACKET.sub("", str(lost)).strip() == BRACKET.sub("", str(kept)).strip():
        return "bracket_other", " | ".join(bracket_payloads(lost) + ["vs"] + bracket_payloads(kept))
    return "other", ""


def scan(folder):
    arms, loaded = [], []
    for root, _dirs, files in os.walk(folder):
        for fn in files:
            path = os.path.join(root, fn)
            if fn.endswith("_merged.json"):
                try:
                    d = json.load(open(path, encoding="utf-8"))
                except Exception as exc:
                    print(f"  ! unreadable {fn}: {exc}")
                    continue
                rep = d.get("_merge_report") or {}
                paper = rep.get("paper") or fn.replace("_merged.json", "")
                for field, info in (rep.get("fields") or {}).items():
                    for sk in (info or {}).get("skipped") or []:
                        lost = _series(sk)
                        kept = _series(sk.get("kept") or {})
                        if not lost or not kept:
                            continue
                        verdict, detail = classify(lost, kept)
                        arms.append(dict(paper=paper, field=field, lost_series=lost,
                                         kept_series=kept, verdict=verdict, detail=detail,
                                         lost_value=json.dumps(sk.get("value"))[:60],
                                         file=fn))
            elif fn.endswith("_formulations.json"):
                try:
                    d = json.load(open(path, encoding="utf-8"))
                except Exception:
                    continue
                paper = d.get("paper") or fn.replace("_formulations.json", "")
                groups = defaultdict(list)
                for r in d.get("rows") or []:
                    groups[_fkey(strip_descriptor(r.get("formulation")))].append(r)
                for _k, rs in groups.items():
                    if len({_fkey(r.get("formulation")) for r in rs}) < 2:
                        continue
                    names = sorted({str(r.get("formulation")) for r in rs})
                    filled = Counter()
                    for r in rs:
                        for c, v in r.items():
                            if v not in (None, "", [], {}):
                                filled[c] += 1
                    shared = [c for c, n in filled.items()
                              if n > 1 and c not in ("formulation", "role", "paper", "aliases")]
                    loaded.append(dict(paper=paper, names=" | ".join(names), n_rows=len(rs),
                                       columns_filled=len([c for c in filled if c not in
                                                           ("formulation", "role", "paper")]),
                                       columns_in_conflict=" ".join(sorted(shared)[:6])))
    return arms, loaded


def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    out = "."
    if "--out" in sys.argv:
        out = sys.argv[sys.argv.index("--out") + 1]
    if not args:
        print(__doc__)
        return 1
    folder = args[0]
    print(f"scanning {folder} ...")
    arms, loaded = scan(folder)

    counts = Counter(a["verdict"] for a in arms)
    papers = {v: len({a["paper"] for a in arms if a["verdict"] == v}) for v in counts}
    print(f"\n{len(arms)} dropped series in total")
    for v in ("route", "bracket_other", "other", "same_name"):
        if counts.get(v):
            print(f"   {v:<16} {counts[v]:>5} series  in {papers[v]:>4} papers")

    if counts.get("route"):
        print(f"\n--- the {counts['route']} a route-aware fix RECOVERS ---")
        for a in arms[:400]:
            if a["verdict"] == "route":
                print(f"   {a['paper'][:30]:<32}{a['field'][:22]:<24}"
                      f"{a['lost_series'][:26]:<28} dropped for {a['kept_series'][:26]:<28} "
                      f"value={a['lost_value'][:28]}")
    if counts.get("bracket_other"):
        print(f"\n--- the {counts['bracket_other']} it LEAVES ALONE (check these by hand) ---")
        seen = set()
        for a in arms:
            if a["verdict"] == "bracket_other" and a["lost_series"] not in seen:
                seen.add(a["lost_series"])
                print(f"   {a['paper'][:30]:<32}{a['lost_series'][:28]:<30} "
                      f"dropped for {a['kept_series'][:28]:<30}{a['detail'][:34]}")
                if len(seen) >= 60:
                    print("   ... (full list in lost_arms.csv)")
                    break

    if loaded:
        print(f"\n--- {len(loaded)} groups where one arm is written two ways "
              f"('X-loaded Y' vs 'X-Y') in {len({l['paper'] for l in loaded})} papers ---")
        for l in loaded[:40]:
            print(f"   {l['paper'][:30]:<32}{l['names'][:62]:<64}rows={l['n_rows']} "
                  f"both_fill={l['columns_in_conflict'][:40]}")

    for name, rows, cols in (("lost_arms.csv", arms,
                              ["paper", "field", "lost_series", "kept_series", "verdict",
                               "detail", "lost_value", "file"]),
                             ("loaded_duplicates.csv", loaded,
                              ["paper", "names", "n_rows", "columns_filled",
                               "columns_in_conflict"])):
        p = os.path.join(out, name)
        with open(p, "w", newline="", encoding="utf-8") as fh:
            w = csv.DictWriter(fh, fieldnames=cols)
            w.writeheader()
            w.writerows(rows)
        print(f"\nwrote {p}  ({len(rows)} rows)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
