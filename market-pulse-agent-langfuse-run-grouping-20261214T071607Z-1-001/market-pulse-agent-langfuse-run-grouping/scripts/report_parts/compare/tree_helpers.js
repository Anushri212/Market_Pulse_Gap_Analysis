// ---- filter tree for Compare Products ---------------------------------------------------------
// Competitor: Line type > Competitor > Offer scope > Category > Product type
// Omantel:    Line type > Offer scope > Category > Product type
const TREE_LEVELS = {
  competitor: ['line', 'op', 'scope', 'cat', 'ptype'],
  omantel: ['line', 'scope', 'cat', 'ptype']
};
const TREE_TITLE = { line: 'Line type', op: 'Competitor', scope: 'Offer scope', cat: 'Category', ptype: 'Product type' };
function treeVal(p, k) {
  if (k === 'line') return p.line;
  if (k === 'op') return p.operator;
  if (k === 'scope') return p.scope;
  if (k === 'cat') return p.cat;
  return p.ptype;
}
function treeLabel(k, v) {
  if (k === 'line') { const hit = CAT_LINES.find(x => x[0] === v); return hit ? hit[1] : v; }
  if (k === 'op') return v;
  return catHuman(v);
}
function catAllProducts() {
  return catLines().filter(l => !l.missing).reduce((acc, l) => acc.concat(catProducts(l)), []);
}
function byOperatorThenName(a, b) {
  const ao = a.kind === 'omantel' ? 0 : 1, bo = b.kind === 'omantel' ? 0 : 1;
  return ao - bo || a.operator.localeCompare(b.operator) || a.plan.localeCompare(b.plan, undefined, { numeric: true });
}

const TREE_ALL = ['line', 'op', 'scope', 'cat', 'ptype'];

