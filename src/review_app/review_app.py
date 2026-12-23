"""
review_app.py — local review/correction interface for the nano2data pipeline
============================================================================

Opens a page in your browser where you can:
  * TEXT tab    : see every paragraph (cropped from the real PDF) next to the
                  fields the model extracted, correct them, and save.
  * FIGURES tab : the figure BIG (original / grid_read / grid / grid_sN), with
                  zoom (wheel) and pan (drag). Add horizontal / vertical guide
                  lines (H / V + click) to check coordinates; double-click a
                  line to give it its axis value — with 2 valued lines per axis
                  the cursor and every line show their (x, y) value and the
                  points of the selected series are drawn on the image (drag a
                  point to correct it, or "add point" + click). Go through the
                  series one at a time with ◀ ▶ or [ ] — the table shows only
                  the points of that series. On a grid_sN image the image
                  follows the selected series. Guide lines are remembered in
                  <review_dir>/guides.json.
  * MERGED TABLE tab (needs review_merged.py next to this file): the rows that
                  will become the final Excel, one per formulation. Click a cell
                  to see the value's trace record (raw text, paragraph / table /
                  figure, unit conversion, equation, flags), read every figure
                  legend, and check the rows against those legends.
                  DOUBLE-CLICK a cell to correct it. Corrections are stored in
                  <review_dir>/overrides/<paper>_overrides.json and re-applied
                  after every merge, so a re-run never loses them; if a later
                  merge contradicts one it is flagged as stale, not hidden.
                  You can also add a formulation the merge missed, leave a row
                  out, re-merge the paper (--merge_cmd), and build
                  <review_dir>/dataset_final.csv / .xlsx from every paper plus
                  your edits and download it from the browser.
  * 📄 Full paper: opens the complete PDF next to the review, scrolled to and
                  highlighting the current paragraph / figure.

Every save writes DIRECTLY into the JSON files the pipeline produced:
  results/<doi>.json          (paragraph "extraction" dicts)
  image_results.json          (figure series / axes)
Safety:
  * the first time a file is changed in a session, a copy goes to
    <review_dir>/backups/<name>.<timestamp>.bak
  * every change is appended to <review_dir>/review_log.jsonl  (old -> new)
  * review status (correct / edited) lives in <review_dir>/review_state.json,
    so your pipeline JSONs keep exactly the same structure.
  * the Merged table tab never writes anything.

Only the Python standard library + pypdfium2/Pillow (already installed with
pdfplumber) are needed. Nothing leaves your computer: the server listens on
127.0.0.1 only.

Usage
-----
  python review_app.py --results_dir results --content_dir content \
                       --pdf_dir input --image_results image_results.json \
                       --debug_dir images_debug [--images_dir images_chosen] \
                       [--merged_dir merged] [--legend_dir legend_maps] \
                       [--review_dir review_data] [--port 8765]

  --image_results can be a file or a folder (all *.json inside), and can be
  given several times.
  --merged_dir holds the merge_folder.py output (<paper>_formulations.json,
  <paper>_trace.json); --legend_dir holds the legend_mapper.py output
  (<paper>_legend.json). Both are optional.
"""

import argparse
import hashlib
import io
import json
import mimetypes
import os
import re
import shutil
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

try:
    import review_merged as RM          # the "Merged table" tab (optional)
except ImportError:                     # review_merged.py not next to this file
    RM = None
try:
    import review_extras as RX          # keyword search + hand-extraction layout (optional)
except ImportError:
    RX = None

CFG = {}
_LOCK = threading.Lock()
_BACKED_UP = set()          # files already backed up in this session
_PDF_CACHE = {}

IMG_EXTS = {".png", ".jpg", ".jpeg", ".tif", ".tiff"}

# Every parameter the paragraph extraction can hold (the fields of
# xlmexlab.nanoparticle_data.NanoparticleData, plus the two the LLM steps add). The Text tab
# offers ALL of them for every paragraph, so a parameter the model missed can still be typed
# in; a field left empty stays missing and is not written to the file.
# --fields_file <json list> adds to this list (e.g. after you add a field to NanoparticleData).
EXTRACTION_FIELDS = [
    "type",
    "subtype",
    "size_nm",
    "zeta_potential_mv",
    "charge_group",
    "shape",
    "lamellarity",
    "pdi",
    "coating_number",
    "total_coating_steps_group",
    "lipid_composition",
    "lipid_composition_ratio",
    "stimulus_responsive",
    "bioconjugation_nature",
    "peg_coat",
    "targeting_type",
    "therapeutic_molecule_type",
    "drug_loading_method",
    "dose_group",
    "no_days_dosing_grouped",
    "route",
    "route_subtype",
    "therapy_a",
    "therapy_b",
    "therapy_c",
    "combined_therapy_grouped",
    "study_strategy",
    "tumor_model",
    "immune_status",
    "cancer_type",
    "breast_cancer_subtype",
    "imaging_a",
    "imaging_b",
    "imaging_c",
    "ic50",
    "encapsulation_efficiency_pct",
    "delivery_efficiency",
    "distribution_half_life_h",
    "circulation_half_life_h",
    "biodistribution",
    "cargos",
    "categories_cargos",
    "formulations",
    "tumor_reduction",
    "tumor_size_or_volume",
    "drug_loading_pct",
    "cargos LLM"
]


def extraction_fields(paragraphs=None):
    """Canonical order first, then anything else actually present in this paper."""
    out = list(EXTRACTION_FIELDS)
    for extra in (CFG.get("fields_extra") or []):
        if extra not in out:
            out.append(extra)
    for p in paragraphs or []:
        for k in (p.get("extraction") or {}):
            if k not in out:
                out.append(k)
    return out


# ─────────────────────────────────────────────────────────────────────────────
# helpers: json io, backups, log, state
# ─────────────────────────────────────────────────────────────────────────────

def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default


def write_json_atomic(path, data):
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def backup_once(path):
    path = Path(path).resolve()
    if path in _BACKED_UP or not path.exists():
        return
    bdir = CFG["review_dir"] / "backups"
    bdir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d-%H%M%S")
    shutil.copy2(path, bdir / f"{path.name}.{stamp}.bak")
    _BACKED_UP.add(path)


def log_change(entry):
    CFG["review_dir"].mkdir(parents=True, exist_ok=True)
    entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), **entry}
    with open(CFG["review_dir"] / "review_log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def state_path():
    return CFG["review_dir"] / "review_state.json"


def load_state():
    return read_json(state_path(), {}) or {}


def set_state(base, key, status, text_hash=None):
    st = load_state()
    st.setdefault(base, {})[key] = {
        "status": status,
        "at": time.strftime("%Y-%m-%d %H:%M:%S"),
        **({"hash": text_hash} if text_hash else {}),
    }
    CFG["review_dir"].mkdir(parents=True, exist_ok=True)
    write_json_atomic(state_path(), st)


def text_hash(t):
    return hashlib.sha1((t or "").encode("utf-8")).hexdigest()[:12]


def normalise(t):
    return re.sub(r"\s+", " ", (t or "").strip())


def has_real(ex):
    """Same rule as annotate_pdf_.py: does the extraction contain anything?"""
    if not isinstance(ex, dict):
        return False
    for v in ex.values():
        if v is None or v is False:
            continue
        if isinstance(v, list):
            if not v:
                continue
            if isinstance(v[0], dict):
                if not [x for d in v for x in d.values() if x not in (None, "", False)]:
                    continue
            elif all(i in (None, "", False) for i in v):
                continue
        if isinstance(v, dict):
            if not any(x not in (None, "", False) for x in v.values()):
                continue
        return True
    return False


# ─────────────────────────────────────────────────────────────────────────────
# data loading
# ─────────────────────────────────────────────────────────────────────────────

def results_suffix():
    """nano2data may write <doi>_extracted.json; the paper id is then <doi>, because that is what
    the content file, the PDF and the figure names use."""
    return CFG.get("results_suffix") or ""


def detect_results_suffix():
    """Work the suffix out from the files themselves: strip the last _word and see whether the
    content file, the PDF or a figure then matches."""
    stems = sorted(p.stem for p in CFG["results_dir"].glob("*.json"))
    if not stems:
        return ""
    from collections import Counter
    tails = Counter("_" + st.rpartition("_")[2] for st in stems if "_" in st)
    figs = {Path(f).stem for f in figure_index()} if CFG.get("image_results_labelled") else set()
    def points_at_a_paper(b):
        return bool(b) and (
            (CFG.get("content_dir") and (CFG["content_dir"] / f"{b}_content.json").exists())
            or (CFG.get("pdf_dir") and (CFG["pdf_dir"] / f"{b}.pdf").exists())
            or any(f.startswith(b + "_") for f in figs))

    for suf, n in tails.most_common(3):
        if n < max(2, len(stems) * 0.5):
            continue
        with_suffix = [st for st in stems if st.endswith(suf) and len(st) > len(suf)]
        if not with_suffix:
            continue
        # does stripping it make the content file, the PDF or a figure appear? (sample the first 60)
        sample = with_suffix[:60]
        hits = sum(1 for st in sample if points_at_a_paper(st[: -len(suf)]))
        kept = sum(1 for st in sample if points_at_a_paper(st))      # already right without stripping
        if hits > kept and hits >= max(1, len(sample) * 0.5):
            return suf
    return ""


def list_papers():
    suf = results_suffix()
    papers = set()
    for p in CFG["results_dir"].glob("*.json"):
        st = p.stem
        papers.add(st[: -len(suf)] if suf and st.endswith(suf) else st)
    if RM is not None:
        papers |= set(RM.available_papers(CFG))     # papers that only have merge output
    return sorted(papers)


def results_path(base):
    return CFG["results_dir"] / f"{base}{results_suffix()}.json"


def load_blocks(base):
    if not CFG.get("content_dir"):
        return []
    data = read_json(CFG["content_dir"] / f"{base}_content.json", {}) or {}
    return data.get("blocks", [])


def pdf_path(base):
    if not CFG.get("pdf_dir"):
        return None
    p = CFG["pdf_dir"] / f"{base}.pdf"
    return p if p.exists() else None


def parse_labelled(values):
    """--image_results fading=a.json plain=b.json  ->  [("fading", a.json), ("plain", b.json)].
    A bare path takes its file (or folder) name as the label, so one run behaves as before."""
    out = []
    for raw in values or []:
        label, _, path = str(raw).partition("=")
        if not path:                                  # no LABEL= given
            path, label = label, ""
        p = Path(path).expanduser()
        if not label:
            label = p.stem if p.suffix else p.name
            for pref in ("image_results_", "image_results", "images_debug_", "images_debug"):
                if label.startswith(pref):
                    label = label[len(pref):].strip("_-") or label
                    break
        used = {l for l, _ in out}
        if label in used:
            label = f"{label}-{len(out) + 1}"
        out.append((label, p))
    return out


def image_variants():
    """[{label, sources: [path...], debug_dir}] — one entry per image2datanano run."""
    debug = dict(parse_labelled(CFG.get("debug_dirs") or []))
    variants = []
    for label, src in CFG.get("image_results_labelled") or []:
        sources = sorted(src.glob("*.json")) if src.is_dir() else ([src] if src.exists() else [])
        variants.append({"label": label, "sources": sources,
                         "debug_dir": debug.get(label) or CFG.get("debug_dir")})
    if len(debug) > len(variants):                    # debug dirs named for runs with no results file
        for label, d in debug.items():
            if label not in {v["label"] for v in variants}:
                variants.append({"label": label, "sources": [], "debug_dir": d})
    return variants


def variant_debug_dir(label):
    for v in image_variants():
        if v["label"] == label:
            return v["debug_dir"]
    return CFG.get("debug_dir")


def image_result_files():
    return [p for v in image_variants() for p in v["sources"]]


def figure_index():
    """fname -> [(label, json file), ...] — EVERY run that extracted this figure."""
    idx = {}
    for v in image_variants():
        for f in v["sources"]:
            data = read_json(f, {}) or {}
            if not isinstance(data, dict):
                continue
            for fname in data:
                entries = idx.setdefault(fname, [])
                if not any(l == v["label"] for l, _ in entries):
                    entries.append((v["label"], f))
    return idx


def figure_file(fname, label=None):
    """The json file holding this figure for this run (first run if none asked for)."""
    entries = figure_index().get(fname) or []
    for l, f in entries:
        if label is None or l == label:
            return f, l
    return (None, None)


# ---------- which run to use for each figure ----------

def choice_path():
    return CFG["review_dir"] / "image_choice.json"


def load_choices():
    return read_json(choice_path(), {}) or {}


def set_choice(fname, label):
    with _LOCK:
        c = load_choices()
        if label:
            c[fname] = label
        else:
            c.pop(fname, None)
        CFG["review_dir"].mkdir(parents=True, exist_ok=True)
        write_json_atomic(choice_path(), c)
    return {"ok": True, "chosen": label}


def chosen_label(fname, entries=None):
    entries = entries if entries is not None else (figure_index().get(fname) or [])
    labels = [l for l, _ in entries]
    want = load_choices().get(fname)
    return want if want in labels else (labels[0] if labels else None)


def write_selected_images():
    """One image_results.json holding, for every figure, the run you chose. Point the merge at it
    ({images_selected}), so the choice you made in the browser is what gets merged."""
    out, counts = {}, {}
    for fname, entries in figure_index().items():
        label = chosen_label(fname, entries)
        for l, f in entries:
            if l != label:
                continue
            entry = (read_json(f, {}) or {}).get(fname)
            if entry is not None:
                out[fname] = entry                   # exactly as stored, wrapper included
                counts[l] = counts.get(l, 0) + 1
    path = CFG["review_dir"] / "image_results_selected.json"
    CFG["review_dir"].mkdir(parents=True, exist_ok=True)
    write_json_atomic(path, out)
    return {"ok": True, "path": str(path), "figures": len(out), "per_run": counts,
            "bytes": path.stat().st_size}


def unwrap(entry, fname):
    """image2datanano stores {fname: {fname: {...}}} — return the inner dict."""
    if isinstance(entry, dict) and len(entry) == 1 and fname in entry and isinstance(entry[fname], dict):
        return entry[fname], True
    return entry, False


def match_paragraph_boxes(results, blocks):
    """For each paragraph result -> list of {page, box} (main block + continuation boxes)."""
    idx, extras, last = {}, {}, None
    for b in blocks:
        if b.get("type") != "paragraph":
            continue
        n = normalise(b.get("content", ""))
        if n:
            idx[(b["page"], n[:80])] = b
            extras[id(b)] = []
            last = b
        elif last is not None and b.get("box"):
            extras[id(last)].append({"page": b["page"], "box": b["box"]})

    out = {}
    for i, r in enumerate(results):
        if r.get("type") != "paragraph":
            continue
        pg, norm = r.get("page"), normalise(r.get("text", ""))[:80]
        blk = idx.get((pg, norm))
        if blk is None:
            for (bpg, bkey), bval in idx.items():
                if bpg == pg and (norm[:40] in bkey or bkey[:40] in norm):
                    blk = bval
                    break
        boxes = []
        if blk is not None:
            boxes.append({"page": blk["page"], "box": blk["box"]})
            boxes += extras.get(id(blk), [])
        for cb in r.get("continuation_boxes") or []:
            if cb.get("box") and not any(
                    b["page"] == cb["page"] and _overlap(b["box"], cb["box"]) > 0.8 for b in boxes):
                boxes.append({"page": cb["page"], "box": cb["box"]})
        boxes.sort(key=lambda b: (b["page"], b["box"][0] > 297, b["box"][1]))
        out[i] = boxes
    return out


def _overlap(a, b):
    ix = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    iy = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    area = min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])) or 1
    return ix * iy / area


