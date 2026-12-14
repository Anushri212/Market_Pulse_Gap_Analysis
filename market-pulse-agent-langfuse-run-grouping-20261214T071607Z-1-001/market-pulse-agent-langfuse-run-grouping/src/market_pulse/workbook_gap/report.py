"""Run the workbook-style analysis on the real data and render the HTML / JSON report.

``build_report_data`` loads the Omantel catalogues, the competitor files and the
performance data, pairs plans (Omantel-centric), scores every pair and returns
one JSON-serialisable dictionary. ``render_html`` turns that dictionary into a
single self-contained HTML page (no external network access, light/dark aware).
"""

from __future__ import annotations

import html
import json
import logging
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional, Union

from market_pulse.workbook_gap import loaders
from market_pulse.workbook_gap.benefits import BenefitConfig, load_benefit_config
from market_pulse.workbook_gap.config import REPO_ROOT, CategoryConfig, GapWorkbookConfig, load_gap_config
from market_pulse.workbook_gap.pairing import PairingResult, pair_plans
from market_pulse.workbook_gap.scoring import (
    PairResult,
    PlanProfile,
    RowResult,
    UsageRecord,
    business_exposure,
    plan_usage,
    score_pair,
    usage_for,
    usage_maxima,
)

logger = logging.getLogger(__name__)

TAB_ORDER = ("prepaid", "postpaid", "hbb")


# --------------------------------------------------------------------------
# Analysis
# --------------------------------------------------------------------------


def load_category_profiles(
    config: GapWorkbookConfig,
    category_key: str,
    root: Path,
    benefits: BenefitConfig,
) -> tuple[list[PlanProfile], dict[str, list[PlanProfile]]]:
    """Omantel in-scope plans and each competitor's main plans for one category."""

    category = config.category(category_key)
    data = config.data
    if category_key == "prepaid":
        omantel = loaders.omantel_prepaid_profiles(category, root / data.prepaid_catalogue)
    elif category_key == "postpaid":
        omantel = loaders.omantel_postpaid_profiles(category, root / data.postpaid_catalogue, benefits)
    elif category_key == "hbb":
        omantel = loaders.omantel_hbb_profiles(category, root / data.hbb_catalogue)
    else:
        raise KeyError(category_key)

    rivals: dict[str, list[PlanProfile]] = {}
    for operator in data.competitors:
        path = loaders.competitor_path(config, category, operator, root)
        plans = loaders.read_competitor_plans(path, category.competitor_plans_key)
        if category_key == "prepaid":
            rivals[operator] = loaders.competitor_prepaid_profiles(category, operator, plans)
        elif category_key == "postpaid":
            rivals[operator] = loaders.competitor_postpaid_profiles(category, benefits, operator, plans)
        else:
            rivals[operator] = loaders.competitor_hbb_profiles(category, operator, plans)
    return omantel, rivals


def _row_dict(row: RowResult) -> dict[str, Any]:
    return asdict(row)


def _pair_dict(
    result: PairResult, omantel: PlanProfile, rival: PlanProfile, usage: Optional[UsageRecord]
) -> dict[str, Any]:
    def point(row: Optional[RowResult]) -> Optional[dict[str, Any]]:
        return None if row is None else {"label": row.label, "points": row.points}

    return {
        "rival": result.rival,
        "omantel_plan": result.omantel_plan,
        "rival_plan": result.rival_plan,
        "omantel_price": omantel.price,
        "rival_price": rival.price,
        "method": result.method,
        "score": result.score,
        "score_raw": result.score_raw,
        "position": result.position,
        "threat": result.threat,
        "exposure": result.exposure,
        "risk": result.risk,
        "risk_level": result.risk_level,
        "nl_count": result.nl_count,
        "biggest_gap": point(result.biggest_gap),
        "biggest_strength": point(result.biggest_strength),
        "usage": None if usage is None else {"customers": usage.customers, "revenue": usage.revenue},
        "omantel_notes": omantel.notes,
        "rival_notes": rival.notes,
        "rows": [_row_dict(r) for r in result.rows],
    }


