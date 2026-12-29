"""
si_sources.py
=============
SUPPLEMENTARY INFORMATION as a fourth source of the merge.

    priority:   paragraph > table > image  >  si_table > si_paragraph > si_image

The SI is treated as its OWN document of the same paper. Its pdf2data outputs are named
<paper>__si (see rename_si_outputs.py), so SI Figure 3 can never be confused with the
paper's Figure 3, nor Table S2 with Table 2.

Four rules, and the reasons for them
------------------------------------
1. SI NEVER OVERWRITES. It is filled last, through the ordinary fill_field, so a value
   only lands where the paper itself left a hole.
2. INSIDE the SI, TABLES COME BEFORE PARAGRAPHS (the opposite of the main paper). In the
   main text the prose is the authoritative statement; in the SI the prose is mostly
   method boilerplate, while the tables are the full per-formulation characterisation
   (exactly the per-sample PDI / zeta / EE the rows are missing).
3. ONLY KNOWN FORMULATIONS. A sample name from the SI that does not resolve to a
   formulation of the main paper is NOT added as a new formulation: it is parked in
   `unassigned` for review. A wrong row is worse than a missing value. Use
   --si-alias '{"L3": "LNP-3"}' to map the ones you recognise.
4. ONLY THE VALUE FIELDS. Nothing from the SI enters the paper-level fields
   (tumor_model, route, therapy...). Those are decided by how many PARAGRAPHS mention
   each value, and the SI's method boilerplate would flip them.

Agreement check (free quality metric)
-------------------------------------
When the SI also has a value for a cell the paper already filled, the SI value is not
used, but the two are compared: a disagreement beyond SI_CONFLICT_RTOL puts an
`si_conflict: ...` flag on the paper's value and a row in the report. The overlap tells
you how often the main-text extraction is right, without hand labelling.

Used by merge_sources.merge_paper(si=...) and merge_folder.py (which finds the
<paper>__si documents by itself).
"""
from __future__ import annotations

import importlib
import re
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

SI_SOURCES = ("si_table", "si_paragraph", "si_image")     # the order they are filled in
SI_PRIORITY = ["paragraph", "table", "image", *SI_SOURCES]
SI_CONFLICT_RTOL = 0.05        # 5 %: below this the paper and the SI "agree"
SI_STEM_RX = re.compile(r"__si\d*$", re.I)


def _ms():
    """merge_sources, imported late (it imports this module lazily too)."""
    return importlib.import_module("merge_sources")


# merge_sources has both of these, but they are private helpers: keep a local copy so an older
# or trimmed merge_sources cannot break the SI pass with an AttributeError.
_IMAGE_PAPER_RX = re.compile(r"^(?P<paper>.+?)_(?:Figure|Fig|Table|Scheme)_?\d+$", re.I)


def _natural_key(s: str):
    fn = getattr(_ms(), "_natural_key", None)
    if fn:
        return fn(s)
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", str(s))]


def _paper_of_image(name: str) -> Optional[str]:
    fn = getattr(_ms(), "paper_of_image", None)
    if fn:
        return fn(name)
    m = _IMAGE_PAPER_RX.match(Path(name).stem)
    return m.group("paper") if m else None


# --------------------------------------------------------------------------- the SI folder
# One folder holds everything the SI produced. The sub-folders may be called anything in
# the lists below, so your own names (sm_pdfs_content_vl_pro_content, sm_images_final...)
# are recognised without renaming them:
#
#   <si-root>/
#       results/       <doc>.json            paragraph extraction   (results, extraction, paragraphs...)
#       content/       <doc>_content.json    parsed PDF -> tables   (content, blocks, parsed...)
#       images/        <doc>_Figure_3.png    the figure images      (images, figures, img...)
#       image_results.json                   what image2datanano read out of them
#
# Any of the four may be missing; whatever is there is used.
DIR_ALIASES = {
    "results": ("results", "result", "extraction", "extractions", "extracted", "paragraphs",
                "paragraph", "nano2data", "json", "jsons"),
    "blocks": ("content", "contents", "blocks", "block", "parsed", "pdf_content"),
    "images": ("images", "image", "figures", "figure", "figs", "img", "pictures"),
}
IMAGE_RESULTS_RX = re.compile(r"^image[s]?[_-]?results?.*\.json$", re.I)


