
import json, re, sys
from pathlib import Path
import numpy as np

# ── CONFIG ────────────────────────────────────────────────────────────────
RESULT_JSON = sys.argv[1] if len(sys.argv) > 1 else "/Users/leagabay/Projects/LNP_Project/nano_test_images/test_result.json"

# V(0) in mm^3 per figure (testing phase, hard-coded placeholders).
# Only needed for additive axes ("increment ... (mm^3)"); it cancels out
# for %, fraction and ratio axes.
V0 = {
    "Figure_42": 100.0,
    "Figure_30_edited": 100.0,
    "Figure_39": 20.0,
    "Figure_47": 50.0,
}

CONTROL_RX = re.compile(r"\b(pbs|control|saline|vehicle|sham|untreated|nacl)\b", re.I)
CONTROL_OVERRIDE = {}          # e.g. {"Figure_39": "PBS (sham)"}


# ── 1. AXIS CLASSIFICATION (label + value range) ──────────────────────────
def classify_axis(y_axis, series):
    a = (y_axis or "").lower()
    if not re.search(r"tumou?r|volume|size|burden", a):
        return None                                   # e.g. biodistribution

    ys = np.array([p[1] for pts in series.values() for p in pts], dtype=float)
    firsts = np.array([pts[0][1] for pts in series.values() if pts], dtype=float)
    vmax = np.nanmax(ys)
    has_pct = "%" in a or "percent" in a
    has_vol_unit = bool(re.search(r"mm|cm|ml|µl|μl|\bul\b", a))

    if re.search(r"reduction|inhibition|regression|\btgi\b", a):
        return "reduction_pct" if (has_pct or vmax > 1) else "reduction_frac"

    if re.search(r"relative|normali[sz]ed|fold|ratio|v\s*/\s*v", a):
        return ("relative_pct"
                if abs(np.median(firsts) - 100) < abs(np.median(firsts) - 1)
                else "relative_ratio")

    if re.search(r"increment|increase|change|growth|delta|Δ", a):
        if has_pct:
            return "change_pct"
        if has_vol_unit:
            return "change_abs"
        return "change_pct" if vmax > 10 else "change_frac"      # value-range fallback

    if has_pct and not has_vol_unit:
        return "relative_pct"
    return "absolute"


# ── 2. CONVERT TO ABSOLUTE VOLUME (returns value + text of the calculation)
def to_volume(kind, y, v0):
    """y: scalar or array. Returns (volume, formula_text_function)."""
    if kind == "absolute":
        return y, lambda yy: f"V = {yy:g}"
    if kind == "change_abs":
        if v0 is None:
            raise ValueError("V0 required for additive (increment) axis")
        return v0 + y, lambda yy: f"V = V0 + ΔV = {v0:g} + ({yy:g})"
    b = 1.0 if v0 is None else v0
    if kind == "change_pct":
        return b * (1 + y / 100), lambda yy: f"V = V0·(1 + {yy:g}/100) = {b:g}·(1 + {yy:g}/100)"
    if kind == "change_frac":
        return b * (1 + y), lambda yy: f"V = V0·(1 + {yy:g}) = {b:g}·(1 + {yy:g})"
    if kind == "relative_pct":
        return b * y / 100, lambda yy: f"V = V0·{yy:g}/100 = {b:g}·{yy:g}/100"
    if kind == "relative_ratio":
        return b * y, lambda yy: f"V = V0·{yy:g} = {b:g}·{yy:g}"
    raise ValueError(kind)


# ── 3. HELPERS ────────────────────────────────────────────────────────────
def find_control(names, fig_key):
    if fig_key in CONTROL_OVERRIDE:
        return CONTROL_OVERRIDE[fig_key]
    for n in names:
        if CONTROL_RX.search(n):
            return n
    return None

def clean_points(pts):
    out = [(float(x), float(y)) for x, y in pts
           if isinstance(x, (int, float)) and isinstance(y, (int, float))]
    return sorted(out)

def reduction(v, ref):
    if ref is None or ref == 0 or v is None:
        return None
    return round((1 - v / ref) * 100, 2)


