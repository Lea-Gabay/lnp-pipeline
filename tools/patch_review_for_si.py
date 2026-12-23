#!/usr/bin/env python3
"""
patch_review_for_si.py - show the supplementary information in the review app.

Correcting an SI value already works (every editable cell goes through the overrides, whatever
the value came from). What was missing is SEEING which values are not from the article. This
patch adds, to review_merged.py:

  * green cells with a small "SI" mark in the merged table for every value the merge took from
    the supplementary information, and a red cell where the SI and the article disagree
  * a checkbox "only rows with SI values"
  * a card "From the supplementary information": which SI documents were used, how many values
    each field gained, every SI cell (click one to open it and correct it), the disagreements
    between the SI and the article, and the SI values whose formulation name the article does
    not have (these were never used)
  * a green banner in the value-detail card, so it is obvious before you correct a value that it
    did not come from the article

Nothing is overwritten without a backup, every edit is checked before anything is written, and
running it twice changes nothing.

    python patch_review_for_si.py --dir /path/to/new_app_2            # look first
    python patch_review_for_si.py --dir /path/to/new_app_2 --apply
    python patch_review_for_si.py --dir /path/to/new_app_2 --revert
    python patch_review_for_si.py --dir ... --show-manual             # the edits, to do by hand

It needs the merge to have run with si_sources.py: the card reads _merge_report["si"] out of
<paper>_merged.json, and the green cells come from the trace records' source (si_table /
si_paragraph / si_image).
"""
from __future__ import annotations

import argparse
import ast
import shutil
import sys
from pathlib import Path

SENTINEL = "si-review patch v1"