def _pick_dir(root: Path, kind: str) -> Optional[Path]:
    """The sub-folder of `root` that holds this kind of output. An exact name wins, then a
    name that contains one of the aliases (longest alias first, so 'content' beats 'image'
    in 'sm_pdfs_content')."""
    subs = [d for d in root.iterdir() if d.is_dir() and not d.name.startswith(".")]
    names = DIR_ALIASES[kind]
    for d in subs:
        if d.name.lower() in names:
            return d
    scored = []
    for d in subs:
        low = d.name.lower()
        hit = max((len(a) for a in names if a in low), default=0)
        if hit:
            scored.append((hit, d.name.lower(), d))
    return sorted(scored, reverse=True)[0][2] if scored else None


def _pick_image_results(root: Path, images_dir: Optional[Path]) -> Optional[Path]:
    for folder in (root, images_dir):
        if not folder or not folder.is_dir():
            continue
        hits = sorted((p for p in folder.iterdir() if p.is_file() and IMAGE_RESULTS_RX.match(p.name)),
                      key=lambda p: (len(p.name), p.name))
        if hits:
            return hits[0]
    return None


def si_tree(root=None, results=None, blocks=None, images_json=None, images_dir=None,
            fallback_results=None, fallback_blocks=None, fallback_images=None) -> Optional[dict]:
    """Work out where the SI outputs are. Anything given explicitly wins over the sub-folder
    found inside `root`; if there is no SI folder at all, the paper's own folders are used
    (the case where the SI outputs sit next to the papers' after rename_si_outputs.py).
    Returns {results, blocks, images_dir, image_results, images, notes} or None."""
    import json
    notes: List[str] = []
    r = Path(root).expanduser() if root else None
    if r and not r.is_dir():
        raise SystemExit(f"--si-root is not a folder: {r}")

    res = Path(results).expanduser() if results else (_pick_dir(r, "results") if r else None)
    blk = Path(blocks).expanduser() if blocks else (_pick_dir(r, "blocks") if r else None)
    imd = Path(images_dir).expanduser() if images_dir else (_pick_dir(r, "images") if r else None)
    irj = Path(images_json).expanduser() if images_json else (_pick_image_results(r, imd) if r else None)

    imgs: dict = {}
    if irj and irj.is_file():
        imgs = json.loads(irj.read_text(encoding="utf-8")) or {}
    elif r:
        notes.append("no image_results JSON in the SI folder: the SI figures contribute nothing")

    used_fallback = []
    if res is None and fallback_results:
        res = Path(fallback_results)
        used_fallback.append("results")
    if blk is None and fallback_blocks:
        blk = Path(fallback_blocks)
        used_fallback.append("content")
    if not imgs and fallback_images:
        imgs = fallback_images
        used_fallback.append("image_results")
    if used_fallback:
        notes.append("taken from the papers' own folders: " + ", ".join(used_fallback))

    if not (res or blk or imgs):
        return None
    if imd and imd.is_dir() and imgs:
        files = {p.name for p in imd.iterdir() if p.is_file()}
        missing = [k for k in imgs if Path(k).name not in files]
        if missing:
            notes.append(f"{len(missing)} key(s) of image_results have no image file in {imd.name} "
                         f"(e.g. {missing[0]})")
    return {"results": res, "blocks": blk, "images_dir": imd, "image_results": irj,
            "images": imgs, "notes": notes}


def tree_line(tree: Optional[dict]) -> str:
    if not tree:
        return "SI: no folder given (--si-root): the papers are merged alone"
    bits = [f"SI folder: results={_show(tree['results'])}  content={_show(tree['blocks'])}  "
            f"images={len(tree['images'])} figure(s) from {_show(tree['image_results'])}"]
    bits += [f"  ! {n}" for n in tree.get("notes") or []]
    return "\n".join(bits)


def _show(p) -> str:
    return Path(p).name if p else "-"


# --------------------------------------------------------------------------- finding
def si_name_of(stem: str) -> Optional[str]:
    """'10.1016_j.x__si2' -> '10.1016_j.x'. None if it is not an SI document."""
    m = SI_STEM_RX.search(stem)
    return stem[:m.start()] if m else None