def analyse_category(
    config: GapWorkbookConfig,
    category_key: str,
    root: Path,
    benefits: BenefitConfig,
    usage_by_id: dict[str, UsageRecord],
) -> dict[str, Any]:
    """Pair and score one category against every configured competitor."""

    category = config.category(category_key)
    omantel, rivals = load_category_profiles(config, category_key, root, benefits)

    usage_by_plan_id = usage_for(omantel, usage_by_id)  # by ID: plan names can repeat
    maxima = usage_maxima(usage_by_plan_id)

    pairs: list[dict[str, Any]] = []
    no_fair: dict[str, list[dict[str, Any]]] = {"omantel": [], "rival": []}
    for operator, rival_plans in rivals.items():
        label = config.data.competitors[operator]
        pairing: PairingResult = pair_plans(omantel, rival_plans, category.pairing, operator)
        for pair in pairing.pairs:
            usage = plan_usage(pair.omantel, usage_by_plan_id)
            result = score_pair(category, pair.omantel, pair.rival, label, usage, maxima, pair.method)
            pairs.append(_pair_dict(result, pair.omantel, pair.rival, usage))
        for plan, reason in pairing.unpaired_omantel:
            no_fair["omantel"].append({"rival": label, "plan": plan.name, "price": plan.price, "reason": reason})
        for plan in pairing.unused_rival:
            no_fair["rival"].append({"rival": label, "plan": plan.name, "price": plan.price})

    settings = category.settings
    exposure_rows = {
        p.name: {
            "customers": u.customers if (u := plan_usage(p, usage_by_plan_id)) else None,
            "revenue": u.revenue if u else None,
            "exposure": business_exposure(u, maxima[0], maxima[1], settings.exposure),
        }
        for p in omantel
    }
    kpis = {
        "pairs": len(pairs),
        "omantel_ahead": sum(1 for p in pairs if p["position"] == "Omantel ahead"),
        "balanced": sum(1 for p in pairs if p["position"] == "Balanced"),
        "rival_ahead": sum(1 for p in pairs if p["position"] not in ("Omantel ahead", "Balanced")),
        "high": sum(1 for p in pairs if p["risk_level"] == "HIGH"),
        "medium": sum(1 for p in pairs if p["risk_level"] == "MEDIUM"),
        "threats": sum(1 for p in pairs if p["threat"] > 0),
    }
    return {
        "key": category_key,
        "label": category.label,
        "settings": settings.model_dump(),
        "pairing_rules": category.pairing.model_dump(),
        "tiers": None if category.tiers is None else category.tiers.model_dump(),
        "parameters": [
            {**p.model_dump(), "share": category.share(p)} for p in category.parameters
        ],
        "total_scored_weight": category.total_scored_weight,
        "kpis": kpis,
        "omantel_plan_count": len(omantel),
        "rival_plan_counts": {config.data.competitors[k]: len(v) for k, v in rivals.items()},
        "max_customers": maxima[0],
        "max_revenue": maxima[1],
        "usage": exposure_rows,
        "pairs": pairs,
        "no_fair_match": no_fair,
    }


def build_report_data(
    config: Optional[GapWorkbookConfig] = None,
    root: Union[str, Path, None] = None,
) -> dict[str, Any]:
    """Compute every number of the report for the three categories."""

    config = config or load_gap_config()
    base = Path(root) if root else REPO_ROOT
    benefits = load_benefit_config(base / config.data.benefit_values)
    usage_by_id = loaders.load_usage_by_product_id(base / config.data.performance)

    categories = {key: analyse_category(config, key, base, benefits, usage_by_id) for key in TAB_ORDER}
    data = config.data
    return {
        "generated_at": datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
        "sources": {
            "omantel_prepaid_catalogue": data.prepaid_catalogue,
            "omantel_postpaid_catalogue": data.postpaid_catalogue,
            "omantel_hbb_catalogue": data.hbb_catalogue,
            "performance": data.performance,
            "benefit_values": data.benefit_values,
            "competitors": {
                cat: {
                    op: str(loaders.competitor_path(config, config.category(cat), op, Path("")))
                    for op in data.competitors
                }
                for cat in TAB_ORDER
            },
            "config": "config/gap_workbook.yaml",
        },
        "categories": categories,
    }


