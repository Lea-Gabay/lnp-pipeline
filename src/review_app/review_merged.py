"""
review_merged.py — "Merged table" tab for review_app.py
=======================================================
Read-only. No LLM, no network: it only reads files you copy next to the review app.

    <merged_dir>/<paper>_formulations.json    treated dataset (rows of the final Excel)
    <merged_dir>/<paper>_trace.json           value id -> raw text, source, formula, flags
    <legend_dir>/<paper>_legend.json          legend_mapper output (optional)

What the tab shows, per paper:
    * the ROWS that will become the Excel sheet, in dataset_schema column order
    * click any cell -> the trace record behind it (raw text, paragraph / table / figure,
      unit conversion, equation, flags, and why it was attached to this formulation)
    * the legend of every figure (group -> sample, dose, schedule, route, co-treatment)
    * a CROSS-CHECK list: what the legend knows and the rows do not

The cross-check is the point: it says which refinement of the merge pipeline is worth
coding, instead of reading seven JSON files by hand.

Column order comes from the rows themselves (validate_row returns them in
dataset_schema.COLUMNS order). MAIN_COLUMNS is imported from dataset_schema when that
module is importable, otherwise the copy below is used, so this file stays stdlib-only.
"""

import json
import re
import unicodedata
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    import review_extras as RX          # topics and column order of hand_extraction.xlsx
except ImportError:
    RX = None

# --- mirror of dataset_schema.MAIN_COLUMNS (used only when dataset_schema is not importable) ---
MAIN_COLUMNS_FALLBACK = [
    "paper", "formulation", "role", "is_main", "therapeutic_molecule_a", "therapeutic_molecule_b",
    "therapeutic_molecule_c", "imaging_agent", "combination", "load",
    "size_nm", "size_sd", "size_category", "pdi", "pdi_text", "pdi_category", "zeta_mv", "charge_group",
    "ee_pct", "dl_pct", "bioconjugation",
    "dose_a_mg_kg", "dose_b_mg_kg", "dose_c_mg_kg", "dose_a_schedule",
    "initial_tumour_volume_mm3", "final_tumour_volume_mm3", "final_tumour_volume_when",
    "tumour_reduction_reported_pct", "tumour_reduction_calculated_pct", "ic50", "ic50_unit",
    "biodist_tumour_value", "biodist_tumour_unit", "biodist_tumour_time_h",
    "biodist_offtarget_1_organ", "biodist_offtarget_1_value", "biodist_offtarget_1_unit",
    "biodist_offtarget_2_organ", "biodist_offtarget_2_value", "biodist_offtarget_2_unit",
    "biodist_offtarget_3_organ", "biodist_offtarget_3_value", "biodist_offtarget_3_unit",
    "biodist_offtarget_4_organ", "biodist_offtarget_4_value", "biodist_offtarget_4_unit",
    "biodist_offtarget_5_organ", "biodist_offtarget_5_value", "biodist_offtarget_5_unit",
    "paper_type", "paper_subtype", "paper_lipid_composition", "paper_lipid_ratio", "paper_lipid_ratio_type",
    "paper_peg_coat", "paper_targeting_type", "paper_route_subtype", "paper_tumor_model", "paper_immune_status",
    "paper_breast_cancer_subtype", "paper_study_strategy", "paper_therapy", "paper_combined_therapy",
    "imaging_a", "imaging_b", "imaging_c", "n_flags",
]


# Columns that read better somewhere else than where dataset_schema puts them. The merge output
# itself is untouched: this only changes the order of the columns you see and export, so the lipid
# composition sits next to the cargo instead of 50 columns later, with the other paper_* fields.
COLUMN_MOVES = [
    (["paper_lipid_composition", "paper_lipid_ratio", "paper_lipid_ratio_type"],
     "after", ["therapeutic_molecule_c", "therapeutic_molecule_b", "therapeutic_molecule_a",
               "imaging_agent", "combination", "load"]),
]


def reorder_columns(cols: List[str]) -> List[str]:
    out = list(cols)
    for group, where, anchors in COLUMN_MOVES:
        present = [c for c in group if c in out]
        anchor = next((a for a in anchors if a in out and a not in present), None)
        if not present or anchor is None:
            continue
        for c in present:
            out.remove(c)
        i = out.index(anchor) + (1 if where == "after" else 0)
        out[i:i] = present
    return out


def main_columns() -> List[str]:
    try:
        from dataset_schema import MAIN_COLUMNS            # type: ignore
        return reorder_columns(list(MAIN_COLUMNS))
    except Exception:
        return reorder_columns(list(MAIN_COLUMNS_FALLBACK))


# --- same normalisation as merge_sources.norm_name / base_name (kept here so this file
#     needs no imports from the merge package, which lives on the other machine) ---

def base_name(s: Any) -> str:
    return re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", str(s or "")).strip()


def norm_name(s: Any) -> str:
    if s is None:
        return ""
    t = unicodedata.normalize("NFKC", str(s)).lower().replace("μ", "µ")
    t = re.sub(r"[^a-z0-9µ@+]", "", t)
    if len(t) > 3 and t.endswith("s"):
        t = t[:-1]
    return t


def fkey(s: Any) -> str:
    return norm_name(base_name(s))


CONTROL_RX = re.compile(r"\b(pbs|control|saline|vehicle|sham|untreated|nacl)\b", re.I)

# ---------------------------------------------------------------------------
# loading
# ---------------------------------------------------------------------------

def _read(path: Optional[Path]) -> Optional[Any]:
    if path is None or not Path(path).exists():
        return None
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return None


def paths_for(base: str, cfg: dict) -> Dict[str, Optional[Path]]:
    md, ld = cfg.get("merged_dir"), cfg.get("legend_dir")
    out: Dict[str, Optional[Path]] = {"formulations": None, "trace": None, "merged": None, "legend": None}
    if md:
        md = Path(md)
        for key, suffix in (("formulations", "_formulations.json"), ("trace", "_trace.json"),
                            ("merged", "_merged.json")):
            p = md / f"{base}{suffix}"
            out[key] = p if p.exists() else None
    if ld:
        ld = Path(ld)
        if ld.is_dir():
            for cand in (ld / f"{base}_legend.json", ld / f"{base}.json"):
                if cand.exists():
                    out["legend"] = cand
                    break
        elif ld.exists():
            out["legend"] = ld            # one file holding one paper
    return out


def available_papers(cfg: dict) -> List[str]:
    md = cfg.get("merged_dir")
    if not md or not Path(md).is_dir():
        return []
    return sorted(p.name[: -len("_formulations.json")] for p in Path(md).glob("*_formulations.json"))


# ---------------------------------------------------------------------------
# legend -> flat list of groups
# ---------------------------------------------------------------------------

def legend_groups(legend: Optional[dict]) -> List[dict]:
    """One record per (figure, label), with the fields merge could use."""
    out: List[dict] = []
    if not legend:
        return out
    for fig_key, fig in (legend.get("figures") or {}).items():
        for label, e in (fig.get("legend") or {}).items():
            out.append({
                "figure": fig.get("figure_number") or fig_key,
                "label": label,
                "display_name": e.get("display_name"),
                "sample_code": e.get("sample_code"),
                "key": fkey(e.get("sample_code") or e.get("display_name") or label),
                "is_control": bool(e.get("is_control")),
                "is_reference_control": bool(e.get("is_reference_control")),
                "doses": e.get("doses") or [],
                "schedule": e.get("schedule"),
                "route": e.get("route"),
                "co_treatment": e.get("co_treatment") or [],
                "co_treatment_details": e.get("co_treatment_details"),
                "confidence": e.get("confidence"),
                "source": e.get("source"),
                "evidence": e.get("evidence"),
            })
    return out


def _dose_text(d: dict) -> str:
    v = d.get("value")
    return " ".join(str(x) for x in (d.get("molecule"), v, d.get("unit")) if x not in (None, ""))


def _arm(g: dict) -> str:
    """What makes this group a distinct study arm: route + co-treatment + dose levels."""
    doses = ";".join(sorted(f"{d.get('molecule') or ''}{d.get('value')}{d.get('unit') or ''}"
                            for d in g["doses"] if d.get("value") is not None))
    return "|".join([g.get("route") or "", ",".join(sorted(c.lower() for c in g["co_treatment"])), doses])


# ---------------------------------------------------------------------------
# cross-check: what the legend knows and the rows do not
# ---------------------------------------------------------------------------

