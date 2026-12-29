"""
analysis.py
===========
"Do I have enough papers?" — three different questions, three different answers.

1. CONVERGENCE (precision of the estimate).  Subsample k of your N papers, without
   replacement, many times, and watch the spread of the headline metric.  The 95 %
   interval narrows roughly as 1/sqrt(k); fitting that gives the number of papers
   needed for an interval you would be willing to publish.  This answers "how
   precisely do I know the score", NOT "is the score right".

2. POWER PER FIELD (which fields are measurable at all).  A field with 4 annotated
   values has a 95 % interval of about +-0.4 on its recall: its F1 is noise, however
   confident the number looks.  Each field is given the Wilson interval for the number
   of gold instances it actually has, and a verdict.

3. SATURATION (coverage of the schema).  A species-accumulation curve over the
   distinct category values the hand set contains, with a Chao1 estimate of how many
   you have not seen yet.  Precision can converge while coverage has not: 19 papers
   can pin the score down tightly and still have met only half the tumour models in
   the literature.

Nothing here needs the model to be good - the curves describe your validation set.
"""
from __future__ import annotations

import math
import random
import statistics
from collections import Counter
from typing import Any, Callable, Dict, List, Optional, Sequence

# --------------------------------------------------------------------------- #
# 1. convergence
# --------------------------------------------------------------------------- #


def learning_curve(papers: Sequence[str],
                   score_fn: Callable[[Sequence[str]], Dict[str, float]],
                   metrics: Sequence[str] = ("cell_f1_macro", "cell_f1_micro", "row_f1"),
                   reps: int = 300, seed: int = 0,
                   min_k: int = 2) -> Dict[str, List[Dict[str, Any]]]:
    """For each sample size k, draw `reps` subsets of k papers WITHOUT replacement.

    Without replacement is the right draw here: the question is what would have
    happened had you annotated k papers instead of N, not what a resampled universe
    looks like.  At k = N there is only one subset, so the spread is 0 by construction
    and that point is reported for reference only.
    """
    rng = random.Random(seed)
    n = len(papers)
    out: Dict[str, List[Dict[str, Any]]] = {m: [] for m in metrics}
    for k in range(min_k, n + 1):
        draws: Dict[str, List[float]] = {m: [] for m in metrics}
        r = 1 if k == n else reps
        for _ in range(r):
            sub = papers if k == n else rng.sample(list(papers), k)
            got = score_fn(sub)
            for m in metrics:
                v = got.get(m)
                if v is not None and v == v:
                    draws[m].append(float(v))
        for m in metrics:
            xs = sorted(draws[m])
            if not xs:
                continue
            lo = xs[int(0.025 * (len(xs) - 1))]
            hi = xs[int(0.975 * (len(xs) - 1))]
            out[m].append({
                "n_papers": k,
                "mean": round(statistics.fmean(xs), 4),
                "median": round(statistics.median(xs), 4),
                "sd": round(statistics.pstdev(xs), 4) if len(xs) > 1 else 0.0,
                "ci_lo": round(lo, 4), "ci_hi": round(hi, 4),
                "ci_half_width": round((hi - lo) / 2, 4),
                "n_draws": len(xs),
            })
    return out


