"""Convert the "Market Intelligence Hub" design export into the business-report template.

The design (``my_updates/Market_Intelligence_Hub_V1.0.2.html``) is a self-contained,
bundled page: a gzip/base64 resource manifest (React, fonts, icons, the 6D design
system, the Oman map) plus a page template. It shipped with a frozen sample dataset
and several MOCK data files. This script:

1. drops the frozen sample dataset (``window.MP_DATA``) and injects the report's
   data placeholder ``/*__MARKET_PULSE_DATA__*/null`` instead, so
   ``services/business_report_service.render_report_html`` fills it per run;
2. drops the MOCK operator portfolio / region estimate / base composition and the
   empty customer-base feed -- the report never shows invented numbers. The
   customer-base feed is re-exposed as ``window.MP_CUSTOMER_BASE``, filled from
   ``MP_DATA.customer_base`` when that data is supplied;
3. patches the page logic so it also reads the workbook-method dataset (dynamic
   parameters instead of the fixed legacy metric list, pairing rule instead of a
   similarity %, home internet, real Omantel portfolio counts).

Every patch must match exactly once, so a changed design fails loudly instead of
silently producing a half-working report. Re-run after a new design version:

    python scripts/build_report_template.py [design.html] [-o scripts/report_template.html]
"""

from __future__ import annotations

import argparse
import base64
import gzip
import json
import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DESIGN = REPO_ROOT / "my_updates" / "Market_Intelligence_Hub_V1.0.2.html"
DEFAULT_OUTPUT = REPO_ROOT / "scripts" / "report_template.html"

DATA_MARKER = "/*__MARKET_PULSE_DATA__*/null"

# Runs in the outer document before the bundle loader; ``window`` survives the
# loader's document swap, so the page logic sees both globals on first render.
DATA_SCRIPT = (
    "<script>window.MP_DATA = " + DATA_MARKER + ";\n"
    "window.MP_CUSTOMER_BASE = (window.MP_DATA && window.MP_DATA.customer_base) || null;\n"
    "window.MP_CATALOGUE = (window.MP_DATA && window.MP_DATA.catalogue) || null;</script>\n"
)

# Resources whose content starts with one of these are removed from the bundle.
DROPPED_RESOURCES = {
    "window.MP_DATA": "frozen sample dataset",
    "/* Customer-base feed": "empty customer-base feed (now from MP_DATA.customer_base)",
    "/* MOCK operator portfolio": "mock operator counts / region estimate / base composition",
}

# (description, old, new) applied to the page template; each old must occur once.
PATCHES: list[tuple[str, str, str]] = [
    (
        "workbook flag + role-aware plan category",
        "function planCat(r) {\n",
        "const WB = !!(((typeof window !== 'undefined' && window.MP_DATA) || {}).parameters);\n"
        "function planCat(r) {\n"
        "  const role = String(r.plan_role || r.role || '').toUpperCase();\n"
        "  if (role === 'ADDON') return 'ADDON';\n"
        "  if (role === 'MASTER' || role === 'BASE_PLAN' || role === 'MAIN_PLAN' || WB) return 'MAIN_PLAN';\n",
    ),
    (
        "operator names match the operator list regardless of case ('ooredoo' -> 'Ooredoo')",
        "function opBase(name) { return String(name || '').replace(/\\s*·\\s*(ATL|BTL)$/, ''); }",
        "function opBase(name) {\n"
        "  const base = String(name || '').replace(/\\s*·\\s*(ATL|BTL)$/i, '').trim();\n"
        "  const key = base.toLowerCase().replace(/[\\s_-]+/g, '');\n"
        "  const known = Object.keys(OP_BRAND).find(k => k.toLowerCase().replace(/[\\s_-]+/g, '') === key);\n"
        "  return known || base;\n"
        "}",
    ),
    (
        "metric list from the dataset's parameters (workbook) or the legacy list",
        "const METRICS = [\n",
        "const LEGACY_METRICS = [\n",
    ),
    (
        "dynamic METRICS + plain-language fallbacks for workbook parameters",
        "function titleCase(s) {\n",
        "function shortLabel(s) { let p = null; s = String(s || ''); while (p !== s) { p = s; s = s.replace(/\\s*\\([^()]*\\)\\s*$/, ''); } return s.trim(); }\n"
        "const METRICS = (function () {\n"
        "  const d = (typeof window !== 'undefined' && window.MP_DATA) || {};\n"
        "  if (!d.parameters) return LEGACY_METRICS;\n"
        "  const seen = {}, out = [];\n"
        "  Object.keys(d.parameters).forEach(function (cat) { (d.parameters[cat] || []).forEach(function (p) {\n"
        "    if (!p || !p.key || seen[p.key]) return; seen[p.key] = 1;\n"
        "    const unit = (String(p.label || '').match(/\\(([^()]{1,8})\\)\\s*$/) || [])[1];\n"
        "    out.push({ key: p.key, label: shortLabel(p.label) || p.key, better: p.better_if === 'lower' ? 'low' : 'high', unit: unit ? ' ' + unit : '' });\n"
        "  }); });\n"
        "  return out.length ? out : LEGACY_METRICS;\n"
        "})();\n"
        "function metricKeysFor(r) {\n"
        "  const g = r.metric_gaps || {};\n"
        "  if (!WB) return ['price', 'data', 'voice', 'validity', 'sms', 'idd', 'social_data', 'roaming'];\n"
        "  return Object.keys(g).filter(function (k) { return g[k] && g[k].scored !== false; });\n"
        "}\n"
        "function metricsFor(r) { const g = r.metric_gaps || {}; return WB ? METRICS.filter(function (m) { return g[m.key]; }) : METRICS; }\n"
        "function simText(r) {\n"
        "  if (typeof r.similarity_score === 'number') return num(r.similarity_score * 100, 1) + '%';\n"
        "  return r.pairing_confidence ? titleCase(r.pairing_confidence) : '—';\n"
        "}\n"
        "function titleCase(s) {\n",
    ),
    (
        "fill plain-language maps for workbook parameter keys",
        "function plainVal(k, v) {\n",
        "METRICS.forEach(function (m) {\n"
        "  if (!(m.key in PLAIN_UNIT)) PLAIN_UNIT[m.key] = m.unit || '';\n"
        "  if (!(m.key in PLAIN_SAME)) PLAIN_SAME[m.key] = String(m.label).toLowerCase();\n"
        "  if (!(m.key in PLAIN_WIN)) PLAIN_WIN[m.key] = (m.better === 'low' ? 'Lower ' : 'Better ') + String(m.label).toLowerCase();\n"
        "});\n"
        "function plainVal(k, v) {\n",
    ),
    (
        "plain-language summary iterates the record's own scored metrics",
        "  ['price', 'data', 'voice', 'validity', 'sms', 'idd', 'social_data', 'roaming'].forEach(k => {\n",
        "  metricKeysFor(r).forEach(k => {\n",
    ),
    (
        "similarity filter ignores rule-paired (no similarity) records",
        "      if ((r.similarity_score || 0) * 100 < f.minSim) return false;\n"
        "      if ((r.risk_score || 0) < f.minRisk) return false;\n",
        "      if (typeof r.similarity_score === 'number' && r.similarity_score * 100 < f.minSim) return false;\n"
        "      if ((r.risk_score || 0) < f.minRisk) return false;\n",
    ),
    (
        "competitor entity carries the pairing rule",
        "        benComp: r.competitor_extra_benefits, benOman: r.omantel_extra_benefits\n      };\n    });\n",
        "        benComp: r.competitor_extra_benefits, benOman: r.omantel_extra_benefits,\n"
        "        pairing: r.pairing_rule, pairConf: r.pairing_confidence\n      };\n    });\n",
    ),
    (
        "compare: pairing rule row in workbook mode",
        "    idRows.push({ label: 'Match similarity', cells:",
        "    if (WB) idRows.push({ label: 'Pairing rule', cells: ents.map(e => cell(e.kind === 'omantel' ? 'Omantel product' : titleCase(e.pairConf || 'Not paired'), e.pairing || '')) });\n"
        "    else idRows.push({ label: 'Match similarity', cells:",
    ),
    (
        "compare: only metrics that any selected product has",
        "    const metricRows = METRICS.map(m => {\n",
        "    const metricRows = METRICS.filter(m => ents.some(e => { const p = (e.metrics || {})[m.key] || {}; return (p.value !== null && p.value !== undefined) || (p.counter !== null && p.counter !== undefined); })).map(m => {\n",
    ),
    (
        "plan table: pairing column header in workbook mode",
        "      { key: 'similarity_score', label: 'Similarity', align: 'right' },\n",
        "      { key: WB ? 'pairing_confidence' : 'similarity_score', label: WB ? 'Pairing' : 'Similarity', align: 'right' },\n",
    ),
    (
        "plan table (data-table columns): pairing column header in workbook mode",
        "      { key: 'similarity', label: 'Similarity' },\n",
        "      { key: 'similarity', label: WB ? 'Pairing' : 'Similarity' },\n",
    ),
    (
        "plan table: similarity or pairing confidence",
        "issue: titleCase(r.primary_attention_area), similarity: num((r.similarity_score || 0) * 100, 1) + '%',",
        "issue: r.primary_attention_label ? titleCase(r.primary_attention_label) : titleCase(r.primary_attention_area), similarity: simText(r),",
    ),
    (
        "plan detail: the record's own metrics, readable labels",
        "        metrics: METRICS.map(m => {\n"
        "          const g = (r.metric_gaps || {})[m.key] || {};\n"
        "          const t = TONE[POS_TONE[g.position] || 'neutral'];\n"
        "          return {\n"
        "            metric: titleCase(m.key),",
        "        metrics: metricsFor(r).map(m => {\n"
        "          const g = (r.metric_gaps || {})[m.key] || {};\n"
        "          const t = TONE[POS_TONE[g.position] || 'neutral'];\n"
        "          return {\n"
        "            metric: WB ? (g.short_label || m.label) : titleCase(m.key),",
    ),
    (
        "decisions: similarity only when it exists",
        "meta: c.competitor + ' · ' + num((c.similarity_score || 0) * 100, 1) + '% similar · risk ' + num(c.risk_score)",
        "meta: c.competitor + ' · ' + (typeof c.similarity_score === 'number' ? num(c.similarity_score * 100, 1) + '% similar · ' : '') + 'risk ' + num(c.risk_score)",
    ),
    (
        "gaps: no-match similarity filter ignores records without a similarity",
        "      if ((r.similarity_score || 0) * 100 < f.minSim) return false;\n      if (f.q) {\n"
        "        const hay = ((r.competitor_plan || '') + ' ' + (r.omantel_match || '')",
        "      if (typeof r.similarity_score === 'number' && r.similarity_score * 100 < f.minSim) return false;\n      if (f.q) {\n"
        "        const hay = ((r.competitor_plan || '') + ' ' + (r.omantel_match || '')",
    ),
    (
        "gaps: closest Omantel plan without a fake 0% similarity",
        "closest: r.omantel_match ? r.omantel_match + ' (' + num((r.similarity_score || 0) * 100, 1) + '% similar)' : 'None found',",
        "closest: r.omantel_match ? r.omantel_match + (typeof r.similarity_score === 'number' ? ' (' + num(r.similarity_score * 100, 1) + '% similar)' : '') : 'None found',",
    ),
    (
        "operators: real Omantel catalog counts, no mock counts",
        "    const opMock = ((typeof window !== 'undefined' && window.MP_OPERATOR_MOCK) || {}).operators || {};\n",
        "    const opMock = { Omantel: d.omantel_portfolio || {} };\n",
    ),
    (
        "operators: status wording without mock estimates",
        "      : name === 'Omantel' ? { status: 'Catalog · split est.', bg: TONE.info.bg, fg: TONE.info.fg }\n"
        "      : { status: 'Mock estimate', bg: TONE.warn.bg, fg: TONE.warn.fg };\n",
        "      : name === 'Omantel' ? { status: d.omantel_portfolio ? 'Catalog' : 'Catalog · no split', bg: TONE.info.bg, fg: TONE.info.fg }\n"
        "      : { status: 'Not in this run', bg: TONE.neutral.bg, fg: TONE.neutral.fg };\n",
    ),
    (
        "portfolio breakdown: live home-internet counts; Omantel counts are real",
        "      if (liveScope[op + '|' + ch] && line !== 'hbb') {\n"
        "        const seen = {};\n"
        "        filtered.forEach(r => { if (opBase(r.competitor) === op && scopeOf(r) === ch && r.category === line && planCat(r) === cat) seen[r.competitor_plan_id || r.competitor_plan] = 1; });\n"
        "        return { v: Object.keys(seen).length, mock: false };\n"
        "      }\n"
        "      const m = (opMock[op] || {})[line + '|' + cat + '|' + ch];\n"
        "      return { v: typeof m === 'number' ? m : 0, mock: true };\n",
        "      if (liveScope[op + '|' + ch] && (line !== 'hbb' || WB)) {\n"
        "        const recCat = line === 'hbb' ? 'home_internet' : line;\n"
        "        const seen = {};\n"
        "        filtered.forEach(r => { if (opBase(r.competitor) === op && scopeOf(r) === ch && r.category === recCat && planCat(r) === cat) seen[r.competitor_plan_id || r.competitor_plan] = 1; });\n"
        "        return { v: Object.keys(seen).length, mock: false };\n"
        "      }\n"
        "      const m = (opMock[op] || {})[line + '|' + cat + '|' + ch];\n"
        "      return { v: typeof m === 'number' ? m : 0, mock: typeof m !== 'number' };\n",
    ),
    (
        "operators: note for operators without data",
        "          : 'Placeholder — not yet scraped',\n",
        "          : 'No data for this operator in this run',\n",
    ),
    (
        "operators: bar tooltip wording",
        "label: s.label + ' · ' + s.v + (s.mock ? ' (mock)' : '')",
        "label: s.label + ' · ' + s.v + (s.mock ? ' (no data)' : '')",
    ),
    (
        "operators: takeaway without mock wording",
        "(mvnoN ? '; ' + mvnoN + (mvnoN === 1 ? ' MVNO is a placeholder' : ' MVNOs are placeholders') + ' on mock estimates until scraped.' : '.');",
        "(mvnoN ? '; ' + mvnoN + (mvnoN === 1 ? ' MVNO has' : ' MVNOs have') + ' no data in this run.' : '.');",
    ),
    (
        "competitor cards: home internet count",
        "+ pre + ' prepaid / ' + post + ' postpaid',",
        "+ pre + ' prepaid / ' + post + ' postpaid' + (s.recs.some(r => r.category === 'home_internet') ? ' / ' + s.recs.filter(r => r.category === 'home_internet').length + ' home internet' : ''),",
    ),
    (
        "breakdown table: home internet row",
        "      bdRow('Postpaid plans', r => r.category === 'postpaid')\n    ]",
        "      bdRow('Postpaid plans', r => r.category === 'postpaid')\n"
        "    ].concat(filtered.some(r => r.category === 'home_internet') ? [bdRow('Home internet plans', r => r.category === 'home_internet')] : [])",
    ),
    (
        "customer base map: no estimated badge when there is nothing to show",
        "      mapEstimated: mapEstimated,\n",
        "      mapEstimated: mapEstimated && mapRegions.length > 0,\n",
    ),
    (
        "customer base map: note without the population estimate",
        "mapNote: mapEstimated ? 'Estimated: customers spread by approximate public population share per governorate. Connect the subscriber feed for the real split.' : 'From the customer-base feed.',",
        "mapNote: mapEstimated ? 'No regional split in this report. Supply the customer-base data (customer_base) to show where subscribers are.' : 'From the customer-base feed.',",
    ),
    (
        "customer base: point at this project's demographics file",
        "data/customer-base.js</code> is populated from the subscriber warehouse — the file documents the expected shape.",
        "data/omantel/CUSTOMER_BASE.json</code> is supplied from the subscriber warehouse — docs/report_data_inputs.md documents the expected shape.",
    ),
    (
        "legend: operators chart",
        "Faded bar = mock estimate",
        "Faded bar = no data in this run",
    ),
    (
        "legend: portfolio breakdown",
        "<em>Italic</em> with a hollow ring = mock estimate from public information",
        "<em>Italic</em> with a hollow ring = no data in this run",
    ),
    (
        "legend: portfolio breakdown live wording",
        "Upright = live scrape",
        "Upright = from this run's data",
    ),
]