def read_assignment(path) -> Dict[str, str]:
    """si_assignment.csv (written by rename_si_outputs.py) -> {document name: paper}.
    Only needed when the SI outputs were NOT renamed: it still tells which paper each one
    belongs to. Both the new and the old name are accepted as keys."""
    import csv
    out: Dict[str, str] = {}
    with Path(path).open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            paper = (row.get("paper_key") or "").strip() or Path(row.get("paper") or "").stem
            for col in ("si_document", "old_name"):
                name = (row.get(col) or "").strip()
                if name and paper:
                    out[name] = paper
    return out


def _owner_of(stem: str, mapping: Optional[Dict[str, str]]) -> Optional[str]:
    """Which paper this SI document belongs to: the __si name space first, then the mapping."""
    if mapping and stem in mapping:
        return mapping[stem]
    return si_name_of(stem)


def find_si_documents(paper: str, results_dir=None, blocks_dir=None, images: Optional[dict] = None,
                      mapping: Optional[Dict[str, str]] = None,
                      paragraphs_suffix: str = ".json", blocks_suffix: str = "_content.json") -> List[dict]:
    """Every SI document of this paper that has at least one output. Returns
    [{name, paragraphs_path, tables_path, image_keys}], in a stable order."""
    MS = _ms()
    names: set = set()

    def add(stem):
        if stem and _owner_of(stem, mapping) == paper:
            names.add(stem)

    for folder, suffix in ((results_dir, paragraphs_suffix), (blocks_dir, blocks_suffix)):
        if not folder:
            continue
        folder = Path(folder)
        if not folder.is_dir():
            continue
        for p in folder.iterdir():
            if p.is_file() and p.name.endswith(suffix):
                add(p.name[:-len(suffix)])
    for k in (images or {}):
        add(_paper_of_image(k))

    docs = []
    for name in sorted(names):
        res = Path(results_dir) / f"{name}{paragraphs_suffix}" if results_dir else None
        blk = Path(blocks_dir) / f"{name}{blocks_suffix}" if blocks_dir else None
        docs.append({
            "name": name,
            "paragraphs_path": str(res) if res and res.exists() else None,
            "tables_path": str(blk) if blk and blk.exists() else None,
            "image_keys": sorted((k for k in (images or {}) if _paper_of_image(k) == name),
                                 key=_natural_key),
        })
    return docs


def load_si_documents(docs: Iterable[dict], images: Optional[dict] = None) -> List[dict]:
    """find_si_documents() output -> what merge_paper(si=...) wants, with the JSON read in."""
    import json
    out = []
    for d in docs:
        pp = d.get("paragraphs_path")
        out.append({
            "name": d["name"],
            "paragraphs": json.loads(Path(pp).read_text(encoding="utf-8")) if pp else None,
            "tables": d.get("tables_path"),
            "images": {k: (images or {})[k] for k in d.get("image_keys") or [] if k in (images or {})},
        })
    return out


def si_documents_for(paper: str, tree: Optional[dict],
                     mapping: Optional[Dict[str, str]] = None) -> List[dict]:
    """The one call merge_folder.py needs: SI folder + paper -> documents ready for merge_paper."""
    if not tree:
        return []
    found = find_si_documents(paper, tree.get("results"), tree.get("blocks"),
                              tree.get("images"), mapping)
    return load_si_documents(found, tree.get("images"))


# --------------------------------------------------------------------------- names
def resolve_known(resolver, name, alias: Optional[dict] = None):
    """None  = the entry has no sample name (allowed: fill_field decides)
       str   = a formulation of the MAIN paper
       False = a name the main paper does not have (parked, never added)"""
    MS = _ms()
    if name is None or MS.is_unknown_sample(name):
        return None
    if alias:
        for raw, main in alias.items():
            if MS.norm_name(raw) == MS.norm_name(name):
                name = main
                break
    n = MS.norm_name(name)
    if n in resolver.known:
        return resolver.known[n]
    b = MS.norm_name(MS.base_name(name))
    if b and b in resolver.known_base:
        return resolver.known_base[b]
    return False