def papers_needed(curve: List[Dict[str, Any]], target_half_width: float = 0.05,
                  n_have: Optional[int] = None) -> Dict[str, Any]:
    """Fit half-width = c / sqrt(k) and solve for the target.

    One constant, fitted in log space on the points that carry real spread. The
    sqrt law is the standard behaviour of a mean over independent clusters; it is an
    extrapolation, so the answer is an order-of-magnitude guide, not a promise.
    """
    # Finite-population correction.  Subsampling k of N papers WITHOUT replacement has
    # SE = (sigma/sqrt(k)) * sqrt((N-k)/(N-1)): the spread is squeezed towards zero as k
    # approaches N, purely because the subsets stop being independent.  Fitting the raw
    # widths would therefore understate sigma and promise convergence sooner than it
    # comes.  Each point is divided back out before the fit.
    N = n_have or (curve[-1]["n_papers"] if curve else 0)
    pts = []
    for p in curve:
        k, hw = p["n_papers"], p["ci_half_width"]
        if hw <= 0 or p["n_draws"] <= 1 or not N or k >= N:
            continue
        fpc = math.sqrt((N - k) / (N - 1)) if N > 1 else 1.0
        if fpc <= 0.2:            # too squeezed to carry information
            continue
        pts.append((k, hw / fpc))
    if len(pts) < 3:
        return {"target_half_width": target_half_width, "fitted_constant_c": None,
                "papers_needed": None, "papers_you_have": n_have, "fit_r2_log": None,
                "note": "too few sample sizes with any spread to fit a curve - "
                        "annotate more papers and run this again"}
    # log hw = log c - 0.5 log k  ->  log c = mean(log hw + 0.5 log k)
    log_c = statistics.fmean(math.log(hw) + 0.5 * math.log(k) for k, hw in pts)
    c = math.exp(log_c)
    need = (c / target_half_width) ** 2
    # how well the one-parameter law describes the points
    ss_res = sum((math.log(hw) - (log_c - 0.5 * math.log(k))) ** 2 for k, hw in pts)
    mean_log = statistics.fmean(math.log(hw) for _, hw in pts)
    ss_tot = sum((math.log(hw) - mean_log) ** 2 for _, hw in pts) or 1e-12
    return {"target_half_width": target_half_width,
            "fitted_constant_c": round(c, 4),
            "papers_needed": int(math.ceil(need)),
            "papers_you_have": n_have,
            "fit_r2_log": round(1 - ss_res / ss_tot, 3),
            "points_used": len(pts),
            "note": "half-width ~ c/sqrt(papers), corrected for sampling without "
                    "replacement; an extrapolation, so treat it as an order of "
                    "magnitude and re-run as papers are added"}


def stability(curve: List[Dict[str, Any]], full_value: float,
              tol: float = 0.05) -> List[Dict[str, Any]]:
    """How often a k-paper estimate lands within +-tol of the all-papers estimate.
    Derived from the interval, so it needs no extra passes."""
    out = []
    for p in curve:
        hw = p["ci_half_width"]
        # normal approximation: sd ~ half-width / 1.96
        sd = hw / 1.96 if hw > 0 else 0.0
        if sd == 0:
            prob = 1.0
        else:
            z = tol / sd
            prob = math.erf(z / math.sqrt(2))
        out.append({"n_papers": p["n_papers"], "mean": p["mean"],
                    "ci_half_width": hw,
                    f"P(within +-{tol})": round(prob, 3)})
    return out


# --------------------------------------------------------------------------- #
# 2. power per field
# --------------------------------------------------------------------------- #

def wilson(k: int, n: int, z: float = 1.96) -> tuple:
    if n == 0:
        return (0.0, 1.0)
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return (max(0.0, c - h), min(1.0, c + h))


def field_power(per_field: Dict[str, Dict[str, Any]],
                usable_half_width: float = 0.15) -> List[Dict[str, Any]]:
    """Per field: how many gold instances it has, and whether that is enough to read
    its score at all.  A field whose interval is wider than +-usable_half_width is
    reported as not yet measurable rather than as a bad field."""
    out = []
    for name, d in per_field.items():
        tp, wrong, fn = d.get("TP", 0), d.get("WRONG", 0), d.get("FN", 0)
        n_gold = tp + wrong + fn
        lo, hi = wilson(tp, n_gold)
        hw = (hi - lo) / 2 if n_gold else 1.0
        # instances needed for the target width, at the observed rate
        p = (tp / n_gold) if n_gold else 0.5
        need = int(math.ceil((1.96 ** 2) * p * (1 - p) / (usable_half_width ** 2))) \
            if 0 < p < 1 else (int(math.ceil((1.96 ** 2) / (usable_half_width ** 2) * 0.25)))
        out.append({
            "field": name,
            "gold_instances": n_gold,
            "recall": round(tp / n_gold, 4) if n_gold else None,
            "ci95_lo": round(lo, 3), "ci95_hi": round(hi, 3),
            "ci_half_width": round(hw, 3),
            "verdict": ("no gold values yet" if n_gold == 0 else
                        "measurable" if hw <= usable_half_width else
                        "too few examples to judge"),
            "instances_needed": need,
        })
    return out