def crosscheck(rows: List[dict], legend: Optional[dict]) -> List[dict]:
    find: List[dict] = []

    def add(sev, kind, what, detail, fix=None):
        find.append({"severity": sev, "kind": kind, "what": what, "detail": detail, "fix": fix})

    by_key = {fkey(r.get("formulation")): r for r in rows}
    groups = legend_groups(legend)

    # ---- rows alone -------------------------------------------------------
    for r in rows:
        if r.get("n_flags"):
            add("warn", "flagged values", r.get("formulation"),
                f"{r['n_flags']} flagged value(s): {r.get('flags')}")
    if rows and not any(r.get("is_main") for r in rows):
        add("warn", "no main formulation", "(paper)",
            "no row has is_main = true, so the paper's own particle was not identified")

    if not legend:
        add("info", "no legend file", "(paper)",
            "no <paper>_legend.json found: group names, doses, routes and co-treatments "
            "from the figures were not checked")
        return find

    # ---- legend vs rows ---------------------------------------------------
    for g in groups:
        row = by_key.get(g["key"])
        name = g["sample_code"] or g["display_name"] or g["label"]
        where = f"Fig. {g['figure']} / {g['label']}"
        if row is None:
            if g["is_control"]:
                add("info", "control group has no row", name,
                    f"{where}: control groups often have no formulation row, which is fine")
            else:
                add("error", "legend group has no row", name,
                    f"{where}: the figure has this group but no row carries that name",
                    "name resolution: check NameResolver / collect_candidates, or the group is "
                    "only in a figure and never named in the text")
            continue
        if g["doses"]:
            cells = " ".join(str(row.get(f"dose_{s}_mg_kg") or "") for s in "abc") + " " + str(row.get("dose_other") or "")
            for d in g["doses"]:
                v = d.get("value")
                if v is not None and re.search(rf"(?<![\d.]){re.escape(('%g' % v))}(?![\d])", cells) is None:
                    add("warn", "dose only in the legend", name,
                        f"{where}: legend says {_dose_text(d)}, row doses are '{cells.strip() or 'empty'}'",
                        "feed the legend doses into dose_group during the merge")
        if g["schedule"] and not any(row.get(f"dose_{s}_schedule") for s in "abc"):
            add("warn", "schedule only in the legend", name,
                f"{where}: legend says '{g['schedule']}', the row has no dose schedule",
                "feed legend schedule into dose_group.schedule")
        if g["route"]:
            pr = row.get("paper_route") or row.get("paper_route_subtype")
            if not pr:
                add("warn", "route only in the legend", name,
                    f"{where}: legend says '{g['route']}', paper_route is empty")
            elif fkey(pr) != fkey(g["route"]):
                add("warn", "route differs from the paper value", name,
                    f"{where}: legend says '{g['route']}', paper_route is '{pr}'",
                    "route is per group, not per paper")
        if g["co_treatment"]:
            add("error", "co-treatment has no column", name,
                f"{where}: legend says {', '.join(g['co_treatment'])}"
                + (f" ({g['co_treatment_details']})" if g["co_treatment_details"] else "")
                + ", and FormulationRow has no field for it",
                "add co_treatment / co_treatment_details to dataset_schema, or split the row per arm")

    # ---- the same formulation in several arms ----------------------------
    arms: Dict[str, Dict[str, List[str]]] = {}
    for g in groups:
        if not g["key"]:
            continue
        a = _arm(g)
        if a.strip("|,;"):
            arms.setdefault(g["key"], {}).setdefault(a, []).append(f"Fig. {g['figure']} / {g['label']}")
    for key, by_arm in arms.items():
        if len(by_arm) > 1:
            row = by_key.get(key)
            name = (row or {}).get("formulation") or key
            parts = []
            for a, wheres in by_arm.items():
                route, co, doses = (a.split("|") + ["", "", ""])[:3]
                desc = ", ".join(x for x in (route, co, doses) if x) or "(nothing stated)"
                parts.append(f"{desc}  [{'; '.join(wheres)}]")
            add("error", "one row, several study arms", name,
                f"{len(by_arm)} different route / co-treatment / dose combinations: " + "  ||  ".join(parts),
                "one row per formulation cannot hold this: split rows per arm, or keep the best arm "
                "and record the others")

    # ---- figure-level ----------------------------------------------------
    for fig_key, fig in (legend.get("figures") or {}).items():
        n = fig.get("figure_number") or fig_key
        ref = fig.get("reference_control")
        if fig.get("tumour_figure") and not ref:
            add("error", "tumour figure without a control", f"Fig. {n}",
                "no reference control: merge cannot calculate a tumour reduction from this figure")
        elif ref and not CONTROL_RX.search(str(ref)):
            add("error", "control invisible to the merge", f"Fig. {n}",
                f"reference control is '{ref}', which has no control word, so "
                "calculate_tumour_reduction.find_control will not pick it",
                "make merge read _reference_control from the renamed image file instead of "
                "matching control words")
        for w in fig.get("warnings") or []:
            add("warn", "legend warning", f"Fig. {n}", w)
        if fig.get("llm_needed") and not fig.get("llm_called"):
            add("warn", "legend not resolved by the LLM", f"Fig. {n}",
                "the labels needed the LLM but it was not called (--llm none): regex only")
    return find


SEV_ORDER = {"error": 0, "warn": 1, "info": 2}


def _mtime(p) -> float:
    try:
        return Path(p).stat().st_mtime
    except (OSError, TypeError):
        return 0.0


def merge_is_stale(base: str, cfg: dict) -> dict:
    """The merge output is only as new as its inputs. Compares <paper>_formulations.json with the
    paragraph extraction, the parsed PDF, the image results and the run you picked per figure, so
    the tab can say 'these numbers are older than what they came from' instead of looking current."""
    out = paths_for(base, cfg)["formulations"]
    if out is None:
        return {"needs_remerge": True, "reasons": ["this paper has never been merged"]}
    t_out = _mtime(out)
    _suf = cfg.get("results_suffix") or ""
    inputs = [(f"the paragraph extraction ({base}{_suf}.json)",
               Path(cfg["results_dir"]) / f"{base}{_suf}.json")]
    if cfg.get("content_dir"):
        inputs.append((f"the parsed PDF ({base}_content.json)",
                       Path(cfg["content_dir"]) / f"{base}_content.json"))
    for p in cfg.get("image_results") or []:
        inputs.append((f"image results ({Path(p).name})", p))
    rd = Path(cfg["review_dir"])
    inputs.append(("the image2datanano run you picked per figure (image_choice.json)",
                   rd / "image_choice.json"))
    inputs.append(("the selected image results (image_results_selected.json)",
                   rd / "image_results_selected.json"))
    reasons = [f"{label} changed after the last merge" for label, p in inputs
               if _mtime(p) > t_out and _mtime(p) > 0]
    return {"needs_remerge": bool(reasons), "reasons": reasons,
            "merged_at": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t_out)) if t_out else None}


# ---------------------------------------------------------------------------
# payload for the browser
# ---------------------------------------------------------------------------

def si_report(base: str, cfg: dict) -> Optional[dict]:          # si-review patch v1
    """_merge_report['si'] of <paper>_merged.json: which supplementary documents were used,
    how many values they filled, where the SI and the article disagree, and the SI values that
    could not be attached to a formulation. None when the merge ran without an SI."""
    rep = (_read(paths_for(base, cfg)["merged"]) or {}).get("_merge_report") or {}
    si = rep.get("si")
    if not si:
        return None
    return {"documents": si.get("documents") or [], "filled": si.get("filled") or {},
            "conflicts": si.get("conflicts") or [], "unassigned": si.get("unassigned") or [],
            "errors": si.get("errors") or [], "priority": rep.get("priority") or []}


def payload(base: str, cfg: dict) -> dict:
    p = paths_for(base, cfg)
    ds = _read(p["formulations"]) or {}
    trace = _read(p["trace"]) or {}
    legend = _read(p["legend"])
    merged_rows = ds.get("rows") or []
    cols = []
    for r in merged_rows:                      # union, so no column can go missing
        for c in r:
            if c not in cols:
                cols.append(c)
    ov = load_overrides(base, cfg)
    rows, meta = apply_overrides(base, merged_rows, cols, ov)
    cols = reorder_columns(cols)
    mains = [c for c in main_columns() if c in cols]
    find = sorted(crosscheck(rows, legend), key=lambda f: SEV_ORDER.get(f["severity"], 9))
    for m in meta:
        for s in m["stale"]:
            find.insert(0, {"severity": "error", "kind": "override may be stale",
                            "what": m["key"], "fix": "reset the override, or re-enter it",
                            "detail": f"{s['column']}: your value {s['override']!r} replaced "
                                      f"{s['was_at_edit']!r}, but the merge now says {s['merged_now']!r}"})
    return {
        "base": base,
        "files": {k: (str(v) if v else None) for k, v in p.items()},
        "have_formulations": bool(rows),
        "rows": rows,
        "columns": cols,
        "main_columns": mains,
        "topics": RX.topics_for(cols) if RX else None,
        "trace": trace,
        "main_formulation": ds.get("main_formulation"),
        "paper_drugs": ds.get("paper_drugs"),
        "dropped_names": ds.get("dropped_names") or [],
        "unassigned": ds.get("unassigned") or [],
        "formulations": ds.get("formulations") or [],
        "legend": {"figures": (legend or {}).get("figures") or {}} if legend else None,
        "legend_groups": legend_groups(legend),
        "crosscheck": find,
        "counts": {s: sum(1 for f in find if f["severity"] == s) for s in ("error", "warn", "info")},
        "merged_rows": merged_rows,
        "meta": meta,
        "overrides": ov,
        "editable": {c: is_editable(c) for c in cols},
        "derived": {c: src for c, (src, _) in DERIVED.items() if c in cols},
        "can_remerge": bool(cfg.get("merge_cmd")),
        "remerge_command": suggested_command(base, cfg) if not cfg.get("merge_cmd") else merge_command(base, cfg),
        "final": {"csv": bool(final_file(cfg, "csv")), "xlsx": bool(final_file(cfg, "xlsx"))},
        "stale_merge": merge_is_stale(base, cfg),
        "si": si_report(base, cfg),
    }


# ===========================================================================
# OVERRIDES: manual corrections of the merged rows
# ===========================================================================
# A row edit must survive the next merge, so it is NEVER written into
# <paper>_formulations.json. It goes to
#     <review_dir>/overrides/<paper>_overrides.json
# and is applied on top of the merged rows every time they are read:
#
#     merged rows  +  overrides  =  what you see  =  what the final table holds
#
# Every edit records the merged value it replaced ("was"), so if a later merge
# produces a different value the override is marked STALE instead of silently
# hiding the new number. Stale overrides are kept (your judgement wins) and
# listed, so you can reset them one by one.

import csv
import shlex
import subprocess
import time

# columns the merge computes or that only describe provenance: not editable
READONLY_SUFFIX = ("_id", "_attached", "_source", "_how", "_text", "_all_times", "_rule",
                   "_why", "_raw", "_n_values")
READONLY_EXACT = {"paper", "aliases", "is_main", "paragraph_mentions", "flags", "n_flags",
                  "biodistribution_n_values", "size_n_values", "edited_columns", "edit_notes"}

SIZE_BINS = ((10, "0-10"), (100, "10-100"), (200, "100-200"), (float("inf"), ">200"))
PDI_BINS = ((0.1, "0-0.1"), (0.2, "0.1-0.2"), (0.3, "0.2-0.3"), (float("inf"), ">0.3"))


def _bin(value, bins):
    if value is None:
        return None
    for limit, label in bins:
        if value <= limit:
            return label
    return None


def charge_of(z):
    if z is None:
        return None
    return "negative" if z < -10 else "neutral" if z < 10 else "positive"


# column -> (source column, function): recomputed from the override, never edited by hand
DERIVED = {
    "size_category": ("size_nm", lambda v: _bin(v, SIZE_BINS)),
    "pdi_category": ("pdi", lambda v: _bin(v, PDI_BINS)),
    "charge_group": ("zeta_mv", charge_of),
}

FLOAT_HINT = ("_nm", "_mv", "_pct", "_value", "_mm3", "_days", "_time_h", "_sd", "_min", "_max")
INT_HINT = ("_n_values", "_mentions", "n_flags")


def is_editable(column: str) -> bool:
    if column in READONLY_EXACT or column in DERIVED:
        return False
    return not column.endswith(READONLY_SUFFIX)


def coerce(column: str, value, sample=None):
    """Keep the column's type: '80' -> 80.0 for size_nm, '' -> None, 'true' -> True."""
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, str):
        t = value.strip()
        if t == "" or t.lower() in ("null", "none"):
            return None
        if t.lower() in ("true", "false"):
            return t.lower() == "true"
        want_num = isinstance(sample, (int, float)) and not isinstance(sample, bool) \
            or column.endswith(FLOAT_HINT) or column in ("pdi", "ic50")
        if want_num:
            try:
                n = float(t.replace(",", "."))
                if column.endswith(INT_HINT) or isinstance(sample, int) and not isinstance(sample, bool):
                    return int(n)
                return n
            except ValueError:
                return t          # keep the text; the UI shows it was not read as a number
        return t
    return value


# ---------------------------------------------------------------------------

