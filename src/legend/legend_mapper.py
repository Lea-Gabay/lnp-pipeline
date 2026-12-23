"""
legend_mapper.py
================
Map the legend labels of extracted figures ("G1", "II", "3", "LNP-DOX 5 mg/kg + laser",
"MSC_IV" ...) to what they really are:

    {legend_label: {sample_code, is_control, is_reference_control, doses[],
                    schedule, route, co_treatment[], evidence, confidence}}

so merge_sources.py can (a) find the right control series and (b) name the
samples like the paragraphs do.

Steps (per paper)
-----------------
1. GROUP IMAGES -> FIGURE NUMBER  (from the parsed-PDF `blocks` JSON)
   The parser cuts one figure into several images and usually puts the whole
   caption on the LAST image; sometimes the caption is copied onto two images
   and sometimes it is missing (only "A", "B", "Control" ...). Rules:
     a) an image whose caption starts with "Fig. N" / "Figure N" closes a group:
        it and every caption-less image before it -> figure N        ("caption")
     b) the same caption again right after              -> N, flagged ("duplicate_caption",
        candidates [N, N+1]; the nearby text decides)
     c) a group closed by "Fig. N" when the last caption was "Fig. N-2" or lower:
        the waiting images may belong to the missing figure(s) -> nearby text
        decides between the candidates                                ("caption_gap")
     d) images left at the end with no caption -> last N + 1, kept only if the text
        mentions that figure                                       ("inferred_after_last")
   Short captions ("A", "free GEM") are kept as `panel_hint`.

2. CONTEXT FOR THE LLM (priority order, cut at --max-context characters)
     caption of the figure
     paragraphs that mention "Fig. N" (Fig. 11A, Figs. 5 and 6, Figure 3E, Figs. 2-4)
     paragraphs that contain a code label of the legend ("G2", "group 3")
     3 paragraphs above + 3 below every image of the figure
     study-design paragraphs (randomly divided, mg/kg, every 3 days, laser ...)

3. REGEX PRE-PASS on every label: code-like? control word? dose, route,
   co-treatment (laser/NIR, magnet, MSC, ultrasound, X-ray, clodronate...),
   "(-)NIR" / "w/o laser". If the labels are already plain names, there is one
   control and nothing to parse, the LLM is skipped (unless --always-llm).

4. ONE LLM CALL PER FIGURE NUMBER (labels of all its images together),
   JSON answer, then VALIDATION: every label present (else regex fallback),
   exactly one reference control (no co-treatment preferred), regex values fill
   what the LLM left empty, unique display names.

5. apply_legend_maps(): renames the series of image_results.json (reference control
   FIRST, so merge_sources.find_control picks it) and adds "_reference_control",
   "_legend" (dose / route / co-treatment per series) and "_figure_number"; merge_sources
   ignores keys that are not lists, so the renamed file can be used as --images directly.

Usage
-----
    python legend_mapper.py --blocks blocks/<paper>_content.json \
        --images image_results.json --paper-id <paper> --llm openai --model gpt-5.2 \
        -o legend_maps/<paper>.json --renamed-images image_results_renamed.json
    --blocks may also be a folder of *_content.json (all papers, paper id from the name).
    --llm none  -> regex only (no API calls), good to check the grouping/context.
    --dump-prompts DIR writes every prompt, to read what the LLM saw.
"""

from __future__ import annotations

import argparse
import importlib
import json
import re
import unicodedata
from collections import OrderedDict, defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

# CONFIG

WINDOW = 3                      # paragraphs above and below each image
MAX_CONTEXT_CHARS = 7000        # total text sent to the LLM (caption always kept)
MAX_DESIGN_PARAGRAPHS = 2
MAX_FIG_NUMBER = 40             # "Fig. 3 and 120 mice" -> 120 is not a figure

CAPTION_RX = re.compile(r"^\s*(?:fig(?:ure)?)\s*\.?\s*(\d{1,2})(?![\d])\s*[.:|]?", re.I)
MENTION_RX = re.compile(
    r"\bfig(?:ure)?s?\.?\s*((?:(?!S\d)\d{1,2}[A-Za-z]{0,2}\d?(?:\s*(?:,|and|&|or|–|-|to)\s*)?)+)", re.I)
RANGE_RX = re.compile(r"(\d{1,2})\s*(?:–|-|to)\s*(\d{1,2})")

CONTROL_RX = re.compile(r"\b(pbs|control|saline|vehicle|sham|untreated|nacl|mock|untreated|UT)\b", re.I)
CODE_LABEL_RX = re.compile(r"^\(?\s*(?:g(?:roup)?\s*[-_.]?\s*)?(\d{1,2}|[ivx]{1,5})\s*\)?\.?$", re.I)
LETTER_LABEL_RX = re.compile(r"^\(?[a-h]\)?$", re.I)

DOSE_RX = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(mg\s*/\s*kg|mg\s*kg\s*[-−⁻]\s*1|mg·kg[-−⁻]1|[µμu]g\s*/\s*kg|nmol\s*/\s*kg|"
    r"[µμu]mol\s*/\s*kg|mg\s*/\s*m2|mg\s*/\s*m²|mg|[µμu]g|Gy|W\s*/\s*cm2|W\s*/\s*cm²)(?![A-Za-z])", re.I)