# --------------------------------------------------------------------------
# HTML
# --------------------------------------------------------------------------


def _esc(value: Any) -> str:
    return html.escape("" if value is None else str(value))


def fmt(value: Any, digits: int = 2) -> str:
    """Compact number / text formatting; ``None`` is shown as ``n/l``."""

    if value is None:
        return "n/l"
    if isinstance(value, str):
        return value
    if abs(value - round(value)) < 1e-9:
        return f"{value:,.0f}"
    return f"{value:,.{digits}f}"


def _pct(advantage: float) -> str:
    return f"{advantage * 100:+.0f}%"


_STATUS_SYMBOL = {"ahead": "▲", "behind": "▼", "par": "●", "nl": "○"}
_STATUS_TEXT = {"ahead": "Ahead", "behind": "Behind", "par": "Par", "nl": "n/l"}


def _position_class(position: str) -> str:
    if position == "Omantel ahead":
        return "good"
    if position == "Balanced":
        return "neutral"
    return "bad"


def _cell_value(row: dict[str, Any], side: str) -> str:
    display = row.get(f"{side}_display")
    value = row[side]
    if row["kind"] == "rank" and display:
        return display
    if row["kind"] == "info" and display:
        return display
    return fmt(value)


def _kpi(label: str, value: Any, css: str = "") -> str:
    return f'<div class="kpi {css}"><div class="kpi-v">{_esc(value)}</div><div class="kpi-l">{_esc(label)}</div></div>'


def _point_text(item: Optional[dict[str, Any]]) -> str:
    """``Label (+1.2)`` for a biggest gap / strength entry, ``—`` when there is none."""

    if not item:
        return "—"
    return f"{_esc(item['label'])} ({item['points']:+.1f})"


def _summary_table(cat: dict[str, Any]) -> str:
    head = (
        "Competitor|Omantel plan|Rival plan|Price O / R|Score|Position|Threat|Exposure|Risk|Level|"
        "Biggest gap|Biggest strength|n/l"
    ).split("|")
    out = ['<table class="sortable"><thead><tr>']
    out += [f"<th>{h}</th>" for h in head]
    out.append("</tr></thead><tbody>")
    for i, p in enumerate(cat["pairs"]):
        anchor = f'{cat["key"]}-pair-{i}'
        gap = p["biggest_gap"]
        strength = p["biggest_strength"]
        exposure = "n/a" if p["exposure"] is None else fmt(p["exposure"], 1)
        risk = "n/a" if p["risk"] is None else fmt(p["risk"], 2)
        level = p["risk_level"] or "n/a"
        out.append(
            "<tr>"
            f'<td data-v="{_esc(p["rival"])}">{_esc(p["rival"])}</td>'
            f'<td data-v="{_esc(p["omantel_plan"])}"><a href="#{anchor}" data-open="{anchor}">{_esc(p["omantel_plan"])}</a></td>'
            f'<td data-v="{_esc(p["rival_plan"])}">{_esc(p["rival_plan"])}'
            f'{" <span class=tag>fallback</span>" if p["method"] == "fallback" else ""}'
            f'{" <span class=tag>override</span>" if p["method"] == "override" else ""}</td>'
            f'<td data-v="{p["omantel_price"] or 0}">{fmt(p["omantel_price"])} / {fmt(p["rival_price"])}</td>'
            f'<td data-v="{p["score"]}" class="num {_position_class(p["position"])}">{p["score"]:+.1f}</td>'
            f'<td data-v="{_esc(p["position"])}"><span class="pill {_position_class(p["position"])}">{_esc(p["position"])}</span></td>'
            f'<td data-v="{p["threat"]}" class="num">{fmt(p["threat"], 1)}</td>'
            f'<td data-v="{p["exposure"] if p["exposure"] is not None else -1}" class="num">{exposure}</td>'
            f'<td data-v="{p["risk"] if p["risk"] is not None else -1}" class="num">{risk}</td>'
            f'<td data-v="{_esc(level)}"><span class="pill lvl-{_esc(level.lower().replace("/", ""))}">{_esc(level)}</span></td>'
            f'<td data-v="{gap["points"] if gap else 0}">{_point_text(gap)}</td>'
            f'<td data-v="{strength["points"] if strength else 0}">{_point_text(strength)}</td>'
            f'<td data-v="{p["nl_count"]}" class="num">{p["nl_count"]}</td>'
            "</tr>"
        )
    out.append("</tbody></table>")
    return "".join(out)


