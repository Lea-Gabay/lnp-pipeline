"""
evaluate.py
===========
Score the model's extraction against the hand extraction.

    python evaluate.py --gold hand_extraction.xlsx --pred model_extraction.xlsx \
                       --out eval_out [--boot 2000] [--score-unannotated]

Both files may be .xlsx or .csv and need not have the same columns: only the columns
present in both are scored, and the rest are listed in the report.

Written to --out:
    report.xlsx    summary / per_field / per_paper / errors / coverage / skipped
    metrics.json   the same numbers, machine readable
    errors.csv     every wrong, missed and invented value  <- read this one first

Three rules that make the numbers mean what they say
----------------------------------------------------
1. Rows are matched on formulation name before any cell is compared, with hard blocks
   on names that differ by a number or a route (AD-LP (iv.) is not AD-LP (it.)).
2. Paper-level columns (paper_tumor_model, paper_therapy, ...) are scored ONCE per
   paper.  They repeat on every row, so scoring them per row would count the tumour
   model of the 7-formulation paper seven times and drown the 4-formulation ones.
3. Columns the hand file never fills are NOT scored by default.  Everything the model
   put there would otherwise count as invented, which is only true if the annotator
   really checked that section and found nothing.  They are reported apart, with their
   counts, so you can decide per column (--score-unannotated scores them).
"""
from __future__ import annotations

import argparse
import csv
import json
import random
import statistics
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Optional

from compare import (FN, FP, SKIP, TN, TP, WRONG, Cell, compare_biodist, compare_cargo,
                     compare_cell, match_rows)
from field_spec import PAPER_LEVEL, is_null, is_scorable, is_unresolved, spec_for
from loader import align_columns, load_sections, load_table
import analysis


class Counts:
    __slots__ = ("tp", "fp", "fn", "tn", "wrong", "skip",
                 "w_tp", "w_fp", "w_fn", "w_wrong", "abs_errs", "rel_errs")

    def __init__(self):
        self.tp = self.fp = self.fn = self.tn = self.wrong = self.skip = 0
        self.w_tp = self.w_fp = self.w_fn = self.w_wrong = 0.0
        self.abs_errs: List[float] = []
        self.rel_errs: List[float] = []

    def add(self, c: Cell) -> None:
        w = c.weight
        if c.outcome == TP:      self.tp += 1;    self.w_tp += w
        elif c.outcome == FP:    self.fp += 1;    self.w_fp += w
        elif c.outcome == FN:    self.fn += 1;    self.w_fn += w
        elif c.outcome == WRONG: self.wrong += 1; self.w_wrong += w
        elif c.outcome == SKIP:  self.skip += 1
        else:                    self.tn += 1
        if c.abs_err is not None: self.abs_errs.append(c.abs_err)
        if c.rel_err is not None: self.rel_errs.append(c.rel_err)

    def merge(self, o: "Counts") -> None:
        self.tp += o.tp; self.fp += o.fp; self.fn += o.fn
        self.tn += o.tn; self.wrong += o.wrong; self.skip += o.skip
        self.w_tp += o.w_tp; self.w_fp += o.w_fp
        self.w_fn += o.w_fn; self.w_wrong += o.w_wrong
        self.abs_errs += o.abs_errs; self.rel_errs += o.rel_errs

    @staticmethod
    def _clean(x: float) -> Optional[float]:
        return None if x != x else round(x, 4)

    def prf(self, weighted: bool = True) -> Dict[str, float]:
        tp, fp, fn, wr = ((self.w_tp, self.w_fp, self.w_fn, self.w_wrong) if weighted
                          else (self.tp, self.fp, self.fn, self.wrong))
        # a wrong value is both a false positive and a false negative
        p_den, r_den = tp + fp + wr, tp + fn + wr
        p = tp / p_den if p_den else float("nan")
        r = tp / r_den if r_den else float("nan")
        if not p_den and not r_den:
            f1 = float("nan")        # the field is on neither side: nothing to score
        elif p != p or r != r or p + r == 0:
            f1 = 0.0                 # one side empty, or nothing right: a score of 0
        else:
            f1 = 2 * p * r / (p + r)
        return {"precision": p, "recall": r, "f1": f1}

    def summary(self) -> Dict[str, Any]:
        d = {"TP": self.tp, "WRONG": self.wrong, "FN": self.fn, "FP": self.fp,
             "TN": self.tn, "SKIP": self.skip}
        d.update({k: self._clean(v) for k, v in self.prf().items()})
        d.update({k + "_unweighted": self._clean(v)
                  for k, v in self.prf(weighted=False).items()})
        if self.abs_errs:
            d["mae"] = round(statistics.fmean(self.abs_errs), 4)
            d["median_abs_err"] = round(statistics.median(self.abs_errs), 4)
        if self.rel_errs:
            d["mape_pct"] = round(100 * statistics.fmean(self.rel_errs), 2)
        n_gold, n_empty = self.tp + self.wrong + self.fn, self.fp + self.tn
        d["miss_rate"] = round(self.fn / n_gold, 4) if n_gold else None
        d["value_accuracy"] = round(self.tp / (self.tp + self.wrong), 4) \
            if (self.tp + self.wrong) else None
        d["hallucination_rate"] = round(self.fp / n_empty, 4) if n_empty else None
        return d