def _tag(entry: dict, source: str, doc_name: str) -> dict:
    """Mark the entry as coming from the SI, keeping whatever 'from' it already has."""
    MS = _ms()
    e = dict(entry)
    e["source"] = source
    e["document"] = "SI"
    e["si_document"] = doc_name
    frm = e.get("from")
    if isinstance(frm, dict):
        e["from"] = {**frm, "document": "SI", "si_document": doc_name}
    else:                                   # paragraphs: a list of {paragraph, page}
        e["from"] = {"document": "SI", "si_document": doc_name, "paragraphs": frm}
    label = {"si_table": "Table", "si_paragraph": "text", "si_image": "Figure"}[source]
    e.setdefault("source_text", f"SI {label}" + (f" ({doc_name})" if doc_name else ""))
    _ = MS
    return e


def _split_by_name(field, cands, resolver, alias, unassigned, doc_name):
    MS = _ms()
    keep = []
    for c in cands:
        raw = MS.sample_of(c)
        hit = resolve_known(resolver, raw, alias)
        if hit is False:
            unassigned.append({"document": doc_name, "field": field, "sample_in_si": raw,
                               "value": c.get("value"), "unit": c.get("unit"),
                               "organ": c.get("organ"), "from": c.get("from"),
                               "why": "this name is not a formulation of the paper; map it with "
                                      "--si-alias to use the value"})
            continue
        if isinstance(hit, str) and hit != raw:
            for k in MS.SAMPLE_KEYS:
                if isinstance(c.get(k), str) and MS.norm_name(c[k]) == MS.norm_name(raw):
                    c[k] = hit
        keep.append(c)
    return keep


# --------------------------------------------------------------------------- agreement
def find_conflicts(organized, field, cands, doc_name, rtol=SI_CONFLICT_RTOL) -> List[dict]:
    """The SI value is not used where the paper already has one, but a real disagreement
    is flagged on the paper's value."""
    MS = _ms()
    covered: Dict[Any, List[dict]] = defaultdict(list)
    for e in organized.get(field) or []:
        if isinstance(e, dict) and MS.entry_number(e) is not None:
            covered[MS.coverage_key(field, e)].append(e)
    rows = []
    for c in cands:
        num = MS.entry_number(c)
        if num is None:
            continue
        key = MS.coverage_key(field, c)
        if key[0] is None:
            continue                                   # no sample name: nothing to compare with
        for e in covered.get(key, []):
            mine = MS.entry_number(e)
            if mine is None:
                continue
            if field == "biodistribution":
                te, tc = MS.time_of(e), MS.time_of(c)
                if te is not None and tc is not None and abs(te - tc) > 1e-6:
                    continue
            if abs(mine - num) > rtol * max(abs(mine), abs(num), 1e-9):
                flag = (f"si_conflict: the SI gives {num}{' ' + str(c.get('unit')) if c.get('unit') else ''} "
                        f"for this value, the paper {mine}")
                flags = list(e.get("flags") or [])
                if flag not in flags:
                    flags.append(flag)
                e["flags"] = flags
                rows.append({"document": doc_name, "field": field, "sample": key[0],
                             "organ": c.get("organ"), "paper_value": mine, "paper_source": e.get("source"),
                             "si_value": num, "si_source": c.get("source"), "si_from": c.get("from"),
                             "kept": "the paper's value (the SI never overwrites)"})
            break                                      # one comparison per SI value is enough
    return rows