def _gap_matrix(cat: dict[str, Any]) -> str:
    params = [p for p in cat["parameters"] if p["scored"]]
    out = ['<div class="scroll"><table class="matrix"><thead><tr><th>Rival</th><th>Omantel plan</th><th>Rival plan</th>']
    out += [f'<th title="{_esc(p["label"])}">{_esc(p["label"])}<br><small>{p["share"] * 100:.0f}%</small></th>' for p in params]
    out.append("</tr></thead><tbody>")
    for p in cat["pairs"]:
        rows = {r["key"]: r for r in p["rows"]}
        out.append(f'<tr><td>{_esc(p["rival"])}</td><td>{_esc(p["omantel_plan"])}</td><td>{_esc(p["rival_plan"])}</td>')
        for param in params:
            row = rows[param["key"]]
            status = row["status"]
            text = "n/l" if status == "nl" else _pct(row["advantage"])
            out.append(f'<td class="m-{status}">{_STATUS_SYMBOL[status]} {text}</td>')
        out.append("</tr>")
    out.append("</tbody></table></div>")
    return "".join(out)


def _pair_detail(cat: dict[str, Any], index: int, pair: dict[str, Any]) -> str:
    anchor = f'{cat["key"]}-pair-{index}'
    exposure = "n/a" if pair["exposure"] is None else fmt(pair["exposure"], 1)
    risk = "n/a" if pair["risk"] is None else fmt(pair["risk"], 2)
    summary = (
        f'<summary><b>{_esc(pair["omantel_plan"])}</b> vs {_esc(pair["rival"])} <b>{_esc(pair["rival_plan"])}</b> '
        f'<span class="pill {_position_class(pair["position"])}">{pair["score"]:+.1f} {_esc(pair["position"])}</span> '
        f'<span class="muted">threat {fmt(pair["threat"], 1)} · exposure {exposure} · risk {risk} {_esc(pair["risk_level"] or "")}</span></summary>'
    )
    out = [f'<details id="{anchor}" class="pair">{summary}']
    notes = []
    for side, plan_notes in (("Omantel", pair["omantel_notes"]), (pair["rival"], pair["rival_notes"])):
        if plan_notes.get("benefit_picked") is not None and cat["key"] == "postpaid":
            flag = " (some options unpriced — value may be higher)" if plan_notes.get("benefit_unpriced") else ""
            notes.append(f'<div><b>{_esc(side)} non-telco benefits picked:</b> {_esc(plan_notes["benefit_picked"])}{_esc(flag)}</div>')
        if plan_notes.get("data_quality_flag"):
            notes.append(f'<div class="warn"><b>{_esc(side)} data-quality flag:</b> {_esc(plan_notes["data_quality_flag"])}</div>')
    if pair["method"] == "fallback":
        notes.append('<div class="muted">Paired across contract types (no plan in the same contract group within the price limit).</div>')
    out += notes
    out.append(
        '<table class="detail"><thead><tr><th>Parameter</th><th>Better if</th><th>Omantel</th><th>'
        f'{_esc(pair["rival"])}</th><th>Δ</th><th>Status</th><th>Advantage</th><th>Share</th><th>Points</th></tr></thead><tbody>'
    )
    for row in pair["rows"]:
        status = row["status"]
        marker = ' <span class="nl" title="Not listed / blank in the data">n/l</span>' if row["nl"] else ""
        delta = "—" if row["delta"] is None else f'{row["delta"]:+,.2f}'.rstrip("0").rstrip(".")
        cls = "" if row["scored"] else ' class="info"'
        out.append(
            f"<tr{cls}><td>{_esc(row['label'])}{'' if row['scored'] else ' <small>(info)</small>'}</td><td>{_esc(row['better_if'])}</td>"
            f"<td>{_esc(_cell_value(row, 'omantel'))}</td><td>{_esc(_cell_value(row, 'rival'))}{marker}</td>"
            f"<td>{delta}</td><td class='m-{status}'>{_STATUS_SYMBOL[status]} {_STATUS_TEXT[status]}</td>"
            f"<td class='num'>{_pct(row['advantage'])}</td><td class='num'>{row['share'] * 100:.1f}%</td>"
            f"<td class='num'>{row['points']:+.2f}</td></tr>"
        )
    out.append(
        f'<tr class="total"><td colspan="8">Score (sum of points)</td><td class="num">{pair["score_raw"]:+.2f}</td></tr>'
        "</tbody></table></details>"
    )
    return "".join(out)


