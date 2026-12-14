"""Dataset for the EXISTING business report, produced by the workbook-style engine.

``scripts/report_template.html`` (rendered by ``services/business_report_service``)
consumes a dataset of ``competitors`` / ``records`` / ``no_match`` /
``portfolio_analysis`` ... This module builds that same shape from the
deterministic engine (Omantel-centric pairs, workbook parameters, score, threat,
exposure, risk) for Ooredoo and Vodafone across prepaid, postpaid and home
internet. One record per workbook pair.

Narratives (``gap_summary`` / ``key_issue`` / ``business_explanation``) go
through the existing LLM layer (``llm/narrative_generator``) with a
deterministic fallback; the portfolio advisor runs on the new records unchanged.
"""

from __future__ import annotations

import logging
import re
import statistics
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional, Union

from market_pulse.config.settings import Settings, get_settings
from market_pulse.workbook_gap import addons as addons_mod
from market_pulse.workbook_gap import capabilities, loaders
from market_pulse.workbook_gap import similarity as similarity_mod
from market_pulse.workbook_gap.benefits import load_benefit_config
from market_pulse.workbook_gap.config import (
    REPO_ROOT,
    CategoryConfig,
    GapWorkbookConfig,
    PairingRules,
    SubTypeMatching,
    load_gap_config,
)
from market_pulse.workbook_gap.pairing import PairingResult, PlanPair, pair_plans
from market_pulse.workbook_gap.report import TAB_ORDER, load_category_profiles
from market_pulse.workbook_gap.scoring import (
    PairResult,
    PlanProfile,
    RowResult,
    UsageRecord,
    plan_usage,
    score_pair,
    usage_for,
    usage_maxima,
)

logger = logging.getLogger(__name__)

Narrator = Callable[[dict[str, Any]], tuple[dict[str, str], str]]

#: Engine category key -> category name used in the report / competitor files.
REPORT_CATEGORY = {"prepaid": "prepaid", "postpaid": "postpaid", "hbb": "home_internet"}

_POSITION = {"Omantel ahead": "OMANTEL_ADVANTAGE", "Balanced": "BALANCED"}
_ROW_POSITION = {"ahead": "OMANTEL_ADVANTAGE", "behind": "COMPETITOR_ADVANTAGE", "par": "BALANCED", "nl": "NOT_SCORED"}

SETTINGS_FILE = "config/gap_workbook.yaml"


def short_label(label: str) -> str:
    """Parameter label without unit / explanation parentheses (``Open data (...) (GB)`` -> ``Open data``)."""

    previous = None
    while previous != label:
        previous = label
        label = re.sub(r"\s*\([^()]*\)\s*$", "", label)
    return label.strip()


def key_name(key: str) -> str:
    """Metric key as used in the report data (upper-case, underscores)."""

    return key.upper()


def overall_position(position: str) -> str:
    """Engine position text -> ``OMANTEL_ADVANTAGE`` / ``BALANCED`` / ``COMPETITOR_ADVANTAGE``."""

    return _POSITION.get(position, "COMPETITOR_ADVANTAGE")


def product_type_of(plan: PlanProfile) -> str:
    """Product type for grouping; home internet uses the technology."""

    if plan.product_type:
        return plan.product_type
    return (plan.technology_group or "OTHER").upper().replace(" ", "_")


def pairing_rule_text(category: CategoryConfig, pair: PlanPair) -> tuple[str, str]:
    """Human text of the pairing rule actually used, and its confidence (HIGH / MEDIUM)."""

    tolerance = f"{category.pairing.price_tolerance:.0%}"
    omantel, rival = pair.omantel, pair.rival
    if pair.method == "override":
        return "Manual override (config/gap_workbook.yaml)", "HIGH"
    if category.key == "prepaid":
        sub = ""
        if category.pairing.sub_types.enabled:
            sub = f", sub type ({category.pairing.sub_types.key(omantel.sub_product_type)})"
        return (
            f"Same product type ({product_type_of(omantel)}){sub} and validity group ({omantel.validity_group}); "
            f"nearest price within ±{tolerance}",
            "HIGH",
        )
    if category.key == "postpaid":
        if pair.method == "fallback":
            return (
                ("" if not category.pairing.sub_types.enabled else
                 f"Same sub type ({category.pairing.sub_types.key(omantel.sub_product_type)}); ")
                + f"Contract fallback: no {omantel.contract_group} plan within ±{tolerance} price, "
                f"nearest-price plan of another contract type ({rival.contract_group})",
                "MEDIUM",
            )
        sub = ""
        if category.pairing.sub_types.enabled:
            sub = f"Same sub type ({category.pairing.sub_types.key(omantel.sub_product_type)}); "
        return f"{sub}Same contract type ({omantel.contract_group}); nearest price within ±{tolerance}", "HIGH"
    by_speed = omantel.download_mbps is not None and rival.download_mbps is not None
    basis = "nearest download speed" if by_speed else "nearest price (speed not listed)"
    if pair.method == "fallback":
        return (
            f"Contract fallback: same technology ({omantel.technology_group}), no {omantel.contract_group} "
            f"plan within ±{tolerance} price; {basis} across contracts",
            "MEDIUM",
        )
    return f"Same technology ({omantel.technology_group}) and contract ({omantel.contract_group}); {basis}", "HIGH"