# --------------------------------------------------------------------------- the pass
def fill_from_si(organized, resolver, report, fill_level, si, v0=None, alias=None,
                 rtol=SI_CONFLICT_RTOL) -> dict:
    """Fill what the paper left empty with the supplementary information.
    `si` is one document dict or a list of them: {name, paragraphs, tables, images}.
    Returns the report that goes into _merge_report['si']."""
    MS = _ms()
    docs = [si] if isinstance(si, dict) else list(si or [])
    out = {"priority": list(SI_SOURCES), "documents": [], "filled": {}, "unassigned": [],
           "conflicts": [], "tables": [], "images": [], "errors": []}
    if not docs:
        return out

    for doc in docs:
        name = doc.get("name") or "SI"
        info = {"document": name, "paragraphs": 0, "tables": 0, "figures": 0, "filled": 0}
        before = _count_values(organized, MS)

        entries: Dict[str, Dict[str, list]] = {s: {} for s in SI_SOURCES}

        # --- SI tables (first inside the SI: see rule 2) -------------------------------
        try:
            tdata, tmeta, tdec = MS.load_tables(doc.get("tables"))
            entries["si_table"] = MS.table_entries(tdata, tmeta, resolver)
            info["tables"] = len({m.get("name") for m in tmeta.values() if m.get("name")})
            out["tables"] += [{**d, "document": name} for d in tdec]
        except Exception as e:
            out["errors"].append({"document": name, "step": "tables", "error": f"{type(e).__name__}: {e}"})

        # --- SI paragraphs --------------------------------------------------------------
        if doc.get("paragraphs"):
            try:
                si_org, si_index, _origin, si_removed, _texts, _corr = MS.organize_paragraphs(doc["paragraphs"])
                entries["si_paragraph"] = {f: [e for e in (si_org.get(f) or []) if isinstance(e, dict)]
                                           for f in MS.FILLABLE_FIELDS if si_org.get(f)}
                info["paragraphs"] = len(si_index)
                if si_removed:
                    out.setdefault("removed_at_input", []).extend(
                        [{**r, "document": name} for r in si_removed])
            except Exception as e:
                out["errors"].append({"document": name, "step": "paragraphs",
                                      "error": f"{type(e).__name__}: {e}"})

        # --- SI figures -------------------------------------------------------------------
        # Only this document's figures. load_si_documents() already filters, but a plain
        # --si-images <image_results.json> holds EVERY paper's SI figures, and without this
        # each paper would swallow all of them.
        imgs = doc.get("images") or {}
        if imgs and name:
            mine = {k: v for k, v in imgs.items() if _paper_of_image(k) == name}
            if len(mine) != len(imgs):
                out.setdefault("figures_of_other_documents", []).append(
                    {"document": name, "kept": len(mine), "ignored": len(imgs) - len(mine)})
            imgs = mine
        if imgs:
            try:
                i_entries, i_log, i_calcs = MS.image_entries(imgs, resolver, organized, v0)
                entries["si_image"] = i_entries
                info["figures"] = len(imgs)
                out["images"] += [{**l, "document": name} for l in i_log]
                if (i_calcs.get("V0") or {}).get("value") is not None:
                    out.setdefault("V0_seen_in_si", []).append({"document": name, "V0": i_calcs["V0"]})
            except Exception as e:
                out["errors"].append({"document": name, "step": "images", "error": f"{type(e).__name__}: {e}"})

        # --- fill, in the SI's own priority order ------------------------------------------
        for source in SI_SOURCES:
            for field, cands in (entries.get(source) or {}).items():
                if field not in MS.FILLABLE_FIELDS or not cands:
                    continue
                tagged = [_tag(c, source, name) for c in cands]
                tagged = _split_by_name(field, tagged, resolver, alias, out["unassigned"], name)
                if not tagged:
                    continue
                out["conflicts"] += find_conflicts(organized, field, tagged, name, rtol)
                MS.fill_field(organized, field, tagged, source, fill_level, report)

        after = _count_values(organized, MS)
        for field, n in after.items():
            gained = n - before.get(field, 0)
            if gained:
                info["filled"] += gained
                out["filled"][field] = out["filled"].get(field, 0) + gained
        out["documents"].append(info)

    return out


def _count_values(organized, MS) -> Dict[str, int]:
    return {f: sum(1 for e in (organized.get(f) or []) if MS.entry_number(e) is not None)
            for f in MS.FILLABLE_FIELDS}


def si_line(si_report: dict) -> str:
    """One line for the console: what the SI added."""
    if not si_report or not si_report.get("documents"):
        return "  SI: none"
    docs = ", ".join(d["document"] for d in si_report["documents"])
    filled = sum(si_report.get("filled", {}).values())
    bits = [f"  SI: {len(si_report['documents'])} document(s) ({docs}) -> {filled} value(s) filled"]
    if si_report.get("filled"):
        bits.append("      " + ", ".join(f"{f}+{n}" for f, n in sorted(si_report["filled"].items())))
    if si_report.get("conflicts"):
        bits.append(f"      !! {len(si_report['conflicts'])} disagreement(s) with the paper (flagged, "
                    f"the paper's value kept)")
    if si_report.get("unassigned"):
        bits.append(f"      {len(si_report['unassigned'])} value(s) with a formulation name the paper "
                    f"does not have (use --si-alias)")
    if si_report.get("errors"):
        bits.append(f"      !! errors: {si_report['errors']}")
    return "\n".join(bits)
