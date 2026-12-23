"""
review_extras.py — two additions to the review app (keep it next to review_app.py)
==================================================================================
1. KEYWORD SEARCH in the Text extractions tab (SEARCH_JS, added by review_app.py)
       finds a keyword in the paragraph text and in the extracted fields, opens the
       paragraph, and highlights the word in the text, on the PDF crop and in the fields.
2. HAND LAYOUT of the Merged table (used by review_merged.py)
       the topics and the column order of hand_extraction.xlsx: the topic on the first header
       row, its parameters on the second. To move a column or rename a topic, edit HAND_TOPICS.

Standard library only (openpyxl is used by the caller for the Excel sheet). If this file is
missing the app still runs, without these two features.
"""

from typing import Any, Dict, List

_DARK = ("#1F3864", "#FFFFFF")


def _offtarget(n: int) -> List[str]:
    return [f"biodist_offtarget_{n}_{x}" for x in ("organ", "value", "unit", "time_h", "all_times", "id")]


# (topic, (background, text colour), columns). A column is the name the merge uses, or
# "merge name = name in hand_extraction.xlsx" when the two differ.
HAND_TOPICS = [
    ("Identification", _DARK, [
        "paper", "formulation", "aliases", "parent_formulation", "role", "paper_type", "paper_subtype",
        "differs_by", "difference_detail"]),
    ("Therapeutic Molecule", ("#D7E4BC", "#1D1D1F"), [
        "therapeutic_molecule_a", "therapeutic_molecule_b", "therapeutic_molecule_c"]),
    ("Lipid Information", ("#DAEEF3", "#1D1D1F"), [
        "paper_lipid_composition", "paper_lipid_ratio", "paper_lipid_ratio_type",
        "paper_lipid_composition_pct"]),
    ("Additional Elements", ("#CCC0DA", "#1D1D1F"), [
        "surfactant", "surfactant_pct", "surfactant_unit", "surfactant_id",
        "ionizable_lipid", "ionizable_lipid_role", "ionizable_lipid_id",
        "paper_peg_coat = peg_coat", "peg_lipid_pct", "peg_lipid_unit", "peg_lipid_name", "peg_lipid_id",
        "ligand_density", "ligand_density_unit", "ligand_name", "ligand_density_id"]),
    ("Nanoparticle Characterization", ("#FFB9D5", "#1D1D1F"), [
        "size_nm", "size_id", "size_category", "size_tem_nm", "size_tem_text", "size_tem_id",
        "pdi", "pdi_operator", "pdi_max", "pdi_text", "pdi_category", "pdi_attached", "pdi_id",
        "zeta_mv", "zeta_sd", "zeta_text", "zeta_attached", "zeta_id", "charge_group",
        "ee_pct", "ee_min", "ee_max", "ee_text", "ee_attached", "ee_id"]),
    ("Route", ("#B8CCE4", "#1D1D1F"), [
        "dose_a_mg_kg", "dose_a_schedule", "dose_a_id", "dose_b_mg_kg", "dose_b_schedule", "dose_b_id",
        "dose_c_mg_kg", "dose_c_schedule", "dose_c_id", "dose_other",
        "paper_targeting_type = targeting_type", "paper_route = route", "paper_route_subtype = subroute"]),
    ("Conjugation / Loading / IC50", _DARK, [
        "bioconjugation", "dl_pct", "dl_text", "dl_attached", "dl_id",
        "ic50", "ic50_unit", "ic50_cell_line", "ic50_id"]),
    ("Tumor Model / Therapies", ("#95B3D7", "#1D1D1F"), [
        "paper_cancer_type", "paper_breast_cancer_subtype", "paper_tumor_model", "paper_immune_status",
        "paper_study_strategy = study_strategy", "paper_therapy = therapy", "paper_combined_therapy",
        "imaging_a", "imaging_b", "imaging_c", "imaging_agent"]),
    ("Outcomes", ("#B7DEE8", "#1D1D1F"), [
        "tumour_reduction_pct", "final_tumour_volume_mm3 = tumour_volume (t)", "initial_tumour_volume_mm3",
        "tumour_volume_change_text", "biodistribution_n_values", "biodist_tumour_value",
        "biodist_tumour_unit", "biodist_tumour_time_h", "biodist_tumour_id", "biodist_tumour_all_times",
        *[c for n in range(1, 9) for c in _offtarget(n)], "biodist_offtarget_other"]),
    ("Quality", _DARK, ["flags", "n_flags"]),
]