def overrides_path(base: str, cfg: dict) -> Path:
    return Path(cfg["review_dir"]) / "overrides" / f"{base}_overrides.json"


def load_overrides(base: str, cfg: dict) -> dict:
    d = _read(overrides_path(base, cfg)) or {}
    d.setdefault("paper", base)
    d.setdefault("edits", {})          # fkey -> {column: {value, was, at, note}}
    d.setdefault("new_rows", {})       # fkey -> {formulation, role, at}
    d.setdefault("excluded", {})       # fkey -> {at, note}
    return d


def _write_overrides(base: str, cfg: dict, data: dict) -> None:
    p = overrides_path(base, cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    tmp.replace(p)


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def set_override(base, cfg, key, column, value, note=None, was=None):
    if not is_editable(column):
        raise ValueError(f"{column} is computed by the merge or derived from another column: not editable")
    d = load_overrides(base, cfg)
    d["edits"].setdefault(key, {})[column] = {"value": value, "was": was, "at": _now(),
                                              "note": note or None}
    _write_overrides(base, cfg, d)
    return d


def clear_override(base, cfg, key, column=None):
    d = load_overrides(base, cfg)
    if column is None:
        d["edits"].pop(key, None)
    elif key in d["edits"]:
        d["edits"][key].pop(column, None)
        if not d["edits"][key]:
            d["edits"].pop(key)
    _write_overrides(base, cfg, d)
    return d


def add_row(base, cfg, formulation, role="test", note=None):
    key = fkey(formulation)
    if not key:
        raise ValueError("a formulation name is required")
    d = load_overrides(base, cfg)
    d["new_rows"][key] = {"formulation": formulation.strip(), "role": role or "test",
                          "at": _now(), "note": note or None}
    _write_overrides(base, cfg, d)
    return d


def drop_new_row(base, cfg, key):
    d = load_overrides(base, cfg)
    d["new_rows"].pop(key, None)
    d["edits"].pop(key, None)
    _write_overrides(base, cfg, d)
    return d


def set_excluded(base, cfg, key, excluded, note=None):
    d = load_overrides(base, cfg)
    if excluded:
        d["excluded"][key] = {"at": _now(), "note": note or None}
    else:
        d["excluded"].pop(key, None)
    _write_overrides(base, cfg, d)
    return d


# ---------------------------------------------------------------------------

def apply_overrides(base: str, rows: List[dict], columns: List[str], ov: dict):
    """Returns (rows, meta). meta[i] = {key, edited, stale, excluded, is_new, notes}."""
    out, meta = [], []
    rows = [dict(r) for r in rows]
    blank = {c: None for c in columns} if columns else {}
    present = {fkey(r.get("formulation")) for r in rows}
    for key, info in (ov.get("new_rows") or {}).items():
        if key in present:
            continue
        r = dict(blank)
        r.update(paper=base, formulation=info.get("formulation"), role=info.get("role") or "test",
                 is_main=False, n_flags=0, paragraph_mentions=0, size_n_values=0,
                 biodistribution_n_values=0)
        r["_added_by_hand"] = True
        rows.append(r)

    for r in rows:
        key = fkey(r.get("formulation"))
        is_new = bool(r.pop("_added_by_hand", False))
        edits = (ov.get("edits") or {}).get(key, {})
        edited, stale, notes = [], [], {}
        for column, e in edits.items():
            if column not in r and columns and column not in columns:
                continue
            merged_now = r.get(column)
            r[column] = e.get("value")
            edited.append(column)
            if e.get("note"):
                notes[column] = e["note"]
            if not is_new and merged_now != e.get("was") and merged_now != e.get("value"):
                stale.append({"column": column, "override": e.get("value"),
                              "was_at_edit": e.get("was"), "merged_now": merged_now})
        derived = []
        for column, (src, fn) in DERIVED.items():
            if src not in edits:
                continue                      # source untouched: keep what the merge computed
            if columns and column not in columns:
                continue
            v = r.get(src)
            r[column] = fn(v if isinstance(v, (int, float)) and not isinstance(v, bool) else None)
            derived.append(column)
        out.append(r)
        meta.append({"key": key, "edited": sorted(edited), "derived": sorted(derived), "stale": stale,
                     "notes": notes, "is_new": is_new, "excluded": key in (ov.get("excluded") or {}),
                     "excluded_note": ((ov.get("excluded") or {}).get(key) or {}).get("note")})
    return out, meta


# ===========================================================================
# RE-MERGE
# ===========================================================================
# --merge_cmd is a shell command template run for ONE paper. Placeholders:
#   {paper} {results} {blocks} {images} {images_selected} {merged_dir} {out}
# {images_selected} is <review_dir>/image_results_selected.json: the run you picked for each
# figure in the Figures tab. Use it instead of {images} when you ran image2datanano more than once.
# With the real pipeline that is typically
#   python merge_sources.py --paragraphs {results} --tables {blocks} \
#          --images {images} --paper-id {paper} -o {out}
# Without --merge_cmd the app does not run anything: it returns the command for
# you to run where merge_v5 lives, and the tab reloads when the files change.

def clean_merge_cmd(tmpl: str) -> str:
    """A --merge_cmd typed over several lines keeps the shell's backslashes inside the quotes when
    one of them has a space after it. Those would cut the command short, and they are never part of
    a real path (a Windows path has no space after the backslash), so drop them."""
    if not tmpl:
        return tmpl
    out = re.sub(r"\\\s*\n\s*", " ", tmpl)        # backslash + newline
    out = re.sub(r"(?<=\s)\\(?=\s)", " ", out)     # a stray backslash between spaces
    return re.sub(r"[ \t]{2,}", " ", out).strip()


def merge_command(base: str, cfg: dict) -> Optional[str]:
    tmpl = clean_merge_cmd(cfg.get("merge_cmd"))
    if not tmpl:
        return None
    md = Path(cfg.get("merged_dir") or ".")
    paths = [str(x) for x in (cfg.get("image_results") or [])]
    existing = [x for x in paths if Path(x).exists()]
    # prefer one that exists, but never expand to nothing: an empty {images} would make
    # "--images {images}" swallow the next flag
    images = existing[0] if existing else (paths[0] if paths else "")
    selected = Path(cfg["review_dir"]) / "image_results_selected.json"
    suf = cfg.get("results_suffix") or ""
    return tmpl.format(paper=base,
                       results=str(Path(cfg["results_dir"]) / f"{base}{suf}.json"),
                       blocks=str(Path(cfg["content_dir"]) / f"{base}_content.json") if cfg.get("content_dir") else "",
                       images=images, images_selected=str(selected),
                       merged_dir=str(md), out=str(md / f"{base}_merged.json"))


def suggested_command(base: str, cfg: dict) -> str:
    md = cfg.get("merged_dir") or "merged"
    res = Path(cfg["results_dir"]) / f"{base}{cfg.get('results_suffix') or ''}.json"
    blocks = (Path(cfg["content_dir"]) / f"{base}_content.json") if cfg.get("content_dir") else "blocks/<paper>_content.json"
    images = (cfg.get("image_results") or ["image_results.json"])[0]
    return (f"python merge_sources.py --paragraphs {res} --tables {blocks} "
            f"--images {images} --paper-id {base} -o {Path(md) / (base + '_merged.json')}")


def remerge(base: str, cfg: dict) -> dict:
    if not cfg.get("merged_dir"):
        # without it the merge would write next to wherever the app was started and the tab
        # would never find <paper>_formulations.json, so say so instead of running anything
        return {"ran": False, "ok": False, "command": None,
                "message": "No --merged_dir, so there is nowhere to put the merge output. Start the "
                           "app with --merged_dir <folder> (it does not have to exist yet) and press "
                           "Re-merge again."}
    Path(cfg["merged_dir"]).mkdir(parents=True, exist_ok=True)   # first merge into a new folder
    cmd = merge_command(base, cfg)
    if not cmd:
        return {"ran": False, "command": suggested_command(base, cfg),
                "message": "No --merge_cmd given, so nothing was run here. Run this where merge_v5 "
                           "lives (numpy / pydantic / reorganize_pipeline), then press Reload."}
    t0 = time.time()
    try:
        p = subprocess.run(cmd if isinstance(cmd, str) else shlex.split(cmd), shell=isinstance(cmd, str),
                           capture_output=True, text=True, timeout=cfg.get("merge_timeout", 900))
    except subprocess.TimeoutExpired:
        return {"ran": True, "ok": False, "command": cmd, "message": "the merge command timed out"}
    tail = "\n".join((p.stdout or "").strip().splitlines()[-25:])
    err = "\n".join((p.stderr or "").strip().splitlines()[-25:])
    return {"ran": True, "ok": p.returncode == 0, "command": cmd, "returncode": p.returncode,
            "seconds": round(time.time() - t0, 1), "stdout": tail, "stderr": err,
            "message": "merge finished" if p.returncode == 0 else f"merge failed (exit {p.returncode})"}


# ===========================================================================
# FINAL TABLE
# ===========================================================================

EXTRA_COLUMNS = ["edited_columns", "edit_notes", "row_added_by_hand"]


def final_table(cfg: dict, include_excluded: bool = False):
    """Every paper's merged rows with the overrides applied. Returns (rows, columns, stats)."""
    columns: List[str] = []
    rows: List[dict] = []
    stats = {"papers": 0, "rows": 0, "excluded": 0, "edited_cells": 0, "stale": 0, "added_rows": 0}
    for base in available_papers(cfg):
        ds = _read(paths_for(base, cfg)["formulations"]) or {}
        base_rows = ds.get("rows") or []
        cols = list(base_rows[0]) if base_rows else []
        for c in cols:
            if c not in columns:
                columns.append(c)
        ov = load_overrides(base, cfg)
        merged, meta = apply_overrides(base, base_rows, cols or columns, ov)
        stats["papers"] += 1
        for r, m in zip(merged, meta):
            stats["edited_cells"] += len(m["edited"])
            stats["stale"] += len(m["stale"])
            stats["added_rows"] += 1 if m["is_new"] else 0
            if m["excluded"]:
                stats["excluded"] += 1
                if not include_excluded:
                    continue
            r = dict(r)
            r["edited_columns"] = "; ".join(m["edited"]) or None
            r["edit_notes"] = "; ".join(f"{k}: {v}" for k, v in m["notes"].items()) or None
            r["row_added_by_hand"] = True if m["is_new"] else None
            if include_excluded:
                r["excluded"] = True if m["excluded"] else None
            rows.append(r)
            stats["rows"] += 1
    columns = reorder_columns(columns)
    for c in EXTRA_COLUMNS + (["excluded"] if include_excluded else []):
        if c not in columns:
            columns.append(c)
    return rows, columns, stats


def write_final_csv(rows, columns, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.DictWriter(fh, fieldnames=columns, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return path


def write_final_xlsx(rows, columns, path: Path, main_cols: Optional[List[str]] = None):
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font
        from openpyxl.utils import get_column_letter
        from openpyxl.worksheet.table import Table, TableStyleInfo
    except ImportError:
        return None
    wb = Workbook()
    wb.remove(wb.active)

    def sheet(title, cols):
        ws = wb.create_sheet(title)
        ws.append(cols)
        for r in rows:
            ws.append([r.get(c) for c in cols])
        for i, c in enumerate(cols, start=1):
            width = max([len(c)] + [len(str(r.get(c))) for r in rows if r.get(c) is not None][:200])
            ws.column_dimensions[get_column_letter(i)].width = min(max(10, width + 2), 45)
            ws.cell(1, i).font = Font(bold=True)
            ws.cell(1, i).alignment = Alignment(wrap_text=True, vertical="top")
        ws.freeze_panes = "C2"
        if rows:
            ref = f"A1:{get_column_letter(len(cols))}{len(rows) + 1}"
            t = Table(displayName=f"t_{title}", ref=ref)
            t.tableStyleInfo = TableStyleInfo(name="TableStyleMedium2", showRowStripes=True)
            ws.add_table(t)

    mains = [c for c in (main_cols or main_columns()) if c in columns]
    sheet("main", mains + [c for c in EXTRA_COLUMNS if c in columns])
    sheet("all", columns)
    if RX is not None:
        RX.add_hand_sheet(wb, rows)          # first sheet: same layout as hand_extraction.xlsx
        wb.active = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


def build_final(cfg: dict, include_excluded: bool = False) -> dict:
    rows, columns, stats = final_table(cfg, include_excluded)
    out = Path(cfg["review_dir"])
    csv_path = write_final_csv(rows, columns, out / "dataset_final.csv")
    xlsx_path = write_final_xlsx(rows, columns, out / "dataset_final.xlsx")
    return {"stats": stats, "columns": len(columns),
            "csv": {"path": str(csv_path), "bytes": csv_path.stat().st_size},
            "xlsx": ({"path": str(xlsx_path), "bytes": xlsx_path.stat().st_size} if xlsx_path else None),
            "xlsx_note": None if xlsx_path else "openpyxl is not installed, so only the CSV was written "
                                                "(pip install openpyxl for the Excel file)",
            "at": _now()}


def final_file(cfg: dict, what: str) -> Optional[Path]:
    name = {"csv": "dataset_final.csv", "xlsx": "dataset_final.xlsx"}.get(what)
    if not name:
        return None
    p = Path(cfg["review_dir"]) / name
    return p if p.exists() else None


# ---------------------------------------------------------------------------
# the browser side: injected into review_app.PAGE_HTML
# ---------------------------------------------------------------------------

MERGED_JS = r"""
/* ===================== Merged table tab (review_merged.py) ===================== */
(function () {
const STYLE = `
body.mtab nav li .t{font-size:12px}
.mwrap{display:grid;grid-template-columns:minmax(0,1fr) clamp(280px,26%,420px);gap:14px;align-items:start}
.mleft{display:flex;flex-direction:column;gap:12px;min-width:0}
.mright{position:sticky;top:0;max-height:calc(100vh - 110px);overflow:auto}
.mscroll{overflow:auto;max-width:100%}
table.mt{border-collapse:collapse;font-size:12px;white-space:nowrap}
table.mt th{position:sticky;top:0;background:#faf9f6;text-align:left;font-weight:600;color:var(--mute);
  font-size:11px;padding:4px 6px;border-bottom:1px solid var(--line);z-index:1}
table.mt td{padding:3px 6px;border-bottom:1px solid #f3f1ec;max-width:260px;overflow:hidden;text-overflow:ellipsis}
table.mt tbody tr:hover td{background:#faf9f6}
table.mt tbody tr.on td{background:#eef3fd}
table.mt td.has{cursor:pointer;border-left:3px solid #cfe0ff}
table.mt td.flagged{background:#fff6e8;border-left:3px solid var(--warn)}
table.mt td.si{background:#f2fbf6;border-left:3px solid #2e9e63}
table.mt td.si::after{content:" SI";color:#2e9e63;font-size:9px;font-weight:700}
table.mt td.siconf{background:#fdeae1;border-left:3px solid var(--bad)}
.sibox{border:1px solid #bfe3cd;background:#f3fbf6;border-radius:8px;padding:7px;margin-top:8px}
table.mt td.num{text-align:right;font-variant-numeric:tabular-nums}
.mtoolbar{display:flex;gap:8px;align-items:center;flex-wrap:wrap}
.mtoolbar .seg{display:flex;background:var(--bg);padding:2px;border-radius:7px}
.mtoolbar .seg button{border:0;background:none;padding:3px 10px;border-radius:5px;cursor:pointer;color:var(--mute);font-size:12px}
.mtoolbar .seg button.on{background:#fff;color:var(--ink);font-weight:600;box-shadow:0 1px 2px #0001}
.mtoolbar input[type=text]{border:1px solid var(--line);border-radius:6px;padding:3px 7px;width:150px}
.mcounts{display:flex;gap:6px;margin-bottom:8px}
.pill{font-size:11px;padding:1px 8px;border-radius:10px;font-weight:600}
.pill.error{background:#fdeae1;color:var(--bad)} .pill.warn{background:#fff3dc;color:var(--warn)}
.pill.info{background:#eef0f4;color:var(--mute)}
.finding{border-left:3px solid var(--line);padding:4px 0 6px 9px;margin-bottom:7px}
.finding.error{border-color:var(--bad)} .finding.warn{border-color:var(--warn)} .finding.info{border-color:#c9c5bb}
.finding .mname{color:var(--acc);font-weight:600}
.finding .fix{font-size:11.5px;color:var(--mute);font-style:italic;margin-top:2px}
.card.ok{color:var(--ok)}
.mkv{display:grid;grid-template-columns:118px 1fr;gap:3px 8px;font-size:12px}
.mkv .mrow{display:contents}
.mkv .k{color:var(--mute)} .mkv .v{word-break:break-word}
.mono{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px}
pre.mono{white-space:pre-wrap;background:#faf9f6;border-radius:6px;padding:6px;margin:4px 0 0}
table.mt td.ovr{background:#eef3fd;border-left:3px solid var(--acc)}
table.mt td.ovr::after{content:" ●";color:var(--acc);font-size:9px}
table.mt td.deriv{background:#f2f7ff}
table.mt td.calc::before{content:"ƒ ";color:#7c3aed;font-size:9px}
.eqbox{font-family:ui-monospace,SFMono-Regular,Menlo,monospace;font-size:11.5px;background:#faf9f6;border-radius:6px;padding:6px;margin:3px 0}
.eqbox .lbl{font-family:system-ui,sans-serif;color:var(--mute);font-size:10.5px;text-transform:uppercase;letter-spacing:.5px}
table.mt td.stale{background:#fdeae1;border-left:3px solid var(--bad)}
table.mt td.ro{color:#8d8a83}
table.mt tr.excl td{opacity:.45;text-decoration:line-through}
table.mt td.act{position:sticky;left:0;background:#fff;border-right:1px solid var(--line);white-space:nowrap;text-decoration:none}
table.mt tr.excl td.act{opacity:1;text-decoration:none}
table.mt th.act{position:sticky;left:0;z-index:2}
input.cellinp{width:100%;min-width:90px;border:2px solid var(--acc);border-radius:4px;padding:1px 4px;font:inherit}
.ovbox{border:1px solid var(--line);border-radius:8px;padding:8px;margin-top:8px;background:#fbfcff}
.ovbox .was{font-size:11.5px;color:var(--mute)}
.msgbox{font-size:12px;white-space:pre-wrap;background:#faf9f6;border-radius:6px;padding:6px;margin-top:6px;
  font-family:ui-monospace,monospace;max-height:220px;overflow:auto}
#mscroll{max-height:calc(100vh - 215px);min-height:260px}
#mtable{border-collapse:separate;border-spacing:0}
#mtable th.band{top:0;height:26px;padding:0 8px;font-size:12px;cursor:pointer;border-bottom:0;border-left:2px solid #fff}
#mtable th.band span{position:sticky;left:250px}
#mtable th.sub{top:26px;border-left:0}
#mtable th.tfirst,#mtable td.tfirst:not(.has):not(.flagged):not(.ovr):not(.stale){border-left:2px solid #b9b6ae}
#mtable td.act,#mtable th.act{left:0;width:66px;min-width:66px;max-width:66px;z-index:2}
#mtable th.act{top:0;z-index:4}
#mtable .fz{position:sticky;left:66px;z-index:2;font-weight:600;border-right:1px solid var(--line)}
#mtable th.fz{z-index:3}
#mtable td.fz{background:#fff}
#mtable tr.on td.fz{background:#eef3fd}
#mtable td.fold{background:#f3f1ec;min-width:26px}
#mtable td.cur{outline:2px solid var(--acc);outline-offset:-2px}
.tchips{display:flex;flex-wrap:wrap;gap:5px;margin-bottom:8px}
.tchips button{border:0;border-radius:10px;padding:2px 10px;font-size:11.5px;font-weight:600;cursor:pointer}
.tchips button.off{opacity:.45}
tr.mflash td{animation:mf 1.1s ease-out 1}
@keyframes mf{0%{background:#fff3c4}100%{background:transparent}}
`;
document.head.append(h('style', {}, STYLE));

// default: the columns of the hand extraction, empty ones included — a missing value must be
// visible as missing. "All columns" adds the ones only the merge has.
S.merged = {cache: {}, cols: 'hand', hideEmpty: false, showIds: false, q: '', sel: null, cell: null,
            folded: {}, scroll: {}, onlySI: false};

const M = () => S.merged.cache[S.base];
S.merged.showExcluded = true;

async function reload() {            // the server is the truth: refetch after every change
  delete S.merged.cache[S.base];
  await draw();
}

async function post(path, body, okMsg) {
  try {
    const r = await api(path, body);
    await reload();
    if (okMsg) note(okMsg);
    return r;
  } catch (e) { alert('Failed: ' + e.message); }
}
function note(t) { const n = $('#mnote'); if (n) { n.textContent = t; setTimeout(() => { if (n.textContent === t) n.textContent = ''; }, 4000); } }
const NUMCOL = /_(nm|mv|pct|mm3|value|sd|min|max|days|time_h|mentions|flags)$|^(pdi|ic50|n_flags)$/;

function fmt(v) {
  if (v === null || v === undefined || v === '') return '';
  if (v === true) return '✓';
  if (v === false) return '';
  return String(v);
}
function kv(k, v) { return h('div', {class: 'mrow'}, h('span', {class: 'k'}, k), h('span', {class: 'v'}, v)); }

/* The id partner of a value column is not always <column>_id: size_nm -> size_id,
   zeta_mv -> zeta_id, biodist_tumour_value -> biodist_tumour_id. Match the LONGEST
   id column whose stem is a prefix of the column, on a _ boundary. */
function idCols(d) {
  if (!d._idcols) d._idcols = (d.columns || []).filter(c => c.endsWith('_id'))
    .map(c => ({id: c, stem: c.slice(0, -3)}))
    .sort((a, b) => b.stem.length - a.stem.length);
  return d._idcols;
}
function traceId(d, r, c) {
  if (c.endsWith('_id')) return r[c] || null;
  for (const x of idCols(d)) {
    if (c === x.stem || (c.startsWith(x.stem) && c[x.stem.length] === '_')) return r[x.id] || null;
  }
  return null;
}
// a cell can hold several values (dose levels "5; 10"), and then several ids: "id1; id2"
function traceRecs(d, r, c) {
  const id = traceId(d, r, c), T = d.trace || {};
  if (!id) return [];
  return T[id] ? [T[id]] : String(id).split('; ').map(x => T[x]).filter(Boolean);
}
function traceRec(d, r, c) { return traceRecs(d, r, c)[0] || null; }

/* A value the merge took from the SUPPLEMENTARY INFORMATION: the merge writes
   source = si_table / si_paragraph / si_image on those, and nothing else does. */
function isSI(rec) { return !!(rec && rec.source && String(rec.source).indexOf('si_') === 0); }
function siKind(rec) { return isSI(rec) ? ({si_table: 'SI table', si_paragraph: 'SI text',
  si_image: 'SI figure'}[rec.source] || 'SI') : null; }
function siConflict(rec) { return (((rec && rec.flags) || [])
  .filter(f => String(f).indexOf('si_conflict') === 0)); }
function rowHasSI(d, r) { return (d.columns || []).some(c => isSI(traceRec(d, r, c))); }
function siCells(d) {
  const out = [];
  d.rows.forEach((r, i) => { for (const c of d.columns) { const rec = traceRec(d, r, c);
    if (isSI(rec) && !out.some(x => x.rec === rec)) out.push({i, row: r, col: c, rec}); } });
  return out;
}

/* A value the merge CALCULATED (tumour reduction from a figure, a volume from V0 ...) carries the
   equation and the same equation with the numbers put in, so it can be checked by eye. */
function calcOf(rec) {
  const c = rec && rec.calculation;
  if (!c) return null;
  if (typeof c === 'string') return {with_numbers: c};
  if (!c.equation && !c.with_numbers && !c.why) return null;
  return c;
}
function eqText(v) {
  if (v === null || v === undefined) return '';
  if (typeof v === 'string') return v;
  if (Array.isArray(v)) return v.map(eqText).join('  |  ');
  return Object.entries(v).map(([k, x]) => k + ': ' + eqText(x)).join('\n');
}
function eqBox(cc) {
  const part = (label, v) => { const t = eqText(v); return t ? [h('div', {class: 'lbl'}, label),
    h('div', {style: 'white-space:pre-wrap;margin-bottom:4px'}, t)] : []; };
  return h('div', {class: 'eqbox'},
    part('equation used', cc.equation), part('with the numbers', cc.with_numbers),
    part('why', cc.why), part('V0', cc.V0));
}

/* topics (first header row) -> parameters (second header row), see review_extras.HAND_TOPICS */
function layout() {
  const d = M(); if (!d) return [];
  const topics = d.topics ? d.topics.list
    : [{name: '', bg: '#faf9f6', fg: '#6b6b70', cols: d.columns.map(c => ({c, label: c, hand: true}))}];
  const view = S.merged.cols, mains = new Set(d.main_columns), q = S.merged.q.trim().toLowerCase();
  const filled = c => d.rows.some(r => r[c] !== undefined && !isEmpty(r[c]));
  // off-target organ slots 2-8 that no row of this paper uses are unused slots, not missing values
  const unused = c => { const m = /^biodist_offtarget_([2-8])_/.exec(c); return m && !filled(`biodist_offtarget_${m[1]}_organ`); };
  return topics.map(t => {
    const folded = !!S.merged.folded[t.name];
    const xs = t.cols.filter(x => x.c === 'formulation' || (
      (view !== 'hand' || (x.hand && !unused(x.c))) && (view !== 'main' || mains.has(x.c))
      && (S.merged.showIds || !x.c.endsWith('_id')) && (!S.merged.hideEmpty || filled(x.c))
      && (!q || (t.name + ' ' + x.c + ' ' + x.label).toLowerCase().includes(q))));
    return {...t, folded, total: xs.length, cols: folded ? xs.filter(x => x.c === 'formulation') : xs};
  }).filter(t => t.total);
}
function cols() { return layout().flatMap(t => t.cols.map(x => x.c)); }

function fold(name, on) { S.merged.folded[name] = on; redraw(); }
function jumpTo(name) {
  if (S.merged.folded[name]) fold(name, false);
  const box = $('#mscroll'), th = [...document.querySelectorAll('#mtable th.band')].find(x => x.dataset.t === name);
  const fz = document.querySelector('#mtable th.fz');
  if (th) box.scrollLeft += th.getBoundingClientRect().left - box.getBoundingClientRect().left - 66 - (fz ? fz.offsetWidth : 0);
}
function topicChips(d, lay) {
  if (!d.topics) return null;
  const miss = d.topics.missing || [];
  return h('div', {}, h('div', {class: 'tchips'}, lay.map(t => h('button', {class: t.folded ? 'off' : '',
      style: `background:${t.bg};color:${t.fg}`, title: 'go to this topic', onclick: () => jumpTo(t.name)}, t.name))),
    miss.length ? h('div', {class: 'small', style: 'margin:-3px 0 6px'},
      'In your hand extraction but not in this merge output: ' + miss.join(', ')) : null);
}
function headRows(lay) {
  return [h('tr', {}, h('th', {class: 'act', rowspan: 2}, ''), lay.map(t => h('th', {class: 'band', 'data-t': t.name,
      colspan: Math.max(1, t.cols.length), style: `background:${t.bg};color:${t.fg}`,
      title: (t.folded ? 'click to open ' : 'click to close ') + t.name, onclick: () => fold(t.name, !t.folded)},
      h('span', {}, (t.folded ? '▸ ' : '▾ ') + t.name)))),
    h('tr', {}, lay.flatMap(t => t.cols.length ? t.cols.map((x, k) => h('th', {title: x.c,
        class: 'sub' + (x.c === 'formulation' ? ' fz' : k ? '' : ' tfirst'), style: `background:${t.bg};color:${t.fg}`}, x.label))
      : [h('th', {class: 'sub tfirst', style: `background:${t.bg};color:${t.fg}`, title: t.total + ' columns closed'}, '…')]))];
}

async function addRow() {
  const name = (prompt('Name of the formulation to add (exactly as the paper writes it)') || '').trim();
  if (!name) return;
  const role = (prompt('Role: test / free_drug / probe / blank / control / reference', 'test') || 'test').trim();
  await post('/api/row_add', {base: S.base, formulation: name, role}, 'row added: ' + name);
}

async function doRemerge(d) {
  if (!d.can_remerge) {
    const box = $('#mmsg');
    if (box) box.replaceChildren(h('div', {class: 'msgbox'},
      'No --merge_cmd was given, so nothing ran here. Run this where merge_v5 lives:\n\n'
      + d.remerge_command + '\n\nthen press Reload.'),
      h('button', {class: 'btn', style: 'margin-top:6px', onclick: reload}, 'Reload'));
    return;
  }
  if (!confirm('Run the merge again for ' + S.base + '?\n\nYour cell edits are kept (they live in '
               + 'review_data/overrides/), and any that the new merge contradicts are flagged as stale.')) return;
  note('merging…');
  const r = await api('/api/remerge', {base: S.base});
  const box = $('#mmsg');
  if (box) box.replaceChildren(h('div', {class: 'msgbox'},
    [r.message, r.command ? '\n$ ' + r.command : '', r.stdout ? '\n' + r.stdout : '',
     r.stderr ? '\nstderr:\n' + r.stderr : ''].join('')));
  await reload();
}

/* Merge EVERY paper, from the button. Same job as --merge_on_start, so the progress shows up in
   the same banner and this paper reloads by itself when its turn is done. */
async function mergeAll(d, force) {
  if (!d.can_remerge) {
    const box = $('#mmsg');
    if (box) box.replaceChildren(h('div', {class: 'msgbox'},
      'No --merge_cmd was given, so nothing can be run from here. Start the app with --merge_cmd '
      + '(and --merged_dir) to merge from the browser, or run the merge yourself:\n\n'
      + (d.remerge_command || '') + '\n\nthen press Reload.'),
      h('button', {class: 'btn', style: 'margin-top:6px', onclick: reload}, 'Reload'));
    return;
  }
  const what = force ? 'EVERY paper, even the ones already up to date'
                     : 'every paper that has never been merged or is out of date';
  if (!confirm('Merge ' + what + '?\n\nIt runs in the background, one paper at a time: you can '
               + 'keep working and the progress shows at the top. Your cell edits are kept.')) return;
  note('starting…');
  let r;
  try { r = await api('/api/merge_all', {force: !!force}); }
  catch (e) { note('failed: ' + e.message); return; }
  const box = $('#mmsg');
  if (box) box.replaceChildren(h('div', {class: 'msgbox'}, r.message || r.error || ''));
  note(r.ok ? (r.started ? 'merging ' + r.started + ' paper(s)' : 'nothing to do') : 'not started');
  clearTimeout(S.merged.statusTimer); tickStatus();
}

async function buildFinal() {
  note('building…');
  const r = await api('/api/final_table', {include_excluded: false});
  const box = $('#mmsg');
  const s = r.stats;
  if (box) box.replaceChildren(h('div', {class: 'msgbox'},
      `${s.rows} rows from ${s.papers} paper(s) · ${s.edited_cells} edited cell(s) · `
      + `${s.added_rows} row(s) added by hand · ${s.excluded} row(s) excluded · ${r.columns} columns`
      + (r.xlsx_note ? '\n' + r.xlsx_note : '')),
    h('div', {style: 'margin-top:6px;display:flex;gap:8px'},
      h('button', {class: 'btn', onclick: () => location.href = '/api/download?what=csv'},
        `⬇ dataset_final.csv (${Math.round(r.csv.bytes / 1024)} kB)`),
      r.xlsx ? h('button', {class: 'btn', onclick: () => location.href = '/api/download?what=xlsx'},
        `⬇ dataset_final.xlsx (${Math.round(r.xlsx.bytes / 1024)} kB)`) : null));
  note('final table written');
}

/* --merge_on_start: a merge may be running in the background while you are reading.
   Show it, and reload this paper by itself the moment its merge finishes. */
async function tickStatus() {
  let st;
  try { st = await api('/api/merge_status'); } catch (e) { return; }
  const box = $('#mstatus');
  if (!box) return;
  if (!st.enabled) { box.replaceChildren(); return; }
  const total = (st.todo || []).length;
  const done = (st.done || []).length + (st.failed || []).length;
  const mine = (st.todo || []).includes(S.base);
  const minePending = mine && !(st.done || []).includes(S.base) && !(st.failed || []).includes(S.base);
  if (st.running) {
    box.replaceChildren(h('div', {class: 'card', style: 'border-color:var(--acc);background:#f4f8ff'},
      h('b', {}, `Merging in the background — ${done} of ${total} done`),
      h('div', {class: 'small'}, st.current ? 'now: ' + st.current : ''),
      minePending ? h('div', {class: 'small'}, 'this paper is in the queue; the table reloads by '
        + 'itself when its merge finishes')
        : h('div', {class: 'small'}, 'this paper is not in the queue')));
    S.merged.statusTimer = setTimeout(tickStatus, 2500);
    S.merged.sawRunning = true;
    if (!minePending && S.merged.waitingForMine) { S.merged.waitingForMine = false; reload(); }
    else if (minePending) S.merged.waitingForMine = true;
    return;
  }
  if (S.merged.sawRunning) {                      // it finished while we were watching
    S.merged.sawRunning = false; S.merged.waitingForMine = false;
    box.replaceChildren();
    reload();
    return;
  }
  const failed = (st.failed || []).filter(Boolean);
  box.replaceChildren(failed.length
    ? h('div', {class: 'card', style: 'border-color:var(--bad)'},
        h('b', {style: 'color:var(--bad)'}, `Merge: ${failed.length} paper(s) failed`),
        h('div', {class: 'small'}, failed.join(', ')),
        ...(st.messages || []).filter(m => !m.ok).map(m =>
          h('div', {class: 'small'}, m.paper + ': ' + m.message)))
    : (st.done || []).length
      ? h('div', {class: 'small'}, `merged ${st.done.length} paper(s), finished ${st.finished}`)
      : null);
}

function staleBanner(d) {
  const st = d.stale_merge || {};
  if (!st.needs_remerge) {
    return st.merged_at ? h('div', {class: 'small', style: 'margin-bottom:-4px'},
      'merged ' + st.merged_at + ' — up to date with the extraction, the figures and the runs you picked')
      : null;
  }
  return h('div', {class: 'card', style: 'border-color:var(--bad);background:#fff7f3'},
    h('b', {style: 'color:var(--bad)'}, 'These rows are older than what they came from'),
    h('div', {class: 'small'}, st.merged_at ? 'last merged ' + st.merged_at : 'never merged'),
    h('ul', {class: 'small', style: 'margin:6px 0 6px 18px;padding:0'},
      (st.reasons || []).map(r => h('li', {}, r))),
    h('div', {class: 'small'}, 'Press Re-merge to bring them up to date. Your cell edits are kept.'),
    h('button', {class: 'btn pri', style: 'margin-top:6px', onclick: () => doRemerge(d)}, '↻ Re-merge now'));
}

function toolbar(d) {
  const seg = (label, val) => {
    const b = h('button', {class: S.merged.cols === val ? 'on' : ''}, label);
    b.onclick = () => { S.merged.cols = val; redraw(); };
    return b;
  };
  const cb = (label, key) => {
    const i = h('input', {type: 'checkbox'}); i.checked = S.merged[key];
    i.onchange = () => { S.merged[key] = i.checked; redraw(); };
    return h('label', {class: 'small'}, i, ' ', label);
  };
  const q = h('input', {type: 'text', placeholder: 'filter columns', value: S.merged.q});
  q.oninput = () => { S.merged.q = q.value; redraw(); };
  return h('div', {class: 'card mtoolbar'},
    h('div', {class: 'seg'}, seg('Hand layout', 'hand'), seg('Main columns', 'main'), seg('All columns', 'all')),
    cb('hide empty', 'hideEmpty'), cb('show ids', 'showIds'), cb('show excluded', 'showExcluded'),
    cb('only rows with SI values', 'onlySI'), q,
    h('span', {class: 'grow'}),
    h('span', {class: 'small'}, `${d.rows.length} rows · ${cols().length} of ${d.columns.length} columns`),
    h('span', {class: 'sep'}),
    h('button', {class: 'btn', title: 'add a formulation the merge missed', onclick: addRow}, '+ row'),
    h('button', {class: 'btn', title: d.can_remerge ? 'run the merge for this paper again'
        : 'no --merge_cmd: shows the command to run where merge_v5 lives', onclick: () => doRemerge(d)},
      '↻ Re-merge'),
    h('button', {class: 'btn', title: 'merge every paper that has never been merged or is out of '
        + 'date — runs in the background, shift-click to re-merge every paper',
      onclick: e => mergeAll(d, e.shiftKey)}, '↻↻ Merge all papers'),
    h('button', {class: 'btn pri', title: 'write dataset_final.csv / .xlsx from every paper + your edits',
      onclick: buildFinal}, 'Build final table'),
    h('span', {class: 'small', id: 'mnote'}));


}

function checks(d) {
  const box = h('div', {class: 'card'}, h('h3', {}, 'Cross-check with the figure legends'));
  if (!d.crosscheck.length) { box.append(h('div', {class: 'small'}, 'Nothing to report.')); return box; }
  box.append(h('div', {class: 'mcounts'},
    ['error', 'warn', 'info'].map(s => d.counts[s] ? h('span', {class: 'pill ' + s}, d.counts[s] + ' ' + s) : null)));
  for (const f of d.crosscheck) {
    box.append(h('div', {class: 'finding ' + f.severity},
      h('b', {}, f.kind), ' — ', h('span', {class: 'mname'}, f.what || ''),
      h('div', {class: 'small'}, f.detail),
      f.fix ? h('div', {class: 'fix'}, '→ ' + f.fix) : null));
  }
  return box;
}

function startEdit(td, d, i, c) {
  const r = d.rows[i], m = d.meta[i];
  const cur = (r[c] === null || r[c] === undefined) ? '' : String(r[c]);
  const inp = h('input', {class: 'cellinp', value: cur});
  let finished = false;
  const finish = async (save) => {
    if (finished) return;
    finished = true;
    if (!save || inp.value === cur) { redraw(); return; }
    await post('/api/override', {base: S.base, key: m.key, column: c, value: inp.value,
                                 was: (d.merged_rows[i] || {})[c]}, c + ' saved');
  };
  inp.onkeydown = e => {
    if (e.key === 'Enter') { e.preventDefault(); finish(true); }
    else if (e.key === 'Escape') { e.preventDefault(); finish(false); }
  };
  inp.onblur = () => finish(true);
  td.replaceChildren(inp);
  inp.focus(); inp.select();
}

function rowActions(d, i) {
  const r = d.rows[i], m = d.meta[i];
  const kids = [];
  if (r.is_main) kids.push(h('span', {title: 'the formulation the paper is about'}, '★'));
  kids.push(h('button', {class: 'x', title: m.excluded ? 'put this row back in the final table'
      : 'leave this row out of the final table',
    onclick: () => post('/api/row_exclude', {base: S.base, key: m.key, excluded: !m.excluded},
                        m.excluded ? 'row included again' : 'row excluded')}, m.excluded ? '⊕' : '⊘'));
  if (m.is_new) kids.push(h('button', {class: 'x', title: 'delete this hand-added row',
    onclick: () => confirm('Delete the row "' + r.formulation + '"?')
      && post('/api/row_drop', {base: S.base, key: m.key}, 'row deleted')}, '×'));
  if (m.edited.length) kids.push(h('button', {class: 'x', title: 'reset every edit of this row: '
      + m.edited.join(', '),
    onclick: () => confirm('Reset ' + m.edited.length + ' edit(s) of "' + r.formulation + '"?')
      && post('/api/override_reset', {base: S.base, key: m.key}, 'row reset')}, '↺'));
  return kids;
}

function table(d) {
  const lay = layout(), firsts = new Set(lay.map(t => t.cols[0] && t.cols[0].c));
  const cs = lay.flatMap(t => t.cols.length ? t.cols.map(x => x.c) : [null]);   // null = a closed topic
  const body = h('tbody', {});
  d.rows.forEach((r, i) => {
    const key = 'm:' + i, m = d.meta[i];
    if (m.excluded && !S.merged.showExcluded) return;
    if (S.merged.onlySI && !rowHasSI(d, r)) return;
    const staleCols = new Set((m.stale || []).map(s => s.column));
    const tr = h('tr', {'data-key': key, class: [key === S.merged.sel ? 'on' : '',
                                                 m.excluded ? 'excl' : ''].filter(Boolean).join(' ')});
    tr.append(h('td', {class: 'act'}, rowActions(d, i)));
    for (const c of cs) {
      if (c === null) { tr.append(h('td', {class: 'fold tfirst'}, '')); continue; }
      const rec = traceRec(d, r, c);
      const flagged = !!(rec && rec.flags && rec.flags.length);
      const edited = m.edited.includes(c), derived = (m.derived || []).includes(c);
      const editable = d.editable[c] !== false;
      const cc = calcOf(rec);
      const cls = [c === 'formulation' ? 'fz' : firsts.has(c) ? 'tfirst' : '', NUMCOL.test(c) ? 'num' : '', rec && !edited ? 'has' : '',
                   flagged && !edited ? 'flagged' : '', isSI(rec) && !edited ? 'si' : '',
                   siConflict(rec).length && !edited ? 'siconf' : '',
                   staleCols.has(c) ? 'stale' : edited ? 'ovr' : '',
                   derived ? 'deriv' : '', cc && !edited ? 'calc' : '',
                   editable ? '' : 'ro'].filter(Boolean).join(' ');
      const title = edited ? 'your value (merge said ' + fmt((d.merged_rows[i] || {})[c]) + ')'
        + (m.notes[c] ? ' — ' + m.notes[c] : '')
        : derived ? 'recomputed from ' + d.derived[c] + ' because you edited it'
        : !editable ? c + ' is computed by the merge: not editable here'
        : cc ? eqText(cc.with_numbers || cc.equation)
        : rec ? (rec.text || '') + ' — ' + (rec.from_text || '') : 'double-click to edit';
      const td = h('td', {class: cls, title}, fmt(r[c]));
      td.onclick = () => {
        S.merged.cell = {row: i, col: c}; S.merged.sel = key;
        document.querySelectorAll('#mtable td.cur').forEach(x => x.classList.remove('cur'));
        td.classList.add('cur');
        document.querySelectorAll('#mtable tbody tr').forEach(x => x.classList.toggle('on', x.dataset.key === key));
        document.querySelectorAll('#list li').forEach(li => li.classList.toggle('on', li.dataset.key === key));
        $('#mdetail').replaceChildren(detail(d));
      };
      if (editable) td.ondblclick = () => startEdit(td, d, i, c);
      tr.append(td);
    }
    body.append(tr);
  });
  return h('div', {class: 'card'},
    h('div', {class: 'small', style: 'margin-bottom:6px'},
      'Double-click a cell to correct it. Edits are saved in review_data/overrides/ and are re-applied '
      + 'after every merge, so they survive a re-run. A GREEN cell marked SI did not come from the '
      + 'article but from its supplementary information; a red one is where the two disagree.'),
    topicChips(d, lay),
    h('div', {class: 'mscroll', id: 'mscroll',
              onscroll: e => { S.merged.scroll = {base: S.base, x: e.target.scrollLeft, y: e.target.scrollTop}; }},
      h('table', {class: 'mt', id: 'mtable'}, h('thead', {}, headRows(lay)), body)),
    h('div', {id: 'mmsg'}));
}

function calcCard(d) {
  const found = [];
  d.rows.forEach((r, i) => {
    for (const c of d.columns) {
      const rec = traceRec(d, r, c), cc = calcOf(rec);
      if (cc && !found.some(x => x.rec === rec)) found.push({row: r, col: c, rec, cc});
    }
  });
  if (!found.length) return null;
  const box = h('div', {class: 'card'}, h('h3', {}, `Calculated values (${found.length})`),
    h('div', {class: 'small'}, 'Every number the merge worked out instead of reading: the equation '
      + 'and the same equation with the numbers put in, so you can check it.'));
  for (const x of found) {
    box.append(h('details', {},
      h('summary', {}, `${x.row.formulation} · ${x.col} = ${fmt(x.row[x.col])}`
        + (x.rec.from_text ? '  (' + x.rec.from_text + ')' : '')),
      eqBox(x.cc)));
  }
  return box;
}

function editsCard(d) {
  const rows = [];
  d.meta.forEach((m, i) => {
    m.edited.forEach(c => rows.push({i, m, c}));
  });
  const box = h('div', {class: 'card'}, h('h3', {}, `Your edits (${rows.length})`));
  if (!rows.length && !d.meta.some(m => m.is_new || m.excluded)) {
    box.append(h('div', {class: 'small'}, 'None yet. Double-click a cell in the table to correct a value.'));
    return box;
  }
  if (rows.length) box.append(h('div', {class: 'mscroll'}, h('table', {class: 'mt'},
    h('thead', {}, h('tr', {}, ['formulation', 'column', 'merge said', 'your value', 'note', ''].map(t => h('th', {}, t)))),
    h('tbody', {}, rows.map(x => h('tr', {},
      h('td', {}, d.rows[x.i].formulation), h('td', {}, x.c),
      h('td', {class: 'small'}, fmt((d.merged_rows[x.i] || {})[x.c])),
      h('td', {}, fmt(d.rows[x.i][x.c])), h('td', {class: 'small'}, x.m.notes[x.c] || ''),
      h('td', {}, h('button', {class: 'x', title: 'reset this cell',
        onclick: () => post('/api/override_reset', {base: S.base, key: x.m.key, column: x.c},
                            x.c + ' reset')}, '↺'))))))));
  const added = d.meta.filter(m => m.is_new), excl = d.meta.filter(m => m.excluded);
  if (added.length) box.append(h('div', {class: 'small', style: 'margin-top:6px'},
    'added by hand: ' + added.map(m => d.rows[d.meta.indexOf(m)].formulation).join(', ')));
  if (excl.length) box.append(h('div', {class: 'small'},
    'excluded from the final table: ' + excl.map(m => d.rows[d.meta.indexOf(m)].formulation).join(', ')));
  return box;
}

function siBanner(rec) {
  const conf = siConflict(rec);
  return h('div', {class: 'sibox'},
    h('b', {style: 'color:#2e7d4f'}, '\u2b1b ' + siKind(rec)),
    h('div', {class: 'small'}, 'This value is NOT from the article: the merge took it from the '
      + 'supplementary information because the article left this cell empty. Correct it like any other.'),
    conf.length ? h('div', {class: 'warnings', style: 'margin-top:4px'},
      conf.map(f => h('div', {}, '\u26a0 ' + f))) : null);
}

function siCard(d) {
  const si = d.si, cells = siCells(d);
  if (!si && !cells.length) return null;
  const box = h('div', {class: 'card'}, h('h3', {}, 'From the supplementary information'));
  if (si) box.append(h('div', {class: 'mkv'},
    kv('SI documents', (si.documents || []).map(x => x.document).join(', ') || '(none)'),
    kv('values filled', Object.keys(si.filled || {}).map(f => f + ' +' + si.filled[f]).join(', ') || 'none'),
    kv('priority', (si.priority || []).join('  >  '))));
  if (!cells.length) {
    box.append(h('div', {class: 'small', style: 'margin-top:6px'},
      'No cell of this paper is filled from the SI.'));
  } else {
    box.append(h('div', {class: 'small', style: 'margin:6px 0'},
      cells.length + ' cell(s) come from the SI (green in the table). Click one to open it and correct it.'));
    box.append(h('div', {class: 'mscroll'}, h('table', {class: 'mt'},
      h('thead', {}, h('tr', {}, ['formulation', 'column', 'value', 'where in the SI'].map(t => h('th', {}, t)))),
      h('tbody', {}, cells.map(x => {
        const tr = h('tr', {style: 'cursor:pointer'},
          h('td', {}, x.row.formulation), h('td', {}, x.col), h('td', {}, fmt(x.row[x.col])),
          h('td', {class: 'small'}, (siKind(x.rec) || '')
            + (x.rec.from_text ? ' \u2014 ' + x.rec.from_text : '')));
        tr.onclick = () => {
          S.merged.cell = {row: x.i, col: x.col};
          $('#mdetail').replaceChildren(detail(d));
          select('m:' + x.i);
        };
        return tr;
      })))));
  }
  const conf = (si && si.conflicts) || [];
  if (conf.length) box.append(
    h('h3', {style: 'margin-top:12px'}, 'The SI and the article disagree (' + conf.length + ')'),
    h('div', {class: 'small'}, 'The article\u2019s value was kept, so these cells are NOT from the SI. '
      + 'One of the two extractions is wrong: check them.'),
    h('div', {class: 'mscroll'}, h('table', {class: 'mt'},
      h('thead', {}, h('tr', {}, ['field', 'formulation', 'the article says', 'the SI says', 'SI source']
        .map(t => h('th', {}, t)))),
      h('tbody', {}, conf.map(x => h('tr', {},
        h('td', {}, x.field || ''), h('td', {}, x.sample || ''),
        h('td', {}, fmt(x.paper_value) + (x.paper_source ? ' (' + x.paper_source + ')' : '')),
        h('td', {}, fmt(x.si_value)), h('td', {class: 'small'}, x.si_source || '')))))));
  const un = (si && si.unassigned) || [];
  if (un.length) box.append(h('details', {style: 'margin-top:8px'},
    h('summary', {}, un.length + ' SI value(s) under a formulation name the article does not have'),
    h('div', {class: 'small'}, 'These were NOT used, on purpose: a wrong row is worse than a missing '
      + 'value. If one of these names IS a formulation of this paper, map it with --si-alias and merge again.'),
    h('div', {class: 'mscroll'}, h('table', {class: 'mt'},
      h('thead', {}, h('tr', {}, ['field', 'name in the SI', 'value', 'document'].map(t => h('th', {}, t)))),
      h('tbody', {}, un.map(u => h('tr', {},
        h('td', {}, u.field || ''), h('td', {}, u.sample_in_si || ''),
        h('td', {}, fmt(u.value)), h('td', {class: 'small'}, u.document || ''))))))));
  if (si && (si.errors || []).length) box.append(h('div', {class: 'warnings', style: 'margin-top:6px'},
    si.errors.map(e => h('div', {}, '\u26a0 ' + [e.document, e.step, e.error].filter(Boolean).join(' / ')))));
  return box;
}

function detail(d) {
  const c = S.merged.cell;
  if (!c) return h('div', {class: 'card'}, h('h3', {}, 'Value detail'),
    h('div', {class: 'small'}, 'Click a cell. A blue left border means the value has a trace record; '
      + 'an orange one means it is flagged.'));
  const r = d.rows[c.row], id = traceId(d, r, c.col), rec = traceRec(d, r, c.col);
  const box = h('div', {class: 'card'}, h('h3', {}, c.col),
    h('div', {class: 'mkv'}, kv('formulation', r.formulation), kv('value', fmt(r[c.col]) || '(empty)')));
  if (!rec) {
    box.append(h('div', {class: 'small', style: 'margin-top:6px'},
      id ? 'id ' + id + ' is not in ' + (d.base || '') + '_trace.json'
         : 'no trace id for this column: it is derived (category, charge group), paper-level, or empty'));
    box.append(overrideBox(d, c.row, c.col));
    return box;
  }
  const recs = traceRecs(d, r, c.col);
  if (recs.length > 1) box.append(h('div', {class: 'small', style: 'margin-top:6px'},
    recs.length + ' values in this cell, each with its own source:'),
    ...recs.map((x, k) => h('div', {class: 'mkv', style: 'margin-top:4px'},
      kv('value ' + (k + 1), [x.text, x.unit].filter(Boolean).join(' ')), kv('from', x.from_text || x.source || ''),
      x.schedule ? kv('schedule', x.schedule) : null, kv('id', x.id))),
    h('div', {class: 'small', style: 'margin-top:8px'}, 'Details of value 1:'));
  const pairs = [['raw text', rec.text], ['value', rec.value], ['sd', rec.sd], ['operator', rec.operator],
    ['min', rec.min], ['max', rec.max], ['unit', rec.unit], ['unit as written', rec.unit_raw],
    ['unit note', rec.unit_note], ['source', rec.source], ['from', rec.from_text], ['attached', rec.attached],
    ['organ', rec.organ], ['time (h)', rec.time_h], ['size type', rec.size_type], ['state', rec.state],
    ['comparison', rec.comparasion], ['cell line', rec.cell_line], ['schedule', rec.schedule],
    ['drug', rec.drug || rec.therapeutic_molecule], ['row context', rec.row_context], ['id', rec.id]];
  box.append(h('div', {class: 'mkv', style: 'margin-top:6px'},
    pairs.filter(p => p[1] !== undefined && !isEmpty(p[1])).map(p => kv(p[0], String(p[1])))));
  if (isSI(rec)) box.append(siBanner(rec));
  box.append(overrideBox(d, c.row, c.col));
  const cc = calcOf(rec);
  if (cc) box.append(h('details', {open: true}, h('summary', {}, 'how this number was calculated'),
    eqBox(cc)));
  if (rec.flags && rec.flags.length) box.append(h('div', {class: 'warnings'}, rec.flags.map(f => h('div', {}, '⚠ ' + f))));
  if (rec.from) box.append(h('details', {}, h('summary', {}, 'raw "from"'),
    h('pre', {class: 'mono'}, JSON.stringify(rec.from, null, 1))));
  return box;
}

function overrideBox(d, i, c) {
  const r = d.rows[i], m = d.meta[i], merged = (d.merged_rows[i] || {})[c];
  if (d.editable[c] === false) {
    const why = d.derived[c] ? 'recomputed from ' + d.derived[c] : 'computed by the merge';
    return h('div', {class: 'ovbox small'}, c + ' is not editable here: ' + why + '.');
  }
  const edited = m.edited.includes(c);
  const stale = (m.stale || []).find(s => s.column === c);
  const val = h('input', {class: 'v', value: (r[c] === null || r[c] === undefined) ? '' : String(r[c])});
  const nte = h('input', {class: 'v', placeholder: 'why (optional, goes into the final table)',
                          value: edited ? (m.notes[c] || '') : ''});
  const box = h('div', {class: 'ovbox'},
    h('div', {class: 'was'}, edited ? 'merge said ' + fmt(merged) + ' — your value:' : 'correct this value:'),
    val, h('div', {style: 'height:4px'}), nte,
    h('div', {style: 'margin-top:6px;display:flex;gap:6px'},
      h('button', {class: 'btn pri', onclick: () => post('/api/override',
        {base: S.base, key: m.key, column: c, value: val.value, note: nte.value, was: merged},
        c + ' saved')}, 'Save'),
      edited ? h('button', {class: 'btn', onclick: () => post('/api/override_reset',
        {base: S.base, key: m.key, column: c}, c + ' reset')}, 'Reset to merge') : null));
  if (stale) box.append(h('div', {class: 'warnings', style: 'margin:6px 0 0'},
    '⚠ the merge now says ' + fmt(stale.merged_now) + ', your value replaced ' + fmt(stale.was_at_edit)
    + '. Your value is being used.'));
  val.onkeydown = e => { if (e.key === 'Enter') box.querySelector('.btn.pri').click(); };
  return box;
}

function legendBox(d) {
  const box = h('div', {class: 'card'}, h('h3', {}, 'Figure legends'));
  if (!d.legend) {
    box.append(h('div', {class: 'small'}, 'No ' + d.base + '_legend.json found. Pass --legend_dir '
      + 'with the legend_mapper output to cross-check group names, doses, routes and co-treatments.'));
    return box;
  }
  const figs = Object.entries(d.legend.figures);
  figs.sort((a, b) => (a[1].figure_number || 0) - (b[1].figure_number || 0));
  if (!figs.length) box.append(h('div', {class: 'small'}, 'the legend file has no figures'));
  const cols9 = ['label', 'sample_code', 'control', 'doses', 'schedule', 'route', 'co-treatment', 'conf.', 'evidence'];
  for (const pair of figs) {
    const k = pair[0], f = pair[1];
    const gs = Object.keys(f.legend || {}).map(x => f.legend[x]);
    box.append(h('details', {},
      h('summary', {}, `Fig. ${f.figure_number === null || f.figure_number === undefined ? k : f.figure_number}`
        + ` — ${gs.length} groups`
        + (f.reference_control ? ` · control: ${f.reference_control}` : ' · no control')
        + (f.tumour_figure ? ' · tumour figure' : '')
        + (f.llm_called ? '' : ' · regex only')),
      h('div', {class: 'mscroll'}, h('table', {class: 'mt'},
        h('thead', {}, h('tr', {}, cols9.map(t => h('th', {}, t)))),
        h('tbody', {}, gs.map(e => h('tr', {},
          h('td', {}, e.label), h('td', {}, e.sample_code || ''),
          h('td', {}, e.is_reference_control ? 'reference' : (e.is_control ? 'yes' : '')),
          h('td', {}, (e.doses || []).map(x =>
            [x.molecule, x.value, x.unit].filter(v => v !== null && v !== undefined && v !== '').join(' ')).join('; ')),
          h('td', {}, e.schedule || ''), h('td', {}, e.route || ''),
          h('td', {}, (e.co_treatment || []).join(', ')),
          h('td', {}, e.confidence || ''), h('td', {class: 'small'}, e.evidence || '')))))),
      (f.warnings || []).length ? h('div', {class: 'warnings'}, f.warnings.map(w => h('div', {}, '⚠ ' + w))) : null));
  }
  return box;
}

function extras(d) {
  const box = h('div', {class: 'card'}, h('h3', {}, 'What merge did with the names'));
  const mf = d.main_formulation || {};
  box.append(h('div', {class: 'mkv'},
    kv('main formulation', (mf.name || '(none)') + (mf.rule ? ' — ' + mf.rule : '')),
    kv('drugs of the paper', (d.paper_drugs || []).join(', ') || '(none)')));
  if (d.unassigned.length) box.append(h('details', {},
    h('summary', {}, `${d.unassigned.length} values not attached to any formulation`),
    h('div', {class: 'mscroll'}, h('table', {class: 'mt'},
      h('thead', {}, h('tr', {}, ['field', 'value', 'sample as written', 'why', 'from'].map(t => h('th', {}, t)))),
      h('tbody', {}, d.unassigned.map(u => h('tr', {},
        h('td', {}, u.field || ''), h('td', {}, fmt(u.text !== undefined ? u.text : u.value)),
        h('td', {}, u.sample_code || ''), h('td', {class: 'small'}, u.reason || ''),
        h('td', {class: 'small'}, u.from_text || ''))))))));
  if (d.dropped_names.length) box.append(h('details', {},
    h('summary', {}, `${d.dropped_names.length} candidate names dropped`),
    h('div', {class: 'mscroll'}, h('table', {class: 'mt'},
      h('thead', {}, h('tr', {}, ['name', 'found in', 'reason'].map(t => h('th', {}, t)))),
      h('tbody', {}, d.dropped_names.map(x => h('tr', {},
        h('td', {}, x.name), h('td', {}, x.found_in || ''), h('td', {class: 'small'}, x.reason || ''))))))));
  box.append(h('details', {}, h('summary', {}, 'files read'),
    h('div', {class: 'mkv'}, Object.keys(d.files).map(k => kv(k, d.files[k] || '(not found)')))));
  return box;
}

function redraw() {
  const d = M(); if (!d) return;
  const at = S.merged.scroll;                    // keep the place in the table after an edit
  const typing = document.activeElement && document.activeElement.placeholder === 'filter columns';
  $('#view').replaceChildren(h('div', {class: 'mwrap'},
    h('div', {class: 'mleft'}, toolbar(d), h('div', {id: 'mstatus'}), staleBanner(d), table(d), checks(d),
      siCard(d), calcCard(d), editsCard(d), legendBox(d), extras(d)),
    h('div', {class: 'mright', id: 'mdetail'}, detail(d))));
  if (at.base === S.base) { $('#mscroll').scrollLeft = at.x; $('#mscroll').scrollTop = at.y; }
  if (typing) { const i = $('.mtoolbar input[type=text]'); i.focus(); i.setSelectionRange(i.value.length, i.value.length); }
}

async function draw() {
  const view = $('#view');
  if (!M()) {
    view.replaceChildren(h('div', {class: 'empty'}, 'Loading merged table…'));
    try { S.merged.cache[S.base] = await api('/api/merged?base=' + encodeURIComponent(S.base)); }
    catch (e) { view.replaceChildren(h('div', {class: 'empty'}, 'Error: ' + e.message)); return; }
    if (S.tab !== 'merged') return;
  }
  const d = M();
  S.merged.cell = null;
  renderList();
  $('#prog').replaceChildren(`${d.rows.length} rows · ${d.counts.error} to fix · ${d.counts.warn} to check`);
  if (!d.have_formulations) {
    // never a dead end: the merge can be started from here, and its output is shown here
    const where = d.files && d.files.formulations;
    view.replaceChildren(h('div', {class: 'mwrap'},
      h('div', {class: 'mleft'},
        h('div', {id: 'mstatus'}),
        h('div', {class: 'card'},
          h('h3', {}, 'This paper has not been merged yet'),
          h('div', {class: 'small'}, `No ${d.base}_formulations.json in the folder given by `
            + `--merged_dir${where ? ' (' + where + ')' : ''}.`),
          d.can_remerge
            ? h('div', {},
                h('div', {class: 'small', style: 'margin:8px 0 6px'},
                  'Run the merge for this paper now — the output appears below:'),
                h('button', {class: 'btn pri', onclick: () => doRemerge(d)}, '↻ Merge this paper'),
                h('button', {class: 'btn', style: 'margin-left:6px',
                  title: 'merge every paper that has never been merged or is out of date — runs in '
                    + 'the background, one at a time; shift-click to re-merge every paper',
                  onclick: e => mergeAll(d, e.shiftKey)}, '↻↻ Merge all papers'),
                h('button', {class: 'btn', style: 'margin-left:6px', onclick: reload}, 'Reload'))
            : h('div', {},
                h('div', {class: 'small', style: 'margin:8px 0 6px'},
                  'No --merge_cmd was given. Run this where merge_v5 lives, then press Reload:'),
                h('div', {class: 'msgbox'}, d.remerge_command || '(start the app with --merged_dir too)'),
                h('div', {class: 'small', style: 'margin:6px 0'},
                  'To merge every paper from here instead, restart the app with --merge_cmd '
                  + '(and --merged_dir) and use “↻↻ Merge all papers”.'),
                h('button', {class: 'btn', onclick: reload}, 'Reload')),
          h('div', {id: 'mmsg'}))),
      h('div', {class: 'mright'}, legendBox(d))));
    clearTimeout(S.merged.statusTimer);
    tickStatus();
    return;
  }
  redraw();
  clearTimeout(S.merged.statusTimer);
  tickStatus();
}

function mitems() {
  const d = M(); if (!d || !d.rows) return [];
  return d.rows.map((r, i) => ({
    key: 'm:' + i, page: null, obj: r,
    label: (r.is_main ? '★ ' : '') + r.formulation + ' · ' + r.role + (r.n_flags ? ` · ${r.n_flags} flags` : ''),
    status: null,
  }));
}

const _renderAll = renderAll, _items = items, _select = select;

renderAll = function () {
  if (S.tab !== 'merged') { document.body.classList.remove('mtab'); return _renderAll(); }
  document.body.classList.add('mtab');
  $('#filters').replaceChildren(h('span', {class: 'small'}, 'one row per formulation — the rows of the final Excel'));
  draw();
};
items = function () { return S.tab === 'merged' ? mitems() : _items(); };
select = function (key) {
  if (S.tab !== 'merged') return _select(key);
  S.merged.sel = key;
  document.querySelectorAll('#list li').forEach(li => li.classList.toggle('on', li.dataset.key === key));
  document.querySelectorAll('#mtable tbody tr').forEach(x => x.classList.toggle('on', x.dataset.key === key));
  const tr = document.querySelector('#mtable tbody tr[data-key="' + key + '"]');
  if (tr) {
    if (tr.scrollIntoView) tr.scrollIntoView({block: 'center'});
    tr.classList.add('mflash');
    setTimeout(() => tr.classList.remove('mflash'), 1200);
  }
};
})();
"""