ROUTES = OrderedDict([
    ("intravenous", r"\bi\.v\.?(?=$|[\s,;)+_])|(?<=[_\s(])IV\b|intraven\w*|tail[\s-]vein"),
    ("intratumoral", r"\bi\.t\.?(?=$|[\s,;)+_])|(?<=[_\s(])IT\b|intratum\w*"),
    ("intraperitoneal", r"\bi\.p\.?(?=$|[\s,;)+_])|(?<=[_\s(])IP\b|intraperit\w*"),
    ("subcutaneous", r"\bs\.c\.?(?=$|[\s,;)+_])|(?<=[_\s(])SC\b|subcut\w*"),
    ("oral", r"\bp\.o\.?(?=$|[\s,;)+_])|\boral\b|gavage"),
    ("intranasal", r"intranasal|\bi\.n\.(?=$|[\s,;)+_])"),
])
ROUTE_RX = [(name, re.compile(rx, re.I)) for name, rx in ROUTES.items()]

# co-treatment: (canonical name, regex). The token must follow "+", "plus", "with",
# "_" or "&" ("LNP + MSC", "LNP_MSC") except laser words, which count anywhere.
CO_TREATMENTS = OrderedDict([
    ("laser", r"laser|NIR\b|irradiat\w*|\bPTT\b|\bPDT\b|\d{3}\s*nm"),
    ("magnetic field", r"magnet\w*|\bAMF\b|\bMF\b"),
    ("ultrasound", r"ultrasound|\bUS\b|sonicat\w*"),
    ("radiotherapy", r"x[-\s]?ray|\bRT\b|radiotherap\w*|radiation|\d+\s*Gy"),
    ("MSC", r"(?<![A-Za-z0-9])MSCs?(?![A-Za-z0-9])|mesenchymal"),
    ("clodronate liposomes", r"clodronate|lipoclodronate"),
])
# drug + drug ("aPD-L1 + RSL3 NPs") is NOT a co-treatment: it stays in sample_code.
ALWAYS_CO = {"laser"}
JOIN = r"(?:\+|\bplus\b|\bwith\b|_|&)\s*"
CO_RX = {n: re.compile(rx, re.I) for n, rx in CO_TREATMENTS.items()}
CO_JOINED_RX = {n: re.compile(JOIN + r"(?:" + rx + r")", re.I) for n, rx in CO_TREATMENTS.items()}
CO_PREFIX_RX = {n: re.compile(r"^\s*(?:" + rx + r")\s*(?:\+|_|&)", re.I) for n, rx in CO_TREATMENTS.items()}
NEGATION_RX = re.compile(
    r"\(\s*[-−]\s*\)\s*(?:NIR|laser|L)\b|\bw/?o\s+(?:laser|NIR|irradiation)|without\s+(?:laser|NIR|irradiation)"
    r"|\bno\s+(?:laser|NIR)|[-−]\s*(?:laser|NIR)\s*$|\(\s*[-−]\s*(?:laser|NIR|L)\s*\)", re.I)
POS_MARK_RX = re.compile(r"\(\s*\+\s*\)\s*(?=NIR|laser|L\b)|\(\s*\+\s*(?=NIR|laser|L\b)", re.I)

DESIGN_RX = re.compile(
    r"randomly\s+(?:divided|assigned|grouped|allocated)|groups?\s*\(n\s*=|\bn\s*=\s*\d+\s*(?:per|/|each)"
    r"|mg\s*/\s*kg|mg\s*kg|every\s+(?:\d+|two|three|other)\s+days?|once\s+(?:daily|a\s+week)|\bq\dd\b"
    r"|intraven|i\.v\.|tail\s+vein|intratum|i\.t\.|laser|irradiat|magnet|tumou?r\s+volume", re.I)

BOILERPLATE_RX = re.compile(
    r"this work was (?:financially )?supported|grant no|funding|acknowledg|supplementary (?:data|material|"
    r"information) (?:associated|related|for this|can be found)|online version|conflicts? of interest|"
    r"competing interest|all rights reserved|©|data availability|author contributions|creative commons", re.I)

FIGURE_TYPES = {"figure", "picture", "image"}
TEXT_TYPES = {"paragraph", "text", "list_item", "caption"}


# SMALL HELPERS

def _clean(s: Any) -> str:
    if s is None:
        return ""
    t = unicodedata.normalize("NFKC", str(s)).replace("−", "-").replace("–", "–")
    return re.sub(r"\s+", " ", t).strip()


def caption_number(caption: str) -> Optional[int]:
    m = CAPTION_RX.match(_clean(caption))
    return int(m.group(1)) if m else None


def mentioned_figures(text: str) -> List[int]:
    """'Fig. 11A3, A4' -> [11]; 'Figs. 5 and 6' -> [5, 6]; 'Figs. 2–4' -> [2, 3, 4];
    'Fig. S3' -> []."""
    out: List[int] = []
    for m in MENTION_RX.finditer(_clean(text)):
        chunk = m.group(1)
        for a, b in RANGE_RX.findall(chunk):
            a, b = int(a), int(b)
            if a < b <= a + 10:
                out.extend(range(a, b + 1))
        out.extend(int(n) for n in re.findall(r"(?<![A-Za-z\d])\d{1,2}(?!\d)", chunk))
    seen, res = set(), []
    for n in out:
        if 0 < n <= MAX_FIG_NUMBER and n not in seen:
            seen.add(n)
            res.append(n)
    return res


def is_code_label(label: str) -> bool:
    return bool(CODE_LABEL_RX.match(_clean(label)))


def norm_key(s: Any) -> str:
    t = unicodedata.normalize("NFKC", str(s or "")).lower().replace("μ", "µ")
    return re.sub(r"[^a-z0-9µ@+]", "", t)


def _import_any(*names):
    for name in names:
        for mod in (name, f"xlmexlab.{name}"):
            try:
                return importlib.import_module(mod)
            except ImportError:
                continue
    return None