# --- Plan detail "Score comparison" (the gap workbook's per-pair sheet layout) ---------------
# Every value comes from the run's stored record: metric_gaps (values, advantage, share, points,
# position, and for newer runs delta / status) plus the pair's score, threat, exposure and risk.
# Older runs without delta / status get them derived with the scoring code's own rules.
_SHEET_JS = r"""const SHEET_STATUS = {
  ahead: { text: '▲ Ahead', tone: 'good' }, behind: { text: '▼ Behind', tone: 'bad' },
  par: { text: '● Par', tone: 'neutral' }, nl: { text: 'Not listed', tone: 'neutral' }
};
const SHEET_FROM_POSITION = { OMANTEL_ADVANTAGE: 'ahead', COMPETITOR_ADVANTAGE: 'behind', BALANCED: 'par', PARITY: 'par', NOT_SCORED: 'nl' };
const SHEET_CARD_EMPTY = { value: '', fg: 'inherit', pill: '', pillBg: 'transparent', pillFg: 'inherit', sub: '' };
const SHEET_EMPTY = {
  show: false, legacy: true, title: '', omantelHead: '', rivalHead: '', omantelDot: 'transparent', rivalDot: 'transparent',
  rows: [], total: '', totalFg: 'inherit', score: SHEET_CARD_EMPTY, risk: SHEET_CARD_EMPTY, note: ''
};
function sheetNum(n, dg) {
  if (typeof n !== 'number' || !isFinite(n)) return '—';
  const t = Number(Math.abs(n).toFixed(dg)).toLocaleString(undefined, { maximumFractionDigits: dg });
  return (n < 0 && Number(t.replace(/,/g, '')) !== 0 ? '−' : '') + t;
}
function sheetSigned(n, dg) {
  const t = sheetNum(n, dg);
  return typeof n === 'number' && Number(n.toFixed(dg)) > 0 ? '+' + t : t;
}
function sheetValue(v) {
  if (v === null || v === undefined || v === '') return '—';
  return typeof v === 'number' ? sheetNum(v, 2) : String(v);
}
function sheetStatus(g, s) {
  if (g.status && SHEET_STATUS[g.status]) return g.status;
  if (SHEET_FROM_POSITION[g.position]) return SHEET_FROM_POSITION[g.position];
  if (typeof g.advantage !== 'number' || !s) return '';
  return Math.abs(g.advantage) <= s.par_band ? 'par' : (g.advantage > 0 ? 'ahead' : 'behind');
}
function sheetDelta(g) {
  if (Object.prototype.hasOwnProperty.call(g, 'delta')) return g.delta;
  if (g.better_if === 'better' || g.better_if === 'shorter') return null;
  return typeof g.omantel === 'number' && typeof g.competitor === 'number' ? g.omantel - g.competitor : null;
}
function sheetSignFg(n) {
  if (typeof n !== 'number' || Math.abs(n) < 0.005) return 'var(--ink-600)';
  return n > 0 ? 'var(--success)' : 'var(--danger)';
}
function scoreSheet(r) {
  const gaps = r.metric_gaps || {};
  const keys = Object.keys(gaps);
  if (!WB || !keys.length || !keys.every(k => gaps[k] && typeof gaps[k].points === 'number')) return SHEET_EMPTY;
  const d = (typeof window !== 'undefined' && window.MP_DATA) || {};
  const s = (d.scoring || {})[r.category] || null;
  const rival = opBase(r.competitor) || 'Competitor';
  const maxPts = Math.max.apply(null, [0.01].concat(keys.map(k => Math.abs(gaps[k].points || 0))));
  const rows = keys.map((k, i) => {
    const g = gaps[k];
    const st = sheetStatus(g, s);
    const t = TONE[(SHEET_STATUS[st] || {}).tone || 'neutral'];
    const info = g.scored === false;
    const pts = g.points;
    return {
      label: g.label || k,
      oman: sheetValue(g.omantel), comp: sheetValue(g.competitor),
      delta: sheetNum(sheetDelta(g), 2),
      status: st ? SHEET_STATUS[st].text : '', stBg: st ? t.bg : 'transparent', stFg: st ? t.fg : 'inherit',
      adv: typeof g.advantage === 'number' ? sheetSigned(g.advantage * 100, 1) + '%' : '—',
      share: typeof g.share_pct === 'number' ? sheetNum(g.share_pct, 1) + '%' : '—',
      points: info ? '—' : sheetSigned(pts, 2), ptsFg: info ? 'var(--ink-400)' : sheetSignFg(pts),
      barW: info ? '0px' : Math.round(Math.abs(pts) / maxPts * 44) + 'px',
      barBg: sheetSignFg(pts),
      fstyle: info ? 'italic' : 'normal', labelFg: info ? 'var(--ink-600)' : 'var(--ink-900)',
      rowBg: i % 2 ? 'var(--surface-50)' : 'var(--surface-0)'
    };
  });
  const posTone = TONE[POS_TONE[r.overall_position] || 'neutral'];
  const pos = ({ OMANTEL_ADVANTAGE: 'Omantel ahead', COMPETITOR_ADVANTAGE: rival + ' ahead' })[r.overall_position] || 'Balanced';
  const lvl = r.risk_level;
  const riskTone = TONE[RISK_TONE[lvl] || 'neutral'];
  const hasRisk = typeof r.risk_score === 'number';
  const score = {
    value: sheetSigned(r.commercial_position_score, 1), fg: sheetSignFg(r.commercial_position_score),
    pill: pos, pillBg: posTone.bg, pillFg: posTone.fg,
    sub: 'Sum of all points · scale −100 to +100' + (s ? ' · beyond ±' + s.position_threshold + ' one side is ahead' : '')
  };
  const risk = {
    value: hasRisk ? sheetNum(r.risk_score, 1) : '—', fg: hasRisk ? riskTone.fg : 'var(--ink-400)',
    pill: lvl || 'Not scored', pillBg: riskTone.bg, pillFg: riskTone.fg,
    sub: hasRisk
      ? (s ? 'LOW below ' + s.risk_medium_from + ' · MEDIUM from ' + s.risk_medium_from + ' · HIGH from ' + s.risk_high_from : '')
      : 'No usage data for this Omantel plan'
  };
  const note = 'Advantage = (Omantel − ' + rival + ') ÷ the bigger of the two (price reversed: cheaper wins; Unlimited beats any number). '
    + 'Points = advantage × share × 100; Share = weight ÷ total scored weight. '
    + 'Risk combines how far Omantel is behind with how many customers and how much revenue the Omantel plan has.';
  return {
    show: true, legacy: false, title: (r.omantel_plan || '—') + ' vs ' + (r.competitor_plan || '—'),
    omantelHead: 'Omantel', rivalHead: rival, omantelDot: opColor('Omantel'), rivalDot: opColor(rival),
    rows: rows, total: sheetSigned(r.commercial_position_score, 1), totalFg: sheetSignFg(r.commercial_position_score),
    score: score, risk: risk, note: note
  };
}
"""