# A grouped block is reported where its first constituent column sits in the workbook,
# so 'therapeutic_molecule' lands under 'Therapeutic Molecule' and not at the end.
GROUP_ANCHOR = {"therapeutic_molecule": "therapeutic_molecule_a",
                "dose_mg_kg": "dose_a_mg_kg",
                "biodist_offtarget_organ": "biodist_offtarget_1_organ",
                "biodist_offtarget_value": "biodist_offtarget_1_value",
                "biodist_offtarget_unit": "biodist_offtarget_1_unit"}


def order_key(gold_cols: List[str]):
    """Sort fields into the order they appear in the hand extraction, not alphabetically.
    A field the workbook does not have goes last, keeping its relative order."""
    pos = {c: i for i, c in enumerate(gold_cols)}

    def key(field: str):
        anchor = GROUP_ANCHOR.get(field, field)
        return (0, pos[anchor]) if anchor in pos else (1, field)
    return key


def by_paper(rows: List[Dict[str, Any]]) -> Dict[str, List[Dict[str, Any]]]:
    out: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for r in rows:
        out[str(r.get("paper", "")).strip()].append(r)
    return dict(out)


def annotated_columns(gold_rows, cols) -> List[str]:
    """Columns the hand file actually fills at least once."""
    return [c for c in cols
            if any(not is_null(r.get(c)) and not is_unresolved(r.get(c)) for r in gold_rows)]