# 1. BLOCKS -> figures (image -> figure number) + paragraphs


def load_blocks(path_or_data) -> List[dict]:
    data = path_or_data
    if isinstance(path_or_data, (str, Path)):
        data = json.loads(Path(path_or_data).read_text(encoding="utf-8"))
    return list(data.get("blocks", data if isinstance(data, list) else []))


def paragraphs_of(blocks: List[dict]) -> List[dict]:
    """[{pid, block, page, text}] in reading order (pid = 1, 2, ...)."""
    out = []
    for i, b in enumerate(blocks):
        if str(b.get("type", "")).lower() in TEXT_TYPES:
            text = _clean(b.get("content") or b.get("text"))
            if len(text) >= 20 and not BOILERPLATE_RX.search(text):   # drop "CrossMark", funding, ...
                out.append({"pid": len(out) + 1, "block": i, "page": b.get("page"), "text": text})
    return out


def _window_mentions(fig_n: int, img_block: int, paras: List[dict], window: int = WINDOW) -> int:
    near = _window(img_block, paras, window)
    return sum(1 for p in near if fig_n in mentioned_figures(p["text"]))


def _window(img_block: int, paras: List[dict], window: int = WINDOW) -> List[dict]:
    before = [p for p in paras if p["block"] < img_block][-window:]
    after = [p for p in paras if p["block"] > img_block][:window]
    return before + after


def _segments(pending) -> List[List[int]]:
    """Split waiting images into runs: a new run starts on a new page or when the
    panel letter goes back ('F' then 'A'). Returns lists of positions in `pending`."""
    segs: List[List[int]] = []
    prev_page, prev_letter = None, None
    for pos, (_, b) in enumerate(pending):
        cap = _clean(b.get("caption"))
        letter = cap.upper() if re.fullmatch(r"[A-Ha-h]", cap) else None
        new = (not segs or b.get("page") != prev_page
               or (letter is not None and prev_letter is not None and letter < prev_letter))
        if new:
            segs.append([])
        segs[-1].append(pos)
        prev_page = b.get("page")
        prev_letter = letter if letter is not None else prev_letter
        if new and letter is None:
            prev_letter = None
    return segs


def assign_gap(pending, cands, paras, first_mention) -> List[int]:
    """Images waiting between 'Fig. a' and 'Fig. b' (b > a+1) -> one of a+1..b each.
    1. split them into runs (page change / panel letters restart)
    2. as many runs as candidates -> run 1 = a+1, run 2 = a+2, ... (figures are in order)
    3. otherwise dynamic programming over runs, figure numbers never go down;
       score = 2 x 'Fig. c' mentions in the 3+3 nearby paragraphs
             + 1 if c is the figure mentioned most recently before the run
             + 1 for every new figure number used (figures rarely have no image)."""
    segs = _segments(pending)
    k = len(cands)
    if len(segs) == k:
        out = [None] * len(pending)
        for seg, c in zip(segs, cands):
            for pos in seg:
                out[pos] = c
        return out
    def seg_score(seg, c):
        sc = 0
        for pos in seg:
            i = pending[pos][0]
            sc += 2 * _window_mentions(c, i, paras)
        i0 = pending[seg[0]][0]
        before = [x for x in cands if first_mention.get(x, 10**9) < i0]
        if before and max(before, key=lambda x: first_mention[x]) == c:
            sc += 1
        return sc
    m = len(segs)
    score = [[seg_score(seg, c) for c in cands] for seg in segs]
    best = [[float("-inf")] * k for _ in range(m)]
    back = [[0] * k for _ in range(m)]
    for j in range(k):
        best[0][j] = score[0][j] + j * 1e-6
    for t in range(1, m):
        for j in range(k):
            def val(q):
                return best[t - 1][q] + (1 if j > q else 0)
            q = max(range(j + 1), key=lambda q: (val(q), q))
            best[t][j] = val(q) + score[t][j] + j * 1e-6
            back[t][j] = q
    j = max(range(k), key=lambda q: (best[m - 1][q], q))
    path = [j]
    for t in range(m - 1, 0, -1):
        j = back[t][j]
        path.append(j)
    path.reverse()
    out = [None] * len(pending)
    for seg, j in zip(segs, path):
        for pos in seg:
            out[pos] = cands[j]
    return out