def rule_with_similarity(
    category: CategoryConfig, pair: PlanPair, plan_role: str = "MAIN_PLAN", rule: Optional[tuple[str, str]] = None
) -> tuple[str, str, Optional[float]]:
    """Pairing text and confidence with the legacy similarity added (LOW when weak), and the score.

    ``rule`` is the add-on rule (text, confidence); main plans use ``pairing_rule_text``.
    """

    rule_text, confidence = rule if rule is not None else pairing_rule_text(category, pair)
    score = similarity_mod.pair_similarity(category.key, plan_role, pair.omantel, pair.rival)
    rule_text, confidence = similarity_mod.with_similarity(rule_text, confidence, score)
    return rule_text, confidence, score


def _display_value(row: RowResult, side: str) -> Any:
    text = row.omantel_display if side == "omantel" else row.rival_display
    value = row.omantel if side == "omantel" else row.rival
    if row.kind in ("rank", "info") and text:
        return text
    if isinstance(value, float):
        return round(value, 2)
    return value


def _metric_gaps(result: PairResult) -> dict[str, dict[str, Any]]:
    gaps: dict[str, dict[str, Any]] = {}
    for row in result.rows:
        position = _ROW_POSITION[row.status] if row.scored else "INFO"
        gaps[row.key] = {
            "label": row.label,
            "short_label": short_label(row.label),
            "scored": row.scored,
            "better_if": row.better_if,
            "competitor": _display_value(row, "rival"),
            "omantel": _display_value(row, "omantel"),
            "gap_pct": round(row.advantage * 100, 1),
            "position": position,
            # Workbook "Δ (Omantel − rival)" (numeric rows only) and "Status" (ahead / behind / par / nl).
            "delta": None if row.delta is None else round(row.delta, 4),
            "status": row.status,
            "advantage": round(row.advantage, 4),
            "points": round(row.points, 3),
            "share_pct": round(row.share * 100, 2),
            "nl": row.nl,
        }
    return gaps


def _risk_reasons(result: PairResult, customer: Optional[float], revenue: Optional[float]) -> list[str]:
    if result.exposure is None:
        return ["No usage data for this Omantel plan: exposure and risk are not calculated; the competitive threat is still valid."]
    reasons = []
    if result.threat > 0:
        reasons.append(f"Pair score {result.score:+.1f} is below the threat threshold, so the competitive threat is {result.threat:.1f}.")
    else:
        reasons.append(f"Pair score {result.score:+.1f} does not fall below the threat threshold: no competitive threat.")
    parts = [f"customers {customer:.1f}" if customer is not None else None, f"revenue {revenue:.1f}" if revenue is not None else None]
    reasons.append(f"Business exposure is {result.exposure:.1f}/100 ({', '.join(p for p in parts if p)}).")
    reasons.append(f"Risk = threat x exposure / 100 = {result.risk:.2f} ({result.risk_level}).")
    return reasons