EDITS = [
    # ---------------------------------------------------------------- python side
    ("1. si_report(): read _merge_report['si']",
     "def payload(base: str, cfg: dict) -> dict:\n",
     '''def si_report(base: str, cfg: dict) -> Optional[dict]:          # si-review patch v1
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
''',
     "def si_report(base: str, cfg: dict)"),

    ("2. payload() passes it to the browser",
     '        "stale_merge": merge_is_stale(base, cfg),\n    }\n',
     '        "stale_merge": merge_is_stale(base, cfg),\n'
     '        "si": si_report(base, cfg),\n    }\n',
     '"si": si_report(base, cfg),'),

    # ---------------------------------------------------------------- styles
    ("3. the colours of an SI cell",
     "table.mt td.flagged{background:#fff6e8;border-left:3px solid var(--warn)}\n",
     "table.mt td.flagged{background:#fff6e8;border-left:3px solid var(--warn)}\n"
     "table.mt td.si{background:#f2fbf6;border-left:3px solid #2e9e63}\n"
     'table.mt td.si::after{content:" SI";color:#2e9e63;font-size:9px;font-weight:700}\n'
     "table.mt td.siconf{background:#fdeae1;border-left:3px solid var(--bad)}\n"
     '.sibox{border:1px solid #bfe3cd;background:#f3fbf6;border-radius:8px;padding:7px;margin-top:8px}\n',
     "table.mt td.si{background:#f2fbf6"),

    # ---------------------------------------------------------------- state
    ("4. the 'only SI' switch",
     "S.merged = {cache: {}, cols: 'hand', hideEmpty: false, showIds: false, q: '', sel: null, cell: null,\n"
     "            folded: {}, scroll: {}};\n",
     "S.merged = {cache: {}, cols: 'hand', hideEmpty: false, showIds: false, q: '', sel: null, cell: null,\n"
     "            folded: {}, scroll: {}, onlySI: false};\n",
     "onlySI: false};"),

    # ---------------------------------------------------------------- helpers
    ("5. isSI / siKind / siCells",
     "function traceRec(d, r, c) { return traceRecs(d, r, c)[0] || null; }\n",
     "function traceRec(d, r, c) { return traceRecs(d, r, c)[0] || null; }\n"
     "\n"
     "/* A value the merge took from the SUPPLEMENTARY INFORMATION: the merge writes\n"
     "   source = si_table / si_paragraph / si_image on those, and nothing else does. */\n"
     "function isSI(rec) { return !!(rec && rec.source && String(rec.source).indexOf('si_') === 0); }\n"
     "function siKind(rec) { return isSI(rec) ? ({si_table: 'SI table', si_paragraph: 'SI text',\n"
     "  si_image: 'SI figure'}[rec.source] || 'SI') : null; }\n"
     "function siConflict(rec) { return (((rec && rec.flags) || [])\n"
     "  .filter(f => String(f).indexOf('si_conflict') === 0)); }\n"
     "function rowHasSI(d, r) { return (d.columns || []).some(c => isSI(traceRec(d, r, c))); }\n"
     "function siCells(d) {\n"
     "  const out = [];\n"
     "  d.rows.forEach((r, i) => { for (const c of d.columns) { const rec = traceRec(d, r, c);\n"
     "    if (isSI(rec) && !out.some(x => x.rec === rec)) out.push({i, row: r, col: c, rec}); } });\n"
     "  return out;\n"
     "}\n",
     "function isSI(rec) {"),

    # ---------------------------------------------------------------- the table
    ("6. green / red cells",
     "      const cls = [c === 'formulation' ? 'fz' : firsts.has(c) ? 'tfirst' : '', NUMCOL.test(c) ? 'num' : '', rec && !edited ? 'has' : '',\n"
     "                   flagged && !edited ? 'flagged' : '', staleCols.has(c) ? 'stale' : edited ? 'ovr' : '',\n",
     "      const cls = [c === 'formulation' ? 'fz' : firsts.has(c) ? 'tfirst' : '', NUMCOL.test(c) ? 'num' : '', rec && !edited ? 'has' : '',\n"
     "                   flagged && !edited ? 'flagged' : '', isSI(rec) && !edited ? 'si' : '',\n"
     "                   siConflict(rec).length && !edited ? 'siconf' : '',\n"
     "                   staleCols.has(c) ? 'stale' : edited ? 'ovr' : '',\n",
     "isSI(rec) && !edited ? 'si' : '',"),

    ("7. the 'only SI' row filter",
     "    if (m.excluded && !S.merged.showExcluded) return;\n",
     "    if (m.excluded && !S.merged.showExcluded) return;\n"
     "    if (S.merged.onlySI && !rowHasSI(d, r)) return;\n",
     "if (S.merged.onlySI && !rowHasSI(d, r)) return;"),

    ("8. say so above the table",
     "      'Double-click a cell to correct it. Edits are saved in review_data/overrides/ and are re-applied '\n"
     "      + 'after every merge, so they survive a re-run.'),\n",
     "      'Double-click a cell to correct it. Edits are saved in review_data/overrides/ and are re-applied '\n"
     "      + 'after every merge, so they survive a re-run. A GREEN cell marked SI did not come from the '\n"
     "      + 'article but from its supplementary information; a red one is where the two disagree.'),\n",
     "A GREEN cell marked SI did not come from the "),

    ("9. the checkbox",
     "    cb('hide empty', 'hideEmpty'), cb('show ids', 'showIds'), cb('show excluded', 'showExcluded'), q,\n",
     "    cb('hide empty', 'hideEmpty'), cb('show ids', 'showIds'), cb('show excluded', 'showExcluded'),\n"
     "    cb('only rows with SI values', 'onlySI'), q,\n",
     "cb('only rows with SI values', 'onlySI')"),

    # ---------------------------------------------------------------- the card
    ("10. the SI card and the detail banner",
     "function detail(d) {\n",
     '''function siBanner(rec) {
  const conf = siConflict(rec);
  return h('div', {class: 'sibox'},
    h('b', {style: 'color:#2e7d4f'}, '\\u2b1b ' + siKind(rec)),
    h('div', {class: 'small'}, 'This value is NOT from the article: the merge took it from the '
      + 'supplementary information because the article left this cell empty. Correct it like any other.'),
    conf.length ? h('div', {class: 'warnings', style: 'margin-top:4px'},
      conf.map(f => h('div', {}, '\\u26a0 ' + f))) : null);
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
            + (x.rec.from_text ? ' \\u2014 ' + x.rec.from_text : '')));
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
    h('div', {class: 'small'}, 'The article\\u2019s value was kept, so these cells are NOT from the SI. '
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
    si.errors.map(e => h('div', {}, '\\u26a0 ' + [e.document, e.step, e.error].filter(Boolean).join(' / ')))));
  return box;
}

function detail(d) {
''',
     "function siCard(d) {"),

    ("11. the banner in the value detail",
     "  box.append(h('div', {class: 'mkv', style: 'margin-top:6px'},\n"
     "    pairs.filter(p => p[1] !== undefined && !isEmpty(p[1])).map(p => kv(p[0], String(p[1])))));\n"
     "  box.append(overrideBox(d, c.row, c.col));\n",
     "  box.append(h('div', {class: 'mkv', style: 'margin-top:6px'},\n"
     "    pairs.filter(p => p[1] !== undefined && !isEmpty(p[1])).map(p => kv(p[0], String(p[1])))));\n"
     "  if (isSI(rec)) box.append(siBanner(rec));\n"
     "  box.append(overrideBox(d, c.row, c.col));\n",
     "if (isSI(rec)) box.append(siBanner(rec));"),

    ("12. put the card on the page",
     "      calcCard(d), editsCard(d), legendBox(d), extras(d)),\n",
     "      siCard(d), calcCard(d), editsCard(d), legendBox(d), extras(d)),\n",
     "siCard(d), calcCard(d),"),
]