def group_figures(blocks: List[dict], paras: Optional[List[dict]] = None) -> Dict[str, dict]:
    """image file name -> {figure_number, how, candidates, caption, panel_hint, block, page}."""
    paras = paras if paras is not None else paragraphs_of(blocks)
    all_mentions = set()
    for p in paras:
        all_mentions.update(mentioned_figures(p["text"]))

    first_mention: Dict[int, int] = {}
    for p in paras:
        for n in mentioned_figures(p["text"]):
            first_mention.setdefault(n, p["block"])
    images = [(i, b) for i, b in enumerate(blocks)
              if str(b.get("type", "")).lower() in FIGURE_TYPES]
    result: Dict[str, dict] = {}
    pending: List[Tuple[int, dict]] = []
    last_n: Optional[int] = None
    last_caption = None
    captions: Dict[int, str] = {}

    def name_of(b):
        return Path(b.get("filepath") or f"Figure_{b.get('number')}.png").name

    def record(i, b, n, how, cands=None):
        cap = _clean(b.get("caption"))
        result[name_of(b)] = {
            "figure_number": n, "how": how, "candidates": cands or ([n] if n else []),
            "caption": None, "panel_hint": cap if cap and caption_number(cap) is None else None,
            "block": i, "page": b.get("page"), "number": b.get("number")}

    def pick(cands, imgs):
        """candidate with most 'Fig. N' mentions near these images; ties -> last."""
        scores = {c: sum(_window_mentions(c, i, paras) for i, _ in imgs) for c in cands}
        best = max(scores.values()) if scores else 0
        if best == 0:
            return cands[-1], scores
        return max((c for c in cands if scores[c] == best), key=lambda c: c), scores

    for i, b in images:
        cap = _clean(b.get("caption"))
        n = caption_number(cap)
        if n is None:
            pending.append((i, b))
            continue
        if last_n is not None and n == last_n and cap == last_caption and not pending:
            cands = [n, n + 1]
            chosen, _ = pick(cands, [(i, b)])
            record(i, b, chosen, "duplicate_caption", cands)
            continue
        captions.setdefault(n, cap)
        if pending and last_n is not None and n > last_n + 1:
            cands = list(range(last_n + 1, n + 1))
            for (pi, pb), chosen in zip(pending, assign_gap(pending, cands, paras, first_mention)):
                record(pi, pb, chosen, "caption_gap", cands)
        else:
            for pi, pb in pending:
                record(pi, pb, n, "caption")
        record(i, b, n, "caption")
        pending, last_n, last_caption = [], n, cap

    if pending:                                       # caption lost at the end
        guess = (last_n or 0) + 1
        ok = guess in all_mentions
        for pi, pb in pending:
            record(pi, pb, guess if ok else None,
                   "inferred_after_last" if ok else "unknown", [guess])

    for info in result.values():
        n = info["figure_number"]
        info["caption"] = captions.get(n) if n else None
    return result


# ===========================================================================
# 2. CONTEXT
# ===========================================================================

def build_context(fig_n: Optional[int], image_blocks: List[int], labels: List[str],
                  paras: List[dict], caption: Optional[str],
                  max_chars: int = MAX_CONTEXT_CHARS) -> Tuple[str, List[dict]]:
    """Returns (text for the prompt, [{pid, page, why}] used)."""
    picked: "OrderedDict[int, str]" = OrderedDict()
    by_pid = {p["pid"]: p for p in paras}

    def add(ps, why):
        for p in ps:
            picked.setdefault(p["pid"], why)

    if fig_n:
        add([p for p in paras if fig_n in mentioned_figures(p["text"])], f"mentions Fig. {fig_n}")
    code_labels = [l for l in labels if is_code_label(l) and not re.fullmatch(r"[ivx]+|\d", l.strip(), re.I)]
    for l in code_labels:                                 # "G2", "group 3" (not bare 1 / I)
        rx = re.compile(rf"(?<![\w-]){re.escape(l.strip())}(?![\w-])", re.I)
        add([p for p in paras if rx.search(p["text"])], f"contains label {l}")
    for blk in image_blocks:
        add(_window(blk, paras), "near the image")
    design = sorted((p for p in paras if p["pid"] not in picked),
                    key=lambda p: -len(DESIGN_RX.findall(p["text"])))
    add([p for p in design[:MAX_DESIGN_PARAGRAPHS] if len(DESIGN_RX.findall(p["text"])) >= 3],
        "study design keywords")

    parts = []
    if caption:
        parts.append(f"CAPTION OF FIG. {fig_n}:\n{caption}")
    used, total = [], sum(len(x) for x in parts)
    order = {"mentions": 0, "contains": 1, "near": 2, "study": 3}
    for pid, why in sorted(picked.items(), key=lambda kv: (order[kv[1].split()[0]], kv[0])):
        p = by_pid[pid]
        chunk = f"[P{pid}, page {p['page']}, {why}] {p['text']}"
        if total + len(chunk) > max_chars:
            continue
        used.append({"pid": pid, "page": p["page"], "why": why})
        total += len(chunk)
    used.sort(key=lambda u: u["pid"])                      # reading order in the prompt
    for u in used:
        p = by_pid[u["pid"]]
        parts.append(f"[P{u['pid']}, page {p['page']}, {u['why']}] {p['text']}")
    return "\n\n".join(parts), used


# ===========================================================================
# 3. REGEX PRE-PASS ON ONE LABEL
# ===========================================================================

def parse_label(label: str) -> dict:
    raw = _clean(label)
    out = {"label": label, "code_like": is_code_label(raw) or bool(LETTER_LABEL_RX.match(raw)),
           "sample_code": None, "is_control": False, "doses": [], "route": None,
           "co_treatment": [], "without": [], "notes": []}
    if out["code_like"]:
        return out
    rest = raw
    if NEGATION_RX.search(rest):
        out["without"].append("laser")
        rest = NEGATION_RX.sub(" ", rest)
    rest = POS_MARK_RX.sub("+ ", rest)
    for name in CO_TREATMENTS:
        joined = CO_JOINED_RX[name].search(rest)
        prefix = CO_PREFIX_RX[name].search(rest)
        anywhere = CO_RX[name].search(rest) if name in ALWAYS_CO else None
        hit = joined or prefix or anywhere
        if not hit:
            continue
        # a laser word that is the whole name ("Laser only") is a treatment, not a sample
        out["co_treatment"].append(name)
        rest = (CO_JOINED_RX[name] if joined else CO_PREFIX_RX[name] if prefix else CO_RX[name]).sub(" ", rest)
    for m in DOSE_RX.finditer(rest):
        unit = re.sub(r"\s+", "", m.group(2)).replace("μ", "µ").replace("u", "µ", 1) \
            if m.group(2).lower().startswith("u") else re.sub(r"\s+", "", m.group(2))
        out["doses"].append({"molecule": None, "value": float(m.group(1).replace(",", ".")), "unit": unit})
    rest = DOSE_RX.sub(" ", rest)
    for name, rx in ROUTE_RX:
        if rx.search(rest):
            out["route"] = name
            rest = rx.sub(" ", rest)
            break
    rest = re.sub(r"\b(?:only|alone)\b", " ", rest, flags=re.I)
    rest = re.sub(r"[\s_+&,;/]+$|^[\s_+&,;/]+", "", re.sub(r"\(\s*\)", " ", rest))
    rest = re.sub(r"\s+", " ", re.sub(r"\s*[_+&]\s*$", "", rest)).strip(" -_+,;")
    out["sample_code"] = rest or None
    out["is_control"] = bool(CONTROL_RX.search(raw)) and not out["code_like"]
    if not rest and out["co_treatment"]:
        out["notes"].append("label is only a co-treatment (e.g. 'Laser only')")
    return out