# columns of the merge that the hand extraction does not have: which topic they are shown in
# ("All columns" view). First prefix that fits wins; anything else goes to Identification.
EXTRA_TOPIC = [
    (("size_", "pdi", "zeta_", "ee_", "charge"), "Nanoparticle Characterization"),
    (("therapeutic_", "load", "combination"), "Therapeutic Molecule"),
    (("paper_lipid",), "Lipid Information"),
    (("surfactant", "ionizable", "peg_", "ligand_", "coating"), "Additional Elements"),
    (("dose_", "paper_route"), "Route"),
    (("dl_", "ic50", "bioconj"), "Conjugation / Loading / IC50"),
    (("paper_", "imaging_"), "Tumor Model / Therapies"),
    (("tumour_", "final_", "initial_", "biodist"), "Outcomes"),
]


def _split(spec: str):
    col, _, label = spec.partition(" = ")
    return col, label or col


def topics_for(columns: List[str]) -> Dict[str, Any]:
    """Every column of this merge output, once, under its topic. hand=True: it is in the hand
    extraction; the others are placed after the column they follow in the merge output.
    missing: hand-extraction columns this merge output does not have (an older merge)."""
    have = set(columns)
    topics, where, missing = [], {}, []
    for name, (bg, fg), specs in HAND_TOPICS:
        cols = []
        for col, label in map(_split, specs):
            where[col] = name
            if col in have:
                cols.append({"c": col, "label": label, "hand": True})
            else:
                missing.append(label)
        topics.append({"name": name, "bg": bg, "fg": fg, "cols": cols})
    by_name = {t["name"]: t for t in topics}
    for i, col in enumerate(columns):
        if col in where:
            continue
        name = next((t for pre, t in EXTRA_TOPIC if col.startswith(pre)), "Identification")
        where[col] = name
        lst = by_name[name]["cols"]
        before = next((c for c in reversed(columns[:i]) if where.get(c) == name), None)
        at = next((k + 1 for k, x in enumerate(lst) if x["c"] == before), len(lst))
        lst.insert(at, {"c": col, "label": col, "hand": False})
    return {"list": [t for t in topics if t["cols"]], "missing": missing}


def add_hand_sheet(wb, rows: List[dict], title: str = "hand_layout") -> None:
    """First sheet of dataset_final.xlsx: the same columns, in the same order and under the same
    names as hand_extraction.xlsx, with the topic row on top."""
    from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
    from openpyxl.utils import get_column_letter
    ws = wb.create_sheet(title, 0)
    edge = Border(left=Side(style="thin", color="FFFFFF"))
    i = 1
    for name, (bg, fg), specs in HAND_TOPICS:
        first = i
        fill, font = PatternFill("solid", fgColor=bg[1:]), Font(bold=True, color=fg[1:])
        for col, label in map(_split, specs):
            for r in (1, 2):
                cell = ws.cell(r, i)
                cell.fill, cell.font, cell.border = fill, font, edge
                cell.alignment = Alignment(wrap_text=r == 2, vertical="center",
                                           horizontal="center" if r == 1 else None)
            ws.cell(2, i).value = label
            longest = len(label)
            for k, row in enumerate(rows, start=3):
                v = row.get(col)
                cell = ws.cell(k, i, v)
                cell.alignment = Alignment(vertical="top", wrap_text=True)
                longest = max(longest, len(str(v)) if v is not None else 0)
            ws.column_dimensions[get_column_letter(i)].width = min(max(11, longest + 2), 34)
            i += 1
        ws.cell(1, first).value = name
        if i - 1 > first:
            ws.merge_cells(start_row=1, start_column=first, end_row=1, end_column=i - 1)
    ws.row_dimensions[1].height = 22
    ws.row_dimensions[2].height = 32
    ws.freeze_panes = "C3"
    ws.auto_filter.ref = f"A2:{get_column_letter(i - 1)}{len(rows) + 2}"


# ---------------------------------------------------------------------------
# keyword search, Text extractions tab
# ---------------------------------------------------------------------------