def build_record(
    category: CategoryConfig,
    pair: PlanPair,
    result: PairResult,
    usage: Optional[UsageRecord],
    maxima: tuple[Optional[float], Optional[float]],
    competitor_label: str,
    window_months: Optional[int],
    *,
    rule: Optional[tuple[str, str]] = None,
    plan_role: str = "MAIN_PLAN",
    omantel_addons: Optional[list[PlanProfile]] = None,
) -> dict[str, Any]:
    """One report record for one workbook pair (same fields the template reads).

    ``rule`` (text, confidence) replaces the main-plan pairing text (add-ons);
    ``plan_role`` is ``MAIN_PLAN`` or ``ADDON``. ``omantel_addons`` (main plans only) turns on the
    capability insights: features the competitor plan has and the Omantel plan lacks, with the
    Omantel add-ons that give them.
    """

    insights = (
        capabilities.capability_insights(pair.omantel, pair.rival, omantel_addons)
        if omantel_addons is not None and plan_role == "MAIN_PLAN"
        else []
    )
    gaps = _metric_gaps(result)
    scored_rows = [r for r in result.rows if r.scored]
    competitor_adv = [key_name(r.key) for r in scored_rows if r.status == "behind"]
    omantel_adv = [key_name(r.key) for r in scored_rows if r.status == "ahead"]
    gap = result.biggest_gap
    rule_text, confidence, match_similarity = rule_with_similarity(category, pair, plan_role, rule)

    customer_exp = revenue_exp = None
    if usage is not None and usage.customers is not None and maxima[0]:
        customer_exp = min(100.0, usage.customers / maxima[0] * 100)
        if usage.revenue is not None and maxima[1]:
            revenue_exp = min(100.0, usage.revenue / maxima[1] * 100)
    scored = result.exposure is not None
    reasons = _risk_reasons(result, customer_exp, revenue_exp)

    return {
        "competitor": competitor_label,
        "competitor_plan_id": pair.rival.plan_id or "",
        "competitor_plan": pair.rival.name,
        "omantel_plan_id": pair.omantel.plan_id or "",
        "omantel_plan": pair.omantel.name,
        "category": REPORT_CATEGORY[category.key],
        "product_type": product_type_of(pair.omantel),
        "sub_product_type": pair.omantel.sub_product_type,
        "competitor_sub_product_type": pair.rival.sub_product_type,
        "plan_role": plan_role,
        "similarity_score": None,
        # Legacy similarity of the pair (display / weak-match flag only; similarity.py)
        "match_similarity": match_similarity,
        "match_confidence": confidence,
        "pairing_rule": rule_text,
        "pairing_confidence": confidence,
        "pairing_method": pair.method,
        "gap_analysis_status": "ANALYZED",
        "match_status": "MATCHED",
        "commercial_position_score": round(result.score, 2),
        "overall_position": overall_position(result.position),
        "primary_attention_area": key_name(gap.key) if gap else "BALANCED",
        "primary_attention_label": short_label(gap.label) if gap else "BALANCED",
        "competitor_advantages": ", ".join(competitor_adv),
        "omantel_advantages": ", ".join(omantel_adv),
        "capability_gaps": capabilities.capability_gaps_text(insights),
        "capability_insights": insights,
        "competitive_threat_score": round(result.threat, 2),
        "avg_active_users_6m": None if usage is None else usage.customers,
        "avg_product_arpu_6m": None if usage is None else usage.arpu,
        "avg_monthly_revenue_6m": None if usage is None else usage.revenue,
        "customer_exposure_score": customer_exp,
        "revenue_exposure_score": revenue_exp,
        "business_exposure_score": result.exposure,
        "risk_score": result.risk,
        "risk_level": result.risk_level,
        "risk_status": "SCORED" if scored else "NOT_SCORED",
        # No usage data -> risk n/a; the action table then ranks this pair by its threat (Q27).
        "rank_by": "risk" if scored else "threat",
        "risk_reasons": "; ".join(r.rstrip(".") for r in reasons),
        "not_listed_count": result.nl_count,
        "gap_summary": None,
        "key_issue": None,
        "business_explanation": None,
        "narrative_source": None,
        "offer_scope": "ATL",
        "omantel_offer_scope": "ATL",
        "performance_window_months": window_months if scored else None,
        "metric_gaps": gaps,
        "competitor_extra_benefits": pair.rival.extra_benefits,
        "omantel_extra_benefits": pair.omantel.extra_benefits,
    }


def _parameters(category: CategoryConfig) -> list[dict[str, Any]]:
    return [
        {
            "key": p.key,
            "label": p.label,
            "short_label": short_label(p.label),
            "group": p.group,
            "better_if": p.better_if,
            "kind": p.kind,
            "weight": p.weight,
            "share": round(category.share(p), 6),
            "scored": p.scored,
        }
        for p in category.parameters
    ]


def _hard_key(plan: PlanProfile, rules: PairingRules) -> tuple:
    """The plan's "kind" for no-match classification: hard groups (+ sub type when that matching is on)."""

    key = tuple(getattr(plan, g, None) for g in rules.hard_groups)
    if rules.sub_types.enabled:
        key += (rules.sub_types.key(plan.sub_product_type),)
    return key


def _missing_sub_type(plan: PlanProfile, sub_types: SubTypeMatching) -> bool:
    return sub_types.enabled and sub_types.key(plan.sub_product_type) is None


def _price_fields(plan: PlanProfile) -> dict[str, Any]:
    """Price and validity of an unmatched plan (tells apart catalogue rows with the same name)."""

    return {"price_omr": plan.price, "validity_days": plan.validity_days}