TUMOUR_AXIS_RX = re.compile(r"tumou?r|volume|growth|survival|burden|inhibition", re.I)


def is_tumour_figure(y_axes: Iterable[Optional[str]]) -> bool:
    return any(TUMOUR_AXIS_RX.search(a or "") and not re.search(r"%\s*ID|ID\s*/\s*g", a or "", re.I)
               for a in y_axes)


def needs_llm(parsed: List[dict], tumour: bool = True) -> Tuple[bool, List[str]]:
    """Call the LLM when the labels are codes, carry dose/route/co-treatment, or the
    figure is a tumour-efficacy figure (per-group dose, schedule and the right control
    matter there). Plain labels of other figures (biodistribution...) are kept as they are."""
    why = []
    if any(p["code_like"] for p in parsed):
        why.append("code-like labels (G1 / I / 1 ...)")
    if any(p["doses"] or p["route"] or p["co_treatment"] or p["without"] for p in parsed):
        why.append("labels carry dose / route / co-treatment")
    if tumour:
        why.append("tumour figure (per-group dose / schedule / control)")
        n_ctrl = sum(1 for p in parsed if p["is_control"])
        if n_ctrl != 1:
            why.append(f"{n_ctrl} control-like labels")
    return bool(why), why


# ===========================================================================
# 4. LLM PROMPT + PARSING + VALIDATION
# ===========================================================================

PROMPT_TEMPLATE = """You read the legend of a figure from a nanoparticle (liposome / LNP) cancer paper.
The figure was digitised; its series / bar labels are listed below EXACTLY as they appear in the legend.
Using ONLY the caption and text given, say what every label is.

FIGURE: Fig. {fig_n}{fig_note}
Y-AXIS of the image(s): {y_axes}
LEGEND LABELS: {labels}

TEXT FROM THE PAPER:
{context}

Answer with ONE JSON object and nothing else:
{{
  "figure_number": {fig_json},
  "series": {{
    "<label exactly as given>": {{
      "sample_code": "formulation / group name as the paper writes it, WITHOUT dose, route or co-treatment (e.g. 'Combo NCs', 'PD-1@RSL3 NPs', 'PBS'); null if the text does not say",
      "is_control": true/false,            // untreated / PBS / saline / vehicle / sham, OR a group the text calls a control (e.g. 'nanoparticle without laser')
      "is_reference_control": true/false,  // the ONE group treated effects are compared to: untreated/PBS/saline/vehicle without any co-treatment
      "doses": [{{"molecule": "drug or material", "value": number, "unit": "mg/kg"}}],   // per-injection dose of THIS group; [] if not given
      "schedule": "e.g. 'every 3 days, 5 injections'" or null,
      "route": "intravenous | intratumoral | intraperitoneal | subcutaneous | oral | other text" or null,
      "co_treatment": ["laser", "magnetic field", "ultrasound", "radiotherapy", "MSC", "clodronate liposomes", ...],  // physical/biological treatment added to the formulation; [] if none; a group marked '(-)NIR' / 'without laser' has NO laser
      "co_treatment_details": "e.g. '808 nm, 2 W/cm2, 2 min, 8 h post-injection'" or null,
      "evidence": "the few words of the text that support this (max 25 words)",
      "confidence": "high" | "medium" | "low"
    }}
  }},
  "notes": "anything ambiguous, or null"
}}
Rules: use every label once, spelled exactly as given; never invent doses or names (use null / []);
a drug combination inside the formulation (e.g. 'aPD-L1 + RSL3 NPs') is part of sample_code, not a co_treatment;
exactly one label should have is_reference_control = true if any control exists.
"""


def build_prompt(fig_n, labels, context, y_axes, fig_note="") -> str:
    return PROMPT_TEMPLATE.format(
        fig_n=fig_n if fig_n else "unknown", fig_note=fig_note,
        y_axes="; ".join(sorted({a for a in y_axes if a})) or "unknown",
        labels=json.dumps(labels, ensure_ascii=False), context=context or "(no text found)",
        fig_json=fig_n if fig_n else "null")


def parse_llm_json(text: str) -> Optional[dict]:
    if not text:
        return None
    t = re.sub(r"^```(?:json)?|```$", "", text.strip(), flags=re.M).strip()
    t = re.sub(r"//[^\n\"]*$", "", t, flags=re.M)               # stray // comments
    start = t.find("{")
    if start < 0:
        return None
    depth = 0
    for i in range(start, len(t)):
        if t[i] == "{":
            depth += 1
        elif t[i] == "}":
            depth -= 1
            if depth == 0:
                chunk = re.sub(r",\s*([}\]])", r"\1", t[start:i + 1])   # trailing commas
                try:
                    return json.loads(chunk)
                except json.JSONDecodeError:
                    return None
    return None