SEARCH_JS = r"""
/* ===================== keyword search (review_extras.py) ===================== */
(function () {
document.head.append(h('style', {}, `
#kwbar{padding:8px 10px;border-bottom:1px solid var(--line);display:flex;flex-direction:column;gap:5px}
#kwbar[hidden]{display:none}
#kwbar .r{display:flex;gap:5px;align-items:center}
#kwq{flex:1;min-width:0;border:1px solid var(--line);border-radius:6px;padding:5px 8px;background:#fff}
#kwq:focus{outline:2px solid #2f6fdb33;border-color:var(--acc)}
#kwbar select{font-size:12px;padding:2px 4px;flex:1;min-width:0}
#kwbar .btn{padding:2px 8px}
mark.kw{background:#ffd43b;box-shadow:0 0 0 1px #f0b400;font-weight:600}
.ptl span.kwhit{background:#ffd43b66;border-radius:2px}
.field.kwrow{background:#fff8db;box-shadow:-4px 0 0 #f0b400}
.field.kwrow .kwin{background:#ffe98a;border-color:#f0b400}
#list li.kw .t{display:block}
#list li .sn{display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
#list li .fx{font-size:11px;color:var(--acc);margin-top:2px}
.kwjump{display:flex;flex-wrap:wrap;gap:5px;align-items:center;margin-bottom:10px;font-size:12px}
.kwjump button{border:1px solid #f0b400;background:#fff8db;border-radius:10px;padding:1px 9px;cursor:pointer;font-size:12px}
`));

const K = {rx: null, scope: 'both', hits: null, data: null};
const GAP = '[\\s_\\-\\u2010-\\u2015]*';        // "size nm" = "size_nm" = "size-nm", also over a line break
function makeRx(q) {
  if (q.trim().length < 2) return null;
  const parts = q.trim().split(/[\s_\-\u2010-\u2015]+/).filter(Boolean);
  if (!parts.length) return null;
  const esc = s => s.replace(/[.*+?^${}()|[\]\\\/]/g, '\\$&').replace(/[\u00b5\u03bc]/g, '[\u00b5\u03bc]');
  return new RegExp(parts.map(esc).join(GAP), 'gi');
}
const test = s => { K.rx.lastIndex = 0; return K.rx.test(s); };
const count = s => (String(s || '').match(K.rx) || []).length;
function leaves(v) {
  if (v === null || v === undefined || v === false || v === '') return [];
  if (Array.isArray(v)) return v.flatMap(leaves);
  if (typeof v === 'object') return Object.entries(v).flatMap(([k, x]) => {
    const l = leaves(x); return l.length && x && typeof x === 'object' ? [k, ...l] : l; });   // {"DOX-LP": {...}}: the name counts
  return [String(v)];
}
function hitOf(p) {
  const text = K.scope === 'ext' ? 0 : count(p.text);
  const fields = K.scope === 'text' ? [] : Object.entries(p.extraction || {})
    .filter(([k, v]) => { const l = leaves(v); return l.length && (test(k) || l.some(test)); }).map(([k]) => k);
  return (text || fields.length) ? {text, fields} : null;
}
function hits() {            // kept until the keyword or the paper changes, so saving never shuffles the list
  if (!K.hits || K.data !== S.data) {
    K.data = S.data; K.hits = new Map();
    for (const p of S.data.paragraphs) { const x = hitOf(p); if (x) K.hits.set(p.idx, x); }
  }
  return K.hits;
}
const active = () => S.tab === 'text' && K.rx && S.data;

// text with the keyword marked; the numbers in between keep their own highlight
function kwText(text, numbers) {
  const f = document.createDocumentFragment(); let last = 0;
  const plain = s => numbers ? highlightNumbers(s) : document.createTextNode(s);
  K.rx.lastIndex = 0;
  for (const m of text.matchAll(K.rx)) {
    f.append(plain(text.slice(last, m.index)), h('mark', {class: 'kw'}, m[0])); last = m.index + m[0].length;
  }
  f.append(plain(text.slice(last)));
  return f;
}
function snippet(p, x) {
  const box = h('span', {});
  if (x.text) {
    const at = p.text.search(K.rx), a = Math.max(0, at - 45), b = at + 110;
    box.append(h('span', {class: 'sn'}, a ? '\u2026' : '', kwText(p.text.slice(a, b)), b < p.text.length ? '\u2026' : ''));
  } else box.append(h('span', {class: 'sn'}, p.text.slice(0, 110)));
  if (x.fields.length) box.append(h('div', {class: 'fx'}, 'extraction: ' + x.fields.map(k => k.replace(/_/g, ' ')).join(', ')));
  return box;
}

// ---- search bar ----
const q = h('input', {id: 'kwq', type: 'search', placeholder: 'search a keyword\u2026  ( / )', autocomplete: 'off', spellcheck: 'false'});
const scope = h('select', {title: 'where to search'}, h('option', {value: 'both'}, 'text + extraction'),
  h('option', {value: 'text'}, 'paragraph text only'), h('option', {value: 'ext'}, 'extraction only'));
const info = h('div', {class: 'small', id: 'kwinfo'});
const bar = h('div', {id: 'kwbar'}, h('div', {class: 'r'}, q), h('div', {class: 'r'}, scope,
  h('button', {class: 'btn', title: 'previous match (Shift+Enter)', onclick: () => go(-1)}, '\u2191'),
  h('button', {class: 'btn', title: 'next match (Enter)', onclick: () => go(1)}, '\u2193')), info);
$('nav').prepend(bar);

function go(d) {
  if (!active()) return;
  const its = items(); if (!its.length) return;
  const i = its.findIndex(x => x.key === S.sel);
  select(its[i < 0 ? 0 : (i + d + its.length) % its.length].key);
}
function run() {
  const had = !!K.rx;
  K.rx = makeRx(q.value); K.scope = scope.value; K.hits = null;
  if (!S.data || S.tab !== 'text' || (!had && !K.rx)) return;
  renderList();
  document.querySelectorAll('.ptl').forEach(markLayer);
  if (S.dirty) return;                          // never re-render over unsaved corrections
  const its = items();
  if (its.some(x => x.key === S.sel)) select(S.sel);
  else if (its.length) select(its[0].key);
  else if (S.sel && S.sel.startsWith('p:')) {   // no match: take the old highlights away
    const p = S.data.paragraphs.find(x => 'p:' + x.idx === S.sel); if (p) renderParagraph(p); }
}
let timer;
q.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(run, 180); });
scope.addEventListener('change', run);
q.addEventListener('keydown', e => {
  if (e.key === 'Enter') { e.preventDefault(); clearTimeout(timer);
    const r = makeRx(q.value); if (String(r) !== String(K.rx)) run(); else go(e.shiftKey ? -1 : 1); }
  else if (e.key === 'Escape') { q.value = ''; run(); q.blur(); }
});
document.addEventListener('keydown', e => {
  if (e.key !== '/' || S.tab !== 'text' || e.ctrlKey || e.metaKey || e.altKey
      || ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target.tagName)) return;
  e.preventDefault(); toggleNav(true); q.focus(); q.select();
});

function markLayer(lay) {     // the line on the PDF picture that holds the keyword
  for (const sp of lay.children) sp.classList.toggle('kwhit', !!(K.rx && K.scope !== 'ext' && S.tab === 'text' && test(sp.textContent)));
}

function decorate(p) {
  const x = hitOf(p); if (!x) return;
  const para = $('#view .para'), jump = h('div', {class: 'kwjump'}, h('b', {}, '\u201c' + q.value.trim() + '\u201d'));
  if (x.text && para) {
    para.replaceChildren(kwText(p.text, true));
    const det = para.closest('details'); det.open = true;
    det.parentElement.querySelector('h3').after(det);          // text first, PDF crop below it
    const first = para.querySelector('mark.kw');
    const toText = () => { para.scrollTop += first.getBoundingClientRect().top - para.getBoundingClientRect().top - para.clientHeight / 3; };
    toText();
    jump.append(h('button', {onclick: () => { $('#view').scrollTop = 0; toText(); }}, `paragraph text \u00d7${x.text}`));
  }
  const rows = [...document.querySelectorAll('#view .cols > div > .card > .field')];
  let firstRow = null;
  for (const k of x.fields) {
    const row = rows.find(r => r.querySelector('label').textContent === k.replace(/_/g, ' '));
    if (!row) continue;
    firstRow = firstRow || row;
    row.classList.add('kwrow');
    row.querySelectorAll('input,textarea').forEach(i => i.classList.toggle('kwin', test(i.value)));
    jump.append(h('button', {onclick: () => row.scrollIntoView({block: 'center', behavior: 'smooth'})}, k.replace(/_/g, ' ')));
  }
  $('#view').prepend(jump);
  if (!x.text && firstRow) firstRow.scrollIntoView({block: 'center'}); else $('#view').scrollTop = 0;
}

// ---- hooks on the page's own functions ----
const _items = items, _renderList = renderList, _renderPar = renderParagraph, _renderAll = renderAll, _layer = addTextLayer;
items = function () {
  if (!active()) return _items();
  const H = hits();             // every paragraph: the list filters must not hide a match
  return S.data.paragraphs.filter(p => H.has(p.idx))
    .map(p => ({key: 'p:' + p.idx, page: p.page, label: p.text.slice(0, 140), status: p.status, obj: p}));
};
renderList = function () {
  _renderList();
  if (!active()) { info.textContent = S.tab === 'text' && q.value.trim().length === 1 ? 'type at least 2 characters' : ''; return; }
  const H = hits();
  document.querySelectorAll('#list li').forEach(li => {
    const idx = Number(li.dataset.key.slice(2)), x = H.get(idx);
    if (!x) return;
    li.classList.add('kw');
    li.querySelector('.t').replaceChildren(snippet(S.data.paragraphs.find(p => p.idx === idx), x));
  });
  const v = [...H.values()];
  info.textContent = v.length ? `${v.length} paragraph(s) \u00b7 ${v.filter(x => x.text).length} in the text \u00b7 `
    + `${v.filter(x => x.fields.length).length} in the extraction` + (S.dirty ? ' \u00b7 save your changes to open a match' : '')
    : 'not found in this paper';
};
renderParagraph = function (p) { _renderPar(p); if (active()) decorate(p); };
addTextLayer = async function (...a) { const l = await _layer(...a); if (l) markLayer(l); return l; };
renderAll = function () { bar.hidden = S.tab !== 'text'; return _renderAll(); };
})();
"""