_TH = '<sc-raw-th style="text-align:{a};padding:9px 12px;border-bottom:1px solid var(--line-200);background:var(--surface-50);color:var(--ink-600);font-size:11px;font-weight:600;white-space:nowrap">{t}</sc-raw-th>'
_TD = '<sc-raw-td style="padding:8px 12px;border-bottom:1px solid var(--line-100);text-align:{a};font-variant-numeric:tabular-nums;{x}">{t}</sc-raw-td>'
_DOT = '<span style="display:inline-flex;align-items:center;gap:6px;justify-content:flex-end"><span style="width:8px;height:8px;border-radius:50%;background:{c}"></span>{t}</span>'
_CARD = (
    '              <div style="flex:1 1 240px;min-width:0;border:1px solid var(--line-100);border-radius:10px;padding:14px 16px;background:var(--surface-0);box-shadow:0 1px 3px rgba(18,32,63,0.06)">\n'
    '                <div style="font-size:10px;letter-spacing:0.06em;text-transform:uppercase;font-weight:600;color:var(--ink-400)">{label}</div>\n'
    '                <div style="display:flex;align-items:center;gap:10px;margin-top:6px;flex-wrap:wrap">\n'
    '                  <span style="font-size:28px;line-height:34px;font-weight:700;color:{{{{ detail.sheet.{k}.fg }}}};font-variant-numeric:tabular-nums">{{{{ detail.sheet.{k}.value }}}}</span>\n'
    '                  <span style="font-size:11px;font-weight:600;padding:2px 10px;border-radius:var(--radius-pill);background:{{{{ detail.sheet.{k}.pillBg }}}};color:{{{{ detail.sheet.{k}.pillFg }}}};white-space:nowrap">{{{{ detail.sheet.{k}.pill }}}}</span>\n'
    '                </div>\n'
    '                <div style="font-size:11px;color:var(--ink-600);margin-top:4px;line-height:15px">{{{{ detail.sheet.{k}.sub }}}}</div>\n'
    '              </div>\n'
)
_SHEET_MARKUP = (
    '          <sc-if value="{{ detail.sheet.show }}" hint-placeholder-val="{{ false }}">\n'
    '          <div>\n'
    '            <h4 style="margin:0 0 4px;font-size:10px;letter-spacing:0.04em;text-transform:uppercase;font-weight:600;color:var(--ink-400)">Score comparison</h4>\n'
    '            <div style="margin:0 0 10px;font-size:14px;font-weight:600;color:var(--ink-900)">{{ detail.sheet.title }}</div>\n'
    '            <div style="overflow-x:auto;border:1px solid var(--line-100);border-radius:10px">\n'
    '            <sc-raw-table style="width:100%;border-collapse:collapse;font-size:12px">\n'
    '              <sc-raw-thead>\n                <sc-raw-tr>\n'
    + "".join(
        "                  " + _TH.format(a=a, t=t) + "\n"
        for a, t in (
            ("left", "Parameter"),
            ("right", _DOT.format(c="{{ detail.sheet.omantelDot }}", t="{{ detail.sheet.omantelHead }}")),
            ("right", _DOT.format(c="{{ detail.sheet.rivalDot }}", t="{{ detail.sheet.rivalHead }}")),
            ("right", "Δ (Omantel − rival)"), ("left", "Status"),
            ("right", "Advantage"), ("right", "Share"), ("right", "Points"),
        )
    )
    + '                </sc-raw-tr>\n              </sc-raw-thead>\n'
    '              <sc-raw-tbody>\n'
    '                <sc-for list="{{ detail.sheet.rows }}" as="q" hint-placeholder-count="0">\n'
    '                  <sc-raw-tr style="background:{{ q.rowBg }}">\n'
    + "".join(
        "                    " + _TD.format(a=a, x=x, t=t) + "\n"
        for a, x, t in (
            ("left", "color:{{ q.labelFg }};font-style:{{ q.fstyle }}", "{{ q.label }}"),
            ("right", "color:var(--ink-900);font-weight:600", "{{ q.oman }}"),
            ("right", "color:var(--ink-900);font-weight:600", "{{ q.comp }}"),
            ("right", "color:var(--ink-700)", "{{ q.delta }}"),
            ("left", "white-space:nowrap", '<span style="font-size:10px;font-weight:600;padding:2px 9px;border-radius:var(--radius-pill);background:{{ q.stBg }};color:{{ q.stFg }};white-space:nowrap">{{ q.status }}</span>'),
            ("right", "color:var(--ink-700)", "{{ q.adv }}"),
            ("right", "color:var(--ink-600)", "{{ q.share }}"),
            ("right", "white-space:nowrap",
             '<span style="display:inline-flex;align-items:center;justify-content:flex-end;gap:8px">'
             '<span style="display:inline-block;width:{{ q.barW }};height:6px;border-radius:3px;background:{{ q.barBg }};opacity:0.55"></span>'
             '<span style="min-width:44px;text-align:right;font-weight:600;color:{{ q.ptsFg }}">{{ q.points }}</span></span>'),
        )
    )
    + '                  </sc-raw-tr>\n                </sc-for>\n'
    '                <sc-raw-tr style="background:var(--surface-50)">\n'
    '                  <sc-raw-td colspan="7" style="padding:10px 12px;border-top:1px solid var(--line-200);text-align:right;font-weight:600;color:var(--ink-700)">Total points</sc-raw-td>\n'
    '                  <sc-raw-td style="padding:10px 12px;border-top:1px solid var(--line-200);text-align:right;font-size:13px;font-weight:700;color:{{ detail.sheet.totalFg }};font-variant-numeric:tabular-nums">{{ detail.sheet.total }}</sc-raw-td>\n'
    '                </sc-raw-tr>\n'
    '              </sc-raw-tbody>\n            </sc-raw-table>\n            </div>\n'
    '            <div style="display:flex;gap:12px;flex-wrap:wrap;margin-top:12px">\n'
    + _CARD.format(label="Score", k="score")
    + _CARD.format(label="Risk", k="risk")
    + '            </div>\n'
    '            <p style="margin:10px 0 0;font-size:11px;line-height:16px;color:var(--ink-600)">{{ detail.sheet.note }}</p>\n'
    '          </div>\n'
    '          </sc-if>\n'
)
_SIDE_BY_SIDE_OPEN = (
    '          <div>\n'
    '            <h4 style="margin:0 0 8px;font-size:10px;letter-spacing:0.04em;text-transform:uppercase;font-weight:600;color:var(--ink-400)">Side by side</h4>\n'
)
_SIDE_BY_SIDE_CLOSE = (
    '{{ m.position }}</span></sc-raw-td>\n                  </sc-raw-tr>\n                </sc-for>\n'
    '              </sc-raw-tbody>\n            </sc-raw-table>\n          </div>\n'
)