def _match_label(llm_series: dict, label: str) -> Optional[dict]:
    if label in llm_series:
        return llm_series[label]
    k = norm_key(label)
    for key, v in llm_series.items():
        if norm_key(key) == k:
            return v
    return None


def _as_bool(v) -> bool:
    if isinstance(v, str):
        return v.strip().lower() in ("true", "yes", "1")
    return bool(v)


def _doses(v) -> List[dict]:
    out = []
    for d in v or []:
        if not isinstance(d, dict):
            continue
        val = d.get("value")
        try:
            val = float(str(val).replace(",", ".")) if val not in (None, "") else None
        except ValueError:
            val = None
        out.append({"molecule": d.get("molecule"), "value": val, "unit": d.get("unit")})
    return [d for d in out if d["value"] is not None or d["molecule"]]


def finalize(labels: List[str], parsed: Dict[str, dict], llm: Optional[dict],
             need_control: bool = True) -> Tuple[Dict[str, dict], Optional[str], List[str]]:
    """Merge LLM + regex, pick the reference control, make unique display names.
    Returns (legend_map, reference_control_label, warnings)."""
    warns: List[str] = []
    series_llm = (llm or {}).get("series") or {}
    legend: Dict[str, dict] = {}
    for label in labels:
        rx = parsed[label]
        got = _match_label(series_llm, label) if series_llm else None
        if llm is not None and got is None:
            warns.append(f"LLM did not return label '{label}' -> regex only")
        got = got or {}
        e = {
            "label": label,
            "sample_code": got.get("sample_code") or rx["sample_code"],
            "is_control": _as_bool(got["is_control"]) if "is_control" in got else rx["is_control"],
            "is_reference_control": _as_bool(got.get("is_reference_control", False)),
            "doses": _doses(got.get("doses")) or rx["doses"],
            "schedule": got.get("schedule"),
            "route": got.get("route") or rx["route"],
            "co_treatment": [c for c in (got.get("co_treatment") or []) if c] or list(rx["co_treatment"]),
            "co_treatment_details": got.get("co_treatment_details"),
            "evidence": got.get("evidence"),
            "confidence": got.get("confidence") or ("regex" if not rx["code_like"] else "none"),
            "source": "llm" if got else "regex",
        }
        if "laser" in rx["without"] and "laser" in [c.lower() for c in e["co_treatment"]]:
            e["co_treatment"] = [c for c in e["co_treatment"] if c.lower() != "laser"]
            warns.append(f"'{label}': legend says without laser -> laser removed")
        if rx["code_like"] and not got.get("sample_code"):
            warns.append(f"'{label}': code label not resolved (no sample_code)")
        legend[label] = e

    # ---- one reference control ------------------------------------------
    refs = [l for l, e in legend.items() if e["is_reference_control"]]
    if len(refs) != 1:
        pool = refs or [l for l, e in legend.items() if e["is_control"]]
        if not pool:
            pool = [l for l, e in legend.items() if CONTROL_RX.search(e["sample_code"] or "")]
        pool.sort(key=lambda l: (bool(legend[l]["co_treatment"]), bool(legend[l]["doses"]),
                                 not CONTROL_RX.search(legend[l]["sample_code"] or l)))
        if len(refs) > 1:
            warns.append(f"{len(refs)} reference controls {refs} -> kept '{pool[0]}'")
        elif not refs and pool and llm is not None:
            warns.append(f"LLM gave no reference control -> chose '{pool[0]}'")
        for l in legend:
            legend[l]["is_reference_control"] = bool(pool) and l == pool[0]
    ref = next((l for l, e in legend.items() if e["is_reference_control"]), None)
    if ref:
        legend[ref]["is_control"] = True
    elif need_control:
        warns.append("no control series in this figure")

    # ---- unique display names (series keys after renaming) ----------------
    base = {l: (e["sample_code"] or l) for l, e in legend.items()}
    counts = defaultdict(int)
    for v in base.values():
        counts[norm_key(v)] += 1
    names = {}
    for l, e in legend.items():
        name = base[l]
        if counts[norm_key(name)] > 1 and e["co_treatment"]:
            name = f"{name} + {' + '.join(e['co_treatment'])}"
        names[l] = name
    counts = defaultdict(int)
    for v in names.values():
        counts[norm_key(v)] += 1
    for l in legend:
        if counts[norm_key(names[l])] > 1:
            names[l] = f"{names[l]} [{l}]"
        legend[l]["display_name"] = names[l]
    return legend, ref, warns


# ===========================================================================
# 5. PAPER LEVEL
# ===========================================================================

ORGAN_LABEL_RX = re.compile(r"^(?:heart|liver|spleen|lungs?|kidneys?|tumou?rs?|brain|blood|plasma|muscle|"
                            r"intestines?|stomach|bone|skin|pancreas|lymph\s*nodes?|[HKST]|Li|Lu)$", re.I)