def find_target(root: Path) -> Path:
    direct = root / "review_merged.py"
    if direct.is_file():
        return direct
    hits = sorted(root.rglob("review_merged.py"))
    if len(hits) == 1:
        return hits[0]
    if not hits:
        sys.exit(f"review_merged.py not found in {root} (use --file to point at it)")
    sys.exit("several review_merged.py found; pick one with --file:\n  " +
             "\n  ".join(str(h) for h in hits))


def check(text: str):
    ok, done, missing = [], [], []
    for name, anchor, new, marker in EDITS:
        if marker and marker in text:
            done.append(name)
            continue
        n = text.count(anchor)
        if n == 1:
            ok.append((name, anchor, new))
        elif n == 0:
            missing.append((name, "the anchor was not found"))
        else:
            missing.append((name, f"the anchor appears {n} times"))
    return ok, done, missing


def backup(path: Path) -> Path:
    n = 1
    while path.with_suffix(path.suffix + f".bak{n}").exists():
        n += 1
    dest = path.with_suffix(path.suffix + f".bak{n}")
    shutil.copy2(path, dest)
    return dest


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dir", default=".", help="folder of the review app (new_app_2)")
    ap.add_argument("--file", help="path to review_merged.py, if --dir cannot find it")
    ap.add_argument("--apply", action="store_true", help="write the changes (default: only report)")
    ap.add_argument("--revert", action="store_true", help="restore the file as it was before the FIRST patch")
    ap.add_argument("--show-manual", action="store_true", help="print every edit as find/replace")
    a = ap.parse_args(argv)

    path = Path(a.file).expanduser() if a.file else find_target(Path(a.dir).expanduser())

    if a.revert:
        baks = sorted(path.parent.glob(path.name + ".bak*"),
                      key=lambda p: int(p.suffix.replace(".bak", "") or 0))
        if not baks:
            sys.exit(f"no backup of {path.name} found")
        shutil.copy2(baks[0], path)
        print(f"  {path.name} <- {baks[0].name} (as it was before the first patch)")
        return

    if a.show_manual:
        for name, anchor, new, _m in EDITS:
            print(f"\n----- {name}\n--- find ---\n{anchor}--- replace with ---\n{new}")
        return

    text = path.read_text(encoding="utf-8")
    ok, done, missing = check(text)
    print(path)
    for name, *_ in ok:
        print(f"   will change   {name}")
    for name in done:
        print(f"   already there {name}")
    for name, why in missing:
        print(f"   !! CANNOT      {name}: {why}")
    if missing:
        print("\nYour file differs from the one this patch was written for, so NOTHING was changed.")
        print("Run with --show-manual to make those edits by hand.")
        sys.exit(1)
    if not ok:
        print("\nEverything is already patched: nothing to do.")
        return
    if not a.apply:
        print(f"\n{len(ok)} edit(s) WOULD be made. Add --apply to do it.")
        return
    new_text = text
    for _name, anchor, new in ok:
        new_text = new_text.replace(anchor, new, 1)
    try:
        ast.parse(new_text)
    except SyntaxError as e:
        sys.exit(f"!! the patched file would not parse ({e}); nothing was written")
    b = backup(path)
    path.write_text(new_text, encoding="utf-8")
    print(f"\n  {len(ok)} edit(s) applied (backup: {b.name})")
    print("  Restart the review app and open the Merged table tab.")


if __name__ == "__main__":
    main()