# ── 4. MAIN ───────────────────────────────────────────────────────────────
def compute_tumour_reduction(result_json=RESULT_JSON):
    data = json.loads(Path(result_json).read_text(encoding="utf-8"))
    rows = []

    for fig_file, outer in data.items():
        fig_key = Path(fig_file).stem
        inner = outer.get(fig_file, outer)
        y_axis = inner.get("y_axis")
        series = {k: clean_points(v) for k, v in inner.items()
                  if k not in ("x_axis", "y_axis") and isinstance(v, list)}
        series = {k: v for k, v in series.items() if v}

        print("\n" + "=" * 78)
        kind = classify_axis(y_axis, series)
        if kind is None:
            print(f"[{fig_key}] SKIPPED - not a tumour graph (y-axis: '{y_axis}')")
            continue

        v0 = V0.get(fig_key)
        print(f"[{fig_key}] y-axis = '{y_axis}'  ->  type = {kind}  |  V0 = {v0}")

        # axis already reports reduction
        if kind.startswith("reduction"):
            for name, pts in series.items():
                x, y = pts[-1]
                val = y * 100 if kind == "reduction_frac" else y
                print(f"  {name} @ x={x:g}: reported reduction {y:g}"
                      f"{' x100' if kind == 'reduction_frac' else ''} = {val:.2f} %")
                rows.append({"figure": fig_key, "series": name, "time": x,
                             "reduction_pct": round(val, 2), "reference": "reported"})
            continue

        # raw series + conversion functions
        vol, fx = {}, {}
        try:
            for name, pts in series.items():
                xs = np.array([p[0] for p in pts]); ys = np.array([p[1] for p in pts])
                vs, f = to_volume(kind, ys, v0)
                vol[name] = (xs, ys, vs); fx[name] = f
        except ValueError as e:
            print(f"  !! {e} -> skipping figure")
            continue

        ctrl = find_control(vol.keys(), fig_key)
        print(f"  control series: {ctrl}")
        if ctrl is None:
            print("  !! no control series found -> cannot compute reduction vs control")
            continue

        for name, (xs, ys, vs) in vol.items():
            if name == ctrl:
                continue
            x_last, y_last, v_last = xs[-1], ys[-1], vs[-1]
            cx, cy, cv = vol[ctrl]

            print(f"\n  ── {name}  (time = {x_last:g}) ──")
            print(f"     treated : raw y = {y_last:g}  ->  {fx[name](y_last)} = {v_last:.2f} mm³")

            if not (cx[0] <= x_last <= cx[-1]):
                print(f"     control : time {x_last:g} outside control range "
                      f"[{cx[0]:g}, {cx[-1]:g}] -> skipped")
                continue

            v_ctrl = float(np.interp(x_last, cx, cv))
            y_ctrl = float(np.interp(x_last, cx, cy))
            interp = "" if x_last in cx else " (linearly interpolated)"
            print(f"     control : {ctrl}, raw y = {y_ctrl:g}{interp}  ->  "
                  f"{fx[ctrl](y_ctrl)} = {v_ctrl:.2f} mm³")

            red = reduction(v_last, v_ctrl)
            print(f"     reduction = (1 - V_treated / V_control) x 100 = "
                  f"(1 - {v_last:.2f} / {v_ctrl:.2f}) x 100 = {red} %")

            warn = ""
            if v_last < 0 or v_ctrl < 0:
                warn = "negative volume (check V0 / extraction)"
                print(f"     !! WARNING: {warn}")

            rows.append({
                "figure": fig_key, "series": name, "time": float(x_last),
                "V_treated_mm3": round(float(v_last), 2),
                "control": ctrl,
                "V_control_mm3": round(v_ctrl, 2),
                "reduction_vs_control_pct": red,
                "warning": warn,
            })
    return rows


if __name__ == "__main__":
    out = compute_tumour_reduction()
    Path("tumour_reduction.json").write_text(json.dumps(out, indent=2), encoding="utf-8")

    print("\n" + "=" * 78 + "\nSUMMARY")
    print(f"{'figure':<18}{'series':<18}{'t':>5}{'V_treat':>10}{'control':>14}{'V_ctrl':>10}{'red %':>9}")
    for r in out:
        if "V_treated_mm3" in r:
            print(f"{r['figure']:<18}{r['series']:<18}{r['time']:>5g}{r['V_treated_mm3']:>10}"
                  f"{r['control']:>14}{r['V_control_mm3']:>10}{str(r['reduction_vs_control_pct']):>9}")