def labels_of_figure(inner: dict) -> Tuple[List[str], bool]:
    """Which names in the image are the GROUPS (legend labels)?
    line charts / one bar per series         -> series names
    bar charts, x labels = organs            -> series names (biodistribution)
    bar charts, several bars per series      -> x labels  (series = measure / time point)"""
    series = {k: v for k, v in inner.items() if not k.startswith("_") and k not in ("x_axis", "y_axis")
              and isinstance(v, list)}
    xs = [p[0] for pts in series.values() for p in pts if isinstance(p, (list, tuple)) and len(p) >= 2]
    categorical = bool(xs) and all(isinstance(x, str) and not re.fullmatch(r"\s*-?\d+(?:[.,]\d+)?\s*", x)
                                   for x in xs)
    # "1", "2" as x labels of a bar chart are categories too when the axis is not time-like
    if not categorical and xs and all(isinstance(x, str) for x in xs):
        categorical = True
    if not categorical:
        return list(series), False
    xlabels = []
    for x in xs:
        if x not in xlabels:
            xlabels.append(x)
    organ_x = sum(1 for x in xlabels if ORGAN_LABEL_RX.match(x.strip())) > len(xlabels) / 2
    one_bar = all(len(v) == 1 for v in series.values())
    if organ_x or one_bar:
        return list(series), True
    return xlabels, True


def paper_of_image(name: str) -> Optional[str]:
    m = re.match(r"^(?P<paper>.+?)_(?:Figure|Fig|Table|Scheme)_?\d+$", Path(name).stem, re.I)
    return m.group("paper") if m else None


def map_paper(blocks, images_raw: dict, llm=None, paper_id: Optional[str] = None,
              always_llm: bool = False, max_context: int = MAX_CONTEXT_CHARS,
              dump_prompts: Optional[Path] = None) -> dict:
    """Returns {"paper", "figures": {N: {...}}, "images": {file: {...}}}."""
    blocks = load_blocks(blocks)
    paras = paragraphs_of(blocks)
    groups = group_figures(blocks, paras)

    imgs = {k: v for k, v in (images_raw or {}).items()
            if paper_id is None or paper_of_image(k) == paper_id}
    by_fig: Dict[Any, List[str]] = defaultdict(list)
    image_info: Dict[str, dict] = {}
    for file, outer in imgs.items():
        inner = outer.get(file, outer) if isinstance(outer, dict) else {}
        labels, categorical = labels_of_figure(inner)
        g = groups.get(Path(file).name) or {"figure_number": None, "how": "image not in blocks",
                                            "candidates": [], "caption": None, "panel_hint": None,
                                            "block": None, "page": None}
        image_info[file] = {"labels": labels, "categorical": categorical, "y_axis": inner.get("y_axis"),
                            **{k: g.get(k) for k in ("figure_number", "how", "candidates", "panel_hint",
                                                     "block", "page")}}
        if labels:
            by_fig[g["figure_number"] if g["figure_number"] else f"unknown:{file}"].append(file)

    figures = {}
    for fig_key, files in by_fig.items():
        fig_n = fig_key if isinstance(fig_key, int) else None
        labels: List[str] = []
        for f in files:
            for l in image_info[f]["labels"]:
                if l not in labels:
                    labels.append(l)
        parsed = {l: parse_label(l) for l in labels}
        tumour = is_tumour_figure(image_info[f]["y_axis"] for f in files)
        need, why = needs_llm(list(parsed.values()), tumour)
        caption = next((g["caption"] for g in groups.values() if g["figure_number"] == fig_n and g["caption"]), None)
        fig_blocks = sorted({g["block"] for g in groups.values() if fig_n and g["figure_number"] == fig_n}
                            | {image_info[f]["block"] for f in files if image_info[f]["block"] is not None})
        how = sorted({image_info[f]["how"] for f in files})
        note = "" if how == ["caption"] else f" (figure number {', '.join(how)}; caption may be missing)"
        context, used = build_context(fig_n, fig_blocks, labels, paras, caption, max_context)
        hints = [image_info[f]["panel_hint"] for f in files if image_info[f]["panel_hint"]]
        if hints:
            context = f"PANEL LABELS ON THE IMAGES: {', '.join(hints)}\n\n" + context

        llm_json, raw, warns = None, None, []
        call = llm is not None and (need or always_llm)
        prompt = build_prompt(fig_n, labels, context, [image_info[f]["y_axis"] for f in files], note)
        if dump_prompts and (need or always_llm):          # also with --llm none: read before paying
            dump_prompts.mkdir(parents=True, exist_ok=True)
            (dump_prompts / f"{paper_id or 'paper'}_fig{fig_n or 'unknown'}.txt").write_text(prompt, encoding="utf-8")
        if call:
            try:
                raw = llm.run_single_prompt(prompt)
                llm_json = parse_llm_json(raw)
                if llm_json is None:
                    warns.append("LLM answer is not valid JSON -> regex only")
            except Exception as e:                          # keep going with regex
                warns.append(f"LLM error {type(e).__name__}: {e} -> regex only")
        elif need:
            warns.append("LLM needed (" + "; ".join(why) + ") but --llm none -> regex only")

        legend, ref, w2 = finalize(labels, parsed, llm_json, need_control=tumour)
        warns += w2
        figures[str(fig_key)] = {
            "figure_number": fig_n, "images": files, "figure_number_how": how,
            "caption": caption, "labels": labels, "llm_needed": need, "llm_needed_why": why,
            "llm_called": call, "reference_control": legend[ref]["display_name"] if ref else None,
            "reference_control_label": ref, "tumour_figure": tumour, "legend": legend, "warnings": warns,
            "context_used": used, "llm_notes": (llm_json or {}).get("notes"),
            "llm_raw": raw if (call and llm_json is None) else None,
        }
    return {"paper": paper_id, "figures": figures, "images": image_info,
            "figure_groups": groups}


# ===========================================================================
# 6. APPLY TO image_results.json
# ===========================================================================