PATCHES += [
    (
        "score comparison: helpers that turn a record into the workbook sheet rows",
        "function metricText(v) {",
        _SHEET_JS + "function metricText(v) {",
    ),
    (
        "score comparison: each plan row carries its sheet",
        "        metrics: metricsFor(r).map(m => {\n",
        "        sheet: scoreSheet(r),\n        metrics: metricsFor(r).map(m => {\n",
    ),
    (
        "score comparison: empty sheet while no row is open",
        "detail: planRows.find(r => r.id === this.state.open) || { metrics: [], ",
        "detail: planRows.find(r => r.id === this.state.open) || { sheet: SHEET_EMPTY, metrics: [], ",
    ),
    (
        "score comparison: replaces the side-by-side table (kept only for legacy runs)",
        _SIDE_BY_SIDE_OPEN,
        _SHEET_MARKUP + '          <sc-if value="{{ detail.sheet.legacy }}" hint-placeholder-val="{{ false }}">\n' + _SIDE_BY_SIDE_OPEN,
    ),
    (
        "score comparison: close the legacy wrapper",
        _SIDE_BY_SIDE_CLOSE,
        _SIDE_BY_SIDE_CLOSE + "          </sc-if>\n",
    ),
]

# --- Overview: full scraped competitor counts (d.competitor_portfolio) ---------------------------
# Operators come from the data (config/gap_workbook.yaml data.competitors that have files) plus the
# competitors analysed in the run; an operator without data is not shown.
PATCHES += [
    (
        "operators: names from the competitor data also count as known operators",
        "  const known = Object.keys(OP_BRAND).find(",
        "  const known = Object.keys(OP_BRAND)\n"
        "    .concat(Object.keys(((typeof window !== 'undefined' && window.MP_DATA) || {}).competitor_portfolio || {}))\n"
        "    .find(",
    ),
    (
        "operators: list built from the data, no hard-coded operators",
        "    const OPS = [\n"
        "      { name: 'Omantel', type: 'MNO · Home' }, { name: 'Ooredoo', type: 'MNO' }, { name: 'Vodafone', type: 'MNO' },\n"
        "      { name: 'Friendi', type: 'MVNO' }, { name: 'Renna', type: 'MVNO' }, { name: 'Red Bull', type: 'MVNO' }\n"
        "    ];\n"
        "    const opMock = { Omantel: d.omantel_portfolio || {} };\n"
        "    const liveOps = Array.from(new Set(d.competitors.map(c => opBase(c.name))));\n",
        "    const CPB = {};\n"
        "    Object.keys(d.competitor_portfolio || {}).forEach(k => { CPB[opBase(k)] = d.competitor_portfolio[k]; });\n"
        "    const opMock = { Omantel: d.omantel_portfolio || {} };\n"
        "    const liveOps = Array.from(new Set(d.competitors.map(c => opBase(c.name))));\n"
        "    const OP_TYPE = { Omantel: 'MNO · Home', Ooredoo: 'MNO', Vodafone: 'MNO', Friendi: 'MVNO', Renna: 'MVNO', 'Red Bull': 'MVNO' };\n"
        "    const OPS = ['Omantel'].concat(Array.from(new Set(Object.keys(CPB).concat(liveOps))).filter(n => n !== 'Omantel'))\n"
        "      .map(n => ({ name: n, type: OP_TYPE[n] || 'Competitor' }));\n",
    ),
    (
        "operators: status of a competitor that has data but is not in this run",
        "      : { status: 'Not in this run', bg: TONE.neutral.bg, fg: TONE.neutral.fg };\n",
        "      : CPB[name] ? { status: 'Not analysed in this run', bg: TONE.info.bg, fg: TONE.info.fg }\n"
        "      : { status: 'Not in this run', bg: TONE.neutral.bg, fg: TONE.neutral.fg };\n",
    ),
    (
        "portfolio breakdown: full scraped competitor counts",
        "    const cellOf = (op, line, cat, ch) => {\n",
        "    const cellOf = (op, line, cat, ch) => {\n"
        "      if (CPB[op]) {\n"
        "        const m = CPB[op][line + '|' + cat + '|' + ch];\n"
        "        return { v: typeof m === 'number' ? m : 0, mock: false };\n"
        "      }\n",
    ),
    (
        "operators: card note says the count is the full scraped catalogue",
        "        note: live ? recs.length + ' plans in view · avg risk '",
        "        note: live ? (CPB[o.name] ? 'Full scraped catalogue · ' : '') + recs.length + ' comparisons in view · avg risk '",
    ),
    (
        "operators: card note for a competitor that has data but is not in this run",
        "          : 'No data for this operator in this run',\n",
        "          : CPB[o.name] ? 'Full scraped catalogue · not analysed in this run'\n"
        "          : 'No data for this operator in this run',\n",
    ),
    (
        "operators: bars with data are not faded",
        "      opacity: x.live || x.name === 'Omantel' ? '1' : '0.5',\n",
        "      opacity: x.live || x.name === 'Omantel' || CPB[x.name] ? '1' : '0.5',\n",
    ),
    (
        "operators: takeaway without the MVNO wording",
        "    const mvnoN = bdOps.filter(o => o.type === 'MVNO' && liveOps.indexOf(o.name) === -1).length;\n",
        "    const dataOnly = bdOps.filter(o => o.name !== 'Omantel' && CPB[o.name] && liveOps.indexOf(o.name) === -1).map(o => o.name);\n",
    ),
    (
        "operators: takeaway names the competitors not analysed in this run",
        " catalog' + (mvnoN ? '; ' + mvnoN + (mvnoN === 1 ? ' MVNO has' : ' MVNOs have') + ' no data in this run.' : '.');\n",
        " catalog; competitor counts are their full scraped catalogues'"
        " + (dataOnly.length ? '; ' + dataOnly.join(', ') + ' not analysed in this run.' : '.');\n",
    ),
]


# --- Plan analysis table: "Score" column (the commercial position score shown in the plan detail) ---
PATCHES += [
    (
        "plans table: Score column left of Risk",
        "      { key: 'risk', label: 'Risk' },\n",
        "      { key: 'score', label: 'Score', render: r => React.createElement('span', { style: { color: r.scoreFg, fontWeight: 600, fontVariantNumeric: 'tabular-nums', whiteSpace: 'nowrap' } }, r.score) },\n"
        "      { key: 'risk', label: 'Risk' },\n",
    ),
    (
        "plans table: Score value per row (same text and colour as the Score comparison panel)",
        "        risk: r.risk_score === null || r.risk_score === undefined ? '—' : num(r.risk_score),\n",
        "        score: typeof r.commercial_position_score === 'number' ? sheetSigned(r.commercial_position_score, 1) : '—',\n"
        "        scoreFg: sheetSignFg(r.commercial_position_score),\n"
        "        risk: r.risk_score === null || r.risk_score === undefined ? '—' : num(r.risk_score),\n",
    ),
]


# --- Filters: Product Type follows Line Type + Category; no Main Attention Area filter;
# --- Plan analysis table starts with the Omantel plan ---
PATCHES += [
    (
        "filters: product types of the compared plans, narrowed by line type and category",
        "    const uniq = key => Array.from(new Set(all.map(r => r[key]).filter(Boolean))).sort();\n",
        "    const uniq = key => Array.from(new Set(all.map(r => r[key]).filter(Boolean))).sort();\n"
        "    const typesFor = (cat, pc) => Array.from(new Set(all\n"
        "      .filter(r => (!cat || r.category === cat) && (!pc || planCat(r) === pc))\n"
        "      .map(r => r.product_type).filter(Boolean))).sort();\n",
    ),
    (
        "filters: Product Type options follow the selected line type and category",
        "      optType: opt('All product types', uniq('product_type')),\n",
        "      optType: opt('All product types', typesFor(f.category, f.plancat)),\n",
    ),
    (
        "filters: changing line type / category clears a product type that no longer applies",
        "      setCategory: v => this.setF('category', v),\n"
        "      setPlanCat: v => this.setF('plancat', v),\n",
        "      setCategory: v => this.setState(s => ({ f: Object.assign({}, s.f, { category: v,\n"
        "        ptype: s.f.ptype && typesFor(v, s.f.plancat).indexOf(s.f.ptype) === -1 ? '' : s.f.ptype }) })),\n"
        "      setPlanCat: v => this.setState(s => ({ f: Object.assign({}, s.f, { plancat: v,\n"
        "        ptype: s.f.ptype && typesFor(s.f.category, v).indexOf(s.f.ptype) === -1 ? '' : s.f.ptype }) })),\n",
    ),
    (
        "filters: no Main Attention Area filter",
        '\n              <x-import component-from-global-scope="Ds6DONEUIDesignSystem_2f2b31.Select" label="Main Attention Area"'
        ' options="{{ optAttention }}" value="{{ fAttention }}" on-change="{{ setAttention }}" hint-size="100%,62px"></x-import>',
        "",
    ),
    (
        "filters: no Main Attention Area chip",
        "      ['attention', 'Issue: ' + titleCase(f.attention), f.attention, ''],\n",
        "",
    ),
    (
        "plans table: Omantel Plan is the first column",
        "      { key: 'competitor', label: 'Competitor', render: r => opTag(r.competitor) },\n"
        "      { key: 'plan', label: 'Competitor Plan' },\n"
        "      { key: 'omantelPlan', label: 'Omantel Plan' },\n",
        "      { key: 'omantelPlan', label: 'Omantel Plan' },\n"
        "      { key: 'competitor', label: 'Competitor', render: r => opTag(r.competitor) },\n"
        "      { key: 'plan', label: 'Competitor Plan' },\n",
    ),
]