def evaluate(gold_rows, pred_rows, row_cols, paper_cols,
             do_cargo: bool = True, do_biodist: bool = True,
             field_order=None) -> Dict[str, Any]:
    g_by_p, p_by_p = by_paper(gold_rows), by_paper(pred_rows)
    per_field: Dict[str, Counts] = defaultdict(Counts)
    per_paper: Dict[str, Counts] = defaultdict(Counts)
    errors: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    warnings: List[str] = []
    rows_stat = {"matched": 0, "missed": 0, "invented": 0}
    paper_rows: Dict[str, Dict[str, int]] = {}

    gold_pos = {(str(r.get("paper")), str(r.get("formulation"))): i
                for i, r in enumerate(gold_rows)}

    def record(paper: str, formulation: str, cell: Cell) -> None:
        per_field[cell.column].add(cell)
        per_paper[paper].add(cell)
        if cell.outcome in (WRONG, FN, FP):
            errors.append({"paper": paper, "formulation": formulation,
                           "column": cell.column, "outcome": cell.outcome,
                           "gold": cell.gold, "pred": cell.pred, "detail": cell.detail,
                           "_row": gold_pos.get((paper, str(formulation)), 10 ** 6)})
        elif cell.outcome == SKIP:
            skipped.append({"paper": paper, "formulation": formulation,
                            "column": cell.column, "gold_note": cell.gold,
                            "pred": cell.pred})

    for paper in g_by_p:                      # insertion order = hand-file order
        g_rows = g_by_p[paper]
        p_rows = p_by_p.get(paper, [])
        pairs, un_g, un_p, warn = match_rows(g_rows, p_rows)
        warnings += [f"[{paper}] {w}" for w in warn]
        rows_stat["matched"] += len(pairs)
        rows_stat["missed"] += len(un_g)
        rows_stat["invented"] += len(un_p)
        paper_rows[paper] = {"gold_rows": len(g_rows), "pred_rows": len(p_rows),
                             "matched": len(pairs), "missed": len(un_g),
                             "invented": len(un_p)}

        # ---- paper-level columns: once per paper, from the first row that has a value
        def first(rows, col):
            for r in rows:
                v = r.get(col)
                if not is_null(v):
                    return v
            return None

        for c in paper_cols:
            record(paper, "<paper>", compare_cell(c, first(g_rows, c), first(p_rows, c)))

        # ---- formulation-level columns
        for gi, pi, _s in pairs:
            g, p = g_rows[gi], p_rows[pi]
            name = g.get("formulation")
            for c in row_cols:
                record(paper, name, compare_cell(c, g.get(c), p.get(c)))
            group: List[Cell] = []
            if do_cargo:
                group += compare_cargo(g, p)
            if do_biodist:
                group += compare_biodist(g, p)
            for cell in group:
                record(paper, name, cell)

        for gi in un_g:
            g = g_rows[gi]
            for c in row_cols:
                if not is_null(g.get(c)) and not is_unresolved(g.get(c)):
                    record(paper, g.get("formulation"),
                           Cell(c, FN, g.get(c), None, spec_for(c).weight, "row not found"))
            errors.append({"paper": paper, "formulation": g.get("formulation"),
                           "column": "<row>", "outcome": FN, "gold": g.get("formulation"),
                           "pred": "", "detail": "formulation missing from the model output",
                           "_row": gi})
        for pi in un_p:
            p = p_rows[pi]
            for c in row_cols:
                if not is_null(p.get(c)):
                    record(paper, p.get("formulation"),
                           Cell(c, FP, None, p.get(c), spec_for(c).weight, "row invented"))
            errors.append({"paper": paper, "formulation": p.get("formulation"),
                           "column": "<row>", "outcome": FP, "gold": "",
                           "pred": p.get("formulation"),
                           "detail": "formulation not in the hand extraction",
                           "_row": 10 ** 6 + pi})

    overall = Counts()
    for c in per_field.values():
        overall.merge(c)

    paper_f1 = [per_paper[p].prf()["f1"] for p in per_paper]
    clean = [v for v in paper_f1 if v == v]
    m, mi, iv = rows_stat["matched"], rows_stat["missed"], rows_stat["invented"]
    rp = m / (m + iv) if (m + iv) else float("nan")
    rr = m / (m + mi) if (m + mi) else float("nan")

    return {
        "rows": {"gold": len(gold_rows), "pred": len(pred_rows), **rows_stat,
                 "precision": Counts._clean(rp), "recall": Counts._clean(rr),
                 "f1": Counts._clean(2 * rp * rr / (rp + rr)) if (rp + rr) else 0.0},
        "cells_micro": overall.summary(),
        "cell_f1_macro": round(statistics.fmean(clean), 4) if clean else None,
        "per_field": {k: per_field[k].summary()
                      for k in sorted(per_field, key=field_order or (lambda x: x))},
        "per_paper": {p: {**paper_rows.get(p, {}), **per_paper[p].summary()}
                      for p in per_paper},
        "_errors": errors, "_skipped": skipped, "_warnings": warnings,
    }