def debug_images(stem, label=None):
    root = variant_debug_dir(label) if label else CFG.get("debug_dir")
    if not root:
        return []
    d = root / stem
    files = [p for p in d.iterdir() if p.suffix.lower() in IMG_EXTS] if d.is_dir() \
        else [p for p in root.glob(f"{stem}_*") if p.suffix.lower() in IMG_EXTS]

    def key(p):
        s = p.stem[len(stem):]
        if s == "_grid_read":
            return (0, 0)
        if s == "_grid":
            return (1, 0)
        m = re.match(r"_grid_s(\d+)$", s)
        return (2, int(m.group(1))) if m else (3, s)
    files.sort(key=key)
    v = f"&v={label}" if label else ""
    return [{"label": p.stem[len(stem):].lstrip("_") or p.name,
             "url": "/file?root=debug" + v + "&path=" + str(p.relative_to(root)).replace(os.sep, "/")}
            for p in files]


def original_image_url(fname, block):
    """Original figure image: images_dir/<filepath> or images_dir/<fname>."""
    d = CFG.get("images_dir")
    if d:
        cands = []
        if block and block.get("filepath"):
            cands += [d / block["filepath"], d / Path(block["filepath"]).name]
        cands.append(d / fname)
        for c in cands:
            if c.exists():
                return "/file?root=images&path=" + str(c.relative_to(d)).replace(os.sep, "/")
    return None


def paper_payload(base):
    res_json = read_json(results_path(base), {}) or {}
    results = res_json.get("results", [])
    blocks = load_blocks(base)
    boxes = match_paragraph_boxes(results, blocks)
    st = load_state().get(base, {})
    has_pdf = pdf_path(base) is not None

    paragraphs = []
    for i, r in enumerate(results):
        if r.get("type") != "paragraph":
            continue
        h = text_hash(r.get("text"))
        s = st.get(f"p:{i}")
        status = s["status"] if s and s.get("hash") in (None, h) else None
        paragraphs.append({
            "idx": i, "page": r.get("page"), "text": r.get("text", ""),
            "extraction": r.get("extraction", {}), "has_real": has_real(r.get("extraction", {})),
            "boxes": boxes.get(i, []) if has_pdf else [], "status": status,
        })

    by_stem = {Path(b["filepath"]).stem: b for b in blocks
               if b.get("type") in ("Figure", "Table") and b.get("filepath")}
    figures = []
    fidx = figure_index()
    choices = load_choices()
    for fname, entries in sorted(fidx.items(), key=lambda kv: _nat(kv[0])):
        stem = Path(fname).stem
        if not stem.startswith(base + "_"):
            continue
        blk = by_stem.get(stem)
        s = st.get(f"f:{fname}")
        variants = []
        for label, fpath in entries:
            data, _ = unwrap((read_json(fpath, {}) or {}).get(fname, {}), fname)
            series = {k: v for k, v in (data or {}).items()
                      if k not in ("x_axis", "y_axis") and isinstance(v, list)}
            variants.append({
                "label": label, "file": fpath.name, "path": str(fpath), "data": data,
                "debug": debug_images(stem, label),
                "summary": {"series": len(series), "points": sum(len(v) for v in series.values()),
                            "x_axis": (data or {}).get("x_axis"), "y_axis": (data or {}).get("y_axis"),
                            "names": list(series)},
            })
        chosen = choices.get(fname)
        if chosen not in [v["label"] for v in variants]:
            chosen = variants[0]["label"] if variants else None
        first = next((v for v in variants if v["label"] == chosen), variants[0] if variants else None)
        figures.append({
            "fname": fname, "stem": stem,
            "page": blk.get("page") if blk else None,
            "box": blk.get("box") if blk else None,
            "kind": blk.get("type") if blk else "Figure",
            "number": blk.get("number") if blk else None,
            "caption": normalise(blk.get("caption", "")) if blk else "",
            "original": original_image_url(fname, blk),
            "status": s["status"] if s else None,
            "variants": variants, "chosen": chosen,
            # what the single-run version of this app used to send, for the chosen run
            "file": first["file"] if first else None,
            "data": first["data"] if first else {}, "debug": first["debug"] if first else [],
        })
    guides = load_guides()
    for f in figures:
        f["guides"] = guides.get(f["fname"], {})
    return {"base": base, "has_pdf": has_pdf, "pages": page_sizes(base) if has_pdf else [],
            "paragraphs": paragraphs, "figures": figures,
            "fields": extraction_fields(results)}


def page_sizes(base):
    try:
        doc = _pdf_doc(pdf_path(base))
        with _LOCK:
            return [dict(zip(("w", "h"), doc[i].get_size())) for i in range(len(doc))]
    except Exception:
        return []


def load_guides():
    return read_json(CFG["review_dir"] / "guides.json", {}) or {}


def save_guides(fname, guides):
    with _LOCK:
        g = load_guides()
        g[fname] = guides
        CFG["review_dir"].mkdir(parents=True, exist_ok=True)
        write_json_atomic(CFG["review_dir"] / "guides.json", g)
    return {"ok": True}


def _nat(s):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


def papers_overview():
    st = load_state()
    fidx = figure_index()
    out = []
    for base in list_papers():
        res = (read_json(results_path(base), {}) or {}).get("results", [])
        n_par = sum(1 for r in res if r.get("type") == "paragraph" and has_real(r.get("extraction", {})))
        n_fig = sum(1 for f in fidx if Path(f).stem.startswith(base + "_"))
        done = len(st.get(base, {}))
        out.append({"base": base, "paragraphs": n_par, "figures": n_fig, "reviewed": done})
    return out


# ─────────────────────────────────────────────────────────────────────────────
# saving
# ─────────────────────────────────────────────────────────────────────────────

def _is_blank(v):
    return v is None or v is False or v == "" or v == [] or v == {}


def save_paragraph(base, idx, extraction, status):
    with _LOCK:
        path = results_path(base)
        data = read_json(path)
        r = data["results"][idx]
        old = r.get("extraction")
        # the Text tab offers every possible parameter; the ones left empty must not be
        # written into results/<doi>.json, so the file keeps the shape the pipeline gave it
        extraction = {k: v for k, v in (extraction or {}).items()
                      if k in (old or {}) or not _is_blank(v)}
        changed = old != extraction
        if changed:
            backup_once(path)
            r["extraction"] = extraction
            write_json_atomic(path, data)
            diff = {k: {"old": (old or {}).get(k), "new": extraction.get(k)}
                    for k in set(old or {}) | set(extraction)
                    if (old or {}).get(k) != extraction.get(k)}
            log_change({"kind": "paragraph", "paper": base, "index": idx, "page": r.get("page"),
                        "text_start": r.get("text", "")[:80], "changes": diff})
        status = status or ("edited" if changed else "correct")
        set_state(base, f"p:{idx}", status, text_hash(r.get("text")))
        return {"ok": True, "changed": changed, "status": status}


def save_figure(base, fname, new_data, status, label=None):
    with _LOCK:
        path, label = figure_file(fname, label)
        if path is None:
            raise ValueError(f"{fname} not found in image_results"
                             + (f" for run '{label}'" if label else ""))
        data = read_json(path)
        entry = data[fname]
        old, wrapped = unwrap(entry, fname)
        changed = old != new_data
        if changed:
            backup_once(path)
            data[fname] = {fname: new_data} if wrapped else new_data
            write_json_atomic(path, data)
            log_change({"kind": "figure", "paper": base, "figure": fname, "file": path.name,
                        "run": label, "old": old, "new": new_data})
        status = status or ("edited" if changed else "correct")
        set_state(base, f"f:{fname}", status)
        return {"ok": True, "changed": changed, "status": status, "run": label}


MERGE_STATUS = {"enabled": False, "running": False, "mode": None, "current": None,
                "todo": [], "done": [], "failed": [], "skipped": [], "messages": [],
                "started": None, "finished": None}


def merge_all(mode="stale", quiet=False):
    """Merge every paper in the background: 'stale' only the ones whose output is missing or older
    than its inputs, 'all' every one of them. Used both by --merge_on_start and by the
    “Merge all papers” button, so the two behave exactly the same."""
    say = (lambda *a: None) if quiet else print
    if RM is None:
        return {"ok": False, "error": "review_merged.py is not next to review_app.py"}
    if MERGE_STATUS.get("running"):
        return {"ok": False, "error": "a merge is already running", "status": MERGE_STATUS}
    if not CFG.get("merge_cmd"):
        say("NOTE: merging every paper needs --merge_cmd; nothing was merged")
        return {"ok": False, "error": "no --merge_cmd given, so nothing can be run from here"}
    if not CFG.get("merged_dir"):
        say("NOTE: merging every paper needs --merged_dir; nothing was merged")
        return {"ok": False, "error": "no --merged_dir given, so there is nowhere to write"}
    papers = list_papers()
    todo, skipped = [], []
    for base in papers:
        if not results_path(base).exists():
            continue                                   # merge output only, nothing to merge from
        stale = RM.merge_is_stale(base, CFG)
        (todo if (mode == "all" or stale["needs_remerge"]) else skipped).append(base)
    MERGE_STATUS.update(enabled=True, running=bool(todo), mode=mode, todo=list(todo),
                        skipped=skipped, done=[], failed=[], messages=[], current=None,
                        started=time.strftime("%H:%M:%S"), finished=None)
    if not todo:
        MERGE_STATUS.update(running=False, finished=time.strftime("%H:%M:%S"))
        say(f"Merge all        : nothing to do, {len(skipped)} paper(s) already up to date")
        return {"ok": True, "started": 0, "skipped": len(skipped),
                "message": f"nothing to do — all {len(skipped)} paper(s) are up to date "
                           f"(use “merge all again” to force them)"}
    say(f"Merge all        : {len(todo)} paper(s) to merge "
        f"({'all' if mode == 'all' else 'out of date'}), {len(skipped)} up to date")

    def run():
        for i, base in enumerate(todo, start=1):
            MERGE_STATUS["current"] = base
            t0 = time.time()
            try:
                r = RM.remerge(base, CFG)
                ok = bool(r.get("ok"))
                msg = (r.get("stderr") or r.get("message") or "").strip().splitlines()[-1:] or [""]
            except Exception as e:
                ok, msg = False, [f"{type(e).__name__}: {e}"]
            (MERGE_STATUS["done"] if ok else MERGE_STATUS["failed"]).append(base)
            MERGE_STATUS["messages"].append({"paper": base, "ok": ok, "message": msg[0],
                                             "seconds": round(time.time() - t0, 1)})
            log_change({"kind": "remerge_batch", "paper": base, "ok": ok})
            print(f"  [{i}/{len(todo)}] {base}: {'merged' if ok else 'FAILED - ' + msg[0]} "
                  f"({round(time.time() - t0, 1)}s)")
        MERGE_STATUS.update(running=False, current=None, finished=time.strftime("%H:%M:%S"))
        print(f"Merge finished   : {len(MERGE_STATUS['done'])} ok, "
              f"{len(MERGE_STATUS['failed'])} failed")

    threading.Thread(target=run, daemon=True, name="merge-all").start()
    return {"ok": True, "started": len(todo), "skipped": len(skipped), "mode": mode,
            "message": f"merging {len(todo)} paper(s) in the background"}


def startup_merge():
    """--merge_on_start: the same job, run as the server comes up. The page opens while it runs;
    the Merged table shows the progress and reloads itself when the paper you are on is done."""
    mode = CFG.get("merge_on_start")
    MERGE_STATUS["mode"] = mode
    if not mode:
        return
    r = merge_all(mode)
    if not r.get("ok") and r.get("error"):
        print(f"NOTE: --merge_on_start did nothing: {r['error']}")


def merged_action(what, body):
    """Edits of the merged rows. Nothing is written into the merge output: cell edits go to
    <review_dir>/overrides/<paper>_overrides.json and are re-applied after every merge."""
    base = body.get("base")
    with _LOCK:
        if what == "override":
            column = body["column"]
            rows = (read_json(RM.paths_for(base, CFG)["formulations"], {}) or {}).get("rows") or []
            sample = next((r.get(column) for r in rows if r.get(column) is not None), None)
            value = RM.coerce(column, body.get("value"), sample)
            RM.set_override(base, CFG, body["key"], column, value, body.get("note"), body.get("was"))
            log_change({"kind": "merged_cell", "paper": base, "formulation": body["key"],
                        "column": column, "old": body.get("was"), "new": value,
                        "note": body.get("note")})
            return {"ok": True, "value": value}
        if what == "override_reset":
            RM.clear_override(base, CFG, body["key"], body.get("column"))
            log_change({"kind": "merged_cell_reset", "paper": base, "formulation": body["key"],
                        "column": body.get("column")})
            return {"ok": True}
        if what == "row_add":
            RM.add_row(base, CFG, body["formulation"], body.get("role"), body.get("note"))
            log_change({"kind": "merged_row_added", "paper": base, "formulation": body["formulation"],
                        "role": body.get("role")})
            return {"ok": True}
        if what == "row_drop":
            RM.drop_new_row(base, CFG, body["key"])
            log_change({"kind": "merged_row_dropped", "paper": base, "formulation": body["key"]})
            return {"ok": True}
        if what == "row_exclude":
            RM.set_excluded(base, CFG, body["key"], bool(body.get("excluded")), body.get("note"))
            log_change({"kind": "merged_row_excluded", "paper": base, "formulation": body["key"],
                        "excluded": bool(body.get("excluded"))})
            return {"ok": True}
    if what == "remerge":                       # outside the lock: it can take minutes
        r = RM.remerge(base, CFG)
        log_change({"kind": "remerge", "paper": base, "ran": r.get("ran"), "ok": r.get("ok"),
                    "command": r.get("command")})
        return r
    if what == "final_table":
        r = RM.build_final(CFG, bool(body.get("include_excluded")))
        log_change({"kind": "final_table", "stats": r["stats"]})
        return r
    raise ValueError(what)


# ─────────────────────────────────────────────────────────────────────────────
# PDF crops
# ─────────────────────────────────────────────────────────────────────────────

def _pdf_doc(p):
    import pypdfium2 as pdfium
    if p is None:
        raise FileNotFoundError("PDF not found")
    with _LOCK:
        doc = _PDF_CACHE.get(p)
        if doc is None:
            doc = _PDF_CACHE[p] = pdfium.PdfDocument(str(p))
        return doc


def pdf_crop_png(base, page, box, scale=2.2, pad=4):
    doc = _pdf_doc(pdf_path(base))
    with _LOCK:
        pg = doc[page - 1]
        W, H = pg.get_size()
        if box:
            x0, y0, x1, y1 = box
            x0, y0 = max(0, x0 - pad), max(0, y0 - pad)
            x1, y1 = min(W, x1 + pad), min(H, y1 + pad)
            crop = (x0, H - y1, W - x1, y0)          # amounts to cut from left, bottom, right, top
        else:
            crop = (0, 0, 0, 0)
        img = pg.render(scale=scale, crop=crop).to_pil()
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


