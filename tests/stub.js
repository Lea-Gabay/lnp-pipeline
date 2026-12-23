// minimal DOM/app stubs so the review-app helpers can be exercised in node
global.h = function (tag, attrs, ...kids) {
  const el = {tag, attrs: attrs || {}, kids: [], style: {},
    append(...xs) { this.kids.push(...xs.flat(9).filter(Boolean)); return this; },
    replaceChildren(...xs) { this.kids = xs.flat(9).filter(Boolean); return this; }};
  el.append(...kids);
  return el;
};
global.S = {base: 'P', merged: {cache: {}, cell: null, sel: null}};
global.$ = () => ({replaceChildren() {}});
global.document = {head: {append() {}}, querySelectorAll: () => [], querySelector: () => null};
global.isEmpty = v => v === null || v === undefined || v === '';
// walk a stub element tree and collect its text
global.text = function t(el) {
  if (el === null || el === undefined || el === false) return '';
  if (typeof el === 'string' || typeof el === 'number') return String(el);
  if (Array.isArray(el)) return el.map(t).join(' ');
  return (el.kids || []).map(t).join(' ');
};