# Portfolio gaps: the original competitor-side chart and table. ``no_match`` also carries Omantel
# plans with no competitor partner (role "Omantel ..."); they are kept out of this section.
PATCHES += [
    (
        "portfolio gaps: filtered list before dropping Omantel-side rows",
        "    const gapSrc = (d.no_match || []).filter(r => {\n",
        "    const gapAll = (d.no_match || []).filter(r => {\n",
    ),
    (
        "portfolio gaps: competitor plans only (no Omantel-side rows)",
        "    const gapRows = gapSrc.map((r, i) => ({\n",
        "    const gapSrc = gapAll.filter(r => String(r.role || '').indexOf('Omantel') !== 0);\n"
        "    const gapOmSeen = {};\n"
        "    const gapChartSrc = gapSrc.concat(gapAll.filter(r => {\n"
        "      if (String(r.role || '').indexOf('Omantel') !== 0) return false;\n"
        "      const k = [r.role, r.category, r.competitor_plan, r.product_type, r.price_omr, r.validity_days].join('|');\n"
        "      if (gapOmSeen[k]) return false;\n"
        "      gapOmSeen[k] = true;\n"
        "      return true;\n"
        "    }).map(r => Object.assign({}, r, { competitor: 'Omantel' })));\n"
        "    const gapRows = gapSrc.map((r, i) => ({\n",
    ),
    (
        "portfolio gaps chart: Omantel unmatched plans as one more series (each plan counted once)",
        "      gapChartRows: (function () {\n"
        "        const src = gapSrc;\n",
        "      gapChartRows: (function () {\n"
        "        const src = gapChartSrc;\n",
    ),
    (
        "portfolio gaps chart legend: Omantel series included",
        "      gapChartSeries: (function () {\n"
        "        const src = gapSrc;\n",
        "      gapChartSeries: (function () {\n"
        "        const src = gapChartSrc;\n",
    ),
    (
        "portfolio gaps chart note: mentions the Omantel series",
        "      gapChartNote: 'Unmatched competitor plans by product type — where Omantel has no comparable product at all.',\n",
        "      gapChartNote: 'Unmatched plans by product type: each competitor’s plans with no comparable Omantel plan,"
        " and Omantel’s plans with no fair partner at a competitor (each Omantel plan counted once).',\n",
    ),
]

# Overview "Plans scraped": total products scraped, Omantel + competitors (the portfolio breakdown's
# "All plans" row), so it follows the competitor / line / category / ATL-BTL filters.
PATCHES += [
    (
        "overview: Plans scraped = total products scraped, Omantel + competitors (follows the filters)",
        "      { label: 'Plans scraped', value: num(filtered.length, 0), sub: liveOps.join(' + ') + ' · '",
        "      { label: 'Plans scraped', value: num(scrapedTotal, 0), sub: scrapedOps.join(' + ') + ' · '",
    ),
    (
        "overview: competitor scraped total from the portfolio breakdown",
        "    pushRow('All plans', '', 3, grandCells);\n",
        "    pushRow('All plans', '', 3, grandCells);\n"
        "    const scrapedOm = bdOps.reduce((a, o, i) => o.name === 'Omantel' ? a + grandCells[i].v : a, 0);\n"
        "    const scrapedTotal = bdOps.reduce((a, o, i) => a + grandCells[i].v, 0);\n"
        "    const scrapedOps = ['Omantel ' + num(scrapedOm, 0), 'competitors ' + num(scrapedTotal - scrapedOm, 0)];\n",
    ),
    (
        # the Line type filter holds the record category (home_internet); the breakdown's HBB line
        # is keyed 'hbb' like the portfolio counts, so map before comparing
        "overview: Line type 'home_internet' keeps the breakdown's HBB line (Plans scraped, Portfolio breakdown)",
        "    const bdLines = LINES.filter(l => !f.category || l[0] === f.category);\n",
        "    const bdLineKey = f.category === 'home_internet' ? 'hbb' : f.category;\n"
        "    const bdLines = LINES.filter(l => !f.category || l[0] === bdLineKey);\n",
    ),
]

# Overview risk cards + donut: banded on the PAIR score (commercial_position_score, every matched
# pair has one), not the risk score (needs usage data). Bands agreed with the business:
# High <= -20, Medium -20..-10 (incl. -10), Low -10..0 (excl. 0), No risk >= 0.
PATCHES += [
    (
        "overview: pair-score bands (High <= -20, Medium <= -10, Low < 0, No risk >= 0)",
        "    const riskTot = high + med + low;\n",
        "    const pairScored = filtered.filter(r => pairRiskLevel(r) !== null);\n"
        "    const pairCount = b => pairScored.filter(r => pairRiskLevel(r) === b).length;\n"
        "    const pHigh = pairCount('HIGH'), pMed = pairCount('MEDIUM'), pLow = pairCount('LOW'), pNone = pairCount('NONE');\n"
        "    const avgPair = pairScored.length ? pairScored.reduce((s, r) => s + r.commercial_position_score, 0) / pairScored.length : 0;\n"
        "    const riskTot = pairScored.length;\n",
    ),
    (
        "overview card: Score analysed (pairs with a pair score)",
        "      { label: 'Risk-scored', value: num(riskTot, 0), sub: 'Average risk score ' + num(avgRisk, 2), go: goTab('plans'),",
        "      { label: 'Score analysed', value: num(riskTot, 0), sub: 'Pairs with a pair score · average ' + num(avgPair, 1), go: goTab('plans'),",
    ),
    (
        "overview card: High-risk plans = pair score <= -20",
        "      { label: 'High-risk plans', value: num(high, 0), sub: 'Competitor clearly ahead — review first', go: () => { this.setF('risk', 'HIGH'); goTab('plans')(); },",
        "      { label: 'High-risk plans', value: num(pHigh, 0), sub: 'Pair score −20 or lower: competitor clearly ahead — review first',"
        " go: () => { this.setF('risk', 'HIGH'); goTab('plans')(); },",
    ),
    (
        "overview donut: four pair-score bands",
        "    const riskLegend = [['High risk', 'var(--danger)', high], ['Medium risk', 'var(--orange-500)', med], ['Low risk', 'var(--success)', low]].map(p => {\n",
        "    const riskLegend = [\n"
        "      ['High risk (≤ −20)', 'var(--danger)', pHigh],\n"
        "      ['Medium risk (−20 to −10)', 'var(--orange-500)', pMed],\n"
        "      ['Low risk (−10 to 0)', 'color-mix(in srgb, var(--orange-500) 40%, white)', pLow],\n"
        "      ['No risk (Omantel equal or ahead)', 'var(--success)', pNone]\n"
        "    ].map(p => {\n",
    ),
    (
        "overview donut: takeaway on pair-score bands",
        "    const riskTakeaway = riskTot ? high + ' of ' + riskTot + ' risk-scored plans are High risk and ' + low + ' are Low.' : 'No risk-scored plans match the current filters.';\n",
        "    const riskTakeaway = riskTot\n"
        "      ? 'By pair score: ' + pHigh + ' of ' + riskTot + ' pairs are High risk, ' + pMed + ' Medium, ' + pLow + ' Low and ' + pNone + ' have no risk (Omantel equal or ahead).'\n"
        "      : 'No scored pairs match the current filters.';\n",
    ),
    (
        "overview donut: centre label",
        ">scored plans</span>",
        ">pairs analysed</span>",
    ),
]