def pdf_text_lines(base, page, box=None):
    """Lines of real PDF text with their positions, so the viewer can put a
    selectable (invisible) text layer on top of the page image: Ctrl+C then
    copies the paper's own text instead of nothing.

    Coordinates are returned in page points with the origin at the TOP-left,
    which is what the HTML overlay needs."""
    doc = _pdf_doc(pdf_path(base))
    with _LOCK:
        pg = doc[page - 1]
        W, H = pg.get_size()
        tp = pg.get_textpage()
        lines, n = [], tp.count_rects()
        for i in range(n):
            l, b, r, t = tp.get_rect(i)
            try:
                txt = tp.get_text_bounded(left=l, bottom=b, right=r, top=t)
            except Exception:
                txt = ""
            txt = txt.replace("\r", "\n").strip()
            if not txt:
                continue
            parts = [q.strip() for q in txt.split("\n") if q.strip()]
            step = (t - b) / max(1, len(parts))      # a rect holding several lines: split it
            for j, q in enumerate(parts):
                lines.append({"x": round(l, 2), "y": round(H - t + j * step, 2),
                              "w": round(r - l, 2), "h": round(step, 2), "text": q})
        if box:                                   # keep what overlaps the paragraph box
            x0, y0, x1, y1 = box
            def hit(ln):
                return (ln["x"] < x1 and ln["x"] + ln["w"] > x0
                        and ln["y"] < y1 and ln["y"] + ln["h"] > y0)
            lines = [ln for ln in lines if hit(ln)]
    lines.sort(key=lambda ln: (round(ln["y"], 1), ln["x"]))
    return {"page": page, "w": W, "h": H, "lines": lines,
            "text": "\n".join(ln["text"] for ln in lines)}


# ─────────────────────────────────────────────────────────────────────────────
# HTTP
# ─────────────────────────────────────────────────────────────────────────────

class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):      # quiet
        pass

    def _send(self, code, body, ctype="application/json"):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False).encode("utf-8")
        elif isinstance(body, str):
            body = body.encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(u.query).items()}
        try:
            if u.path == "/":
                return self._send(200, PAGE_HTML, "text/html; charset=utf-8")
            if u.path == "/favicon.ico":
                return self._send(204, b"", "image/x-icon")
            if u.path == "/api/papers":
                return self._send(200, papers_overview())
            if u.path == "/api/paper":
                return self._send(200, paper_payload(q["base"]))
            if u.path == "/api/merge_status":
                return self._send(200, MERGE_STATUS)
            if u.path == "/api/merged" and RM is not None:
                return self._send(200, RM.payload(q["base"], CFG))
            if u.path == "/api/download" and RM is not None:
                f = RM.final_file(CFG, q.get("what"))
                if f is None:
                    return self._send(404, {"error": "build the final table first"})
                self.send_response(200)
                ctype = ("text/csv" if f.suffix == ".csv"
                         else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
                body = f.read_bytes()
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Disposition", f'attachment; filename="{f.name}"')
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                return self.wfile.write(body)
            if u.path == "/api/pdftext":
                box = [float(v) for v in q["box"].split(",")] if q.get("box") else None
                return self._send(200, pdf_text_lines(q["base"], int(q["page"]), box))
            if u.path == "/api/crop":
                box = [float(v) for v in q["box"].split(",")] if q.get("box") else None
                scale = min(6.0, max(0.5, float(q.get("scale", 2.2))))
                return self._send(200, pdf_crop_png(q["base"], int(q["page"]), box, scale=scale), "image/png")
            if u.path == "/file":
                root = {"debug": variant_debug_dir(q.get("v")) if q.get("v") else CFG.get("debug_dir"),
                        "images": CFG.get("images_dir")}.get(q.get("root"))
                if root is None:
                    return self._send(404, {"error": "unknown root"})
                f = (root / q["path"]).resolve()
                if root.resolve() not in f.parents or not f.is_file():   # no path traversal
                    return self._send(404, {"error": "not found"})
                ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
                return self._send(200, f.read_bytes(), ctype)
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})

    def do_POST(self):
        u = urlparse(self.path)
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            if u.path == "/api/save_paragraph":
                return self._send(200, save_paragraph(body["base"], int(body["idx"]),
                                                      body["extraction"], body.get("status")))
            if u.path == "/api/save_figure":
                return self._send(200, save_figure(body["base"], body["fname"],
                                                   body["data"], body.get("status"), body.get("run")))
            if u.path == "/api/image_choice":
                r = set_choice(body["fname"], body.get("label"))
                # keep image_results_selected.json in step with the choice, so the only thing
                # left to do by hand is the re-merge
                try:
                    r["selected"] = write_selected_images()
                except Exception as e:                      # never lose the choice over this
                    r["selected_error"] = f"{type(e).__name__}: {e}"
                log_change({"kind": "image_run_chosen", "paper": body.get("base"),
                            "figure": body["fname"], "run": body.get("label")})
                return self._send(200, r)
            if u.path == "/api/image_selected":
                r = write_selected_images()
                log_change({"kind": "image_results_selected", "figures": r["figures"],
                            "per_run": r["per_run"]})
                return self._send(200, r)
            if u.path == "/api/merge_all" and RM is not None:
                r = merge_all("all" if body.get("force") else "stale")
                log_change({"kind": "merge_all", "mode": r.get("mode"),
                            "started": r.get("started"), "ok": r.get("ok")})
                return self._send(200, r)
            if u.path == "/api/guides":
                return self._send(200, save_guides(body["fname"], body["guides"]))
            if u.path == "/api/status":
                set_state(body["base"], body["key"], body["status"])
                return self._send(200, {"ok": True})
            if RM is not None and u.path.startswith("/api/") and u.path[5:] in (
                    "override", "override_reset", "row_add", "row_drop", "row_exclude",
                    "remerge", "final_table"):
                return self._send(200, merged_action(u.path[5:], body))
            return self._send(404, {"error": "not found"})
        except Exception as e:
            return self._send(500, {"error": f"{type(e).__name__}: {e}"})


# ─────────────────────────────────────────────────────────────────────────────
# the page (HTML + CSS + JS in one string)
# ─────────────────────────────────────────────────────────────────────────────

