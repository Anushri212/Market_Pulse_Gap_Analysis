// ---- product catalogue (window.MP_CATALOGUE, written by tools/compare_catalogue.py) -------------
// One entry per line type; each has its own columns, so everything below is header-driven.
const CAT_LINES = [['prepaid', 'Prepaid'], ['postpaid', 'Postpaid'], ['home_internet', 'Home Broadband']];
const CAT_LINE_ALIAS = { hbb: 'home_internet', home_broadband: 'home_internet', broadband: 'home_internet', fixed: 'home_internet' };
function catLineKey(k) { const s = String(k || '').toLowerCase(); return CAT_LINE_ALIAS[s] || s; }
function catLines() {
  const c = (typeof window !== 'undefined' && window.MP_CATALOGUE) || null;
  const lines = (c && Array.isArray(c.lines)) ? c.lines : [];
  return CAT_LINES.map(([key, label]) => lines.find(l => catLineKey(l.key) === key) || { key: key, label: label, columns: [], rows: [], roles: {}, filters: [], constants: [], groups: [], missing: true });
}
function catBlank(v) { return v === null || v === undefined || (typeof v === 'string' && !v.trim()); }
function catHuman(v) {
  // snake_case codes from the catalogue (e.g. data_voice_combo) read better as words
  return typeof v === 'string' && /^[a-z0-9]+(_[a-z0-9]+)+$/.test(v) ? titleCase(v) : v;
}
function catText(col, v) {
  if (catBlank(v)) return '—';
  if (typeof v === 'number') return num(v, 2);
  const s = String(catHuman(v)).trim();
  if (col && col.long && s.indexOf(';') !== -1) return s.split(';').map(x => x.trim()).filter(Boolean).map(x => '• ' + x).join('\n');
  return s;
}
function catOperatorName(v) {
  const s = String(v || '').trim();
  if (!s) return '—';
  const base = opBase(s);
  return base === s && s === s.toLowerCase() ? s.charAt(0).toUpperCase() + s.slice(1) : base;
}
function catProducts(line) {
  if (line.__products) return line.__products;
  const cols = line.columns || [], roles = line.roles || {};
  const ix = k => cols.findIndex(c => c.key === k);
  const iOp = ix(roles.operator), iName = ix(roles.name), iId = ix(roles.id), iType = ix(roles.type);
  const iPrice = ix(roles.price), iVal = ix(roles.validity);
  const iScope = ix(roles.scope), iCat = ix(roles.type), iPtype = ix(roles.ptype);
  const seen = {};
  const list = (line.rows || []).map((vals, n) => {
    const raw = {};
    cols.forEach((c, i) => { raw[c.key] = vals[i]; });
    let id = iId !== -1 && !catBlank(vals[iId]) ? String(vals[iId]) : 'row' + n;
    if (seen[id]) id = id + '#' + n;
    seen[id] = 1;
    const operator = iOp !== -1 ? catOperatorName(vals[iOp]) : '—';
    const plan = iName !== -1 && !catBlank(vals[iName]) ? String(vals[iName]) : 'Product ' + (n + 1);
    const meta = [operator];
    if (iType !== -1 && !catBlank(vals[iType])) meta.push(String(catHuman(vals[iType])));
    if (iPrice !== -1 && !catBlank(vals[iPrice])) meta.push(catText(cols[iPrice], vals[iPrice]) + ' OMR');
    if (iVal !== -1 && !catBlank(vals[iVal])) meta.push(catText(cols[iVal], vals[iVal]) + (vals[iVal] === 1 ? ' day' : ' days'));
    return {
      id: line.key + ':' + id, rawId: iId !== -1 ? vals[iId] : null, line: line.key, lineLabel: line.label,
      scope: iScope !== -1 && !catBlank(vals[iScope]) ? String(vals[iScope]) : 'Not specified',
      cat: iCat !== -1 && !catBlank(vals[iCat]) ? String(vals[iCat]) : 'Not specified',
      ptype: iPtype !== -1 && !catBlank(vals[iPtype]) ? String(vals[iPtype]) : 'Not specified',
      kind: operator.toLowerCase() === 'omantel' ? 'omantel' : 'competitor',
      operator: operator, plan: plan, meta: meta.join(' · '), values: vals, raw: raw,
      hay: vals.filter(v => !catBlank(v)).join(' ').toLowerCase()
    };
  });
  // Omantel first, then operator, then name — the order people scan a portfolio in
  list.sort((a, b) => (a.kind === b.kind ? 0 : a.kind === 'omantel' ? -1 : 1) || a.operator.localeCompare(b.operator) || a.plan.localeCompare(b.plan, undefined, { numeric: true }));
  Object.defineProperty(line, '__products', { value: list, enumerable: false });
  return list;
}
function catNormName(s) { return String(s || '').toLowerCase().replace(/[^a-z0-9]+/g, ''); }
// Plan Analysis rows -> catalogue product (by plan id, else operator + plan name)
function catProductForRecord(r) {
  const line = catLines().find(l => l.key === catLineKey(r.category));
  if (!line || line.missing) return null;
  const prods = catProducts(line);
  const pid = r.competitor_plan_id ? String(r.competitor_plan_id) : '';
  return (pid && prods.find(p => p.rawId !== null && String(p.rawId) === pid)) ||
    prods.find(p => catNormName(p.plan) === catNormName(r.competitor_plan) && catNormName(p.operator) === catNormName(opBase(r.competitor))) || null;
}