# Risk level everywhere in the report UI = the pair-score band above (one shared helper), so the
# Risk Level filter, the Plan Analysis column / KPIs / chart and the overview all agree.
PATCHES += [
    (
        "risk level: shared pair-score band helper",
        "const RISK_TONE = { LOW: 'good', MEDIUM: 'warn', HIGH: 'bad' };\n",
        "const RISK_TONE = { LOW: 'good', MEDIUM: 'warn', HIGH: 'bad' };\n"
        "const PAIR_TONE = { HIGH: 'bad', MEDIUM: 'warn', LOW: 'warn', NONE: 'good' };\n"
        "// Risk level from the pair score: High <= -20, Medium <= -10, Low < 0, No risk >= 0 (null = no score).\n"
        "const PAIR_HIGH = -20, PAIR_MEDIUM = -10;\n"
        "function pairRiskLevel(r) {\n"
        "  const s = r ? r.commercial_position_score : null;\n"
        "  if (typeof s !== 'number') return null;\n"
        "  return s <= PAIR_HIGH ? 'HIGH' : s <= PAIR_MEDIUM ? 'MEDIUM' : s < 0 ? 'LOW' : 'NONE';\n"
        "}\n"
        "const riskLevelLabel = k => k === 'NONE' ? 'No risk' : k ? titleCase(k) : 'Not scored';\n",
    ),
    (
        "risk level filter: pair-score band",
        "      if (f.risk && (r.risk_level || 'NOT_SCORED') !== f.risk) return false;\n",
        "      if (f.risk && (pairRiskLevel(r) || 'NOT_SCORED') !== f.risk) return false;\n",
    ),
    (
        "risk level filter: options High / Medium / Low / No risk",
        "      optRisk: opt('All risk levels', ['HIGH', 'MEDIUM', 'LOW'], titleCase),\n",
        "      optRisk: opt('All risk levels', ['HIGH', 'MEDIUM', 'LOW', 'NONE'], riskLevelLabel),\n",
    ),
    (
        "risk level filter chip label",
        "      ['risk', 'Risk: ' + titleCase(f.risk), f.risk, ''],\n",
        "      ['risk', 'Risk: ' + riskLevelLabel(f.risk), f.risk, ''],\n",
    ),
    (
        "plan analysis KPIs: High / Medium / Low by pair score",
        "    const high = filtered.filter(r => r.risk_level === 'HIGH').length;\n"
        "    const med = filtered.filter(r => r.risk_level === 'MEDIUM').length;\n"
        "    const low = filtered.filter(r => r.risk_level === 'LOW').length;\n",
        "    const high = filtered.filter(r => pairRiskLevel(r) === 'HIGH').length;\n"
        "    const med = filtered.filter(r => pairRiskLevel(r) === 'MEDIUM').length;\n"
        "    const low = filtered.filter(r => pairRiskLevel(r) === 'LOW').length;\n",
    ),
    (
        "plan analysis KPI caption: pair-score bands",
        "{ label: 'High / Medium / Low', value: high + ' / ' + med + ' / ' + low, caption: 'Risk tier split in view' }",
        "{ label: 'High / Medium / Low', value: high + ' / ' + med + ' / ' + low,"
        " caption: 'By pair score: ≤ −20 / −20 to −10 / −10 to 0' }",
    ),
    (
        "plan analysis table: Risk Level pill = pair-score band",
        "      const riskT = TONE[RISK_TONE[r.risk_level] || 'neutral'];\n",
        "      const riskT = TONE[PAIR_TONE[pairRiskLevel(r)] || 'neutral'];\n",
    ),
    (
        "plan analysis table: Risk Level text = pair-score band",
        "        riskLevel: titleCase(r.risk_level || 'Not scored'), riskBg: riskT.bg, riskFg: riskT.fg,\n",
        "        riskLevel: riskLevelLabel(pairRiskLevel(r)), riskBg: riskT.bg, riskFg: riskT.fg,\n",
    ),
    (
        "plan analysis chart by product type: pair-score bands",
        "      const g = groups[k] = groups[k] || { HIGH: 0, MEDIUM: 0, LOW: 0, NOT_SCORED: 0, total: 0 };\n"
        "      g[r.risk_level && g[r.risk_level] !== undefined ? r.risk_level : 'NOT_SCORED']++;\n",
        "      const g = groups[k] = groups[k] || { HIGH: 0, MEDIUM: 0, LOW: 0, NONE: 0, NOT_SCORED: 0, total: 0 };\n"
        "      g[pairRiskLevel(r) || 'NOT_SCORED']++;\n",
    ),
    (
        "plan analysis chart by product type: No risk segment and colours",
        "        segments: ['HIGH', 'MEDIUM', 'LOW', 'NOT_SCORED'].filter(k => g[k] > 0).map(k => ({\n"
        "          key: titleCase(k), value: g[k],\n",
        "        segments: ['HIGH', 'MEDIUM', 'LOW', 'NONE', 'NOT_SCORED'].filter(k => g[k] > 0).map(k => ({\n"
        "          key: riskLevelLabel(k === 'NOT_SCORED' ? null : k), value: g[k],\n",
    ),
    (
        "plan analysis chart by product type: colours match the overview donut",
        "color: k === 'HIGH' ? 'var(--danger)' : k === 'MEDIUM' ? 'var(--orange-500)' : k === 'LOW' ? 'var(--success)' : 'var(--line-200)'",
        "color: k === 'HIGH' ? 'var(--danger)' : k === 'MEDIUM' ? 'var(--orange-500)'"
        " : k === 'LOW' ? 'color-mix(in srgb, var(--orange-500) 40%, white)' : k === 'NONE' ? 'var(--success)' : 'var(--line-200)'",
    ),
    (
        "overview operators: high count by pair score",
        "recs.filter(r => r.risk_level === 'HIGH').length + ' high'",
        "recs.filter(r => pairRiskLevel(r) === 'HIGH').length + ' high'",
    ),
]

# Capability insights (workbook runs): name the Omantel add-on, or say there is none. Legacy runs
# (no ``capability_insights`` list) keep the design's original sentence.
PATCHES += [
    (
        "plain summary: capability insights with the Omantel add-on (or none)",
        "  const cap = (r.capability_gaps || '').trim();\n"
        "  if (cap) {\n"
        "    const name = titleCase(cap.split(/[\\s(]/)[0]);\n"
        "    them.push(name + ' is included in their plan; ours sells it separately');\n"
        "    todo.push('Bundle ' + name.toLowerCase() + ' into the plan instead of a separate add-on');\n"
        "  }\n",
        "  const CAP_NAME = { ROAMING: 'Roaming', IDD: 'International calling', SOCIAL_DATA: 'Social data', ENTERTAINMENT: 'Entertainment' };\n"
        "  if (Array.isArray(r.capability_insights)) {\n"
        "    r.capability_insights.forEach(c => {\n"
        "      const name = CAP_NAME[c.capability] || titleCase(String(c.capability || ''));\n"
        "      const offers = c.separate_omantel_offers || [];\n"
        "      if (offers.length) {\n"
        "        const list = offers.slice(0, 3).map(o => o.plan_name + (o.price_omr === null || o.price_omr === undefined ? '' : ' (' + num(o.price_omr, 2) + ' OMR)')).join(', ');\n"
        "        them.push(name + ' is included in their plan; we sell it separately: ' + list);\n"
        "        todo.push('Bundle ' + name.toLowerCase() + ' into the plan, or promote ' + offers[0].plan_name + ' with it');\n"
        "      } else {\n"
        "        them.push(name + ' is included in their plan; we have no add-on for it');\n"
        "        todo.push('Consider adding ' + name.toLowerCase() + ': no Omantel add-on covers it today');\n"
        "      }\n"
        "    });\n"
        "  } else {\n"
        "  const cap = (r.capability_gaps || '').trim();\n"
        "  if (cap) {\n"
        "    const name = titleCase(cap.split(/[\\s(]/)[0]);\n"
        "    them.push(name + ' is included in their plan; ours sells it separately');\n"
        "    todo.push('Bundle ' + name.toLowerCase() + ' into the plan instead of a separate add-on');\n"
        "  }\n"
        "  }\n",
    ),
    (
        "plain summary: IDD add-on country coverage (postpaid)",
        "  if (!todo.length) todo.push('No change needed; keep monitoring');\n",
        "  const cov = r.coverage_gap;\n"
        "  if (cov) {\n"
        "    const cname = n => n.length <= 3 ? n.toUpperCase() : n.replace(/\\b\\w/g, ch => ch.toUpperCase());\n"
        "    const theirs = cov.competitor_only || [], ours = cov.omantel_only || [];\n"
        "    if (theirs.length) {\n"
        "      them.push('Wider coverage: they also call ' + theirs.length + (theirs.length === 1 ? ' country' : ' countries') + ' our pack does not: ' + theirs.map(cname).join(', '));\n"
        "      todo.push('Consider adding ' + theirs.slice(0, 3).map(cname).join(', ') + (theirs.length > 3 ? ' and more' : '') + ' to the pack');\n"
        "    }\n"
        "    if (ours.length) us.push('Wider coverage: we also call ' + ours.length + (ours.length === 1 ? ' country' : ' countries') + ' their pack does not: ' + ours.map(cname).join(', '));\n"
        "    if (!theirs.length && !ours.length && cov.text) same.push('country coverage');\n"
        "  }\n"
        "  if (!todo.length) todo.push('No change needed; keep monitoring');\n",
    ),
]

# ---- Compare Products tab from design V2.0.8 ("new UI change in comparison") ------------------
# Only the Compare tab changes: it browses the full product catalogue (window.MP_CATALOGUE, built
# by services/compare_catalogue.py) with a filter tree / name search on the left and compares the
# catalogue values of products from one line type. The top filter bar is hidden on this tab only.
# The V2.0.8 code lives in scripts/report_parts/compare/ (taken from the design file, plus the
# +/- filter markers and the full product list).
_PARTS = REPO_ROOT / "scripts" / "report_parts" / "compare"


def _part(name: str) -> str:
    return (_PARTS / name).read_text(encoding="utf-8")


_FILTER_BAR = (
    '      <div style="background:var(--surface-0);border:1px solid var(--line-100);border-radius:8px;'
    'box-shadow:0 1px 3px rgba(18,32,63,0.08);padding:16px 20px">\n'
)

PATCHES += [
    (
        "compare: top filter bar hidden on the Compare tab (open)",
        "      </sc-if>\n\n" + _FILTER_BAR,
        "      </sc-if>\n\n      <sc-if value=\"{{ showGlobalFilters }}\" hint-placeholder-val=\"{{ true }}\">\n" + _FILTER_BAR,
    ),
    (
        "compare: top filter bar hidden on the Compare tab (close)",
        "        </sc-if>\n      </div>\n\n      <div style=\"display:none\">\n",
        "        </sc-if>\n      </div>\n      </sc-if>\n\n      <div style=\"display:none\">\n",
    ),
    (
        "compare: up to 5 products by default (max 8); no best-value highlight setting",
        "&quot;default&quot;:4,&quot;min&quot;:2,&quot;max&quot;:6,&quot;tsType&quot;:&quot;number&quot;,"
        "&quot;section&quot;:&quot;Comparison&quot;},&quot;highlightBest&quot;:{&quot;editor&quot;:&quot;boolean&quot;,"
        "&quot;default&quot;:true,&quot;tsType&quot;:&quot;boolean&quot;,&quot;section&quot;:&quot;Comparison&quot;},",
        "&quot;default&quot;:5,&quot;min&quot;:2,&quot;max&quot;:8,&quot;tsType&quot;:&quot;number&quot;,"
        "&quot;section&quot;:&quot;Comparison&quot;},",
    ),
    (
        "compare: catalogue helpers",
        "const LEGACY_METRICS = [\n",
        _part("catalogue_helpers.js") + "const LEGACY_METRICS = [\n",
    ),
    (
        "compare: filter tree helpers",
        "class Component extends DCLogic {\n",
        _part("tree_helpers.js") + "class Component extends DCLogic {\n",
    ),
    (
        "compare: picker state",
        "    psrc: 'all',\n",
        "    psrc: 'all',\n    ptab: 'competitor',\n    tree: {},\n    cq: '',\n    cview: 'all',\n    swapNote: '',\n",
    ),
    (
        "compare: 5 slots by default",
        "  maxSlots() { return Math.max(2, this.props.maxCompareSlots || 4); }",
        "  maxSlots() { return Math.max(2, this.props.maxCompareSlots || 5); }",
    ),
    (
        "plan analysis Compare button: the catalogue product of the row (selected?)",
        "      const inSel = sel.indexOf('c:' + r.__id) !== -1;\n",
        "      const cp = catProductForRecord(r);\n      const inSel = !!cp && sel.indexOf(cp.id) !== -1;\n",
    ),
    (
        "plan analysis Compare button: label",
        "        compareLabel: inSel ? 'Selected' : 'Compare',\n",
        "        compareLabel: !cp ? 'Not in catalogue' : (inSel ? 'Selected' : 'Compare'),\n",
    ),
    (
        "plan analysis Compare button: adds the catalogue product",
        "        compare: (e) => { if (e && e.stopPropagation) e.stopPropagation(); this.toggleSel('c:' + r.__id); this.setState({ tab: 'compare' }); },\n",
        "        compare: (e) => { if (e && e.stopPropagation) e.stopPropagation(); if (!cp) return; this.toggleSel(cp.id);"
        " this.setState({ tab: 'compare', ptab: cp.kind === 'omantel' ? 'omantel' : 'competitor' }); },\n",
    ),
]

