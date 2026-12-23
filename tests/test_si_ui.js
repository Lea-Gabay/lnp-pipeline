require('./stub.js');
const U = require('./si_ui.js');
let fail = 0;
function check(name, got, want) {
  const ok = JSON.stringify(got) === JSON.stringify(want);
  console.log((ok ? '  PASS  ' : '  FAIL  ') + name + (ok ? '' : `\n          got ${JSON.stringify(got)}\n          want ${JSON.stringify(want)}`));
  if (!ok) fail++;
}
const paper = {source: 'paragraph', text: '95 nm'};
const siT = {source: 'si_table', from_text: 'SI Table S1', text: '0.19'};
const siP = {source: 'si_paragraph', from_text: 'SI text'};
const siF = {source: 'si_image', from_text: 'SI Figure 3'};
const conf = {source: 'paragraph', flags: ['si_conflict: the SI gives 0.28 for this value, the paper 0.12']};

console.log('\n1. telling an SI value from an article value');
check('paragraph is not SI', U.isSI(paper), false);
check('si_table is SI', U.isSI(siT), true);
check('si_paragraph is SI', U.isSI(siP), true);
check('si_image is SI', U.isSI(siF), true);
check('null is not SI', U.isSI(null), false);
check('label of an SI table value', U.siKind(siT), 'SI table');
check('label of an SI figure value', U.siKind(siF), 'SI figure');
check('no label for an article value', U.siKind(paper), null);

console.log('\n2. the conflict flag');
check('conflict found', U.siConflict(conf).length, 1);
check('a plain flag is not a conflict', U.siConflict({flags: ['implausible value']}).length, 0);
check('no flags at all', U.siConflict(paper).length, 0);

console.log('\n3. which rows and cells are SI');
const d = {
  columns: ['formulation', 'size_nm', 'size_id', 'pdi', 'pdi_id'],
  rows: [{formulation: 'LNP-1', size_nm: 95, size_id: 'v1', pdi: 0.12, pdi_id: 'v2'},
         {formulation: 'LNP-2', size_nm: 110, size_id: 'v3', pdi: 0.19, pdi_id: 'v4'}],
  trace: {v1: paper, v2: conf, v3: paper, v4: siT},
  si: {documents: [{document: 'P__si'}], filled: {pdi: 1}, priority: ['paragraph', 'table', 'image', 'si_table'],
       conflicts: [{field: 'pdi', sample: 'LNP-1', paper_value: 0.12, paper_source: 'paragraph', si_value: 0.28, si_source: 'si_table'}],
       unassigned: [{field: 'size_nm', sample_in_si: 'Formulation Q', value: 77, document: 'P__si'}],
       errors: []},
};
check('LNP-1 has no SI value', U.rowHasSI(d, d.rows[0]), false);
check('LNP-2 has an SI value', U.rowHasSI(d, d.rows[1]), true);
const cells = U.siCells(d);
check('exactly one SI cell', cells.length, 1);
check('it is LNP-2 / pdi', [cells[0].row.formulation, cells[0].col], ['LNP-2', 'pdi']);

console.log('\n4. the card');
const card = U.siCard(d);
const t = text(card);
check('names the SI document', t.includes('P__si'), true);
check('says what was filled', t.includes('pdi +1'), true);
check('lists the SI cell', t.includes('SI Table S1'), true);
check('shows the disagreement', t.includes('The SI and the article disagree (1)'), true);
check('shows the unassigned name', t.includes('Formulation Q'), true);
check('no card when there is no SI at all',
      U.siCard({columns: [], rows: [], trace: {}, si: null}), null);

console.log('\n5. the banner');
check('banner names the kind', text(U.siBanner(siT)).includes('SI table'), true);
check('banner says it is not from the article', text(U.siBanner(siT)).includes('NOT from the article'), true);

console.log('\n' + (fail ? fail + ' FAILED' : 'ALL TESTS PASSED'));
process.exit(fail ? 1 : 0);