def _no_fair_match(cat: dict[str, Any]) -> str:
    nfm = cat["no_fair_match"]
    out = ["<h3>No fair match</h3>"]
    if not nfm["omantel"] and not nfm["rival"]:
        return "".join(out) + "<p class='muted'>Every plan has a partner.</p>"
    if nfm["omantel"]:
        out.append("<p>Omantel plans with no fair partner from a competitor:</p><table><thead><tr><th>Competitor</th><th>Omantel plan</th><th>Price</th><th>Reason</th></tr></thead><tbody>")
        out += [
            f'<tr><td>{_esc(x["rival"])}</td><td>{_esc(x["plan"])}</td><td>{fmt(x["price"])}</td><td>{_esc(x["reason"])}</td></tr>'
            for x in nfm["omantel"]
        ]
        out.append("</tbody></table>")
    if nfm["rival"]:
        out.append("<p>Competitor main plans never chosen as a partner:</p><table><thead><tr><th>Competitor</th><th>Plan</th><th>Price</th></tr></thead><tbody>")
        out += [f'<tr><td>{_esc(x["rival"])}</td><td>{_esc(x["plan"])}</td><td>{fmt(x["price"])}</td></tr>' for x in nfm["rival"]]
        out.append("</tbody></table>")
    return "".join(out)