def bootstrap_ci(gold_rows, pred_rows, row_cols, paper_cols, n=1000, seed=0,
                 do_cargo=True, do_biodist=True):
    """Cluster bootstrap over PAPERS: rows of one paper share a PDF, a parser run and a
    prompt, so resampling cells would give intervals several times too narrow."""
    g_by_p, p_by_p = by_paper(gold_rows), by_paper(pred_rows)
    papers, rng = list(g_by_p), random.Random(seed)
    micro, macro, rowf1 = [], [], []
    for _ in range(n):
        g, p = [], []
        for i, name in enumerate(rng.choice(papers) for _ in papers):
            g += [{**r, "paper": f"{name}#{i}"} for r in g_by_p[name]]
            p += [{**r, "paper": f"{name}#{i}"} for r in p_by_p.get(name, [])]
        if not g:
            continue
        res = evaluate(g, p, row_cols, paper_cols, do_cargo, do_biodist)
        if res["cells_micro"]["f1"] is not None:
            micro.append(res["cells_micro"]["f1"])
        if res["cell_f1_macro"] is not None:
            macro.append(res["cell_f1_macro"])
        if res["rows"]["f1"] is not None:
            rowf1.append(res["rows"]["f1"])

    def ci(xs):
        xs = sorted(x for x in xs if x == x)
        return [None, None] if not xs else [round(xs[int(.025 * (len(xs) - 1))], 4),
                                            round(xs[int(.975 * (len(xs) - 1))], 4)]
    return {"cell_f1_micro_ci95": ci(micro), "cell_f1_macro_ci95": ci(macro),
            "row_f1_ci95": ci(rowf1)}


# --------------------------------------------------------------------------- #