# (description, start, end, new): the text from ``start`` up to (not including) ``end`` is
# replaced; both must occur once. Applied after PATCHES, for whole blocks of the old Compare tab.
RANGE_PATCHES: list[tuple[str, str, str, str]] = [
    (
        "compare tab markup (V2.0.8)",
        '      <sc-if value="{{ isCompare }}"', '      <sc-if value="{{ isDecisions }}"', _part("compare_tab.html"),
    ),
    ("compare: old allowance chart removed", "  metricChart(ents) {", "  // ---- customer base: real", ""),
    ("compare: one-line-type selection + filter tree", "  toggleSel(id) {", "  download(name, rows) {", _part("selection_methods.js")),
    ("compare: old analysis-based compare table removed", "  // ---- comparable entities", "  renderVals() {", ""),
    ("compare: catalogue picker", "    // ---- compare picker", "    // ---- customer base tab", _part("picker.js")),
    ("compare: render values", "      addVisibleToCompare: () => {", "      decisionSummary:", _part("render_values.js")),
]


# --- Score level vs risk score (2026-12-11) ---------------------------------------------------------
# The "Risk level" bands come from the pair score (commercial_position_score), so they are called
# "Score level"; the risk score (threat x exposure) stays only as the last Plan Comparison column.
PATCHES += [
    (
        "filters: Risk Level -> Score Level (pair-score bands)",
        'label="Risk Level" options="{{ optRisk }}"',
        'label="Score Level" options="{{ optRisk }}"',
    ),
    (
        "filters: Score Level options heading",
        "      optRisk: opt('All risk levels', ['HIGH', 'MEDIUM', 'LOW', 'NONE'], riskLevelLabel),\n",
        "      optRisk: opt('All score levels', ['HIGH', 'MEDIUM', 'LOW', 'NONE'], riskLevelLabel),\n",
    ),
    (
        "filters: Score Level chip",
        "      ['risk', 'Risk: ' + riskLevelLabel(f.risk), f.risk, ''],\n",
        "      ['risk', 'Score level: ' + riskLevelLabel(f.risk), f.risk, ''],\n",
    ),
    (
        "operators tracked: no risk metrics on the card note",
        " + recs.length + ' comparisons in view · avg risk ' + num(avg, 2) + ' · ' + recs.filter(r => pairRiskLevel(r) === 'HIGH').length + ' high'",
        " + recs.length + ' comparisons in view'",
    ),
    (
        "operators tracked: no risk average",
        "      const sc = recs.filter(r => typeof r.risk_score === 'number');\n"
        "      const avg = sc.length ? sc.reduce((a, r) => a + r.risk_score, 0) / sc.length : 0;\n",
        "",
    ),
    (
        "plan comparison table: Score, Score Level, ..., Risk last",
        "      { key: 'risk', label: 'Risk' },\n"
        "      { key: 'riskLevel', label: 'Risk Level', render: r => pill(r.riskLevel, r.riskBg, r.riskFg) }\n",
        "      { key: 'riskLevel', label: 'Score Level', render: r => pill(r.riskLevel, r.riskBg, r.riskFg) },\n"
        "      { key: 'risk', label: 'Risk' }\n",
    ),
    (
        "plan-by-plan chart: pair-score bins of 10",
        "      riskHistogram: this.histogram(filtered, 2).bins,\n"
        "      histGrid: this.histogram(filtered, 2).grid,\n",
        "      riskHistogram: this.histogram(filtered, 10).bins,\n"
        "      histGrid: this.histogram(filtered, 10).grid,\n",
    ),
    (
        "plan-by-plan chart: title",
        ">How risky are the plans in view?</h4>",
        ">How do the plans in view score?</h4>",
    ),
    (
        "plan-by-plan chart: axis",
        "<span>← Lower risk</span><span>Risk score</span><span>Higher risk →</span>",
        "<span>← Competitor ahead</span><span>Score</span><span>Omantel ahead →</span>",
    ),
]

# Decisions tab ("Where should Omantel act first?"): rows come ranked from
# services/portfolio_analysis_service.py by score level, then pair score, then active customers.
# Tiles and the Act tag follow the row's score_level; older datasets fall back to the risk level.
PATCHES += [
    (
        "decisions: level of a row = score level (older data: risk level)",
        "      const riskT = TONE[RISK_TONE[row.headline_risk_level] || 'neutral'];\n",
        "      const decLvl = row.score_level || row.headline_risk_level;\n"
        "      const riskT = TONE[(row.score_level ? PAIR_TONE : RISK_TONE)[decLvl] || 'neutral'];\n",
    ),
    (
        "decisions: main threat = comparison with the lowest pair score",
        "          const comps = (row.comparisons || []).slice().sort((a, b) => (b.risk_score || 0) - (a.risk_score || 0));\n",
        "          const comps = (row.comparisons || []).slice().sort(row.score_level\n"
        "            ? (a, b) => (typeof a.commercial_position_score === 'number' ? a.commercial_position_score : 1e9)"
        " - (typeof b.commercial_position_score === 'number' ? b.commercial_position_score : 1e9)\n"
        "            : (a, b) => (b.risk_score || 0) - (a.risk_score || 0));\n",
    ),
    (
        "decisions: Act tag from the row level (score level)",
        "            act: p.act, actBg: p.actBg, actFg: p.actFg, level: row.headline_risk_level,\n",
        "            act: (DEC_ACT[decLvl] || DEC_ACT.LOW)[0], actBg: (DEC_ACT[decLvl] || DEC_ACT.LOW)[1],"
        " actFg: (DEC_ACT[decLvl] || DEC_ACT.LOW)[2], level: decLvl,\n",
    ),
    (
        "decisions: Act tag colours per level",
        "const riskLevelLabel = k => k === 'NONE' ? 'No risk' : k ? titleCase(k) : 'Not scored';\n",
        "const riskLevelLabel = k => k === 'NONE' ? 'No risk' : k ? titleCase(k) : 'Not scored';\n"
        "const DEC_ACT = {\n"
        "  HIGH: ['Act first', 'var(--danger-bg)', 'var(--danger)'],\n"
        "  MEDIUM: ['Review soon', 'var(--alert-bg)', '#A05C00'],\n"
        "  LOW: ['Monitor', 'var(--success-bg)', 'var(--success)']\n"
        "};\n",
    ),
    (
        "decisions: comparison line shows the pair score",
        "'risk ' + num(c.risk_score)",
        "(typeof c.commercial_position_score === 'number' ? 'score ' + sheetSigned(c.commercial_position_score, 1) : 'risk ' + num(c.risk_score))",
    ),
    (
        "decisions: tiles describe the score levels",
        "      decTiles: [['HIGH', 'Act first', 'Competitor clearly ahead', 'var(--danger)', 'var(--danger-bg)'],"
        " ['MEDIUM', 'Review soon', 'Gap worth checking', 'var(--orange-500)', 'var(--alert-bg)'],"
        " ['LOW', 'Monitor', 'No action yet', 'var(--success)', 'var(--success-bg)']].map(k => {\n",
        "      decTiles: [['HIGH', 'Act first', 'Score −20 or lower', 'var(--danger)', 'var(--danger-bg)'],"
        " ['MEDIUM', 'Review soon', 'Score −20 to −10', 'var(--orange-500)', 'var(--alert-bg)'],"
        " ['LOW', 'Monitor', 'Score −10 to 0', 'var(--success)', 'var(--success-bg)']].map(k => {\n",
    ),
    (
        # A comparison is in view only for its own Omantel plan (the same competitor plan is often
        # paired with several Omantel plans), and each row's level / main threat is recalculated
        # from its in-view comparisons with a pair score below 0; rows left with none are dropped.
        "decisions: in-view comparisons per Omantel plan; level recalculated for the filtered view",
        "    const inView = {};\n"
        "    filtered.forEach(r => { inView[r.competitor + '|' + r.competitor_plan] = true; });\n"
        "    const paRows = (pa.rows || []).map(row => {\n"
        "      const comps2 = (row.comparisons || []).filter(c => inView[c.competitor + '|' + c.competitor_plan]);\n"
        "      return comps2.length ? Object.assign({}, row, { comparisons: comps2 }) : null;\n"
        "    }).filter(Boolean);\n",
        "    const decKey = (comp, cpid, cplan, omid, score) => [comp, cpid || cplan, omid || ''].join('|')\n"
        "      + (typeof score === 'number' ? '|' + score : '');\n"
        "    const inView = {};\n"
        "    filtered.forEach(r => {\n"
        "      inView[decKey(r.competitor, r.competitor_plan_id, r.competitor_plan, r.omantel_plan_id)] = true;\n"
        "      inView[decKey(r.competitor, r.competitor_plan_id, r.competitor_plan, r.omantel_plan_id, r.commercial_position_score)] = true;\n"
        "    });\n"
        "    const DEC_RANK = { HIGH: 0, MEDIUM: 1, LOW: 2 };\n"
        "    const paRows = (pa.rows || []).map(row => {\n"
        "      const comps2 = (row.comparisons || []).filter(c => inView[decKey(c.competitor, c.competitor_plan_id, c.competitor_plan,\n"
        "        row.omantel_plan_id, row.score_level ? c.commercial_position_score : undefined)]);\n"
        "      if (!comps2.length) return null;\n"
        "      if (!row.score_level) return Object.assign({}, row, { comparisons: comps2 });\n"
        "      const behind = comps2.filter(c => typeof c.commercial_position_score === 'number' && c.commercial_position_score < 0);\n"
        "      if (!behind.length) return null;\n"
        "      const worst = Math.min.apply(null, behind.map(c => c.commercial_position_score));\n"
        "      return Object.assign({}, row, { comparisons: comps2, view_pair_score: worst,\n"
        "        score_level: pairRiskLevel({ commercial_position_score: worst }) });\n"
        "    }).filter(Boolean).sort((a, b) => !a.score_level || !b.score_level ? a.priority - b.priority\n"
        "      : DEC_RANK[a.score_level] - DEC_RANK[b.score_level] || a.view_pair_score - b.view_pair_score\n"
        "        || (b.active_customers || 0) - (a.active_customers || 0) || a.priority - b.priority);\n",
    ),
    (
        "decisions: empty view explains why",
        'empty-message="No plans need attention for the current filters."',
        'empty-message="No plan needs action in this view: Omantel is equal or ahead on every comparison shown,'
        ' or no comparison matches the filters."',
    ),
    (
        "decisions: summary names the ranking",
        " attention, ranked by threat. Click a priority to filter the list.',",
        " attention: competitor ahead on the pair score, ranked by score level, then lowest score,"
        " then active customers. Click a priority to filter the list.',",
    ),
]