def _settings_panel(cat: dict[str, Any]) -> str:
    s = cat["settings"]
    rules = cat["pairing_rules"]
    out = ['<details class="panel"><summary><b>Weights &amp; settings</b></summary>']
    out.append('<div class="cols"><div><table><thead><tr><th>Group</th><th>Parameter</th><th>Better if</th><th>Scored</th><th>Weight</th><th>Share</th></tr></thead><tbody>')
    for p in cat["parameters"]:
        out.append(
            f'<tr><td>{_esc(p["group"])}</td><td>{_esc(p["label"])}</td><td>{_esc(p["better_if"])}</td>'
            f'<td>{"Yes" if p["scored"] else "No"}</td><td class="num">{p["weight"]:g}</td><td class="num">{p["share"] * 100:.1f}%</td></tr>'
        )
    out.append(f'<tr class="total"><td colspan="4">Total of scored weights</td><td class="num">{cat["total_scored_weight"]:.3f}</td><td class="num">100%</td></tr></tbody></table></div>')
    rows = [
        ("Par band (|advantage| ≤)", s["par_band"]),
        ("Overall position threshold", s["position_threshold"]),
        ("Competitive threat threshold", s["threat_threshold"]),
        ("Customer weight in exposure", s["exposure"]["customer_weight"]),
        ("Revenue weight in exposure", s["exposure"]["revenue_weight"]),
        ("Risk MEDIUM from", s["risk"]["medium_from"]),
        ("Risk HIGH from", s["risk"]["high_from"]),
        ("Blank rule", s["blank_rule"]),
        ("Pairing: price tolerance", f'±{rules["price_tolerance"]:.0%}'),
        ("Pairing: hard groups", ", ".join(rules["hard_groups"])),
        ("Pairing: soft group", rules["soft_group"] or "—"),
        ("Pairing: distance", rules["distance"]),
        ("Pairing: manual overrides", len(rules["overrides"])),
    ]
    if cat["tiers"]:
        rows += [("Local-voice tier 2 from (min)", cat["tiers"]["medium_from"]), ("Local-voice tier 3 from (min)", cat["tiers"]["high_from"])]
    rows += [
        ("Biggest plan — customers", fmt(cat["max_customers"], 0) if cat["max_customers"] else "n/a"),
        ("Biggest plan — revenue (OMR)", fmt(cat["max_revenue"], 0) if cat["max_revenue"] else "n/a"),
    ]
    out.append('<div><table><thead><tr><th>Setting</th><th>Value</th></tr></thead><tbody>')
    out += [f"<tr><td>{_esc(k)}</td><td>{_esc(v)}</td></tr>" for k, v in rows]
    out.append("</tbody></table></div></div></details>")
    return "".join(out)


def _tab(cat: dict[str, Any], active: bool) -> str:
    k = cat["kpis"]
    exposure_note = ""
    if cat["max_customers"] is None:
        exposure_note = '<p class="muted">No Omantel usage data for this category: exposure and risk show n/a; the threat (score gap) is still shown.</p>'
    kpis = "".join(
        [
            _kpi("Pairs compared", k["pairs"]),
            _kpi("Omantel ahead", k["omantel_ahead"], "good"),
            _kpi("Balanced", k["balanced"], "neutral"),
            _kpi("Rival ahead", k["rival_ahead"], "bad"),
            _kpi("HIGH risk", k["high"], "bad"),
            _kpi("MEDIUM risk", k["medium"], "warn"),
        ]
    )
    details = "".join(_pair_detail(cat, i, p) for i, p in enumerate(cat["pairs"]))
    counts = ", ".join(f"{_esc(n)}: {c}" for n, c in cat["rival_plan_counts"].items())
    return (
        f'<section class="tab{" active" if active else ""}" id="tab-{cat["key"]}">'
        f'<div class="kpis">{kpis}</div>{exposure_note}'
        f'<p class="muted">{cat["omantel_plan_count"]} Omantel plans in scope · competitor main plans — {counts}</p>'
        f"<h3>Summary by pair</h3>{_summary_table(cat)}"
        f"<h3>Gap matrix</h3><p class='muted'>▲ Omantel better · ▼ rival better · ● par (within ±{cat['settings']['par_band']:.0%}) · ○ not listed (Neutral). Column header shows the share of score.</p>{_gap_matrix(cat)}"
        f'<h3>Pair details</h3><div class="toolbar"><button type="button" data-expand="1">Expand all</button><button type="button" data-expand="0">Collapse all</button></div>{details}'
        f"{_no_fair_match(cat)}{_settings_panel(cat)}</section>"
    )