# --------------------------------------------------------------------------- #
# 3. saturation
# --------------------------------------------------------------------------- #

def saturation(gold_rows: List[Dict[str, Any]], columns: Sequence[str],
               reps: int = 200, seed: int = 0) -> Dict[str, Any]:
    """Species-accumulation over the distinct values the hand set contains.

    A 'species' is one (column, canonical value) pair - 'paper_tumor_model = 4T1',
    'charge_group = anionic'.  If the curve is still climbing at N papers, the next
    paper will still bring vocabulary the pipeline has never been tested on, whatever
    the F1 says.
    """
    from field_spec import CATEGORY, SET, canon, is_null, is_unresolved, spec_for
    from collections import defaultdict

    # Only closed-vocabulary fields have a vocabulary to saturate.  A number
    # (size_nm = 83.1) and a free-text note (role = "...best in vitro performance") are
    # unique almost by definition; counting them would make every value a singleton and
    # send Chao1 to infinity.
    columns = [c for c in columns if spec_for(c).kind in (CATEGORY, SET)]

    per_paper: Dict[str, set] = defaultdict(set)
    for r in gold_rows:
        for c in columns:
            v = r.get(c)
            if is_null(v) or is_unresolved(v):
                continue
            per_paper[str(r.get("paper"))].add((c, canon(v)))

    papers = list(per_paper)
    n = len(papers)
    rng = random.Random(seed)
    curve = []
    for k in range(1, n + 1):
        totals = []
        r = 1 if k == n else reps
        for _ in range(r):
            sub = papers if k == n else rng.sample(papers, k)
            seen = set()
            for p in sub:
                seen |= per_paper[p]
            totals.append(len(seen))
        curve.append({"n_papers": k, "mean_distinct_values": round(statistics.fmean(totals), 1)})

    # Chao1 on the full set: how many values exist that you have not met
    counts = Counter()
    for p in papers:
        for sp in per_paper[p]:
            counts[sp] += 1
    f1 = sum(1 for v in counts.values() if v == 1)     # seen in exactly one paper
    f2 = sum(1 for v in counts.values() if v == 2)
    obs = len(counts)
    chao1 = obs + (f1 * (f1 - 1)) / (2 * (f2 + 1))
    last = curve[-1]["mean_distinct_values"] if curve else 0
    prev = curve[-2]["mean_distinct_values"] if len(curve) > 1 else 0
    return {"curve": curve,
            "fields_counted": len(columns),
            "observed_distinct_values": obs,
            "seen_in_only_one_paper": f1,
            "chao1_estimated_total": round(chao1, 1),
            "estimated_unseen": round(chao1 - obs, 1),
            "coverage_pct": round(100 * obs / chao1, 1) if chao1 else None,
            "new_values_per_extra_paper_at_N": round(last - prev, 1),
            "note": "Chao1 from values seen in exactly one or two papers; "
                    "a low coverage % means the next papers still bring new vocabulary"}


# --------------------------------------------------------------------------- #
# chart
# --------------------------------------------------------------------------- #