_PAIR_HISTOGRAM_JS = r"""  histogram(recs, size) {
    // Pair score (commercial_position_score) bins. Negative bins are (lo, hi] and the others
    // [lo, hi), so each bin sits inside one score level (High <= -20, Medium <= -10, Low < 0, No risk >= 0).
    const scored = recs.filter(r => typeof r.commercial_position_score === 'number');
    const binOf = s => s < 0 ? Math.ceil(s / size) - 1 : Math.floor(s / size);
    const idx = scored.map(r => binOf(r.commercial_position_score));
    const first = Math.min.apply(null, [-2].concat(idx));
    const last = Math.max.apply(null, [1].concat(idx));
    const bins = [];
    for (let i = first; i <= last; i++) bins.push({ lo: i * size, hi: (i + 1) * size, HIGH: 0, MEDIUM: 0, LOW: 0, NONE: 0, n: 0 });
    scored.forEach((r, j) => {
      const b = bins[idx[j] - first];
      b[pairRiskLevel(r)]++; b.n++;
    });
    const max = Math.max.apply(null, [1].concat(bins.map(b => b.n)));
    const niceMax = max <= 5 ? 5 : max <= 10 ? 10 : Math.ceil(max / 10) * 10;
    const C = { HIGH: 'var(--danger)', MEDIUM: 'var(--orange-500)', LOW: 'color-mix(in srgb, var(--orange-500) 40%, white)', NONE: 'var(--success)' };
    return {
      max: niceMax,
      grid: [niceMax, Math.round(niceMax / 2), 0].map(v => ({ label: String(v) })),
      bins: bins.map(b => ({
        label: num(b.lo, 0) + '…' + num(b.hi, 0),
        countLabel: b.n ? String(b.n) : '',
        heightPct: b.n ? Math.max(4, Math.round(b.n / niceMax * 100)) : 0,
        title: 'Score ' + num(b.lo, 0) + ' to ' + num(b.hi, 0) + ': ' + b.n + ' plans (' + b.HIGH + ' high, ' + b.MEDIUM + ' medium, ' + b.LOW + ' low, ' + b.NONE + ' no risk)',
        segs: ['HIGH', 'MEDIUM', 'LOW', 'NONE'].filter(k => b[k]).map(k => ({ flexCss: b[k] + ' 1 0px', color: C[k] }))
      }))
    };
  }

"""

_PAIR_BANDS_JS = r"""      histBands: (function () {
        const sc = filtered.filter(r => pairRiskLevel(r) !== null);
        const t = sc.length || 1;
        return [
          ['HIGH', 'High (≤ −20)', 'Act first', 'var(--danger)', 'var(--danger-bg)'],
          ['MEDIUM', 'Medium (−20 to −10)', 'Review soon', 'var(--orange-500)', 'var(--alert-bg)'],
          ['LOW', 'Low (−10 to 0)', 'Monitor', 'color-mix(in srgb, var(--orange-500) 40%, white)', 'var(--alert-bg)'],
          ['NONE', 'No risk (≥ 0)', 'Omantel equal or ahead', 'var(--success)', 'var(--success-bg)']
        ].map(k => {
          const n = sc.filter(r => pairRiskLevel(r) === k[0]).length;
          return { label: k[1], action: k[2], value: String(n), pct: Math.round(n / t * 100) + '%', color: k[3], bg: k[4] };
        });
      })(),
      histogramNote: (function () {
        const sc = filtered.filter(r => pairRiskLevel(r) !== null);
        if (!sc.length) return 'No scored plans match the current filters.';
        const hi = sc.filter(r => pairRiskLevel(r) === 'HIGH').length;
        const ok = sc.filter(r => pairRiskLevel(r) === 'NONE').length;
        return 'Pair score of each comparison: ' + ok + ' of ' + sc.length + ' plans score 0 or more (Omantel equal or ahead). '
          + (hi ? hi + (hi === 1 ? ' plan scores' : ' plans score') + ' −20 or lower (High) and should be reviewed first.' : 'None score −20 or lower.');
      })(),
"""

RANGE_PATCHES_SCORE = [
    ("plan-by-plan chart: histogram on the pair score", "  histogram(recs, size) {\n",
     "  // ---- customer base: real subscriber figures", _PAIR_HISTOGRAM_JS),
    ("plan-by-plan chart: score-level boxes and note", "      histBands: (function () {\n",
     "      positionBars: (function () {\n", _PAIR_BANDS_JS),
]


def _decode(entry: dict) -> bytes:
    raw = base64.b64decode(entry["data"])
    return gzip.decompress(raw) if entry.get("compressed") else raw


def _block(html: str, kind: str) -> tuple[int, int]:
    """Span of the text inside ``<script type="__bundler/<kind>">``."""

    match = re.search(r'<script type="__bundler/' + kind + r'">(.*?)</script>', html, re.S)
    if match is None:
        raise ValueError(f"Design file has no __bundler/{kind} block; is it a bundled design export?")
    return match.span(1)


def build(design_html: str) -> str:
    """Return the report template built from the bundled design export."""

    m_start, m_end = _block(design_html, "manifest")
    manifest = json.loads(design_html[m_start:m_end])
    t_start, t_end = _block(design_html, "template")
    template = json.loads(design_html[t_start:t_end])

    dropped = []
    for uuid, entry in list(manifest.items()):
        if not entry.get("mime", "").endswith("javascript"):
            continue
        head = _decode(entry)[:200].decode("utf-8", "replace").lstrip()
        for prefix, why in DROPPED_RESOURCES.items():
            if head.startswith(prefix):
                tag = f'<script src="{uuid}"></script>'
                if template.count(tag) != 1:
                    raise ValueError(f"Expected one script tag for {why} ({uuid}), found {template.count(tag)}")
                template = template.replace(tag, "")
                del manifest[uuid]
                dropped.append(prefix)
    missing = set(DROPPED_RESOURCES) - set(dropped)
    if missing:
        raise ValueError(f"Design no longer contains: {sorted(missing)}")

    for description, old, new in PATCHES:
        count = template.count(old)
        if count != 1:
            raise ValueError(f"Patch '{description}' matched {count} times (expected 1); the design changed.")
        template = template.replace(old, new)

    for description, start, end, new in RANGE_PATCHES + RANGE_PATCHES_SCORE:
        counts = (template.count(start), template.count(end))
        if counts != (1, 1) or template.index(start) > template.index(end):
            raise ValueError(f"Range patch '{description}' anchors matched {counts} times (expected 1 each, in order).")
        template = template[: template.index(start)] + new + template[template.index(end):]

    new_manifest = json.dumps(manifest, separators=(",", ":"))
    # Same escaping the bundler uses inside its JSON script blocks.
    new_template = json.dumps(template).replace("</", "<\\u002F")
    out = (
        design_html[:m_start] + new_manifest + design_html[m_end:t_start] + new_template + design_html[t_end:]
    )
    # Data placeholder goes first in <head>, before the loader script runs.
    head_at = out.index("<head>") + len("<head>")
    out = out[:head_at] + "\n  " + DATA_SCRIPT + out[head_at:]
    if out.count(DATA_MARKER) != 1:
        raise ValueError("Data placeholder must appear exactly once in the template.")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("design", nargs="?", default=str(DEFAULT_DESIGN))
    parser.add_argument("-o", "--output", default=str(DEFAULT_OUTPUT))
    args = parser.parse_args(argv)
    result = build(Path(args.design).read_text(encoding="utf-8"))
    Path(args.output).write_text(result, encoding="utf-8", newline="\n")
    print(f"Wrote {args.output} ({len(result):,} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