_CSS = """
:root{--bg:#f6f7f9;--fg:#1c2330;--card:#fff;--line:#dfe3ea;--muted:#667085;--good:#1a7f4b;--bad:#c0392b;--warn:#b7791f;--neu:#667085;--accent:#2b5fd9;--goodbg:#e3f4ea;--badbg:#fbe5e2;--warnbg:#fbf0d9;--neubg:#eceff3}
@media (prefers-color-scheme:dark){:root{--bg:#10141b;--fg:#e6e9ef;--card:#181e28;--line:#2a3342;--muted:#9aa4b5;--good:#5fd391;--bad:#ff8577;--warn:#f0c06a;--neu:#9aa4b5;--accent:#7fa6ff;--goodbg:#15352a;--badbg:#3b1f1c;--warnbg:#3a2f17;--neubg:#232b38}}
*{box-sizing:border-box}body{margin:0;font:14px/1.45 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif;background:var(--bg);color:var(--fg)}
header{padding:18px 24px;border-bottom:1px solid var(--line);background:var(--card)}h1{margin:0;font-size:20px}h3{margin:26px 0 8px}
main{padding:0 24px 40px}.muted{color:var(--muted)}small{color:var(--muted)}
.tabs{display:flex;gap:6px;margin:16px 0}.tabs button{padding:8px 16px;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:6px;cursor:pointer;font-size:14px}.tabs button.active{background:var(--accent);color:#fff;border-color:var(--accent)}
.tab{display:none}.tab.active{display:block}
.kpis{display:flex;flex-wrap:wrap;gap:10px;margin:8px 0}.kpi{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:10px 16px;min-width:120px}.kpi-v{font-size:24px;font-weight:600}.kpi-l{color:var(--muted);font-size:12px}
.kpi.good .kpi-v{color:var(--good)}.kpi.bad .kpi-v{color:var(--bad)}.kpi.warn .kpi-v{color:var(--warn)}
table{border-collapse:collapse;width:100%;background:var(--card);border:1px solid var(--line)}th,td{padding:6px 9px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}th{background:var(--neubg);font-weight:600;position:sticky;top:0}
td.num{text-align:right;font-variant-numeric:tabular-nums}.scroll{overflow:auto;max-height:70vh}
table.sortable th{cursor:pointer;user-select:none}table.sortable th.asc::after{content:" ▲"}table.sortable th.desc::after{content:" ▼"}
.pill{display:inline-block;padding:1px 8px;border-radius:10px;font-size:12px;white-space:nowrap}.pill.good{background:var(--goodbg);color:var(--good)}.pill.bad{background:var(--badbg);color:var(--bad)}.pill.neutral{background:var(--neubg);color:var(--neu)}
.pill.lvl-high{background:var(--badbg);color:var(--bad)}.pill.lvl-medium{background:var(--warnbg);color:var(--warn)}.pill.lvl-low{background:var(--goodbg);color:var(--good)}.pill.lvl-na{background:var(--neubg);color:var(--neu)}
td.good{color:var(--good)}td.bad{color:var(--bad)}.tag{font-size:11px;background:var(--warnbg);color:var(--warn);border-radius:4px;padding:0 5px}
.matrix td{text-align:center;white-space:nowrap;font-size:12px}.m-ahead{color:var(--good);background:var(--goodbg)}.m-behind{color:var(--bad);background:var(--badbg)}.m-par{color:var(--neu)}.m-nl{color:var(--muted);font-style:italic}
details.pair,details.panel{background:var(--card);border:1px solid var(--line);border-radius:8px;margin:8px 0;padding:8px 12px}details>summary{cursor:pointer}details table{margin-top:8px}
.detail tr.info td{color:var(--muted)}.detail tr.total td{font-weight:600}.nl{font-size:11px;background:var(--warnbg);color:var(--warn);border-radius:4px;padding:0 4px}.warn{color:var(--warn)}
.cols{display:grid;grid-template-columns:2fr 1fr;gap:16px}@media(max-width:900px){.cols{grid-template-columns:1fr}}
.toolbar button{margin-right:6px;padding:4px 10px;border:1px solid var(--line);background:var(--card);color:var(--fg);border-radius:6px;cursor:pointer}
footer{padding:16px 24px;border-top:1px solid var(--line);color:var(--muted);font-size:12px}
"""