def _no_match_rows(
    category: CategoryConfig,
    competitor_label: str,
    omantel: list[PlanProfile],
    rival_plans: list[PlanProfile],
    unpaired: list[tuple[PlanProfile, str]],
    unused: list[PlanProfile],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    rules = category.pairing
    omantel_groups = {_hard_key(p, rules) for p in omantel}
    kind = " / ".join(rules.hard_groups + (["sub_product_type"] if rules.sub_types.enabled else []))
    base = {"competitor": competitor_label, "category": REPORT_CATEGORY[category.key], "offer_scope": "ATL",
            "omantel_match": None, "similarity_score": None, "match_confidence": None}
    for plan in unused:
        direct = _hard_key(plan, rules) in omantel_groups
        if _missing_sub_type(plan, rules.sub_types):
            reason = "The competitor plan has no sub_product_type, so it cannot be compared."
        elif direct:
            reason = "Omantel has plans of the same kind, but none paired with this plan as its nearest partner within the price limit."
        else:
            reason = f"Omantel has no in-scope plan of this kind ({kind})."
        rows.append({
            **base, "competitor_plan": plan.name, "role": "Competitor plan", "product_type": product_type_of(plan),
            "sub_product_type": plan.sub_product_type,
            **_price_fields(plan),
            "match_status": "NO_GOOD_MATCH" if direct else "NO_DIRECT_MATCH",
            "reason": reason,
        })
    for plan, reason in unpaired:
        rows.append({
            **base, "competitor_plan": plan.name, "role": "Omantel plan", "product_type": product_type_of(plan),
            "sub_product_type": plan.sub_product_type,
            **_price_fields(plan),
            "match_status": "NO_DIRECT_MATCH" if reason.startswith("no competitor plan of the same") else "NO_GOOD_MATCH",
            "reason": f"No fair {competitor_label} partner: {reason}.",
        })
    return rows


def _competitor_summary(
    label: str, run_id: str, records: list[dict[str, Any]], plan_counts: dict[str, int],
    product_types: Counter, match_counts: Counter,
) -> dict[str, Any]:
    scored = [r for r in records if r["risk_status"] == "SCORED"]
    risks = [r["risk_score"] for r in scored if r["risk_score"] is not None]
    scores = [r["commercial_position_score"] for r in records]
    return {
        "name": label, "label": label, "offer_scope": "ATL", "run_id": run_id, "competitor_run_id": None,
        "total_plans": sum(plan_counts.values()),
        "category_counts": dict(plan_counts),
        "product_type_counts": dict(product_types),
        "match_status_counts": dict(match_counts),
        "overall_position_counts": dict(Counter(r["overall_position"] for r in records)),
        "risk_level_counts": dict(Counter(r["risk_level"] for r in scored)),
        "analyzed_count": len(records),
        "scored_count": len(scored),
        "narrative_generated_count": sum(1 for r in records if r.get("narrative_source") == "LLM_GENERATED"),
        "avg_commercial_position_score": round(statistics.mean(scores), 2) if scores else None,
        "min_commercial_position_score": round(min(scores), 2) if scores else None,
        "avg_risk_score": round(statistics.mean(risks), 2) if risks else None,
        "max_risk_score": round(max(risks), 2) if risks else None,
    }


def retrying_advisor(attempts: int = 3) -> Callable[[dict[str, Any]], Any]:
    """Portfolio advisor that retries a segment, feeding the validation error back to the model.

    Implemented in ``llm/portfolio_advisor`` (``generate_segment_advice_with_retry``); a long
    segment can overshoot the 500-character schema limit and a retry that says so usually fixes it.
    After the last attempt the error is raised so the portfolio service uses its fallback.
    """

    from market_pulse.llm import portfolio_advisor

    def advise(payload: dict[str, Any]) -> Any:
        return portfolio_advisor.generate_segment_advice_with_retry(payload, attempts=attempts)

    return advise


def competitor_profiles(
    config: GapWorkbookConfig,
    category_key: str,
    operator: str,
    plans: list[dict[str, Any]],
    benefits: Any,
) -> list[PlanProfile]:
    """Competitor main-plan profiles for one category from raw plan dicts."""

    category = config.category(category_key)
    if category_key == "prepaid":
        return loaders.competitor_prepaid_profiles(category, operator, plans)
    if category_key == "postpaid":
        return loaders.competitor_postpaid_profiles(category, benefits, operator, plans)
    return loaders.competitor_hbb_profiles(category, operator, plans)


def omantel_profiles(config: GapWorkbookConfig, category_key: str, csv_path: Union[str, Path], benefits: Any) -> list[PlanProfile]:
    """Omantel in-scope profiles for one category from a catalogue CSV (scope rules Q20 / Q25)."""

    category = config.category(category_key)
    if category_key == "prepaid":
        return loaders.omantel_prepaid_profiles(category, csv_path)
    if category_key == "postpaid":
        return loaders.omantel_postpaid_profiles(category, csv_path, benefits)
    return loaders.omantel_hbb_profiles(category, csv_path)


@dataclass
class CategoryOutcome:
    """Pairing and scoring of one competitor in one category."""

    category: CategoryConfig
    omantel: list[PlanProfile]
    rival_plans: list[PlanProfile]
    pairing: PairingResult
    scored: list[tuple[PlanPair, PairResult, Optional[UsageRecord]]]
    maxima: tuple[Optional[float], Optional[float]]
    match_counts: Counter = field(default_factory=Counter)


def analyse_competitor_category(
    category: CategoryConfig,
    omantel: list[PlanProfile],
    rival_plans: list[PlanProfile],
    operator: str,
    label: str,
    usage_by_plan_id: dict[str, UsageRecord],
) -> CategoryOutcome:
    """Pair (Omantel-centric) and score one competitor's plans in one category."""

    maxima = usage_maxima(usage_by_plan_id)
    pairing = pair_plans(omantel, rival_plans, category.pairing, operator)
    scored = []
    for pair in pairing.pairs:
        usage = plan_usage(pair.omantel, usage_by_plan_id)
        scored.append((pair, score_pair(category, pair.omantel, pair.rival, label, usage, maxima, pair.method), usage))
    counts: Counter = Counter()
    groups = {_hard_key(o, category.pairing) for o in omantel}
    counts["MATCHED"] += len({p.rival.name for p in pairing.pairs})
    for plan in pairing.unused_rival:
        counts["NO_GOOD_MATCH" if _hard_key(plan, category.pairing) in groups else "NO_DIRECT_MATCH"] += 1
    return CategoryOutcome(category, omantel, rival_plans, pairing, scored, maxima, counts)


def outcome_records(
    outcome: CategoryOutcome,
    label: str,
    window_months: Optional[int] = 6,
    omantel_addons: Optional[list[PlanProfile]] = None,
) -> list[dict[str, Any]]:
    """Report records (template shape) of one outcome, without narratives.

    ``omantel_addons`` (the category's Omantel add-ons) adds the capability insights.
    """

    return [
        build_record(
            outcome.category, pair, result, usage, outcome.maxima, label, window_months, omantel_addons=omantel_addons
        )
        for pair, result, usage in outcome.scored
    ]


def outcome_no_match(outcome: CategoryOutcome, label: str) -> list[dict[str, Any]]:
    """"No fair match" rows (both sides) of one outcome."""

    return _no_match_rows(
        outcome.category, label, outcome.omantel, outcome.rival_plans,
        outcome.pairing.unpaired_omantel, outcome.pairing.unused_rival,
    )


# ---------------------------------------------------------------------------
# Add-ons (prepaid, postpaid, HBB): same scoring, add-on pairing and per-type parameters
# ---------------------------------------------------------------------------

#: categories whose add-ons can be compared (each still needs ``addons.enabled`` in the config)
ADDON_CATEGORIES = ("prepaid", "postpaid", "hbb")


def addons_enabled(category: CategoryConfig) -> bool:
    """True when the category compares add-ons."""

    return category.key in ADDON_CATEGORIES and category.addons is not None and category.addons.enabled


def omantel_addon_profiles(config: GapWorkbookConfig, category_key: str, csv_path: Union[str, Path]) -> list[PlanProfile]:
    """Omantel in-scope add-ons for one category (prepaid / postpaid / HBB; empty otherwise)."""

    category = config.category(category_key)
    if not addons_enabled(category):
        return []
    if category_key == "hbb":
        return addons_mod.omantel_hbb_addon_profiles(category, csv_path)
    if category_key == "postpaid":
        return addons_mod.omantel_postpaid_addon_profiles(category, csv_path)
    return addons_mod.omantel_prepaid_addon_profiles(category, csv_path)


def competitor_addon_profiles(
    config: GapWorkbookConfig, category_key: str, operator: str, plans: list[dict[str, Any]]
) -> list[PlanProfile]:
    """A competitor's in-scope add-ons for one category (prepaid / postpaid / HBB; empty otherwise)."""

    category = config.category(category_key)
    if not addons_enabled(category):
        return []
    if category_key == "hbb":
        return addons_mod.competitor_hbb_addon_profiles(category, operator, plans)
    return addons_mod.competitor_prepaid_addon_profiles(category, operator, plans)


def read_addon_plans(path: Union[str, Path], plans_key: str) -> list[dict[str, Any]]:
    """A competitor file's add-on list; a file without that list has no add-ons (logged)."""

    try:
        return loaders.read_competitor_plans(path, plans_key)
    except ValueError:
        logger.warning("%s has no %r list: no add-ons compared for this competitor", path, plans_key)
        return []


@dataclass
class AddonOutcome:
    """Add-on pairing and scoring of one competitor in one category."""

    category: CategoryConfig
    omantel: list[PlanProfile]
    rival_plans: list[PlanProfile]
    pairing: PairingResult
    scored: list[tuple[PlanPair, PairResult, Optional[UsageRecord], CategoryConfig]]
    maxima: tuple[Optional[float], Optional[float]]
    match_counts: Counter = field(default_factory=Counter)


def analyse_competitor_addons(
    category: CategoryConfig,
    omantel_addons: list[PlanProfile],
    rival_addons: list[PlanProfile],
    operator: str,
    label: str,
    usage_by_plan_id: dict[str, UsageRecord],
) -> AddonOutcome:
    """Pair (Omantel-centric) and score one competitor's add-ons; exposure is relative to the biggest add-on."""

    assert category.addons is not None
    maxima = usage_maxima(usage_by_plan_id)
    pairing = addons_mod.pair_addons(omantel_addons, rival_addons, category.addons, operator)
    scored = []
    type_categories: dict[str, CategoryConfig] = {}
    for pair in pairing.pairs:
        addon_type = pair.omantel.product_type or ""
        if addon_type not in type_categories:
            type_categories[addon_type] = category.addon_category(addon_type)
        type_category = type_categories[addon_type]
        usage = plan_usage(pair.omantel, usage_by_plan_id)
        result = score_pair(type_category, pair.omantel, pair.rival, label, usage, maxima, pair.method)
        scored.append((pair, result, usage, type_category))
    counts: Counter = Counter()
    counts["MATCHED"] += len({p.rival.name for p in pairing.pairs})
    for plan in pairing.unused_rival:
        counts["NO_GOOD_MATCH" if addons_mod.is_direct(plan, omantel_addons, category.addons) else "NO_DIRECT_MATCH"] += 1
    return AddonOutcome(category, list(omantel_addons), list(rival_addons), pairing, scored, maxima, counts)


def addon_records(outcome: AddonOutcome, label: str, window_months: Optional[int] = 6) -> list[dict[str, Any]]:
    """Report records (template shape, ``plan_role = ADDON``) of one add-on outcome, without narratives."""

    assert outcome.category.addons is not None
    records = []
    for pair, result, usage, type_category in outcome.scored:
        record = build_record(
            type_category, pair, result, usage, outcome.maxima, label, window_months,
            rule=addons_mod.addon_rule_text(outcome.category.addons, pair), plan_role=addons_mod.PLAN_ROLE,
        )
        record["category"] = REPORT_CATEGORY[outcome.category.key]
        # Countries each side covers that the other does not (postpaid IDD; display only).
        record["coverage_gap"] = addons_mod.coverage_gap(pair.omantel, pair.rival, label)
        records.append(record)
    return records


def addon_no_match(outcome: AddonOutcome, label: str) -> list[dict[str, Any]]:
    """"No fair match" rows (both sides) of one add-on outcome (``plan_role = ADDON``)."""

    base = {"competitor": label, "category": REPORT_CATEGORY[outcome.category.key], "offer_scope": "ATL",
            "plan_role": addons_mod.PLAN_ROLE, "omantel_match": None, "similarity_score": None, "match_confidence": None}
    rows: list[dict[str, Any]] = []
    for plan in outcome.pairing.unused_rival:
        assert outcome.category.addons is not None
        direct = addons_mod.is_direct(plan, outcome.omantel, outcome.category.addons)
        if _missing_sub_type(plan, outcome.category.addons.pairing.sub_types):
            reason = "The competitor add-on has no sub_product_type, so it cannot be compared."
        elif direct:
            reason = "Omantel has add-ons of the same kind, but none chose this add-on as its nearest partner."
        else:
            reason = (
                "Omantel has no in-scope add-on of this kind "
                "(type / sub type / destination / roaming zone / Unlimited or limited)."
            )
        rows.append({
            **base, "competitor_plan": plan.name, "role": "Competitor add-on", "product_type": product_type_of(plan),
            "sub_product_type": plan.sub_product_type,
            **_price_fields(plan),
            "match_status": "NO_GOOD_MATCH" if direct else "NO_DIRECT_MATCH",
            "reason": reason,
        })
    for plan, reason in outcome.pairing.unpaired_omantel:
        rows.append({
            **base, "competitor_plan": plan.name, "role": "Omantel add-on", "product_type": product_type_of(plan),
            "sub_product_type": plan.sub_product_type,
            **_price_fields(plan),
            "match_status": "NO_DIRECT_MATCH",
            "reason": f"No fair {label} partner: {reason}.",
        })
    return rows


def apply_narratives(records: list[dict[str, Any]], narrator: Narrator) -> None:
    """Fill gap_summary / key_issue / business_explanation / narrative_source on every record."""

    for index, record in enumerate(records, start=1):
        narrative, source = narrator(record)
        record["gap_summary"] = narrative.get("gap_summary")
        record["key_issue"] = narrative.get("key_issue")
        record["business_explanation"] = narrative.get("business_explanation")
        record["narrative_source"] = source
        if index % 10 == 0 or index == len(records):
            logger.info("Narratives %d/%d", index, len(records))


def category_parameters(config: GapWorkbookConfig) -> dict[str, list[dict[str, Any]]]:
    """``dataset.parameters`` (per report category) from the config."""

    out = {REPORT_CATEGORY[k]: _parameters(config.category(k)) for k in TAB_ORDER}
    for key in TAB_ORDER:
        category = config.category(key)
        if not addons_enabled(category):
            continue
        assert category.addons is not None
        rows: list[dict[str, Any]] = []
        for addon_type in category.addons.types:
            for row in _parameters(category.addon_category(addon_type)):
                rows.append({**row, "addon_type": addon_type})
        if category.addons.default_type is not None:
            # parameters used by every product type not listed under ``types`` (e.g. TOURIST)
            default = category.model_copy(update={"parameters": category.addons.default_type.parameters})
            for row in _parameters(default):
                rows.append({**row, "addon_type": "OTHER"})
        out[f"{REPORT_CATEGORY[key]}_addons"] = rows
    return out


def category_scoring(config: GapWorkbookConfig) -> dict[str, dict[str, Any]]:
    """``dataset.scoring`` (per report category): the thresholds the report's score sheet explains."""

    out: dict[str, dict[str, Any]] = {}
    for key in TAB_ORDER:
        s = config.category(key).settings
        out[REPORT_CATEGORY[key]] = {
            "par_band": s.par_band,
            "position_threshold": s.position_threshold,
            "threat_threshold": s.threat_threshold,
            "customer_weight": s.exposure.customer_weight,
            "revenue_weight": s.exposure.revenue_weight,
            "risk_medium_from": s.risk.medium_from,
            "risk_high_from": s.risk.high_from,
        }
    return out


def category_list(config: GapWorkbookConfig) -> list[dict[str, str]]:
    """``dataset.categories`` for the template."""

    return [{"key": REPORT_CATEGORY[k], "label": config.category(k).label} for k in TAB_ORDER]


def competitor_summary(
    label: str, run_id: str, records: list[dict[str, Any]], plan_counts: dict[str, int],
    product_types: Counter, match_counts: Counter,
) -> dict[str, Any]:
    """Public wrapper of the per-competitor summary the template reads."""

    return _competitor_summary(label, run_id, records, plan_counts, product_types, match_counts)


def build_workbook_dataset(
    config: Optional[GapWorkbookConfig] = None,
    root: Union[str, Path, None] = None,
    *,
    narrator: Optional[Narrator] = None,
    advisor: Optional[Callable[[dict[str, Any]], Any]] = None,
    settings: Optional[Settings] = None,
    analysis_run_id: Optional[str] = None,
) -> dict[str, Any]:
    """Build the full report dataset (all categories, both competitors, narratives, portfolio advice)."""

    from market_pulse.llm.narrative_generator import generate_workbook_narrative
    from market_pulse.services.portfolio_analysis_service import build_portfolio_analysis

    config = config or load_gap_config()
    settings = settings or get_settings()
    base = Path(root) if root else REPO_ROOT
    narrator = narrator or generate_workbook_narrative
    now = datetime.now(timezone.utc)
    run_id = analysis_run_id or f"WORKBOOK-{now:%Y%m%d}"

    benefits = load_benefit_config(base / config.data.benefit_values)
    usage_by_id = loaders.load_usage_by_product_id(base / config.data.performance)

    records: list[dict[str, Any]] = []
    no_match: list[dict[str, Any]] = []
    per_comp: dict[str, dict[str, Any]] = {
        op: {"records": [], "plans": {}, "types": Counter(), "match": Counter()} for op in config.data.competitors
    }
    omantel_total = 0

    for key in TAB_ORDER:
        category = config.category(key)
        omantel, rivals = load_category_profiles(config, key, base, benefits)
        omantel_total += len(omantel)
        usage_by_plan_id = usage_for(omantel, usage_by_id)
        addon_catalogue = {
            "prepaid": config.data.prepaid_catalogue,
            "postpaid": config.data.postpaid_catalogue,
            "hbb": config.data.hbb_catalogue,
        }.get(key)
        omantel_addons = omantel_addon_profiles(config, key, base / addon_catalogue) if addon_catalogue else []
        addon_usage = usage_for(omantel_addons, usage_by_id)
        for operator, rival_plans in rivals.items():
            label = config.data.competitors[operator]
            bucket = per_comp[operator]
            outcome = analyse_competitor_category(category, omantel, rival_plans, operator, label, usage_by_plan_id)
            new_records = outcome_records(outcome, label, omantel_addons=omantel_addons)
            records.extend(new_records)
            bucket["records"].extend(new_records)
            no_match.extend(outcome_no_match(outcome, label))
            bucket["plans"][REPORT_CATEGORY[key]] = len(rival_plans)
            bucket["types"].update(product_type_of(p) for p in rival_plans)
            bucket["match"].update(outcome.match_counts)
            if omantel_addons:
                assert category.addons is not None
                path = loaders.competitor_path(config, category, operator, base)
                raw_addons = read_addon_plans(path, category.addons.competitor_plans_key)
                rival_addons = competitor_addon_profiles(config, key, operator, raw_addons)
                addon_outcome = analyse_competitor_addons(category, omantel_addons, rival_addons, operator, label, addon_usage)
                new_addon_records = addon_records(addon_outcome, label)
                records.extend(new_addon_records)
                bucket["records"].extend(new_addon_records)
                no_match.extend(addon_no_match(addon_outcome, label))

    apply_narratives(records, narrator)

    competitors = [
        _competitor_summary(config.data.competitors[op], run_id, b["records"], b["plans"], b["types"], b["match"])
        for op, b in per_comp.items()
    ]
    kwargs: dict[str, Any] = {"advisor": advisor if advisor is not None else retrying_advisor()}
    portfolio = build_portfolio_analysis(
        records, run_id=run_id, minimum_risk=settings.portfolio_analysis_minimum_risk, settings=settings, **kwargs
    )
    return {
        "mode": "workbook",
        "generated_at": now.isoformat(),
        "run_id": run_id,
        "settings_file": SETTINGS_FILE,
        "omantel_atl_products": omantel_total,
        "omantel_btl_products": None,
        "categories": category_list(config),
        "parameters": category_parameters(config),
        "scoring": category_scoring(config),
        "competitors": competitors,
        "portfolio_analysis": portfolio,
        "records": records,
        "no_match": no_match,
    }


def narrative_counts(dataset: dict[str, Any]) -> dict[str, int]:
    """Number of records per ``narrative_source`` (LLM_GENERATED vs DETERMINISTIC_FALLBACK)."""

    return dict(Counter(r.get("narrative_source") for r in dataset["records"]))


def write_workbook_business_report(
    output_path: Union[str, Path],
    *,
    config: Optional[GapWorkbookConfig] = None,
    settings: Optional[Settings] = None,
    narrator: Optional[Narrator] = None,
    advisor: Optional[Callable[[dict[str, Any]], Any]] = None,
    backup_suffix: Optional[str] = None,
) -> dict[str, Any]:
    """Build the workbook-style dataset and render it into the existing business report.

    Writes ``output_path`` (HTML) and the dataset as JSON next to it
    (``<name>.json``). When ``backup_suffix`` is given and ``output_path``
    already exists, it is first copied to ``<stem>_<suffix>.html`` (never
    overwriting an existing backup).
    """

    import json
    import shutil

    from market_pulse.llm.langfuse_metrics import flush_langfuse, llm_trace
    from market_pulse.services.business_report_service import report_extras, write_dataset_report

    settings = settings or get_settings()
    target = Path(output_path)
    if backup_suffix and target.exists():
        backup = target.with_name(f"{target.stem}_{backup_suffix}{target.suffix}")
        if not backup.exists():
            shutil.copy2(target, backup)
            logger.info("Backed up %s to %s", target, backup)

    run_id = f"WORKBOOK-{datetime.now(timezone.utc):%Y%m%d}"
    try:
        with llm_trace(name="workbook_business_report", settings=settings, run_id=run_id):
            dataset = build_workbook_dataset(
                config, narrator=narrator, advisor=advisor, settings=settings, analysis_run_id=run_id
            )
        # Catalogue / portfolio counts and customer base go into the saved JSON too, not only the HTML.
        dataset = {**dataset, **report_extras(dataset, settings)}
        write_dataset_report(dataset, target)
        target.with_suffix(".json").write_text(
            json.dumps(dataset, indent=1, ensure_ascii=False, default=str), encoding="utf-8"
        )
    finally:
        flush_langfuse(settings)
    logger.info("Wrote %s; narratives: %s", target, narrative_counts(dataset))
    return dataset