PAGE_HTML = r"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<title>nano2data · review</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<style>
:root{--bg:#f6f5f2;--panel:#fff;--ink:#1d1d1f;--mute:#6b6b70;--line:#e3e1dc;--acc:#2f6fdb;
      --ok:#2e9d5b;--edit:#2f6fdb;--warn:#d97706;--bad:#c2410c;--hl:#fff6c7}
*{box-sizing:border-box}
body{margin:0;font:13px/1.45 system-ui,-apple-system,"Segoe UI",sans-serif;color:var(--ink);background:var(--bg);height:100vh;display:flex;flex-direction:column}
header{display:flex;align-items:center;gap:14px;padding:8px 14px;background:var(--panel);border-bottom:1px solid var(--line)}
header h1{font-size:14px;margin:0;font-weight:650;letter-spacing:.2px}
select,input,textarea,button{font:inherit;color:inherit}
select{padding:4px 6px;border:1px solid var(--line);border-radius:6px;background:#fff;max-width:340px}
.tabs{display:flex;gap:2px;background:var(--bg);padding:2px;border-radius:8px}
.tabs button{border:0;background:none;padding:5px 12px;border-radius:6px;cursor:pointer;color:var(--mute)}
.tabs button.on{background:#fff;color:var(--ink);box-shadow:0 1px 2px #0001;font-weight:600}
.grow{flex:1}
.prog{color:var(--mute);font-size:12px}
.bar{width:120px;height:6px;background:var(--line);border-radius:3px;overflow:hidden;display:inline-block;vertical-align:middle;margin-left:6px}
.bar i{display:block;height:100%;background:var(--ok)}
main{flex:1;display:flex;min-height:0}
nav{width:290px;border-right:1px solid var(--line);background:var(--panel);display:flex;flex-direction:column;min-height:0}
nav .filters{padding:8px 10px;border-bottom:1px solid var(--line);display:flex;gap:10px;align-items:center;font-size:12px;color:var(--mute)}
nav ul{list-style:none;margin:0;padding:0;overflow:auto;flex:1}
nav li{padding:7px 10px;border-bottom:1px solid #f0eee9;cursor:pointer;display:flex;gap:8px;align-items:flex-start}
nav li:hover{background:#faf9f6}
nav li.on{background:#eef3fd}
nav li .t{flex:1;overflow:hidden;display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;font-size:12px}
nav li .pg{color:var(--mute);font-size:11px;min-width:26px}
.dot{width:9px;height:9px;border-radius:50%;background:#d6d3cc;margin-top:4px;flex:none}
.dot.correct{background:var(--ok)} .dot.edited{background:var(--edit)} .dot.wrong{background:var(--bad)}
section#view{flex:1;overflow:auto;padding:16px 20px 20px}
.empty{color:var(--mute);padding:40px;text-align:center}
.cols{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,1.1fr);gap:18px;align-items:start}
body.paper-open .cols{grid-template-columns:minmax(0,1fr)}
nav.collapsed{display:none}
#bNav{padding:4px 9px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:12px 14px}
.card h3{margin:0 0 8px;font-size:12px;text-transform:uppercase;letter-spacing:.6px;color:var(--mute);font-weight:600}
.crop{display:block;max-width:100%;border:1px solid var(--line);border-radius:4px;margin-bottom:8px;background:#fff}
.para{white-space:pre-wrap;font-size:12.5px;max-height:340px;overflow:auto}
mark{background:var(--hl);padding:0 1px;border-radius:2px}
details summary{cursor:pointer;color:var(--mute);font-size:12px;margin:6px 0}
.field{display:grid;grid-template-columns:170px 1fr;gap:8px;padding:5px 0;border-bottom:1px dashed #eceae5;align-items:start}
.field>label{font-weight:600;font-size:12px;padding-top:4px;word-break:break-word}
.field.changed>label{color:var(--edit)}
.field.changed>label::after{content:" ●";font-size:9px}
.field.miss>label{color:#a8a49b;font-weight:500}
.field.miss>label::before{content:"· "}
input.v,textarea.v{width:100%;border:1px solid var(--line);border-radius:5px;padding:3px 6px;background:#fff}
input.v:focus,textarea.v:focus{outline:2px solid #2f6fdb33;border-color:var(--acc)}
input.v.bad,textarea.v.bad{border-color:var(--bad);background:#fff4ef}
input.v::placeholder{color:#b9b6ae;font-style:italic}
table.t{border-collapse:collapse;width:100%;font-size:12px}
table.t th{text-align:left;font-weight:600;color:var(--mute);font-size:11px;padding:2px 4px;border-bottom:1px solid var(--line)}
table.t td{padding:2px 3px;vertical-align:top}
table.t input.v{padding:2px 4px;min-width:60px}
.chips{display:flex;flex-wrap:wrap;gap:4px}
.chips .chip{display:flex;align-items:center;border:1px solid var(--line);border-radius:5px;background:#fff}
.chips .chip input{border:0;padding:2px 5px;width:auto;min-width:50px;background:none}
.x{border:0;background:none;color:#a8a49b;cursor:pointer;padding:0 5px;font-size:14px;line-height:1}
.x:hover{color:var(--bad)}
.add{border:1px dashed #c9c5bb;background:none;border-radius:5px;padding:2px 8px;cursor:pointer;color:var(--mute);font-size:12px}
.add:hover{border-color:var(--acc);color:var(--acc)}
.small{font-size:11px;color:var(--mute)}
.actions{position:sticky;bottom:-20px;z-index:2;margin-top:14px;display:flex;gap:8px;align-items:center;padding:10px 12px;background:var(--bg);border-top:1px solid var(--line);box-shadow:0 -6px 10px -8px #0003}
.btn{border:1px solid var(--line);background:#fff;border-radius:7px;padding:6px 14px;cursor:pointer;font-weight:600}
.btn.pri{background:var(--acc);border-color:var(--acc);color:#fff}
.btn.ok{background:var(--ok);border-color:var(--ok);color:#fff}
.btn.badb{color:var(--bad)}
.btn:disabled{opacity:.45;cursor:default}
.msg{font-size:12px;color:var(--mute)}
.imgs{display:grid;grid-template-columns:1fr 1fr;gap:12px}
.imgs img{width:100%;max-height:420px;object-fit:contain;border:1px solid var(--line);border-radius:4px;background:#fff;cursor:zoom-in}
.thumbs{display:flex;gap:6px;flex-wrap:wrap;margin-top:6px}
.thumbs button{border:1px solid var(--line);background:#fff;border-radius:5px;padding:2px 7px;font-size:11px;cursor:pointer}
.thumbs button.on{border-color:var(--acc);color:var(--acc);font-weight:600}
.series{border:1px solid var(--line);border-radius:8px;padding:8px;margin-bottom:10px}
.series .head{display:flex;gap:6px;align-items:center;margin-bottom:6px;white-space:nowrap}
.legend{display:flex;flex-wrap:wrap;gap:4px 14px;font-size:12px;margin-bottom:4px}.legend span{display:flex;align-items:center;gap:5px}
.sw{width:12px;height:12px;border-radius:3px;flex:none}
.pts{max-height:260px;overflow:auto}
.warnings{font-size:12px;color:var(--warn);margin:4px 0 8px}
.kbd{font:11px ui-monospace,monospace;border:1px solid var(--line);border-bottom-width:2px;border-radius:4px;padding:0 4px;background:#fff}
#zoom{position:fixed;inset:0;background:#000c;display:none;align-items:center;justify-content:center;z-index:9;cursor:zoom-out}
#zoom img{max-width:95vw;max-height:95vh;background:#fff}
svg text{font-size:10px;fill:#6b6b70}
.btn.on{background:var(--acc);border-color:var(--acc);color:#fff}
aside#paperPanel{width:var(--ppw,38vw);min-width:260px;border-left:1px solid var(--line);background:#e9e7e2;display:flex;flex-direction:column;position:relative}
aside#paperPanel[hidden]{display:none}
#ppResize{position:absolute;left:-5px;top:0;bottom:0;width:10px;cursor:col-resize;z-index:3}
.pph{display:flex;gap:8px;align-items:center;padding:7px 12px;background:var(--panel);border-bottom:1px solid var(--line)}
#ppBody{flex:1;overflow:auto;padding:12px}
.ppg{position:relative;margin:0 auto 12px;background:#fff;box-shadow:0 1px 3px #0002;width:100%}
.ppg img{display:block;width:100%;height:100%}
.ppg .num{position:absolute;left:0;top:0;background:#0008;color:#fff;font-size:10px;padding:1px 6px;border-radius:0 0 6px 0}
.ppbox{position:absolute;border:2px solid #f59e0b;background:#f59e0b26;border-radius:2px;pointer-events:none}
.ptl{position:absolute;inset:0;container-type:size;overflow:hidden;line-height:1;cursor:text}
.ptl span{position:absolute;white-space:pre;color:transparent;transform-origin:0 0;font-family:serif}
.ptl span::selection{background:#2563eb55;color:transparent}
.ptl.off{display:none}
.cropwrap{position:relative;display:block;margin:0 0 8px}
.cropwrap img{margin:0}
.ptl-busy{opacity:.5}
.ppbox.flash{animation:ppf 1s ease-out 2}
@keyframes ppf{0%{box-shadow:0 0 0 0 #f59e0bcc}100%{box-shadow:0 0 0 22px #f59e0b00}}
.fighead{margin-bottom:8px}
.figwrap{display:grid;grid-template-columns:minmax(0,1fr) clamp(250px,30%,380px);gap:14px;height:calc(100vh - 150px);min-height:420px}
.figleft{display:flex;flex-direction:column;min-height:0;min-width:0}
.figright{overflow:auto;min-height:0;display:flex;flex-direction:column;gap:10px;padding-right:2px}
.figright .actions{position:sticky;bottom:0;margin-top:0}
.vtools{display:flex;gap:5px;flex-wrap:wrap;align-items:center;margin-bottom:6px}
.vtools .seg{display:flex;background:var(--bg);padding:2px;border-radius:7px;flex-wrap:wrap}
.vtools .seg button{border:0;background:none;padding:3px 9px;border-radius:5px;cursor:pointer;color:var(--mute);font-size:12px}
.vtools .seg button.on{background:#fff;color:var(--ink);font-weight:600;box-shadow:0 1px 2px #0001}
.sep{width:1px;height:20px;background:var(--line);margin:0 3px}
.tool{border:1px solid var(--line);background:#fff;border-radius:6px;padding:3px 9px;cursor:pointer;font-size:12px}
.tool.on{background:var(--acc);color:#fff;border-color:var(--acc)}
.calib{font-size:11.5px;padding:2px 8px;border-radius:10px;background:#eee;color:var(--mute)}
.calib.ok{background:#e3f4ea;color:var(--ok)} .calib.half{background:#fff3dc;color:var(--warn)}
.viewer{position:relative;flex:1;min-height:0;overflow:hidden;border:1px solid var(--line);border-radius:8px;cursor:grab;touch-action:none;user-select:none;
  background:#fff linear-gradient(45deg,#f1efea 25%,transparent 25%,transparent 75%,#f1efea 75%),linear-gradient(45deg,#f1efea 25%,transparent 25%,transparent 75%,#f1efea 75%);background-size:20px 20px;background-position:0 0,10px 10px}
.viewer.panning{cursor:grabbing} .viewer.m-h{cursor:row-resize} .viewer.m-v{cursor:col-resize} .viewer.m-pt{cursor:crosshair}
.stage{position:absolute;left:0;top:0;transform-origin:0 0}
.stage img{display:block;width:100%;height:100%;pointer-events:none;image-rendering:auto}
.stage svg.ov{position:absolute;left:0;top:0;overflow:visible}
svg.ov .gh{cursor:row-resize} svg.ov .gv{cursor:col-resize} svg.ov .ptm{cursor:move}
svg.ov .lbl{paint-order:stroke;stroke:#fff;stroke-width:3px;stroke-linejoin:round;font-weight:600;font-family:system-ui,sans-serif;pointer-events:none}
.vfoot{display:flex;gap:10px;align-items:center;margin-top:4px;min-height:18px}
.readout{font:12px ui-monospace,monospace;color:var(--ink)}
.snav{display:flex;gap:6px;align-items:center;min-width:0}
.snav select{min-width:0}
.snav .btn{padding:4px 10px}
#ptbody tr.hl td{background:#fff3c4}
</style></head>
<body>
<header>
  <button class="btn" id="bNav" title="show / hide the list">☰</button>
  <h1>nano2data · review</h1>
  <select id="paper"></select>
  <div class="tabs"><button data-tab="text" class="on">Text extractions</button><button data-tab="fig">Figures</button></div>
  <div class="grow"></div>
  <button class="btn" id="bPaper" title="show the complete paper next to the review">📄 Full paper</button>
  <span class="prog" id="prog"></span>
  <span class="small"><span class="kbd">Ctrl S</span> save · <span class="kbd">Alt ↓/↑</span> next/prev</span>
</header>
<main>
  <nav>
    <div class="filters" id="filters"></div>
    <ul id="list"></ul>
  </nav>
  <section id="view"><div class="empty">Loading…</div></section>
  <aside id="paperPanel" hidden><div id="ppResize" title="drag to resize"></div>
    <div class="pph"><b>Paper</b><span class="small" id="ppInfo"></span><div class="grow"></div><button class="add on" id="ppText" style="text-transform:none;letter-spacing:0" title="selectable text on top of the page — Ctrl/Cmd+C copies the paper's own text">Aa select text</button><button class="x" id="ppClose" title="close">×</button></div>
    <div id="ppBody"></div></aside>
</main>
<div id="zoom"><img></div>
<script>
const $ = (s, el=document) => el.querySelector(s);
const h = (tag, attrs={}, ...kids) => {
  const e = document.createElement(tag);
  for (const [k,v] of Object.entries(attrs||{})) {
    if (k === 'class') e.className = v;
    else if (k.startsWith('on')) e.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null && v !== false) e.setAttribute(k, v === true ? '' : v);
  }
  for (const k of kids.flat()) if (k !== null && k !== undefined && k !== false) e.append(k.nodeType ? k : document.createTextNode(k));
  return e;
};
const clone = o => JSON.parse(JSON.stringify(o));
const eq = (a,b) => JSON.stringify(a) === JSON.stringify(b);
const isEmpty = v => v === null || v === false || v === '' || (Array.isArray(v) && v.length === 0) ||
                     (v && typeof v === 'object' && !Array.isArray(v) && Object.keys(v).length === 0);
const isScalar = v => v === null || ['string','number','boolean'].includes(typeof v);
const COLORS = ['#e6194b','#2f6fdb','#2e9d5b','#a03ad8','#f58231','#0f9fa8','#b8860b','#d6336c','#555'];

let S = {papers:[], base:null, data:null, tab:'text', sel:null, onlyReal:true, hideDone:false,
         allFields:true, draft:null, orig:null, dirty:false, hints:{}};

// ───────── api ─────────
async function api(path, body) {
  const r = await fetch(path, body ? {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(body)} : {});
  const j = await r.json();
  if (!r.ok) throw new Error(j.error || r.status);
  return j;
}

// ───────── value parsing (keep the original types) ─────────
function parseScalar(text, orig) {
  const t = text.trim();
  if (t === '') return (orig === false) ? false : null;
  if (t === 'null') return null;
  if (t === 'false') return false;
  if (t === 'true') return true;
  if (typeof orig === 'number' || (orig === null || orig === false)) {
    if (/^[-+]?(\d+\.?\d*|\.\d+)(e[-+]?\d+)?$/i.test(t)) return Number(t);
  }
  return text;
}
const showScalar = v => (v === null || v === false) ? '' : String(v);

// generic editor: returns an element; `set(newValue)` writes back into the draft
function editor(value, set, hint) {
  // scalar
  if (isScalar(value) && !(isEmpty(value) && hint && !isScalar(hint))) {
    return scalarInput(value, set);
  }
  // empty value but other paragraphs show a structure -> offer it
  if (isEmpty(value) && hint !== undefined) {
    if (Array.isArray(hint)) value = [];
    else if (hint && typeof hint === 'object') value = {};
  }
  if (Array.isArray(value)) {
    const objRows = value.length ? value.every(x => x && typeof x === 'object' && !Array.isArray(x))
                                 : (Array.isArray(hint) && hint.length && typeof hint[0] === 'object');
    if (objRows) return objTable(value, set, Array.isArray(hint) ? hint[0] : null);
    if (value.every(isScalar)) return chips(value, set);
    return jsonBox(value, set);
  }
  if (value && typeof value === 'object') {
    const vals = Object.values(value);
    if (vals.length && vals.every(x => x && typeof x === 'object' && !Array.isArray(x)))
      return keyedTable(value, set);
    if (!vals.length && hint && typeof hint === 'object' && Object.values(hint).every(x => x && typeof x === 'object' && !Array.isArray(x)))
      return keyedTable(value, set, Object.values(hint)[0]);
    return kvList(value, set, hint);
  }
  return jsonBox(value, set);
}

function scalarInput(v, set, cls='v') {
  const ph = v === null ? 'null' : v === false ? 'false' : '';
  const i = h('input', {class:cls, value:showScalar(v), placeholder:ph});
  i.addEventListener('input', () => set(parseScalar(i.value, v)));
  return i;
}

function cellEditor(v, set) {
  if (isScalar(v)) return scalarInput(v, set);
  if (Array.isArray(v) && v.every(isScalar)) {
    const i = h('input', {class:'v', value:v.join(' | '), title:'list — separate items with |'});
    i.addEventListener('input', () => set(i.value.split('|').map(s => s.trim()).filter(Boolean)
                                              .map(s => parseScalar(s, v[0] ?? ''))));
    return i;
  }
  return jsonBox(v, set, true);
}

function jsonBox(v, set, small) {
  const t = h(small ? 'input' : 'textarea', {class:'v', rows: 3, spellcheck:'false'});
  t.value = JSON.stringify(v);
  t.addEventListener('input', () => {
    try { set(JSON.parse(t.value || 'null')); t.classList.remove('bad'); }
    catch { t.classList.add('bad'); }
  });
  return t;
}

function chips(arr, set) {
  const wrap = h('div', {class:'chips'});
  const draw = () => {
    wrap.replaceChildren(...arr.map((x, k) => h('span', {class:'chip'},
        (() => { const i = h('input', {value:showScalar(x), size: Math.max(4, showScalar(x).length)});
                 i.addEventListener('input', () => { arr[k] = parseScalar(i.value, x); i.size = Math.max(4, i.value.length); set(arr); });
                 return i; })(),
        h('button', {class:'x', title:'remove', onclick:() => { arr.splice(k,1); set(arr); draw(); }}, '×'))),
      h('button', {class:'add', onclick:() => { arr.push(''); set(arr); draw(); wrap.querySelector('.chip:last-of-type input')?.focus(); }}, '+ add'));
  };
  draw();
  return wrap;
}

function objTable(rows, set, template) {
  const wrap = h('div');
  const draw = () => {
    const cols = [...new Set([...rows.flatMap(r => Object.keys(r)), ...(rows.length ? [] : Object.keys(template || {}))])];
    const tbl = h('table', {class:'t'},
      h('tr', {}, cols.map(c => h('th', {}, c)), h('th')),
      rows.map((r, k) => h('tr', {}, cols.map(c => h('td', {}, cellEditor(r[c] ?? null, nv => { r[c] = nv; set(rows); }))),
                                h('td', {}, h('button', {class:'x', title:'delete row', onclick:() => { rows.splice(k,1); set(rows); draw(); }}, '×')))));
    const add = h('button', {class:'add', onclick:() => {
      const proto = rows[rows.length-1] || template || {};
      rows.push(Object.fromEntries(Object.keys(proto).map(k => [k, null])));
      set(rows); draw(); }}, '+ row');
    wrap.replaceChildren(h('div', {style:'overflow-x:auto'}, tbl), add);
  };
  draw();
  return wrap;
}

function keyedTable(obj, set, template) {
  // {key: {a:..,b:..}, key2: {...}}  -> table with editable key column
  const wrap = h('div');
  let entries = Object.entries(obj);
  const commit = () => { const o = {}; for (const [k,v] of entries) if (k !== '') o[k] = v; set(o); };
  const draw = () => {
    const cols = [...new Set([...entries.flatMap(([,v]) => Object.keys(v)), ...(entries.length ? [] : Object.keys(template || {}))])];
    const tbl = h('table', {class:'t'},
      h('tr', {}, h('th', {}, 'key'), cols.map(c => h('th', {}, c)), h('th')),
      entries.map((e, k) => h('tr', {},
        h('td', {}, (() => { const i = h('input', {class:'v', value:e[0]}); i.addEventListener('input', () => { e[0] = i.value; commit(); }); return i; })()),
        cols.map(c => h('td', {}, cellEditor(e[1][c] ?? null, nv => { e[1][c] = nv; commit(); }))),
        h('td', {}, h('button', {class:'x', onclick:() => { entries.splice(k,1); commit(); draw(); }}, '×')))));
    const add = h('button', {class:'add', onclick:() => {
      const proto = entries.length ? entries[entries.length-1][1] : (template || {});
      entries.push(['new_' + (entries.length+1), Object.fromEntries(Object.keys(proto).map(k => [k, null]))]);
      commit(); draw(); }}, '+ row');
    wrap.replaceChildren(h('div', {style:'overflow-x:auto'}, tbl), add);
  };
  draw();
  return wrap;
}

function kvList(obj, set, hint) {
  const keys = [...new Set([...Object.keys(obj), ...Object.keys((hint && typeof hint === 'object' && !Array.isArray(hint)) ? hint : {})])];
  return h('div', {}, keys.map(k => h('div', {class:'field', style:'grid-template-columns:120px 1fr;border:0;padding:2px 0'},
    h('label', {style:'font-weight:500'}, k),
    editor(obj[k] ?? null, nv => { obj[k] = nv; set(obj); }, hint ? hint[k] : undefined))));
}

// ───────── schema hints: first non-empty example of each field in this paper ─────────
function buildHints(paragraphs) {
  const hints = {};
  for (const p of paragraphs) for (const [k, v] of Object.entries(p.extraction || {}))
    if (!(k in hints) && !isEmpty(v) && !isScalar(v)) hints[k] = v;
  return hints;
}

// ───────── loading ─────────
async function loadPapers() {
  S.papers = await api('/api/papers');
  const sel = $('#paper');
  sel.replaceChildren(...S.papers.map(p => h('option', {value:p.base}, `${p.base}  (${p.paragraphs} ¶ · ${p.figures} fig)`)));
  const want = new URLSearchParams(location.hash.slice(1)).get('paper');
  S.base = S.papers.find(p => p.base === want)?.base || S.papers[0]?.base;
  if (!S.base) { $('#view').replaceChildren(h('div', {class:'empty'}, 'No results/*.json found.')); return; }
  sel.value = S.base;
  await loadPaper();
}

async function loadPaper() {
  S.data = await api('/api/paper?base=' + encodeURIComponent(S.base));
  S.hints = buildHints(S.data.paragraphs);
  S.sel = null; S.fig = null;
  if (S.paperOpen) { $('#ppBody').dataset.base = ''; drawPaperPanel(); }
  location.hash = 'paper=' + encodeURIComponent(S.base);
  renderAll();
  const first = items()[0];
  if (first) select(first.key);
}

function items() {
  if (S.tab === 'text') return S.data.paragraphs
      .filter(p => (!S.onlyReal || p.has_real) && !(S.hideDone && p.status))
      .map(p => ({key:'p:'+p.idx, page:p.page, label:p.text.slice(0,140), status:p.status, obj:p}));
  return S.data.figures.filter(f => !(S.hideDone && f.status))
      .map(f => ({key:'f:'+f.fname, page:f.page, status:f.status, obj:f,
        label:`${f.kind} ${f.number ?? ''} — ${seriesKeys(f.data).length} series · ${f.data.y_axis ?? ''}`
          + ((f.variants && f.variants.length > 1) ? `  [${f.variants.length} runs · ${f.chosen}]` : '')}));
}

function renderAll() { renderFilters(); renderList(); renderProgress(); if (!S.sel) $('#view').replaceChildren(h('div',{class:'empty'},'Nothing to show with these filters.')); }

function renderFilters() {
  const f = $('#filters');
  const cb = (label, key) => { const i = h('input', {type:'checkbox'}); i.checked = S[key];
      i.onchange = () => { S[key] = i.checked; renderList(); }; return h('label', {}, i, ' ', label); };
  const redrawCb = (label, key, title) => { const i = h('input', {type:'checkbox', title}); i.checked = S[key];
      i.onchange = () => { S[key] = i.checked; if (S.sel) select(S.sel); }; return h('label', {title}, i, ' ', label); };
  f.replaceChildren(...(S.tab === 'text'
      ? [cb('only with extraction', 'onlyReal'),
         redrawCb('all fields', 'allFields',
                  'list every parameter the extraction can hold, not only the ones this paragraph has')]
      : []), cb('hide reviewed', 'hideDone'));
}

function renderList() {
  const ul = $('#list');
  ul.replaceChildren(...items().map(it => h('li', {class: it.key === S.sel ? 'on' : '', 'data-key':it.key, onclick:() => select(it.key)},
    h('span', {class:'dot ' + (it.status || '')}), h('span', {class:'pg'}, it.page ? 'p'+it.page : ''), h('span', {class:'t'}, it.label))));
}

function renderProgress() {
  const all = [...S.data.paragraphs.filter(p => p.has_real), ...S.data.figures];
  const done = all.filter(x => x.status).length;
  const pct = all.length ? Math.round(100*done/all.length) : 0;
  $('#prog').replaceChildren(`${done}/${all.length} reviewed`, h('span', {class:'bar'}, h('i', {style:`width:${pct}%`})));
}

async function select(key) {
  if (S.dirty && key !== S.sel && !confirm('You have unsaved changes. Discard them?')) return;
  S.sel = key; S.dirty = false;
  document.querySelectorAll('#list li').forEach(li => li.classList.toggle('on', li.dataset.key === key));
  $('#list li.on')?.scrollIntoView({block:'nearest'});
  const it = items().find(i => i.key === key) || allItems().find(i => i.key === key);
  if (!it) return;
  if (key.startsWith('p:')) { S.fig = null; renderParagraph(it.obj); } else renderFigure(it.obj);
  highlightCurrent();
}
const allItems = () => [...S.data.paragraphs.map(p => ({key:'p:'+p.idx, obj:p})), ...S.data.figures.map(f => ({key:'f:'+f.fname, obj:f}))];

function move(d) {
  const its = items(); const i = its.findIndex(x => x.key === S.sel);
  const n = its[Math.min(its.length-1, Math.max(0, i + d))]; if (n) select(n.key);
}

function markDirty() {
  S.dirty = !eq(S.draft, S.orig);
  const b = $('#saveBtn'); if (b) b.disabled = !S.dirty;
  $('#msg') && ($('#msg').textContent = S.dirty ? 'unsaved changes' : '');
}

// ───────── selectable PDF text layer ─────────
// The pages are PNGs rendered from the PDF, so by itself nothing in them can be
// selected or copied. These helpers put the PDF's own text, invisible, exactly
// on top of the picture: selecting and Ctrl/Cmd+C then copy the real text.
const TXT = {};                                       // base|page -> promise
function pdfTextFor(page) {
  const k = S.base + '|' + page;
  return TXT[k] || (TXT[k] = fetch(`/api/pdftext?base=${encodeURIComponent(S.base)}&page=${page}`)
    .then(r => r.json()).catch(() => ({lines: []})));
}
function cropRegion(page, box, pad = 4) {             // mirrors pdf_crop_png() on the server
  const sz = (S.data.pages || [])[page - 1];
  if (!sz) return null;
  if (!box) return {x0:0, y0:0, x1:sz.w, y1:sz.h};
  return {x0: Math.max(0, box[0] - pad), y0: Math.max(0, box[1] - pad),
          x1: Math.min(sz.w, box[2] + pad), y1: Math.min(sz.h, box[3] + pad)};
}
function fitSpans(layer) {                            // stretch each line onto the glyphs below it
  const W = layer.clientWidth;
  if (!W) return;
  for (const sp of layer.children) {
    sp.style.transform = '';
    const want = parseFloat(sp.dataset.w) / 100 * W, got = sp.getBoundingClientRect().width;
    if (got > 1 && want > 1) sp.style.transform = `scaleX(${(want / got).toFixed(4)})`;
  }
}
const FITTER = new ResizeObserver(es => es.forEach(e => fitSpans(e.target)));
async function addTextLayer(wrap, page, box) {
  const reg = cropRegion(page, box);
  if (!reg) return null;
  const lay = h('div', {class: 'ptl'});
  wrap.append(lay);
  const d = await pdfTextFor(page);
  const rw = reg.x1 - reg.x0, rh = reg.y1 - reg.y0;
  if (rw <= 0 || rh <= 0) return lay;
  for (const ln of (d.lines || [])) {
    const l = (ln.x - reg.x0) / rw * 100, t = (ln.y - reg.y0) / rh * 100;
    const w = ln.w / rw * 100, hh = ln.h / rh * 100;
    if (l > 100 || t > 100 || l + w < 0 || t + hh < 0) continue;   // outside this crop
    lay.append(h('span', {style: `left:${l}%;top:${t}%;font-size:${hh.toFixed(3)}cqh`,
                          'data-w': w.toFixed(3)}, ln.text));
  }
  fitSpans(lay); FITTER.observe(lay);
  return lay;
}
async function copyPdfText(page, box, btn) {
  const reg = cropRegion(page, box), d = await pdfTextFor(page);
  let lines = d.lines || [];
  if (reg && box) lines = lines.filter(ln => ln.x < reg.x1 && ln.x + ln.w > reg.x0
                                          && ln.y < reg.y1 && ln.y + ln.h > reg.y0);
  const txt = lines.map(ln => ln.text).join('\n');
  try { await navigator.clipboard.writeText(txt); }
  catch (e) {                                          // clipboard blocked (http on another host)
    const ta = h('textarea', {style: 'position:fixed;left:-9999px'}); ta.value = txt;
    document.body.append(ta); ta.select(); document.execCommand('copy'); ta.remove();
  }
  if (btn) { const old = btn.textContent; btn.textContent = '✓ copied'; setTimeout(() => btn.textContent = old, 1200); }
}

// ───────── paragraph view ─────────
function highlightNumbers(text) {
  // highlight numbers + units so values are easy to find while checking
  const frag = document.createDocumentFragment();
  const re = /([~∼<>≤≥±]?\s?-?\d[\d.,]*\s?(?:%|nm|mV|mg\/kg|mg|μg|µg|ng|g|kg|h|d|wk|days?|weeks?|μM|µM|nM|mM|mL|μL|µL|mm\^?3|mm³|fold)?)/g;
  let last = 0, m;
  while ((m = re.exec(text))) {
    frag.append(text.slice(last, m.index), h('mark', {}, m[0])); last = m.index + m[0].length;
  }
  frag.append(text.slice(last));
  return frag;
}

function renderParagraph(p) {
  S.orig = clone(p.extraction || {}); S.draft = clone(p.extraction || {});
  const left = h('div', {class:'card'}, h('h3', {style:'display:flex;align-items:center;gap:8px'}, `Source · page ${p.page}`,
      S.data.has_pdf ? h('button', {class:'add', style:'text-transform:none;letter-spacing:0', onclick:() => showInPaper(p.boxes)}, '📄 show in paper') : null));
  if (p.boxes.length) for (const b of p.boxes) {
    const img = h('img', {class:'crop', loading:'lazy', alt:'pdf crop',
      src:`/api/crop?base=${encodeURIComponent(S.base)}&page=${b.page}&box=${b.box.map(x=>x.toFixed(1)).join(',')}`});
    const wrap = h('div', {class:'cropwrap'}, img);
    const cp = h('button', {class:'add', style:'text-transform:none;letter-spacing:0;margin:0 0 8px',
      title:'copy this crop\u2019s text from the PDF'}, '\u{1F4CB} copy text');
    cp.onclick = () => copyPdfText(b.page, b.box, cp);
    left.append(wrap, cp);
    if (S.data.has_pdf) addTextLayer(wrap, b.page, b.box).then(lay => {
      if (lay) lay.ondblclick = () => zoom(img.src);
    });
    else img.onclick = () => zoom(img.src);
  }
  else left.append(h('div', {class:'small'}, S.data.has_pdf ? 'No box found in content.json for this paragraph.' : 'PDF not found (--pdf_dir) — showing text only.'));
  left.append(h('details', {open: !p.boxes.length}, h('summary', {}, 'Paragraph text (numbers highlighted)'), h('div', {class:'para'}, highlightNumbers(p.text))));

  const right = h('div', {class:'card'}, h('h3', {}, 'Extraction'));
  // every parameter the extraction can hold, so one the model missed can still be typed in;
  // a field left empty stays missing and is never written to the file
  const universe = S.allFields ? (S.data.fields || Object.keys(S.draft)) : Object.keys(S.draft);
  const all = [...universe, ...Object.keys(S.draft).filter(k => !universe.includes(k))];
  const blank = v => v === undefined || isEmpty(v);   // a field the paragraph does not have at all
  const filled = all.filter(k => !blank(S.draft[k]));
  const empty = all.filter(k => blank(S.draft[k]));
  const fieldRow = k => {
    const miss = blank(S.draft[k]);
    const row = h('div', {class:'field' + (miss ? ' miss' : '')},
      h('label', {title: miss ? k + ' — missing in this paragraph; type a value to add it' : k},
        k.replace(/_/g, ' ')));
    row.append(editor(S.draft[k] ?? null, nv => {
      S.draft[k] = nv;
      row.classList.toggle('changed', !eq(nv, S.orig[k] ?? null));
      row.classList.toggle('miss', blank(nv));
      markDirty();
    }, S.hints[k]));
    return row;
  };
  right.append(h('div', {class:'small', style:'margin-bottom:4px'},
    `${filled.length} with a value · ${empty.length} missing`
    + (S.allFields ? ' · every possible parameter is listed' : ' · only this paragraph\'s fields')));
  right.append(...filled.map(fieldRow), ...empty.map(fieldRow));
  if (!all.length) right.append(h('div', {class:'small'}, 'Nothing extracted.'));

  const actions = h('div', {class:'actions'},
    h('button', {class:'btn pri', id:'saveBtn', disabled:true, onclick:() => saveParagraph(p)}, 'Save changes'),
    h('button', {class:'btn ok', onclick:() => saveParagraph(p, 'correct')}, '✓ Correct as is'),
    h('button', {class:'btn', onclick:() => renderParagraph(p)}, 'Revert'),
    h('button', {class:'btn badb', title:'Mark as wrong without fixing it now', onclick:() => mark(p, 'p:'+p.idx, 'wrong')}, '✗ Flag wrong'),
    h('span', {class:'msg', id:'msg'}, p.status ? `status: ${p.status}` : ''));
  $('#view').replaceChildren(h('div', {class:'cols'}, left, h('div', {}, right, actions)));
}

async function saveParagraph(p, forced) {
  const useDraft = forced === 'correct' ? S.orig : S.draft;
  try {
    const r = await api('/api/save_paragraph', {base:S.base, idx:p.idx, extraction:useDraft, status: forced === 'correct' ? 'correct' : undefined});
    p.extraction = clone(useDraft); p.status = r.status; S.dirty = false;
    renderList(); renderProgress();
    flash(r.changed ? 'Saved to ' + S.base + '.json' : 'Marked as correct');
    if (forced === 'correct' || r.changed) move(1);
  } catch (e) { alert('Save failed: ' + e.message); }
}

async function mark(obj, key, status) {
  await api('/api/status', {base:S.base, key, status});
  obj.status = status; renderList(); renderProgress(); flash('Flagged as ' + status); move(1);
}

// ───────── figure view ─────────
// Big zoomable image + guide lines (horizontal / vertical) + series-by-series review.
//  * Guides: click "— H line" / "| V line" then click on the image. Drag to move.
//    Double-click a guide to type its value (e.g. y = 100). With 2 valued lines
//    per axis the axis is "calibrated": every line / the cursor shows its value and
//    the points of the selected series are drawn on top of the image (drag them to fix).
//  * Series: ◀ ▶ (or [ ]) go through the series one at a time; the table shows only
//    the selected series.
const AXIS_KEYS = ['x_axis', 'y_axis'];
const seriesKeys = d => Object.keys(d || {}).filter(k => !AXIS_KEYS.includes(k) && Array.isArray(d[k]));
const SVGNS = 'http://www.w3.org/2000/svg';
const sv = (tag, attrs={}, text) => { const e = document.createElementNS(SVGNS, tag); for (const [k, v] of Object.entries(attrs)) if (v != null) e.setAttribute(k, v); if (text != null) e.textContent = text; return e; };
const fmt = v => (v == null || isNaN(v)) ? '' : (Math.abs(v) >= 1e4 || (Math.abs(v) < 1e-3 && v !== 0)) ? v.toExponential(3) : String(+v.toPrecision(5));
const round4 = v => Math.round(v * 1e4) / 1e4;

function renderFigure(f) {
  // one figure can have been extracted by several image2datanano runs: show one at a time
  const runs = (f.variants && f.variants.length) ? f.variants
      : [{label: null, data: f.data, debug: f.debug, summary: null}];
  if (f.vi === undefined || f.vi < 0 || f.vi >= runs.length)
    f.vi = Math.max(0, runs.findIndex(v => v.label === f.chosen));
  const run = runs[f.vi];
  S.orig = clone(run.data || {}); S.draft = clone(run.data || {});
  const d = S.draft;
  const origSrc = f.original || (S.data.has_pdf && f.page && f.box
      ? `/api/crop?base=${encodeURIComponent(S.base)}&page=${f.page}&box=${f.box.map(x=>x.toFixed(1)).join(',')}&scale=4` : null);
  const images = [...(origSrc ? [{label:'original', url:origSrc}] : []), ...(run.debug || [])];
  const F = S.fig = {f, d, images, runs, run: run.label, si:0, img:0, hover:null, selGuide:null,
                     guides: clone(f.guides || {}), showOthers:true};
  // start on grid_read if there is one (it shows what the model read), else first image
  const gr = images.findIndex(x => x.label === 'grid_read'); F.img = gr >= 0 ? gr : 0;

  // ── left: viewer ──
  const tools = h('div', {class:'vtools'});
  const viewer = buildViewer(F);
  const readout = h('span', {class:'readout', id:'readout'});
  const help = h('div', {class:'small', style:'margin-top:4px'},
    'Wheel = zoom · drag = move · H / V = add line, then click · double-click a line = type its value (2 per axis = calibrated → points drawn on the image, drag them to fix) · Del = delete selected line · [ ] = previous / next series');
  const left = h('div', {class:'figleft'}, tools, viewer.box, h('div', {class:'vfoot'}, readout), help);

  // ── right: series navigator + points ──
  const right = h('div', {class:'figright'});
  $('#view').replaceChildren(h('div', {class:'fighead'},
      h('b', {}, `${f.kind} ${f.number ?? ''}`), h('span', {class:'small'}, ` · page ${f.page ?? '?'} · ${f.fname}`),
      run.label ? h('span', {class:'small'}, ` · run: ${run.label}`
        + (run.label === f.chosen ? ' (in use)' : ' (not the one in use)')) : null,
      f.page ? h('button', {class:'add', style:'margin-left:8px', onclick:() => showInPaper([{page:f.page, box:f.box}])}, '📄 show in paper') : null,
      f.caption ? h('div', {class:'small', title:f.caption}, f.caption.slice(0, 260)) : null),
    h('div', {class:'figwrap'}, left, right));

  F.drawTools = () => drawTools(F, tools);
  F.drawRight = () => drawRight(F, right);
  F.drawTools(); F.drawRight();
  viewer.load();
  S.dirty = false; markDirty();
}

// ── image viewer ─────────────────────────────────────────────────────────────
function buildViewer(F) {
  const box = h('div', {class:'viewer'});
  const stage = h('div', {class:'stage'});
  const img = h('img', {draggable:'false', alt:'figure'});
  const svg = sv('svg', {class:'ov'});
  stage.append(img, svg); box.append(stage);
  const V = F.V = {box, stage, img, svg, scale:1, tx:0, ty:0, W:0, H:0, mode:'pan', cross:true, mouse:null, drag:null};

  V.load = () => {
    const im = F.images[F.img];
    if (!im) { box.replaceChildren(h('div', {class:'empty'}, 'No image for this figure (give --images_dir, --pdf_dir or --debug_dir).')); return; }
    img.onload = () => { V.W = img.naturalWidth; V.H = img.naturalHeight;
      stage.style.width = V.W + 'px'; stage.style.height = V.H + 'px';
      svg.setAttribute('viewBox', `0 0 ${V.W} ${V.H}`); svg.setAttribute('width', V.W); svg.setAttribute('height', V.H);
      V.fit(); };
    img.src = im.url;
  };
  V.apply = () => { stage.style.transform = `translate(${V.tx}px,${V.ty}px) scale(${V.scale})`; drawOverlay(F); };
  V.fit = () => { const r = box.getBoundingClientRect(); if (!V.W || !r.width) return;
    V.scale = Math.min(r.width / V.W, r.height / V.H) * 0.98;
    V.tx = (r.width - V.W * V.scale) / 2; V.ty = (r.height - V.H * V.scale) / 2; V.apply(); F.drawTools(); };
  V.zoomAt = (factor, mx, my) => { const ns = Math.min(40, Math.max(0.05, V.scale * factor));
    V.tx = mx - (mx - V.tx) * ns / V.scale; V.ty = my - (my - V.ty) * ns / V.scale; V.scale = ns; V.apply(); F.drawTools(); };
  V.toImg = e => { const r = box.getBoundingClientRect(); return {u:(e.clientX - r.left - V.tx) / V.scale, v:(e.clientY - r.top - V.ty) / V.scale, mx:e.clientX - r.left, my:e.clientY - r.top}; };

  box.addEventListener('wheel', e => { e.preventDefault(); const p = V.toImg(e); V.zoomAt(e.deltaY < 0 ? 1.15 : 1/1.15, p.mx, p.my); }, {passive:false});
  box.addEventListener('pointerdown', e => {
    if (e.button !== 0) return;
    const p = V.toImg(e), t = e.target;
    // our own double-click detection (the overlay is redrawn between clicks, so the browser's dblclick is unreliable)
    const now = performance.now(), L = V.lastDown;
    V.lastDown = {t:now, x:e.clientX, y:e.clientY};
    if (L && now - L.t < 380 && Math.abs(e.clientX - L.x) < 6 && Math.abs(e.clientY - L.y) < 6 && V.mode === 'pan') {
      V.lastDown = null; V.drag = null;
      const gi = nearestGuide(F, p); if (gi != null) { askGuideValue(F, gi); return; }
    }
    box.setPointerCapture(e.pointerId);
    if (t.dataset && t.dataset.g != null) {                       // drag a guide
      F.selGuide = +t.dataset.g; V.drag = {kind:'guide', i:+t.dataset.g}; drawOverlay(F); return; }
    if (t.dataset && t.dataset.pt != null) {                      // drag a point
      F.hover = +t.dataset.pt; V.drag = {kind:'pt', i:+t.dataset.pt}; focusRow(F, F.hover); drawOverlay(F); return; }
    if (V.mode === 'h' || V.mode === 'v') {                       // add a guide
      const g = curGuides(F);
      g.lines.push({o:V.mode, p: V.mode === 'h' ? p.v : p.u, val:null});
      F.selGuide = g.lines.length - 1; saveGuides(F); drawOverlay(F); return; }
    if (V.mode === 'pt') { addPointAt(F, p.u, p.v); return; }
    F.selGuide = null;
    V.drag = {kind:'pan', x:e.clientX, y:e.clientY, tx:V.tx, ty:V.ty}; box.classList.add('panning'); drawOverlay(F);
  });
  box.addEventListener('pointermove', e => {
    const p = V.toImg(e); V.mouse = p;
    const D = V.drag;
    if (D && D.kind === 'pan') { V.tx = D.tx + e.clientX - D.x; V.ty = D.ty + e.clientY - D.y; V.apply(); return; }
    if (D && D.kind === 'guide') { const l = curGuides(F).lines[D.i]; l.p = l.o === 'h' ? p.v : p.u; D.moved = true; }
    if (D && D.kind === 'pt') movePointTo(F, D.i, p.u, p.v);
    drawOverlay(F); updateReadout(F);
  });
  const end = () => { if (V.drag && V.drag.kind === 'guide' && V.drag.moved) saveGuides(F); V.drag = null; box.classList.remove('panning'); };
  box.addEventListener('pointerup', end); box.addEventListener('pointercancel', end);
  box.addEventListener('pointerleave', () => { V.mouse = null; drawOverlay(F); updateReadout(F); });

  new ResizeObserver(() => { if (V.W && !V.userMoved) V.fit(); }).observe(box);
  return V;
}

function askGuideValue(F, gi) {
  F.selGuide = gi; drawOverlay(F);
  const l = curGuides(F).lines[gi];
  const ans = prompt(`Value of this ${l.o === 'h' ? 'horizontal (y)' : 'vertical (x)'} line?\n(read it from the axis ticks; empty = no value)`, l.val ?? '');
  if (ans === null) return;
  l.val = ans.trim() === '' || isNaN(Number(ans)) ? null : Number(ans);
  saveGuides(F); drawOverlay(F); F.drawTools();
}
// index of the guide line within 8 screen pixels of the cursor (or null)
function nearestGuide(F, p) {
  let best = null, bd = 8 / F.V.scale;
  curGuides(F).lines.forEach((l, i) => { const dd = Math.abs(l.o === 'h' ? p.v - l.p : p.u - l.p); if (dd <= bd) { bd = dd; best = i; } });
  return best;
}
const curGuides = F => {
  const img = F.images[F.img]?.label || 'image';
  const key = F.run ? F.run + '/' + img : img;
  return F.guides[key] || (F.guides[key] = {lines:[], logx:false, logy:false});
};
let _gTimer;
function saveGuides(F) {
  clearTimeout(_gTimer);
  _gTimer = setTimeout(() => { F.f.guides = clone(F.guides);
    api('/api/guides', {base:S.base, fname:F.f.fname, guides:F.guides}).catch(() => {}); }, 300);
}

// least-squares line through the valued guides of one axis: pixel <-> value
function calib(F) {
  const g = curGuides(F);
  const fit = (lines, log) => {
    const L = lines.filter(l => typeof l.val === 'number' && (!log || l.val > 0));
    if (L.length < 2) return null;
    const P = L.map(l => l.p), Y = L.map(l => log ? Math.log10(l.val) : l.val);
    const mp = P.reduce((a, b) => a + b) / P.length, my = Y.reduce((a, b) => a + b) / Y.length;
    let sxy = 0, sxx = 0; P.forEach((p, i) => { sxy += (p - mp) * (Y[i] - my); sxx += (p - mp) ** 2; });
    if (!sxx) return null;
    const b = sxy / sxx, a = my - b * mp;
    return {toVal: p => { const t = a + b * p; return log ? 10 ** t : t; },
            toPx: v => ((log ? Math.log10(v) : v) - a) / b};
  };
  return {x: fit(g.lines.filter(l => l.o === 'v'), g.logx), y: fit(g.lines.filter(l => l.o === 'h'), g.logy)};
}

const isNum = v => typeof v === 'number' && isFinite(v);

function drawOverlay(F) {
  const V = F.V; if (!V || !V.W) return;
  const svg = V.svg, k = 1 / V.scale, C = calib(F), g = curGuides(F);
  svg.replaceChildren();
  const names = seriesKeys(F.d), cur = names[F.si];
  const col = COLORS[F.si % COLORS.length];

  // points of the other series (faint), then the selected one
  const drawSeries = (name, si, selected) => {
    const pts = F.d[name] || []; const c = COLORS[si % COLORS.length];
    pts.forEach((pt, i) => {
      if (!Array.isArray(pt) || !isNum(Number(pt[1])) || pt[1] === null || pt[1] === '' || !C.y) return;
      const py = C.y.toPx(Number(pt[1]));
      const hasX = C.x && isNum(Number(pt[0])) && pt[0] !== null && pt[0] !== '';
      if (hasX) {
        const px = C.x.toPx(Number(pt[0]));
        if (selected) {
          if (F.hover === i) {
            svg.append(sv('line', {x1:0, x2:V.W, y1:py, y2:py, stroke:c, 'stroke-width':k, 'stroke-dasharray':`${4*k} ${3*k}`}));
            svg.append(sv('line', {x1:px, x2:px, y1:0, y2:V.H, stroke:c, 'stroke-width':k, 'stroke-dasharray':`${4*k} ${3*k}`}));
          }
          svg.append(sv('circle', {cx:px, cy:py, r:(F.hover === i ? 7 : 5) * k, fill:'#ffffffcc', stroke:c, 'stroke-width':2.2 * k, 'data-pt':i, class:'ptm'}));
          svg.append(sv('text', {x:px + 7 * k, y:py - 7 * k, 'font-size':11 * k, fill:c, class:'lbl'}, String(i + 1)));
        } else svg.append(sv('circle', {cx:px, cy:py, r:3 * k, fill:c, opacity:.45}));
      } else if (selected) {          // categorical x (or no x calibration): a mark at the y value
        const hl = F.hover === i;
        svg.append(sv('line', {x1:0, x2:V.W, y1:py, y2:py, stroke:c, 'stroke-width':(hl ? 2.2 : 1.2) * k, 'stroke-dasharray':`${6*k} ${4*k}`, opacity: hl ? 1 : .75}));
        svg.append(sv('text', {x:6 * k, y:py - 4 * k, 'font-size':11 * k, fill:c, class:'lbl'}, `${i + 1}. ${pt[0] ?? ''}: ${pt[1]}`));
      }
    });
  };
  if (F.showOthers) names.forEach((n, si) => { if (si !== F.si) drawSeries(n, si, false); });
  if (cur) drawSeries(cur, F.si, true);

  // guides
  g.lines.forEach((l, i) => {
    const sel = F.selGuide === i, valued = typeof l.val === 'number';
    const color = valued ? '#7c3aed' : '#e8590c';
    const A = l.o === 'h' ? {x1:0, x2:V.W, y1:l.p, y2:l.p} : {x1:l.p, x2:l.p, y1:0, y2:V.H};
    svg.append(sv('line', {...A, stroke:color, 'stroke-width':(sel ? 2.4 : 1.4) * k, opacity:.95}));
    svg.append(sv('line', {...A, stroke:'transparent', 'stroke-width':10 * k, 'data-g':i, class: l.o === 'h' ? 'gh' : 'gv'}));
    const cal = l.o === 'h' ? C.y : C.x;
    const txt = valued ? `${l.o === 'h' ? 'y' : 'x'} = ${l.val}` : cal ? `≈ ${fmt(cal.toVal(l.p))}` : '';
    if (txt) svg.append(sv('text', l.o === 'h' ? {x:V.W - 4 * k, y:l.p - 4 * k, 'text-anchor':'end', 'font-size':12 * k, fill:color, class:'lbl'}
                                             : {x:l.p + 4 * k, y:14 * k, 'font-size':12 * k, fill:color, class:'lbl'}, txt));
  });

  // cursor crosshair
  if (V.cross && V.mouse && !(V.drag && V.drag.kind === 'pan')) {
    const {u, v} = V.mouse;
    if (u >= 0 && v >= 0 && u <= V.W && v <= V.H) {
      svg.append(sv('line', {x1:0, x2:V.W, y1:v, y2:v, stroke:'#111', 'stroke-width':k, opacity:.35, 'stroke-dasharray':`${3*k} ${3*k}`, 'pointer-events':'none'}));
      svg.append(sv('line', {x1:u, x2:u, y1:0, y2:V.H, stroke:'#111', 'stroke-width':k, opacity:.35, 'stroke-dasharray':`${3*k} ${3*k}`, 'pointer-events':'none'}));
    }
  }
}

function updateReadout(F) {
  const r = $('#readout'); if (!r) return;
  const V = F.V, C = calib(F);
  if (!V.mouse) { r.textContent = ''; return; }
  const {u, v} = V.mouse;
  r.textContent = `pixel (${u | 0}, ${v | 0})` + (C.x || C.y ? `   →   x = ${C.x ? fmt(C.x.toVal(u)) : '?'}   y = ${C.y ? fmt(C.y.toVal(v)) : '?'}` : '   (add 2 valued lines per axis to read values)');
}

function addPointAt(F, u, v) {
  const C = calib(F), name = seriesKeys(F.d)[F.si];
  if (!name) return alert('Create a series first (+ series).');
  if (!C.y) return alert('Give values to 2 horizontal lines first (double-click a line) so the click can be converted to a y value.');
  const pts = F.d[name], last = pts[pts.length - 1];
  const x = C.x ? round4(C.x.toVal(u)) : (last ? last[0] : null);
  pts.push([x, round4(C.y.toVal(v))]);
  F.hover = pts.length - 1; F.drawRight(); drawOverlay(F); markDirty(); focusRow(F, F.hover);
}

function movePointTo(F, i, u, v) {
  const C = calib(F), pt = F.d[seriesKeys(F.d)[F.si]][i];
  if (C.y) pt[1] = round4(C.y.toVal(v));
  if (C.x && isNum(Number(pt[0])) && pt[0] !== null && pt[0] !== '') pt[0] = round4(C.x.toVal(u));
  const row = document.querySelector(`#ptbody tr[data-i="${i}"]`);
  if (row) { const ins = row.querySelectorAll('input'); ins[0].value = pt[0] ?? ''; ins[1].value = pt[1] ?? ''; }
  markDirty(); refreshWarnings(F);
}

function focusRow(F, i) {
  document.querySelectorAll('#ptbody tr').forEach(tr => tr.classList.toggle('hl', +tr.dataset.i === i));
  document.querySelector(`#ptbody tr[data-i="${i}"]`)?.scrollIntoView({block:'nearest'});
}

// ── toolbar ──────────────────────────────────────────────────────────────────
function drawTools(F, el) {
  const V = F.V, g = curGuides(F), C = calib(F);
  const tool = (label, on, onclick, title) => h('button', {class:'tool' + (on ? ' on' : ''), title, onclick}, label);
  const setMode = m => { V.mode = V.mode === m ? 'pan' : m; V.box.className = 'viewer m-' + V.mode; F.drawTools(); };
  el.replaceChildren(
    h('div', {class:'seg'}, F.images.map((im, i) => h('button', {class: i === F.img ? 'on' : '', onclick:() => { F.img = i; F.selGuide = null; V.load(); F.drawTools(); }}, im.label))),
    h('span', {class:'sep'}),
    tool('— H line', V.mode === 'h', () => setMode('h'), 'add a horizontal line (H), then click on the image'),
    tool('| V line', V.mode === 'v', () => setMode('v'), 'add a vertical line (V), then click on the image'),
    tool('• add point', V.mode === 'pt', () => setMode('pt'), 'click on the image to add a point to the selected series (needs calibration)'),
    tool('✛ cursor', V.cross, () => { V.cross = !V.cross; F.drawTools(); drawOverlay(F); }, 'cursor crosshair (C)'),
    tool('others', F.showOthers, () => { F.showOthers = !F.showOthers; F.drawTools(); drawOverlay(F); }, 'show the other series faintly'),
    h('label', {class:'small'}, (() => { const c = h('input', {type:'checkbox'}); c.checked = g.logx; c.onchange = () => { g.logx = c.checked; saveGuides(F); drawOverlay(F); }; return c; })(), ' log x'),
    h('label', {class:'small'}, (() => { const c = h('input', {type:'checkbox'}); c.checked = g.logy; c.onchange = () => { g.logy = c.checked; saveGuides(F); drawOverlay(F); }; return c; })(), ' log y'),
    tool('clear lines', false, () => { if (g.lines.length && confirm('Remove all lines on this image?')) { g.lines = []; F.selGuide = null; saveGuides(F); drawOverlay(F); F.drawTools(); } }),
    h('span', {class:'sep'}),
    tool('fit', false, () => { V.fit(); }, 'fit the image (F)'),
    tool('−', false, () => { const r = V.box.getBoundingClientRect(); V.zoomAt(1/1.25, r.width/2, r.height/2); }),
    h('span', {class:'small', style:'min-width:38px;text-align:center'}, Math.round(V.scale * 100) + '%'),
    tool('+', false, () => { const r = V.box.getBoundingClientRect(); V.zoomAt(1.25, r.width/2, r.height/2); }),
    h('span', {class:'calib ' + (C.x && C.y ? 'ok' : C.y || C.x ? 'half' : '')},
      C.x && C.y ? 'calibrated x + y' : C.y ? 'calibrated y only' : C.x ? 'calibrated x only' : 'not calibrated'));
}

// ── right panel: axes + one series at a time ─────────────────────────────────
function drawRight(F, el) {
  const d = F.d, names = seriesKeys(d);
  if (F.si >= names.length) F.si = Math.max(0, names.length - 1);
  const name = names[F.si];
  const go = delta => { if (!names.length) return; F.si = (F.si + delta + names.length) % names.length; F.hover = null; followSeriesImage(F); F.drawRight(); drawOverlay(F); };
  F.go = go;

  const axes = h('div', {class:'card'}, h('h3', {}, 'Axes'),
    ...AXIS_KEYS.map(k => h('div', {class:'field', style:'grid-template-columns:50px 1fr'}, h('label', {}, k[0]),
      (() => { const i = h('input', {class:'v', value:d[k] ?? ''}); i.oninput = () => { d[k] = i.value; markDirty(); refreshWarnings(F); }; return i; })())),
    ...Object.keys(d).filter(k => !AXIS_KEYS.includes(k) && !Array.isArray(d[k]))
       .map(k => h('div', {class:'field', style:'grid-template-columns:90px 1fr'}, h('label', {}, k), editor(d[k], nv => { d[k] = nv; markDirty(); }))));

  // series navigator
  const sel = h('select', {class:'v', style:'flex:1'}, names.map((n, i) => h('option', {value:i}, `${i + 1}. ${n}  (${d[n].length} pts)`)));
  sel.value = F.si; sel.onchange = () => { F.si = +sel.value; F.hover = null; followSeriesImage(F); F.drawRight(); drawOverlay(F); };
  const nav = h('div', {class:'card'}, h('h3', {}, `Series ${names.length ? F.si + 1 : 0} / ${names.length}`),
    h('div', {class:'snav'},
      h('button', {class:'btn', title:'previous series ([)', onclick:() => go(-1)}, '◀'),
      name ? h('span', {class:'sw', style:`background:${COLORS[F.si % COLORS.length]}`}) : null, sel,
      h('button', {class:'btn', title:'next series (])', onclick:() => go(1)}, '▶')),
    h('div', {class:'snav', style:'margin-top:6px'},
      h('button', {class:'add', onclick:() => { let n = 'new series', j = 2; while (n in d) n = 'new series ' + j++; d[n] = []; F.si = seriesKeys(d).length - 1; F.drawRight(); drawOverlay(F); markDirty(); }}, '+ series'),
      name ? h('button', {class:'add', onclick:() => renameSeries(F, name)}, 'rename') : null,
      name ? h('button', {class:'add', style:'color:var(--bad)', onclick:() => { if (confirm(`Delete series "${name}"?`)) { delete d[name]; F.drawRight(); drawOverlay(F); markDirty(); } }}, 'delete') : null));

  // points of the selected series
  const pts = name ? d[name] : [];
  const tbody = h('tbody', {id:'ptbody'});
  pts.forEach((pt, i) => {
    const tr = h('tr', {'data-i':i, class: F.hover === i ? 'hl' : '',
      onmouseenter:() => { F.hover = i; drawOverlay(F); }, onmouseleave:() => {}},
      h('td', {class:'small'}, i + 1),
      ...[0, 1].map(c => h('td', {}, (() => { const inp = h('input', {class:'v', value: pt[c] ?? ''});
        inp.onfocus = () => { F.hover = i; focusRow(F, i); drawOverlay(F); };
        inp.oninput = () => { pt[c] = parseScalar(inp.value, typeof pt[c] === 'number' ? 0 : (pt[c] ?? 0)); if (pt[c] === false) pt[c] = null; drawOverlay(F); markDirty(); refreshWarnings(F); };
        return inp; })())),
      h('td', {}, h('button', {class:'x', title:'delete point', onclick:() => { pts.splice(i, 1); F.hover = null; F.drawRight(); drawOverlay(F); markDirty(); }}, '×')));
    tbody.append(tr);
  });
  const ptsCard = h('div', {class:'card'}, h('h3', {}, name ? `Points of “${name}”` : 'No series'),
    name ? h('div', {class:'pts', style:'max-height:none'}, h('table', {class:'t'}, h('thead', {}, h('tr', {}, h('th', {}, '#'), h('th', {}, 'x'), h('th', {}, 'y'), h('th'))), tbody)) : null,
    name ? h('div', {class:'snav', style:'margin-top:6px'},
      h('button', {class:'add', onclick:() => { const last = pts[pts.length - 1]; pts.push(last ? [last[0], last[1]] : [null, null]); F.hover = pts.length - 1; F.drawRight(); drawOverlay(F); markDirty(); document.querySelector('#ptbody tr:last-child input')?.focus(); }}, '+ point'),
      h('button', {class:'add', onclick:() => { pts.sort((a, b) => (isNum(a[0]) && isNum(b[0])) ? a[0] - b[0] : 0); F.drawRight(); drawOverlay(F); markDirty(); }}, 'sort x'),
      h('button', {class:'add', onclick:() => { const seen = new Set(); for (let k = pts.length - 1; k >= 0; k--) { const s = JSON.stringify(pts[k]); if (seen.has(s)) pts.splice(k, 1); else seen.add(s); } F.drawRight(); drawOverlay(F); markDirty(); }}, 'dedupe')) : null);

  const warnBox = h('div', {class:'warnings', id:'warnbox'});
  const actions = h('div', {class:'actions'},
    h('button', {class:'btn pri', id:'saveBtn', disabled:!S.dirty, onclick:() => saveFigure(F.f)}, 'Save changes'),
    h('button', {class:'btn ok', onclick:() => saveFigure(F.f, 'correct')}, '✓ Correct'),
    h('button', {class:'btn', onclick:() => renderFigure(F.f)}, 'Revert'),
    h('button', {class:'btn badb', onclick:() => mark(F.f, 'f:' + F.f.fname, 'wrong')}, '✗ Flag'),
    h('span', {class:'msg', id:'msg'}, S.dirty ? 'unsaved changes' : F.f.status ? `status: ${F.f.status}` : ''));
  const rc = runsCard(F);
  el.replaceChildren(...(rc ? [rc] : []), nav, ptsCard, axes, warnBox, actions);
  refreshWarnings(F);
}

function runsCard(F) {
  const f = F.f, runs = f.variants || [];
  if (runs.length < 2) return null;
  const row = (v, i) => h('tr', {style: i === f.vi ? 'background:#eef3fd' : ''},
    h('td', {}, v.label === f.chosen ? '✓' : ''),
    h('td', {}, h('b', {}, v.label)),
    h('td', {}, String(v.summary.series)),
    h('td', {}, String(v.summary.points)),
    h('td', {class:'small', title: v.summary.names.join(', ')}, (v.summary.y_axis || '').slice(0, 28)),
    h('td', {}, i === f.vi ? h('span', {class:'small'}, 'showing')
      : h('button', {class:'add', onclick:() => showRun(f, i)}, 'show')),
    h('td', {}, v.label === f.chosen ? h('span', {class:'small'}, 'in use')
      : h('button', {class:'add', onclick:() => useRun(f, v.label)}, 'use this')));
  return h('div', {class:'card'}, h('h3', {}, `image2datanano runs (${runs.length})`),
    h('div', {style:'overflow-x:auto'}, h('table', {class:'t'},
      h('thead', {}, h('tr', {}, ['', 'run', 'series', 'points', 'y axis', '', ''].map(t => h('th', {}, t)))),
      h('tbody', {}, runs.map(row)))),
    h('div', {class:'small', style:'margin-top:6px'},
      'The merge reads ONE image file, so "use this" writes your choice straight into '
      + 'image_results_selected.json — per figure, so two figures of the same paper can come from '
      + 'different runs. The numbers in the Merged table only change after you Re-merge that paper. '
      + '"show" only changes what you are looking at; edits are saved into the run shown.'),
    h('button', {class:'btn', style:'margin-top:6px', onclick:writeSelected},
      'Rewrite image_results_selected.json'));
}

function showRun(f, i) {
  if (S.dirty && !confirm('Discard unsaved changes to this run?')) return;
  S.dirty = false; f.vi = i; renderFigure(f);
}

async function useRun(f, label) {
  try {
    await api('/api/image_choice', {base:S.base, fname:f.fname, label});
    f.chosen = label; f.vi = (f.variants || []).findIndex(v => v.label === label);
    f.data = (f.variants || [])[f.vi]?.data || f.data;
    renderFigure(f); renderList();
    flash(`run "${label}" chosen — re-merge this paper to update its rows`);
  } catch (e) { alert('Failed: ' + e.message); }
}

async function writeSelected() {
  try {
    const r = await api('/api/image_selected', {});
    alert(`image_results_selected.json written\n\n${r.figures} figures\n`
      + Object.entries(r.per_run).map(([k, v]) => `  ${k}: ${v} figure(s)`).join('\n')
      + `\n\n${r.path}\n\nPoint the merge at this file ({images_selected}).`);
  } catch (e) { alert('Failed: ' + e.message); }
}

function refreshWarnings(F) {
  const b = $('#warnbox'); if (b) b.replaceChildren(...warnings(F.d).map(w => h('div', {}, '⚠ ' + w)));
}

function renameSeries(F, cur) {
  const nn = (prompt('New name for the series', cur) || '').trim();
  if (!nn || nn === cur) return;
  if (nn in F.d) return alert('A series with this name already exists');
  const entries = Object.entries(F.d).map(([k, v]) => k === cur ? [nn, v] : [k, v]);   // keep key order
  for (const k of Object.keys(F.d)) delete F.d[k];
  for (const [k, v] of entries) F.d[k] = v;
  F.drawRight(); drawOverlay(F); markDirty();
}

// when looking at a per-series debug image (grid_sN), follow the selected series
function followSeriesImage(F) {
  const cur = F.images[F.img]?.label || '';
  if (!/^grid_s\d+$/.test(cur)) return;
  const j = F.images.findIndex(x => x.label === 'grid_s' + F.si);
  if (j >= 0 && j !== F.img) { F.img = j; F.V.load(); F.drawTools(); }
}

function figKeys(e) {
  const F = S.fig;
  if (!F || !S.sel || !S.sel.startsWith('f:') || !F.V) return;
  if (['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName) || e.ctrlKey || e.metaKey || e.altKey) return;
  const V = F.V, k = e.key.toLowerCase();
  const setMode = m => { V.mode = V.mode === m ? 'pan' : m; V.box.className = 'viewer m-' + V.mode; F.drawTools(); };
  if (k === 'h') setMode('h');
  else if (k === 'v') setMode('v');
  else if (k === 'p') setMode('pt');
  else if (k === 'c') { V.cross = !V.cross; F.drawTools(); drawOverlay(F); }
  else if (k === 'f') V.fit();
  else if (e.key === 'Enter' && F.selGuide != null) askGuideValue(F, F.selGuide);
  else if (e.key === '[') F.go(-1);
  else if (e.key === ']') F.go(1);
  else if (e.key === 'Escape') { if (V.mode !== 'pan') setMode(V.mode); F.selGuide = null; drawOverlay(F); }
  else if ((e.key === 'Delete' || e.key === 'Backspace') && F.selGuide != null) {
    e.preventDefault(); curGuides(F).lines.splice(F.selGuide, 1); F.selGuide = null; saveGuides(F); drawOverlay(F); F.drawTools(); }
  else return;
  e.preventDefault();
}
document.addEventListener('keydown', figKeys);

function warnings(d) {
  const w = [];
  if (!d.x_axis || /UNKNOWN/.test(d.x_axis)) w.push('x axis label is missing/UNKNOWN');
  if (!d.y_axis || /UNKNOWN/.test(d.y_axis)) w.push('y axis label is missing/UNKNOWN');
  const keys = seriesKeys(d);
  if (!keys.length) w.push('no series extracted');
  for (const k of keys) {
    const pts = d[k];
    const ys = pts.map(p => p[1]).filter(v => typeof v === 'number');
    if (ys.some(v => v < 0) && /volume|weight|mass|%\s?ID|concentration/i.test(d.y_axis || '')) w.push(`"${k}": negative values on a quantity that cannot be negative`);
    const xs = pts.map(p => p[0]).filter(v => typeof v === 'number');
    if (xs.length > 3) { const diffs = xs.slice(1).map((v, i) => +(v - xs[i]).toFixed(3)); if (diffs.every(x => x === diffs[0]) && ys.every(v => v === ys[0])) w.push(`"${k}": looks like a gridline (evenly spaced x, constant y)`); }
    if (pts.length > 40) w.push(`"${k}": ${pts.length} points — unusually many`);
    if (pts.length > 2 && pts.every(p => eq(p, pts[0]))) w.push(`"${k}": all points are identical`);
  }
  return w;
}

async function saveFigure(f, forced) {
  const useDraft = forced === 'correct' ? S.orig : S.draft;
  try {
    const r = await api('/api/save_figure', {base:S.base, fname:f.fname, data:useDraft,
      run: S.fig ? S.fig.run : undefined, status: forced === 'correct' ? 'correct' : undefined});
    f.status = r.status; S.dirty = false;
    const v = (f.variants || []).find(x => x.label === (S.fig ? S.fig.run : null));
    if (v) v.data = clone(useDraft);
    if (!v || v.label === f.chosen) f.data = clone(useDraft);
    renderList(); renderProgress();
    flash(r.changed ? 'Saved to ' + (v ? v.file : f.file) + (r.run ? ' (run ' + r.run + ')' : '')
                    : 'Marked as correct');
    if (forced === 'correct' || r.changed) move(1);
  } catch (e) { alert('Save failed: ' + e.message); }
}

// ───────── misc ─────────
function flash(t) { const m = $('#msg'); if (m) { m.textContent = '✓ ' + t; m.style.color = 'var(--ok)'; setTimeout(() => { m.style.color = ''; }, 1500); } }
function zoom(src) { const z = $('#zoom'); $('img', z).src = src; z.style.display = 'flex'; }
$('#zoom').onclick = () => $('#zoom').style.display = 'none';

document.querySelectorAll('.tabs button').forEach(b => b.onclick = () => {
  if (S.dirty && !confirm('Discard unsaved changes?')) return;
  S.dirty = false; S.tab = b.dataset.tab;
  document.querySelectorAll('.tabs button').forEach(x => x.classList.toggle('on', x === b));
  S.sel = null; renderAll(); const first = items()[0]; if (first) select(first.key);
});
$('#paper').onchange = async e => {
  if (S.dirty && !confirm('Discard unsaved changes?')) { e.target.value = S.base; return; }
  S.dirty = false; S.base = e.target.value; await loadPaper();
};
document.addEventListener('keydown', e => {
  if ((e.ctrlKey || e.metaKey) && e.key === 's') { e.preventDefault(); $('#saveBtn') && !$('#saveBtn').disabled && $('#saveBtn').click(); }
  if (e.altKey && e.key === 'ArrowDown') { e.preventDefault(); move(1); }
  if (e.altKey && e.key === 'ArrowUp') { e.preventDefault(); move(-1); }
  if (e.key === 'Escape') $('#zoom').style.display = 'none';
});

// ───────── full paper panel ─────────
function toggleNav(show) {
  const n = $('nav'); n.classList.toggle('collapsed', show === undefined ? !n.classList.contains('collapsed') : !show);
  if (S.fig && S.fig.V) setTimeout(() => S.fig.V.fit(), 30);
}
$('#bNav').onclick = () => toggleNav();
try { S.pageText = localStorage.getItem('pageText') !== '0'; } catch (e) { S.pageText = true; }
$('#ppText').classList.toggle('on', !!S.pageText);
$('#ppText').onclick = () => togglePageText();
function togglePaper(force) {
  S.paperOpen = force ?? !S.paperOpen;
  document.body.classList.toggle('paper-open', S.paperOpen);
  if (S.paperOpen) { S.navWasOpen = !$('nav').classList.contains('collapsed'); if (window.innerWidth < 1900) toggleNav(false); }
  else if (S.navWasOpen) toggleNav(true);
  $('#paperPanel').hidden = !S.paperOpen;
  $('#bPaper').classList.toggle('on', S.paperOpen);
  if (S.paperOpen) { drawPaperPanel(); highlightCurrent(); }
  if (S.fig && S.fig.V) setTimeout(() => S.fig.V.fit(), 50);
}
function drawPaperPanel() {
  const body = $('#ppBody'), d = S.data;
  if (!S.paperOpen) return;
  if (!d.has_pdf || !d.pages?.length) { body.replaceChildren(h('div', {class:'empty'}, 'PDF not found (--pdf_dir).')); return; }
  if (body.dataset.base === d.base) return;          // already drawn
  body.dataset.base = d.base;
  body.replaceChildren(...d.pages.map((sz, i) => h('div', {class:'ppg', id:'ppg' + (i + 1), style:`aspect-ratio:${sz.w}/${sz.h}`, 'data-w':sz.w, 'data-h':sz.h},
    h('img', {loading:'lazy', src:`/api/crop?base=${encodeURIComponent(d.base)}&page=${i + 1}&scale=1.6`, alt:'page ' + (i + 1)}),
    h('span', {class:'num'}, 'p' + (i + 1)))));
  $('#ppInfo').textContent = `${d.pages.length} pages`;
  wantPageText();
}

// text layers for the full page view, built only for the pages actually on screen
let PP_SEEN = null;
function wantPageText() {
  if (PP_SEEN) { PP_SEEN.disconnect(); PP_SEEN = null; }
  if (!S.pageText) return;
  PP_SEEN = new IntersectionObserver(es => {
    for (const e of es) {
      if (!e.isIntersecting || e.target.dataset.txt) continue;
      e.target.dataset.txt = '1';
      addTextLayer(e.target, Number(e.target.id.slice(3)), null);
    }
  }, {root: $('#ppBody'), rootMargin: '400px'});
  document.querySelectorAll('#ppBody .ppg').forEach(e => PP_SEEN.observe(e));
}
function togglePageText(on) {
  S.pageText = on === undefined ? !S.pageText : on;
  localStorage.setItem('pageText', S.pageText ? '1' : '0');
  $('#ppText').classList.toggle('on', S.pageText);
  document.querySelectorAll('#ppBody .ptl').forEach(e => e.classList.toggle('off', !S.pageText));
  wantPageText();
}
function boxesOfCurrent() {
  if (!S.sel) return [];
  if (S.sel.startsWith('p:')) return S.data.paragraphs.find(p => 'p:' + p.idx === S.sel)?.boxes || [];
  const f = S.data.figures.find(f => 'f:' + f.fname === S.sel);
  return f && f.page ? [{page:f.page, box:f.box}] : [];
}
function highlightCurrent(scroll = true) {
  if (!S.paperOpen) return;
  document.querySelectorAll('.ppbox').forEach(e => e.remove());
  const boxes = boxesOfCurrent();
  let first = null;
  for (const b of boxes) {
    const pg = $('#ppg' + b.page); if (!pg) continue;
    if (!b.box) { first = first || pg; continue; }
    const W = +pg.dataset.w, H = +pg.dataset.h, [x0, y0, x1, y1] = b.box;
    const el = h('div', {class:'ppbox', style:`left:${x0/W*100}%;top:${y0/H*100}%;width:${(x1-x0)/W*100}%;height:${(y1-y0)/H*100}%`});
    pg.append(el); first = first || el;
  }
  if (first && scroll) { first.scrollIntoView({block:'center', behavior:'smooth'}); first.classList.add('flash'); setTimeout(() => first.classList.remove('flash'), 2200); }
}
function showInPaper(boxes) { if (!S.paperOpen) togglePaper(true); else highlightCurrent(); }
$('#bPaper').onclick = () => togglePaper();
$('#ppClose').onclick = () => togglePaper(false);
(() => {   // drag the left edge of the panel to resize it
  const hd = $('#ppResize'); let x0, w0;
  hd.addEventListener('pointerdown', e => { x0 = e.clientX; w0 = $('#paperPanel').getBoundingClientRect().width; hd.setPointerCapture(e.pointerId); });
  hd.addEventListener('pointermove', e => { if (x0 == null) return; const w = Math.max(260, Math.min(window.innerWidth * .75, w0 + x0 - e.clientX)); document.documentElement.style.setProperty('--ppw', w + 'px'); });
  hd.addEventListener('pointerup', () => { x0 = null; if (S.fig && S.fig.V) S.fig.V.fit(); });
})();

window.addEventListener('beforeunload', e => { if (S.dirty) { e.preventDefault(); e.returnValue = ''; } });
loadPapers().catch(e => $('#view').replaceChildren(h('div', {class:'empty'}, 'Error: ' + e.message)));
</script>
</body></html>
"""

# the "Merged table" tab lives in review_merged.py: add its button and append its
# JavaScript inside the page's existing <script> (nothing changes without that file)
if RM is not None:
    PAGE_HTML = PAGE_HTML.replace(
        '<button data-tab="fig">Figures</button>',
        '<button data-tab="fig">Figures</button><button data-tab="merged">Merged table</button>')
    PAGE_HTML = PAGE_HTML.replace("</script>\n</body>", RM.MERGED_JS + "</script>\n</body>")
if RX is not None:                      # after the merged tab: it wraps the same page functions
    PAGE_HTML = PAGE_HTML.replace("</script>\n</body>", RX.SEARCH_JS + "</script>\n</body>")


# ─────────────────────────────────────────────────────────────────────────────
# main
# ─────────────────────────────────────────────────────────────────────────────

def main():
    ap = argparse.ArgumentParser(description="Review & correct nano2data extractions in the browser.")
    ap.add_argument("--results_dir", required=True, help="folder with <doi>.json (paragraph extractions)")
    ap.add_argument("--content_dir", default=None, help="folder with <doi>_content.json (boxes)")
    ap.add_argument("--results_suffix", default=None,
                    help="extra text in the result file names, e.g. '_extracted' when nano2data "
                         "wrote <doi>_extracted.json. The paper id is the name without it, so the "
                         "content file, the PDF and the figures line up. Detected automatically "
                         "when not given; pass '' to switch the detection off.")
    ap.add_argument("--pdf_dir", default=None, help="folder with <doi>.pdf (for the crops)")
    ap.add_argument("--image_results", action="append", default=[],
                    help="image_results.json file or folder of them. Repeatable, once per "
                         "image2datanano run, as LABEL=path: --image_results fading=res_fading.json "
                         "--image_results plain=res_plain.json. The Figures tab then shows every run "
                         "for each figure and you pick the one to use.")
    ap.add_argument("--debug_dir", action="append", default=[],
                    help="images_debug folder from image2datanano, as LABEL=path with the same "
                         "labels as --image_results (a bare path is used by every run)")
    ap.add_argument("--images_dir", default=None, help="folder with the original figure images (optional)")
    ap.add_argument("--review_dir", default="review_data", help="backups, change log and review status go here")
    ap.add_argument("--merged_dir", default=None,
                    help="folder with <paper>_formulations.json and <paper>_trace.json (merge_folder.py output)")
    ap.add_argument("--legend_dir", default=None,
                    help="folder with <paper>_legend.json (legend_mapper.py output)")
    ap.add_argument("--fields_file", default=None,
                    help="JSON list of extra extraction field names to offer in the Text tab "
                         "(added to the built-in list taken from NanoparticleData)")
    ap.add_argument("--merge_cmd", default=None,
                    help="shell command that re-merges ONE paper, with placeholders {paper} {results} "
                         "{blocks} {images} {merged_dir} {out}. Typically: 'python merge_sources.py "
                         "--paragraphs {results} --tables {blocks} --images {images} --paper-id {paper} "
                         "-o {out}'. Without it the Re-merge button only shows the command to run.")
    ap.add_argument("--merge_on_start", nargs="?", const="stale", default=None,
                    choices=["stale", "all"],
                    help="run the merge in the background as the app starts: 'stale' (the default "
                         "when the flag is given alone) merges only the papers whose output is "
                         "missing or older than the extraction, the figures or the run you picked; "
                         "'all' merges every paper. Needs --merge_cmd and --merged_dir.")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--no_browser", action="store_true")
    a = ap.parse_args()

    def P(x):
        return Path(x).expanduser() if x else None

    labelled = parse_labelled(a.image_results)
    debug_labelled = parse_labelled(a.debug_dir)
    plain_debug = next((d for raw, d in zip(a.debug_dir, [x for _, x in debug_labelled])
                        if "=" not in str(raw)), None)
    CFG.update(results_dir=P(a.results_dir), content_dir=P(a.content_dir), pdf_dir=P(a.pdf_dir),
               image_results=[p for _, p in labelled], image_results_labelled=labelled,
               debug_dirs=a.debug_dir, debug_dir=plain_debug,
               images_dir=P(a.images_dir), review_dir=P(a.review_dir),
               merged_dir=P(a.merged_dir), legend_dir=P(a.legend_dir), merge_cmd=a.merge_cmd,
               merge_on_start=a.merge_on_start, results_suffix=a.results_suffix,
               fields_extra=(read_json(P(a.fields_file), []) if a.fields_file else []))

    if not CFG["results_dir"].is_dir():
        sys.exit(f"results_dir not found: {CFG['results_dir']}")
    for k in ("content_dir", "pdf_dir", "debug_dir", "images_dir", "merged_dir"):
        if CFG[k] and not CFG[k].is_dir():
            print(f"WARNING: {k} not found: {CFG[k]}  (that part of the view will be empty)")
    for _label, _d in parse_labelled(CFG["debug_dirs"]):
        if not _d.is_dir():
            print(f"WARNING: debug_dir not found: {_d}")
    if CFG["legend_dir"] and not CFG["legend_dir"].exists():
        print(f"WARNING: legend_dir not found: {CFG['legend_dir']}")
    for f in CFG["image_results"]:
        if not f.exists():
            print(f"WARNING: image_results not found: {f}")

    if a.results_suffix is None:
        CFG["results_suffix"] = detect_results_suffix()
        if CFG["results_suffix"]:
            print(f"Results files    : <doi>{CFG['results_suffix']}.json  -> paper id is the name "
                  f"without '{CFG['results_suffix']}' (use --results_suffix '' to switch this off)")
    papers = list_papers()
    print(f"Papers found     : {len(papers)}")
    if papers:
        _b = papers[0]
        _missing = [n for n, ok in (
            ("results", results_path(_b).exists()),
            ("content", bool(CFG.get("content_dir")) and (CFG["content_dir"] / f"{_b}_content.json").exists()),
            ("pdf", bool(CFG.get("pdf_dir")) and pdf_path(_b) is not None),
        ) if not ok]
        print(f"  first paper    : {_b}" + (f"   (no {', no '.join(_missing)} file found)" if _missing else ""))
        _nfig = sum(1 for f in figure_index() if Path(f).stem.startswith(_b + "_"))
        print(f"  its figures    : {_nfig}")
    print(f"Extraction fields: {len(extraction_fields())} offered in the Text tab")
    _v = image_variants()
    print(f"Figures found    : {len(figure_index())}")
    if len(_v) > 1:
        for _x in _v:
            print(f"  run '{_x['label']:<10}': {sum(len(read_json(f, {}) or {}) for f in _x['sources'])} "
                  f"figures, debug {_x['debug_dir'] or '-'}")
        print(f"  pick per figure in the Figures tab -> "
              f"{(CFG['review_dir'] / 'image_results_selected.json')}")
    if RM is None:
        print("Merged table tab : off (review_merged.py not found next to review_app.py)")
    elif CFG["merged_dir"]:
        print(f"Merged papers    : {len(RM.available_papers(CFG))}")
        print(f"Re-merge         : {'on (--merge_cmd)' if CFG['merge_cmd'] else 'off (shows the command instead)'}")
        print(f"Edits / exports  : {(CFG['review_dir'] / 'overrides').resolve()}, "
              f"{(CFG['review_dir'] / 'dataset_final.csv').resolve()}")
    if CFG.get("merge_cmd") and RM is not None and papers:
        if RM.clean_merge_cmd(CFG["merge_cmd"]) != CFG["merge_cmd"].strip():
            print("NOTE: --merge_cmd was typed over several lines; the leftover backslashes were "
                  "removed, so it runs as one command.")
        _cmd = RM.merge_command(papers[0], CFG) or ""
        if "\\" in _cmd:
            print("WARNING: --merge_cmd still contains a backslash; check the line below.")
        print(f"Re-merge runs    : {_cmd}")
    print(f"Backups / log    : {CFG['review_dir'].resolve()}")
    url = f"http://127.0.0.1:{a.port}/"
    srv = HTTPServer(("127.0.0.1", a.port), Handler)
    startup_merge()                      # in the background: the page opens while it runs
    print(f"\nOpen {url}   (Ctrl+C to stop)")
    if not a.no_browser:
        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")


if __name__ == "__main__":
    main()