_JS = """
(function(){
  var tabs=document.querySelectorAll('.tabs button'),secs=document.querySelectorAll('.tab');
  function show(id){tabs.forEach(function(b){b.classList.toggle('active',b.dataset.tab===id)});secs.forEach(function(s){s.classList.toggle('active',s.id==='tab-'+id)});}
  tabs.forEach(function(b){b.addEventListener('click',function(){show(b.dataset.tab);history.replaceState(null,'','#'+b.dataset.tab)})});
  var h=location.hash.replace('#','');if(h&&document.getElementById('tab-'+h))show(h);
  document.querySelectorAll('table.sortable').forEach(function(t){
    t.querySelectorAll('th').forEach(function(th,i){th.addEventListener('click',function(){
      var asc=!th.classList.contains('asc');t.querySelectorAll('th').forEach(function(x){x.classList.remove('asc','desc')});th.classList.add(asc?'asc':'desc');
      var body=t.tBodies[0],rows=Array.prototype.slice.call(body.rows);
      rows.sort(function(a,b){var x=a.cells[i].dataset.v,y=b.cells[i].dataset.v,nx=parseFloat(x),ny=parseFloat(y);
        var r=(!isNaN(nx)&&!isNaN(ny))?nx-ny:String(x).localeCompare(String(y));return asc?r:-r});
      rows.forEach(function(r){body.appendChild(r)});});});
  });
  document.querySelectorAll('[data-open]').forEach(function(a){a.addEventListener('click',function(e){
    var d=document.getElementById(a.dataset.open);if(d){d.open=true;d.scrollIntoView({behavior:'smooth',block:'start'});e.preventDefault();}});});
  document.querySelectorAll('[data-expand]').forEach(function(b){b.addEventListener('click',function(){
    b.closest('section').querySelectorAll('details.pair').forEach(function(d){d.open=b.dataset.expand==='1'})});});
})();
"""


def render_html(data: dict[str, Any]) -> str:
    """Render the self-contained HTML report (tabs, KPI strip, tables, matrix, details)."""

    cats = data["categories"]
    buttons = "".join(
        f'<button type="button" data-tab="{k}" class="{"active" if i == 0 else ""}">{_esc(cats[k]["label"])}</button>'
        for i, k in enumerate(TAB_ORDER)
    )
    tabs = "".join(_tab(cats[k], i == 0) for i, k in enumerate(TAB_ORDER))
    src = data["sources"]
    comp_files = "; ".join(f"{cat}/{op}: {path}" for cat, ops in src["competitors"].items() for op, path in ops.items())
    footer = (
        f'Data sources — Omantel: {_esc(src["omantel_prepaid_catalogue"])}, {_esc(src["omantel_postpaid_catalogue"])}, '
        f'{_esc(src["omantel_hbb_catalogue"])}; performance: {_esc(src["performance"])}; benefit values: {_esc(src["benefit_values"])}; '
        f'competitors: {_esc(comp_files)}; settings: {_esc(src["config"])}. Generated {_esc(data["generated_at"])}. '
        "Deterministic workbook-style scoring (no LLM)."
    )
    return (
        "<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Market Pulse — Gap Analysis (workbook style)</title>"
        f"<style>{_CSS}</style></head><body>"
        "<header><h1>Market Pulse — Omantel gap analysis</h1>"
        "<div class='muted'>Prepaid · Postpaid · Home Broadband — Omantel vs Ooredoo and Vodafone, same method as the business workbooks</div></header>"
        f"<main><div class='tabs'>{buttons}</div>{tabs}</main>"
        f"<footer>{footer}</footer><script>{_JS}</script></body></html>"
    )


def write_reports(data: dict[str, Any], html_path: Union[str, Path], json_path: Union[str, Path]) -> None:
    """Write the HTML report and the JSON with all computed numbers."""

    html_target, json_target = Path(html_path), Path(json_path)
    html_target.parent.mkdir(parents=True, exist_ok=True)
    html_target.write_text(render_html(data), encoding="utf-8")
    json_target.write_text(json.dumps(data, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    logger.info("Wrote %s and %s", html_target, json_target)