def plot_convergence(curve: List[Dict[str, Any]], need: Dict[str, Any],
                     sat: Dict[str, Any], path, metric_label: str = "cell F1 (macro)") -> None:
    """Two panels, light background, one series each, directly labelled."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    BLUE, ORANGE = "#257de0", "#f47230"
    INK, INK2, SURFACE, GRID = "#191919", "#666666", "#ffffff", "#e6e6e6"
    plt.rcParams.update({"font.size": 9, "axes.edgecolor": GRID,
                         "axes.labelcolor": INK2, "xtick.color": INK2,
                         "ytick.color": INK2, "figure.facecolor": SURFACE,
                         "axes.facecolor": SURFACE})

    from matplotlib.ticker import MaxNLocator
    fig, (a1, a2) = plt.subplots(1, 2, figsize=(10.5, 3.9), dpi=170)
    ks = [p["n_papers"] for p in curve]
    # at k = N there is only one possible subset, so its spread is 0 by construction;
    # plotting it would show the interval collapsing to nothing
    spread = [p for p in curve if p["n_draws"] > 1]

    # panel 1: the estimate and its spread
    a1.fill_between(ks, [p["ci_lo"] for p in curve], [p["ci_hi"] for p in curve],
                    color=BLUE, alpha=0.16, linewidth=0)
    a1.plot(ks, [p["mean"] for p in curve], color=BLUE, linewidth=2)
    full = curve[-1]["mean"]
    a1.axhline(full, color=INK2, linewidth=1, linestyle=(0, (4, 3)))
    a1.annotate(f"all {ks[-1]} papers: {full:.3f}", (ks[0], full), xytext=(0, 6),
                textcoords="offset points", color=INK2, fontsize=8)
    a1.set_title(f"{metric_label} as papers are added", color=INK, fontsize=10,
                 loc="left", pad=10)
    a1.set_xlabel("papers annotated"); a1.set_ylabel(metric_label)
    a1.set_ylim(0, 1)

    # panel 2: how fast the interval narrows, and where the target sits
    hk = [p["n_papers"] for p in spread]
    a2.plot(hk, [p["ci_half_width"] for p in spread], color=ORANGE, linewidth=2)
    tgt = need.get("target_half_width")
    c = need.get("fitted_constant_c")
    if c:
        xs = list(range(ks[0], max(ks[-1], int(need.get("papers_needed") or 0)) + 1))
        a2.plot(xs, [c / math.sqrt(x) for x in xs], color=ORANGE, linewidth=1,
                linestyle=(0, (3, 3)), alpha=0.8)
        a2.annotate("c/√n fit", (xs[-1], c / math.sqrt(xs[-1])), xytext=(-38, 8),
                    textcoords="offset points", color=ORANGE, fontsize=8)
    if tgt:
        a2.axhline(tgt, color=INK2, linewidth=1, linestyle=(0, (4, 3)))
        nn = need.get("papers_needed")
        a2.annotate(f"target ±{tgt:g}" + (f"  →  ~{nn} papers" if nn else ""),
                    (ks[0], tgt), xytext=(0, 6), textcoords="offset points",
                    color=INK2, fontsize=8)
    a2.set_title("width of the 95 % interval", color=INK, fontsize=10, loc="left", pad=10)
    a2.set_xlabel("papers annotated"); a2.set_ylabel("± half-width")
    a2.set_ylim(bottom=0)

    for ax in (a1, a2):
        ax.grid(axis="y", color=GRID, linewidth=0.8)
        ax.set_axisbelow(True)
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
        for sp in ("top", "right"):
            ax.spines[sp].set_visible(False)
    cov = sat.get("coverage_pct")
    if cov is not None:
        fig.text(0.011, 0.015,
                 f"schema coverage {cov:.0f}% — about {sat['estimated_unseen']:.0f} distinct "
                 f"values not yet seen (Chao1); precision converging is not the same as "
                 f"coverage being complete.", color=INK2, fontsize=7.5)
    fig.tight_layout(rect=(0, 0.045, 1, 1))
    fig.savefig(path, facecolor=SURFACE)
    plt.close(fig)