def write_report(out: Path, res, coverage, colinfo, unannotated_counts,
                 sections=None, conv=None, chart=None) -> None:
    sections = sections or {}
    import openpyxl
    from openpyxl.styles import Font
    wb = openpyxl.Workbook()

    def sheet(title, rows, header):
        ws = wb.create_sheet(title)
        ws.append(header)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append([r.get(h) if not isinstance(r.get(h), (list, tuple, set))
                       else "; ".join(map(str, r.get(h))) for h in header])
        ws.freeze_panes = "A2"
        for i, h in enumerate(header, 1):
            ws.column_dimensions[ws.cell(1, i).column_letter].width = \
                min(42, max(12, len(str(h)) + 4))
        return ws

    wb.remove(wb.active)
    r, c = res["rows"], res["cells_micro"]
    summary = [
        {"metric": "papers in both files", "value": coverage["papers_both"]},
        {"metric": "papers only in hand file", "value": "; ".join(coverage["gold_only"]) or "-"},
        {"metric": "papers only in model file", "value": "; ".join(coverage["pred_only"]) or "-"},
        {"metric": "", "value": ""},
        {"metric": "formulations matched", "value": r["matched"]},
        {"metric": "formulations missed by the model", "value": r["missed"]},
        {"metric": "formulations the model invented", "value": r["invented"]},
        {"metric": "row F1", "value": r["f1"]},
        {"metric": "", "value": ""},
        {"metric": "cell precision", "value": c["precision"]},
        {"metric": "cell recall", "value": c["recall"]},
        {"metric": "cell F1 (micro)", "value": c["f1"]},
        {"metric": "cell F1 (macro over papers)  <- headline", "value": res["cell_f1_macro"]},
        {"metric": "value accuracy (of the cells it filled where gold had one)",
         "value": c["value_accuracy"]},
        {"metric": "miss rate", "value": c["miss_rate"]},
        {"metric": "hallucination rate", "value": c["hallucination_rate"]},
        {"metric": "", "value": ""},
        {"metric": "cells right", "value": c["TP"]},
        {"metric": "cells wrong", "value": c["WRONG"]},
        {"metric": "cells missed", "value": c["FN"]},
        {"metric": "cells invented", "value": c["FP"]},
        {"metric": "cells correctly left empty", "value": c["TN"]},
        {"metric": "gold cells skipped (annotator question)", "value": c["SKIP"]},
    ]
    for k, v in (res.get("bootstrap") or {}).items():
        summary.append({"metric": k, "value": f"{v[0]} - {v[1]}"})
    sheet("summary", summary, ["metric", "value"])

    sheet("per_field",
          [{"field": k, "section": sections.get(k, ""), **v}
           for k, v in res["per_field"].items()],
          ["section", "field", "TP", "WRONG", "FN", "FP", "TN", "SKIP",
           "precision", "recall", "f1", "value_accuracy", "miss_rate",
           "hallucination_rate", "mae", "median_abs_err", "mape_pct"])
    sheet("per_paper", [{"paper": k, **v} for k, v in res["per_paper"].items()],
          ["paper", "gold_rows", "pred_rows", "matched", "missed", "invented",
           "TP", "WRONG", "FN", "FP", "SKIP", "precision", "recall", "f1"])
    sheet("errors", res["_errors"],
          ["paper", "formulation", "column", "outcome", "gold", "pred", "detail"])
    sheet("skipped_gold", res["_skipped"], ["paper", "formulation", "column", "gold_note", "pred"])
    sheet("columns", [{"column": k, "status": v} for k, v in colinfo.items()],
          ["column", "status"])
    sheet("unannotated_model_values",
          [{"column": k, "values_the_model_filled": v} for k, v in unannotated_counts.items()],
          ["column", "values_the_model_filled"])
    if res["_warnings"]:
        sheet("match_warnings", [{"warning": w} for w in res["_warnings"]], ["warning"])

    if conv:
        ws = sheet("convergence", conv["curve_rows"],
                   ["metric", "n_papers", "mean", "median", "sd", "ci_lo", "ci_hi",
                    "ci_half_width", "P(within +-0.05)", "n_draws"])
        head = ws.max_row + 2
        ws.cell(head, 1, "how many papers are needed").font = Font(bold=True)
        for i, (k, v) in enumerate(conv["needed"].items(), start=head + 1):
            ws.cell(i, 1, k); ws.cell(i, 2, str(v))
        head = ws.max_row + 2
        ws.cell(head, 1, "schema coverage (are the papers varied enough)").font = Font(bold=True)
        for i, (k, v) in enumerate(conv["saturation_summary"].items(), start=head + 1):
            ws.cell(i, 1, k); ws.cell(i, 2, str(v))
        if chart and Path(chart).exists():
            from openpyxl.drawing.image import Image as XLImage
            img = XLImage(str(chart))
            ws.add_image(img, f"M2")
        sheet("field_power", conv["field_power"],
              ["field", "gold_instances", "recall", "ci95_lo", "ci95_hi",
               "ci_half_width", "verdict", "instances_needed"])
        sheet("saturation", conv["saturation_curve"],
              ["n_papers", "mean_distinct_values"])
    wb.save(out)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--hand", "--gold", dest="hand", required=True,
                    metavar="hand_extraction.xlsx",
                    help="the hand extraction (the reference)")
    ap.add_argument("--model", "--pred", dest="model", required=True,
                    metavar="model_extraction.xlsx",
                    help="the pipeline's extraction (the one being scored)")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--hand-sheet", "--gold-sheet", dest="hand_sheet", default=None)
    ap.add_argument("--model-sheet", "--pred-sheet", dest="model_sheet", default=None)
    ap.add_argument("--converge", type=int, default=0, metavar="N",
                    help="how many papers are needed for the metrics to settle: "
                         "N subsamples per sample size (300 is plenty)")
    ap.add_argument("--boot", type=int, default=0)
    ap.add_argument("--score-unannotated", action="store_true",
                    help="also score columns the hand file never fills "
                         "(every model value there counts as invented)")
    ap.add_argument("--converge-target", type=float, default=0.05, metavar="H",
                    help="CI half-width you want on the headline metric (default 0.05)")
    args = ap.parse_args()

    gold, g_cols = load_table(args.hand, args.hand_sheet)
    pred, p_cols = load_table(args.model, args.model_sheet)
    sections = load_sections(args.hand, args.hand_sheet)
    if not gold:
        raise SystemExit("the hand extraction has no rows")
    args.out.mkdir(parents=True, exist_ok=True)

    al = align_columns(g_cols, p_cols)
    shared = [c for c in al["both"] if is_scorable(c)]
    annotated = set(annotated_columns(gold, shared))
    scored = shared if args.score_unannotated else [c for c in shared if c in annotated]

    # `formulation` is the key the rows were matched on, so the row-level numbers already
    # account for it; scoring it again as a cell would charge a second penalty for a
    # cosmetic naming difference on a row that was matched correctly.
    row_cols = [c for c in scored if c not in PAPER_LEVEL and c != "formulation"]
    paper_cols = [c for c in scored if c in PAPER_LEVEL]

    colinfo: Dict[str, str] = {}
    for c in shared:
        colinfo[c] = ("scored (paper level)" if c in paper_cols else
                      "scored (per formulation)" if c in row_cols else
                      "not scored: it is the row-matching key" if c == "formulation" else
                      "not scored: hand file never fills it")
    for c in al["gold_only"]:
        colinfo[c] = "not scored: missing from the model file"
    for c in al["pred_only"]:
        colinfo[c] = "not scored: missing from the hand file"

    unannotated = {c: sum(1 for r in pred if not is_null(r.get(c)))
                   for c in shared if c not in annotated}
    unannotated = {k: v for k, v in sorted(unannotated.items(), key=lambda x: -x[1]) if v}

    # The grouped blocks (cargo, off-target biodistribution) sidestep the column filter,
    # so they get the same treatment: not scored unless the hand file fills them.
    def gold_fills(cols) -> bool:
        return any(not is_null(r.get(c)) for r in gold for c in cols)

    do_cargo = args.score_unannotated or gold_fills(
        ["therapeutic_molecule_a", "therapeutic_molecule_b", "therapeutic_molecule_c"])
    do_biodist = args.score_unannotated or gold_fills(
        [f"biodist_offtarget_{i}_organ" for i in range(1, 9)])
    for label, on in (("cargo (drugs + doses)", do_cargo),
                      ("off-target biodistribution", do_biodist)):
        colinfo[f"<group> {label}"] = "scored" if on else "not scored: hand file never fills it"

    fo = order_key(g_cols)
    res = evaluate(gold, pred, row_cols, paper_cols, do_cargo, do_biodist, field_order=fo)
    if args.boot:
        res["bootstrap"] = bootstrap_ci(gold, pred, row_cols, paper_cols, args.boot,
                                        do_cargo=do_cargo, do_biodist=do_biodist)

    conv = chart_path = None
    if args.converge:
        g_by_p = by_paper(gold)
        p_by_p = by_paper(pred)
        papers = list(g_by_p)

        def score_subset(sub):
            g = [r for pz in sub for r in g_by_p[pz]]
            pr = [r for pz in sub for r in p_by_p.get(pz, [])]
            r = evaluate(g, pr, row_cols, paper_cols, do_cargo, do_biodist)
            return {"cell_f1_macro": r["cell_f1_macro"],
                    "cell_f1_micro": r["cells_micro"]["f1"],
                    "row_f1": r["rows"]["f1"]}

        curves = analysis.learning_curve(papers, score_subset, reps=args.converge)
        head = curves.get("cell_f1_macro", [])
        needed = analysis.papers_needed(head, args.converge_target, len(papers))
        stab = {d["n_papers"]: d for d in
                analysis.stability(head, res["cell_f1_macro"] or 0.0)}
        rows_out = []
        for metric, pts in curves.items():
            for d in pts:
                rows_out.append({"metric": metric, **d,
                                 "P(within +-0.05)": stab.get(d["n_papers"], {})
                                 .get("P(within +-0.05)") if metric == "cell_f1_macro" else None})
        sat = analysis.saturation(gold, [c for c in row_cols + paper_cols])
        conv = {"curve_rows": rows_out, "needed": needed,
                "field_power": analysis.field_power(res["per_field"]),
                "saturation_curve": sat["curve"],
                "saturation_summary": {k: v for k, v in sat.items() if k != "curve"}}
        try:
            chart_path = args.out / "convergence.png"
            analysis.plot_convergence(head, needed, sat, chart_path)
        except Exception as exc:                       # a missing matplotlib is not fatal
            print(f"(chart skipped: {exc})")
            chart_path = None
        res["convergence"] = {"needed": needed,
                              "saturation": conv["saturation_summary"]}

    g_papers = {r["paper"] for r in gold}
    p_papers = {r["paper"] for r in pred}
    coverage = {"papers_both": len(g_papers & p_papers),
                "gold_only": sorted(g_papers - p_papers),
                "pred_only": sorted(p_papers - g_papers)}

    errors, skipped, warns = res.pop("_errors"), res.pop("_skipped"), res.pop("_warnings")
    # same order as the workbook: paper, then row, then column
    paper_pos = {p: i for i, p in enumerate(dict.fromkeys(r["paper"] for r in gold))}
    col_pos = {c: i for i, c in enumerate(g_cols)}
    errors.sort(key=lambda e: (paper_pos.get(e["paper"], 10 ** 6), e.pop("_row", 10 ** 6),
                               col_pos.get(e["column"], 10 ** 6), str(e["column"])))
    (args.out / "metrics.json").write_text(
        json.dumps({**res, "coverage": coverage}, indent=2, default=str), encoding="utf-8")
    with (args.out / "errors.csv").open("w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, ["paper", "formulation", "column", "outcome",
                                "gold", "pred", "detail"], extrasaction="ignore")
        w.writeheader(); w.writerows(errors)
    res["_errors"], res["_skipped"], res["_warnings"] = errors, skipped, warns
    write_report(args.out / "report.xlsx", res, coverage, colinfo, unannotated,
                 sections, conv, chart_path)

    r, c = res["rows"], res["cells_micro"]
    print(f"papers   : {coverage['papers_both']} in both"
          f"{', ' + str(len(coverage['gold_only'])) + ' only hand' if coverage['gold_only'] else ''}"
          f"{', ' + str(len(coverage['pred_only'])) + ' only model' if coverage['pred_only'] else ''}")
    print(f"columns  : {len(row_cols)} per-formulation + {len(paper_cols)} paper-level scored; "
          f"{len(shared) - len(scored)} shared but never filled by hand")
    print(f"rows     : matched {r['matched']}  missed {r['missed']}  invented {r['invented']}"
          f"  F1={r['f1']}")
    print(f"cells    : P={c['precision']} R={c['recall']} F1={c['f1']}  "
          f"macro={res['cell_f1_macro']}")
    print(f"           value_acc={c['value_accuracy']} miss={c['miss_rate']} "
          f"halluc={c['hallucination_rate']} skipped={c['SKIP']}")
    worst = sorted((v["f1"], k) for k, v in res["per_field"].items() if v["f1"] is not None)
    print("weakest  : " + ", ".join(f"{k} {f:.2f}" for f, k in worst[:8]))
    if warns:
        print(f"warnings : {len(warns)} ambiguous row matches (see report.xlsx)")
    if conv:
        nd, sat = conv["needed"], conv["saturation_summary"]
        if nd.get("papers_needed"):
            print(f"converge : +-{nd['target_half_width']:g} on the headline needs about "
                  f"{nd['papers_needed']} papers; you have {nd.get('papers_you_have')} "
                  f"(fit R2={nd.get('fit_r2_log')})")
        else:
            print(f"converge : {nd['note']}")
        print(f"coverage : {sat['coverage_pct']}% of the distinct values seen; about "
              f"{sat['estimated_unseen']:.0f} still unseen, "
              f"{sat['new_values_per_extra_paper_at_N']:.1f} new per extra paper")
        weak = sum(1 for f in conv["field_power"] if f["verdict"] == "too few examples to judge")
        print(f"power    : {weak} of {len(conv['field_power'])} fields have too few "
              f"examples to judge yet")
    print(f"written  : {args.out}/report.xlsx, errors.csv, metrics.json")


if __name__ == "__main__":
    main()