def apply_legend_maps(images_raw: dict, paper_maps: Iterable[dict]) -> dict:
    """New image JSON: series (and categorical x labels) renamed to display names,
    plus "_reference_control", "_legend" {display_name: legend entry}, "_figure_number"."""
    file_to_fig = {}
    for pm in paper_maps:
        for fig in pm["figures"].values():
            for f in fig["images"]:
                file_to_fig[f] = fig
    out = {}
    for file, outer in images_raw.items():
        inner = outer.get(file, outer) if isinstance(outer, dict) else outer
        fig = file_to_fig.get(file)
        if not fig or not isinstance(inner, dict):
            out[file] = outer
            continue
        ren = {l: e["display_name"] for l, e in fig["legend"].items()}
        ref = fig["reference_control"]
        new = {}
        items = [(k, v) for k, v in inner.items()]
        # reference control FIRST: merge_sources / calculate_tumour_reduction.find_control
        # take the first control-looking series, so 'PBS' wins over 'PBS + laser'
        items.sort(key=lambda kv: 0 if ren.get(kv[0], kv[0]) == ref else 1)
        for k, v in items:
            if k in ("x_axis", "y_axis") or not isinstance(v, list):
                new[k] = v
                continue
            pts = [[ren.get(p[0], p[0]) if isinstance(p[0], str) else p[0], *p[1:]]
                   if isinstance(p, (list, tuple)) and p else p for p in v]
            pts.sort(key=lambda p: 0 if isinstance(p, list) and p and p[0] == ref else 1)  # bar x labels
            new[ren.get(k, k)] = pts
        new = {"x_axis": new.pop("x_axis", None), "y_axis": new.pop("y_axis", None), **new}
        if ref and not re.search(r"\b(pbs|control|saline|vehicle|sham|untreated|nacl)\b", ref, re.I):
            new["_warning"] = (f"reference control '{ref}' has no control word: merge_sources.find_control "
                               f"will not see it (set CONTROL_OVERRIDE or use _reference_control)")
        new["_figure_number"] = fig["figure_number"]
        new["_reference_control"] = fig["reference_control"]
        new["_legend"] = {e["display_name"]: {k: e[k] for k in (
            "label", "sample_code", "is_control", "is_reference_control", "doses", "schedule",
            "route", "co_treatment", "co_treatment_details", "confidence", "source")}
            for e in fig["legend"].values()}
        out[file] = {file: new} if isinstance(outer, dict) and file in outer else new
    return out


# ===========================================================================
# CLI
# ===========================================================================

def make_llm(kind: str, model: Optional[str], params: Optional[str]):
    if kind == "none":
        return None
    mod = _import_any("llm")
    if mod is None:
        raise ImportError("llm.py (or xlmexlab.llm) not importable")
    if kind == "openai":
        llm = mod.OpenAILLM(model_name=model or "gpt-5.2")
    elif kind == "aiedu":
        llm = mod.AIeduLLM(model_name=model or "gpt_4o_aiedu")
    else:
        llm = mod.ModelLLM(model_name=model)
        if params:
            llm.load_model_parameters(params)
        llm.vllm_load_model()
        return llm
    if params:
        llm.load_model_parameters(params)
    return llm


def main():
    ap = argparse.ArgumentParser(description="Map figure legend labels to samples / controls / doses.")
    ap.add_argument("--blocks", required=True, help="<paper>_content.json or a folder of them")
    ap.add_argument("--images", required=True, help="image2datanano output (image_results.json)")
    ap.add_argument("--paper-id", help="single paper id (default: from the blocks file name)")
    ap.add_argument("--llm", choices=["openai", "aiedu", "vllm", "none"], default="none")
    ap.add_argument("--model")
    ap.add_argument("--model-params", help="json with generation parameters")
    ap.add_argument("--always-llm", action="store_true", help="call the LLM even for plain legends")
    ap.add_argument("--max-context", type=int, default=MAX_CONTEXT_CHARS)
    ap.add_argument("--dump-prompts", type=Path)
    ap.add_argument("-o", "--output", required=True, help="legend maps JSON (file, or folder for many papers)")
    ap.add_argument("--renamed-images", help="write image_results with renamed series here")
    args = ap.parse_args()

    images_raw = json.loads(Path(args.images).read_text(encoding="utf-8"))
    llm = make_llm(args.llm, args.model, args.model_params)
    bpath = Path(args.blocks)
    files = sorted(bpath.glob("*_content.json")) if bpath.is_dir() else [bpath]
    maps = []
    for f in files:
        pid = args.paper_id if (args.paper_id and not bpath.is_dir()) else f.name.replace("_content.json", "")
        pm = map_paper(f, images_raw, llm, pid, args.always_llm, args.max_context, args.dump_prompts)
        maps.append(pm)
        for key, fig in pm["figures"].items():
            print(f"[{pid}] Fig {key}: {len(fig['labels'])} labels, control={fig['reference_control']!r}, "
                  f"llm={'yes' if fig['llm_called'] else 'no'}, warnings={len(fig['warnings'])}")
    out = Path(args.output)
    if len(maps) > 1 or out.suffix != ".json":
        out.mkdir(parents=True, exist_ok=True)
        for pm in maps:
            (out / f"{pm['paper']}_legend.json").write_text(json.dumps(pm, indent=2, ensure_ascii=False), encoding="utf-8")
    else:
        out.write_text(json.dumps(maps[0], indent=2, ensure_ascii=False), encoding="utf-8")
    if args.renamed_images:
        Path(args.renamed_images).write_text(json.dumps(apply_legend_maps(images_raw, maps), indent=2,
                                                        ensure_ascii=False), encoding="utf-8")
    print(f"Saved {out}" + (f" and {args.renamed_images}" if args.renamed_images else ""))


if __name__ == "__main__":
    main()
