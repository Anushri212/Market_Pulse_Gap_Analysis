"""Run-level executive comparison and batched portfolio recommendations."""

from __future__ import annotations

import logging
import re
from collections import defaultdict
from typing import Any, Callable

from market_pulse.config.settings import Settings, get_settings
from market_pulse.llm.langfuse_metrics import llm_workflow_span, update_workflow_span
from market_pulse.llm.portfolio_advisor import generate_segment_advice
from market_pulse.schemas.portfolio import PortfolioRecommendation, PortfolioSegmentAdvice

logger = logging.getLogger(__name__)

Advisor = Callable[[dict[str, Any]], PortfolioSegmentAdvice]
ANALYSIS_VERSION = "portfolio-advice-v4"

# Score level bands on the pair score (commercial_position_score), the same bands the report UI
# shows as "Score Level": High <= -20, Medium <= -10, Low < 0 (0 or more = Omantel equal or ahead).
SCORE_LEVEL_HIGH = -20.0
SCORE_LEVEL_MEDIUM = -10.0
_LEVEL_RANK = {"HIGH": 0, "MEDIUM": 1, "LOW": 2}


def _number(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _scope(record: dict[str, Any]) -> str:
    return "BTL" if record.get("offer_scope") == "BTL" else "ATL"


def _segment_key(record: dict[str, Any]) -> tuple[str, ...]:
    """ATL keeps (category, product_type); BTL is prefixed so scopes never mix."""
    product_type = str(record.get("product_type") or "OTHER").upper()
    if str(record.get("plan_role") or "").upper() == "ADDON":
        product_type += " ADD-ON"  # add-ons never share a segment with main plans of the same type
    key = (
        str(record.get("category") or "uncategorized").lower(),
        product_type,
    )
    return ("btl", *key) if _scope(record) == "BTL" else key


def _advisor_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """ATL payloads are sent exactly as before BTL support (stable cache keys)."""
    if payload.get("offer_scope") == "BTL":
        return payload

    def strip(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: strip(v) for k, v in value.items() if k != "offer_scope"}
        if isinstance(value, list):
            return [strip(v) for v in value]
        return value

    return strip(payload)


def _pair_score(record: dict[str, Any]) -> float | None:
    return _number(record.get("commercial_position_score"))


def score_level(score: float | None) -> str | None:
    """HIGH / MEDIUM / LOW for a negative pair score; None for 0 or more, or no score."""
    if score is None or score >= 0:
        return None
    if score <= SCORE_LEVEL_HIGH:
        return "HIGH"
    if score <= SCORE_LEVEL_MEDIUM:
        return "MEDIUM"
    return "LOW"


def _is_threat_ranked(record: dict[str, Any]) -> bool:
    """Workbook record without usage data (risk n/a) that still carries a competitive threat."""
    return record.get("rank_by") == "threat" and (_number(record.get("competitive_threat_score")) or 0) > 0


def _is_material(item: dict[str, Any]) -> bool:
    """A comparison that matters: the competitor is ahead (pair score below 0).

    Records without a pair score (older runs) keep the earlier rule: positive calculated risk,
    or (no usage data) a positive threat.
    """
    score = _pair_score(item)
    if score is not None:
        return score < 0
    return (_number(item.get("risk_score")) or 0) > 0 or _is_threat_ranked(item)


def _is_positive_risk(record: dict[str, Any], minimum_risk: float) -> bool:
    """Comparison that puts its Omantel plan in the decision view.

    Pair score below 0 (any score level); records without a pair score use the earlier
    risk / threat rule with ``minimum_risk``.
    """
    score = _pair_score(record)
    if score is not None:
        return score < 0 and bool(record.get("omantel_plan_id"))
    if _is_threat_ranked(record):
        return bool(record.get("omantel_plan_id"))
    risk = _number(record.get("risk_score"))
    return (
        record.get("risk_status") == "SCORED"
        and bool(record.get("omantel_plan_id"))
        and risk is not None
        and risk > minimum_risk
    )


def _comparison_fact(record: dict[str, Any]) -> dict[str, Any]:
    fact = {
        "offer_scope": _scope(record),
        "competitor": record.get("competitor"),
        "competitor_plan_id": record.get("competitor_plan_id"),
        "competitor_plan": record.get("competitor_plan"),
        "similarity_score": record.get("similarity_score"),
        "commercial_position_score": record.get("commercial_position_score"),
        "score_level": score_level(_pair_score(record)),
        "risk_score": record.get("risk_score"),
        "risk_level": record.get("risk_level"),
        "primary_attention_area": record.get("primary_attention_area"),
        "competitor_advantages": record.get("competitor_advantages"),
        "omantel_advantages": record.get("omantel_advantages"),
        "capability_gaps": record.get("capability_gaps"),
        "customer_exposure_score": record.get("customer_exposure_score"),
        "revenue_exposure_score": record.get("revenue_exposure_score"),
        "business_exposure_score": record.get("business_exposure_score"),
        "avg_active_users_6m": record.get("avg_active_users_6m"),
        "avg_monthly_revenue_6m": record.get("avg_monthly_revenue_6m"),
        "metric_gaps": record.get("metric_gaps") or {},
    }
    # Workbook-style records are paired by rule, not by similarity: carry the rule and its
    # confidence. Absent for run-based records, so their payloads/cache keys are unchanged.
    if record.get("rank_by") == "threat":
        fact["rank_by"] = "threat"
        fact["competitive_threat_score"] = record.get("competitive_threat_score")
    if record.get("primary_attention_label"):
        fact["primary_attention_label"] = record.get("primary_attention_label")
    if record.get("pairing_rule"):
        fact["pairing_rule"] = record.get("pairing_rule")
        fact["pairing_confidence"] = record.get("pairing_confidence")
    return fact


def _main_gap_names(comparisons: list[dict[str, Any]]) -> list[str]:
    gaps: set[str] = set()
    for comparison in comparisons:
        if not _is_material(comparison):
            continue
        for metric, detail in (comparison.get("metric_gaps") or {}).items():
            if (detail or {}).get("position") == "COMPETITOR_ADVANTAGE":
                # workbook records carry a readable parameter label; run-based ones keep the metric key
                label = (detail or {}).get("short_label")
                gaps.add(str(label) if label else str(metric).upper())
        capability_text = str(comparison.get("capability_gaps") or "")
        # "ROAMING (missing natively; separate addon exists); IDD (...)": the ";" inside the
        # brackets means a plain split would keep only the first capability.
        named = re.findall(r"([A-Za-z_]+)\s*\(missing natively", capability_text)
        for capability in named or capability_text.split(","):
            capability = capability.strip().split(" ", 1)[0].upper()
            if capability:
                gaps.add(capability)
    return sorted(gaps)


def _evidence_confidence(comparisons: list[dict[str, Any]]) -> str:
    similarities = [
        similarity
        for item in comparisons
        if _is_material(item)
        for similarity in [_number(item.get("similarity_score"))]
        if similarity is not None
    ]
    strongest = max(similarities, default=0)
    rank = {"HIGH": 2, "MEDIUM": 1, "LOW": 0}
    rule_levels = [
        rank[item["pairing_confidence"]]
        for item in comparisons
        if _is_material(item) and item.get("pairing_confidence") in rank
    ]
    if rule_levels and not similarities:
        return {2: "HIGH", 1: "MEDIUM", 0: "LOW"}[max(rule_levels)]
    if strongest >= 0.8:
        return "HIGH"
    if strongest >= 0.65:
        return "MEDIUM"
    return "LOW"


def _fallback_recommendation(plan: dict[str, Any]) -> PortfolioRecommendation:
    gaps = plan["main_gaps"]
    gap_text = ", ".join(gaps) if gaps else "the measured proposition"
    if plan["evidence_confidence"] == "LOW":
        decision = "INVESTIGATE"
        action = (
            f"Validate whether customers treat the listed offers as substitutes before changing "
            f"{plan['omantel_plan']}; then review {gap_text.lower()} if the comparison is confirmed."
        )
    elif gaps == ["PRICE"]:
        decision = "REPRICE"
        action = (
            f"Review the price positioning of {plan['omantel_plan']} against the listed offers "
            "while preserving its measured advantages."
        )
    elif len(gaps) > 1:
        decision = "REPACKAGE"
        action = (
            f"Review the {gap_text.lower()} bundle for {plan['omantel_plan']} against the listed "
            "offers while preserving Omantel's measured advantages."
        )
    elif gaps:
        decision = "ENHANCE"
        action = (
            f"Review the {gap_text.lower()} allowance or capability in {plan['omantel_plan']} "
            "against the listed competitor offers."
        )
    else:
        decision = "MONITOR"
        action = f"Monitor {plan['omantel_plan']} and validate the measured risk before changing it."

    return PortfolioRecommendation(
        omantel_plan_id=plan["omantel_plan_id"],
        decision=decision,
        suggested_action=action,
    )


def _calculated_rationale(plan: dict[str, Any]) -> str:
    """Explain materiality using calculated fields only, without model inference."""

    competitors = sorted(
        {
            str(item.get("competitor"))
            for item in plan["comparisons"]
            if _is_material(item) and item.get("competitor")
        }
    )
    if not competitors:
        competitor_text = "The compared competitor"
        competitor_verb = "has"
    elif len(competitors) == 1:
        competitor_text = competitors[0]
        competitor_verb = "has"
    else:
        competitor_text = ", ".join(competitors[:-1]) + f" and {competitors[-1]}"
        competitor_verb = "have"
    gaps = plan["main_gaps"]
    gap_text = ", ".join(gaps) if gaps else "no named metric gap"
    if plan.get("ranking_basis") == "PAIR_SCORE":
        score_text = f'{plan["headline_pair_score"]:.1f}'.rstrip("0").rstrip(".")
        verb = "is" if competitor_verb == "has" else "are"
        return (
            f"{competitor_text} {verb} ahead of this plan. The lowest pair score is {score_text} "
            f"({plan['score_level'].title()} score level); measured gaps: {gap_text}. "
            f"Evidence confidence is {plan['evidence_confidence'].lower()}."
        )
    if plan.get("ranking_basis") == "THREAT":
        threat_text = f'{plan["headline_threat_score"]:.2f}'.rstrip("0").rstrip(".")
        return (
            f"{competitor_text} {competitor_verb} a positive competitive threat for this plan. "
            f"The highest pairwise threat is {threat_text}; there is no usage data, so exposure and risk "
            f"are not calculated. Measured gaps: {gap_text}. Evidence confidence is {plan['evidence_confidence'].lower()}."
        )
    risk_text = f'{plan["headline_risk_score"]:.2f}'.rstrip("0").rstrip(".")
    return (
        f"{competitor_text} {competitor_verb} a positive calculated risk for this plan. "
        "The highest pairwise "
        f"score is {risk_text} ({plan['headline_risk_level']}); measured gaps: {gap_text}. "
        f"Evidence confidence is {plan['evidence_confidence'].lower()}."
    )


def _plan_fact(
    omantel_plan_id: str,
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    comparisons = [_comparison_fact(record) for record in records]
    comparisons.sort(
        key=lambda item: (
            str(item.get("competitor") or ""),
            -(_number(item.get("risk_score")) or 0),
            str(item.get("competitor_plan") or ""),
        )
    )
    positive = [item for item in comparisons if _is_material(item)]
    scored = [item for item in positive if _pair_score(item) is not None]
    if scored:
        # Pair score decides: the headline is the comparison where the competitor is furthest ahead.
        headline = min(scored, key=lambda item: _pair_score(item))
        risks = [r for r in (_number(item.get("risk_score")) for item in comparisons) if r is not None]
        users = [u for u in (_number(item.get("avg_active_users_6m")) for item in comparisons) if u is not None]
        top_risk = max(risks) if risks else None
        threat_fact = {
            "ranking_basis": "PAIR_SCORE",
            "headline_pair_score": _pair_score(headline),
            "score_level": score_level(_pair_score(headline)),
            "headline_competitor": headline.get("competitor"),
            "headline_competitor_plan": headline.get("competitor_plan"),
            "active_customers": max(users) if users else None,
        }
        # Risk stays as information only (highest calculated risk among the comparisons).
        risk_fields = {
            "headline_risk_score": top_risk,
            "headline_risk_level": next(
                (item.get("risk_level") for item in comparisons if _number(item.get("risk_score")) == top_risk),
                "NOT_SCORED",
            ) if top_risk is not None else "NOT_SCORED",
        }
    elif all(_is_threat_ranked(item) for item in positive):
        headline = max(positive, key=lambda item: _number(item.get("competitive_threat_score")) or 0)
        threat_fact = {
            "ranking_basis": "THREAT",
            "headline_threat_score": _number(headline.get("competitive_threat_score")) or 0,
            "risk_and_exposure": "Unavailable: no usage data for this Omantel plan, so no exposure or risk was calculated.",
        }
        risk_fields = {"headline_risk_score": None, "headline_risk_level": "NOT_SCORED"}
    else:
        headline = max(positive, key=lambda item: _number(item.get("risk_score")) or 0)
        threat_fact = {}
        risk_fields = {
            "headline_risk_score": _number(headline.get("risk_score")) or 0,
            "headline_risk_level": headline.get("risk_level") or "NOT_SCORED",
        }
    return {
        **threat_fact,
        "offer_scope": _scope(records[0]),
        "omantel_plan_id": omantel_plan_id,
        "omantel_plan": next(
            (record.get("omantel_plan") for record in records if record.get("omantel_plan")),
            omantel_plan_id,
        ),
        **risk_fields,
        "evidence_confidence": _evidence_confidence(comparisons),
        "main_gaps": _main_gap_names(comparisons),
        "comparisons": comparisons,
    }


def _fallback_segment_summary(payload: dict[str, Any]) -> str:
    """Deterministic segment summary; basis-aware for plans ranked by threat (no usage data)."""
    plans = payload["plans"]
    pair = [p for p in plans if p.get("ranking_basis") == "PAIR_SCORE"]
    threat = [p for p in plans if p.get("ranking_basis") == "THREAT"]
    risk = len(plans) - len(threat) - len(pair)
    parts = []
    if pair:
        levels: dict[str, int] = defaultdict(int)
        for p in pair:
            levels[p["score_level"]] += 1
        split = ", ".join(f"{levels[k]} {k.title()}" for k in ("HIGH", "MEDIUM", "LOW") if levels[k])
        parts.append(f"{len(pair)} Omantel plan(s) in this segment have a competitor ahead on the pair score ({split})")
    if risk:
        parts.append(f"{risk} Omantel plan(s) in this segment have positive calculated risk")
    if threat:
        parts.append(
            f"{len(threat)} Omantel plan(s) in this segment have a positive competitive threat "
            "(no usage data, so risk is not calculated)"
        )
    return " and ".join(parts) + "."


def _plan_order(plan: dict[str, Any]) -> tuple:
    """Pair-score plans first: score level (High, Medium, Low), then lowest pair score, then most
    active customers. Plans without a pair score (older runs) after: by risk, then by threat."""
    if plan.get("ranking_basis") == "PAIR_SCORE":
        return (
            0, _LEVEL_RANK[plan["score_level"]], plan["headline_pair_score"],
            -(plan.get("active_customers") or 0), 0, plan["omantel_plan_id"],
        )
    if plan.get("ranking_basis") == "THREAT":
        return (2, 0, 0, 0, -plan["headline_threat_score"], plan["omantel_plan_id"])
    return (1, 0, 0, 0, -plan["headline_risk_score"], plan["omantel_plan_id"])


def _segment_facts(
    segment: tuple[str, ...],
    affected_ids: set[str],
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    category, product_type = segment[-2:]
    offer_scope = "BTL" if len(segment) == 3 else "ATL"
    records_by_plan: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for record in records:
        if (
            _segment_key(record) == segment
            and record.get("omantel_plan_id") in affected_ids
            and record.get("gap_analysis_status") == "ANALYZED"
        ):
            records_by_plan[str(record["omantel_plan_id"])].append(record)

    plans = [
        _plan_fact(plan_id, records_by_plan[plan_id])
        for plan_id in sorted(records_by_plan)
    ]
    plans.sort(key=_plan_order)
    return {
        "segment_key": ":".join(segment),
        "offer_scope": offer_scope,
        "category": category,
        "product_type": product_type,
        "plans": plans,
    }


def build_portfolio_analysis(
    records: list[dict[str, Any]],
    *,
    run_id: str,
    minimum_risk: float = 0,
    advisor: Advisor = generate_segment_advice,
    settings: Settings | None = None,
) -> dict[str, Any]:
    """Build an executive decision dataset with one LLM call per risky segment."""

    settings = settings or get_settings()
    affected_by_segment: dict[tuple[str, ...], set[str]] = defaultdict(set)
    positive_records = [record for record in records if _is_positive_risk(record, minimum_risk)]
    for record in positive_records:
        affected_by_segment[_segment_key(record)].add(str(record["omantel_plan_id"]))

    segment_payloads = [
        _segment_facts(segment, affected_by_segment[segment], records)
        for segment in sorted(affected_by_segment, key=lambda key: (len(key), key))
    ]
    rows: list[dict[str, Any]] = []
    group_summaries: list[dict[str, Any]] = []

    with llm_workflow_span(
        name="portfolio_analysis",
        settings=settings,
        metadata={"run_id": run_id, "analysis_version": ANALYSIS_VERSION},
        input_payload={
            "segments": [payload["segment_key"] for payload in segment_payloads],
            "positive_risk_comparisons": len(positive_records),
        },
    ) as workflow_span:
        for payload in segment_payloads:
            expected_ids = {plan["omantel_plan_id"] for plan in payload["plans"]}
            advice: PortfolioSegmentAdvice | None = None
            try:
                advice = advisor(_advisor_payload(payload))
            except Exception as exc:  # noqa: BLE001 - report generation must degrade gracefully
                logger.warning(
                    "Portfolio advice fallback used for segment %s: %s",
                    payload["segment_key"],
                    exc,
                )

            recommendations: dict[str, PortfolioRecommendation] = {}
            if advice is not None:
                for recommendation in advice.recommendations:
                    plan_id = recommendation.omantel_plan_id
                    if plan_id not in expected_ids or plan_id in recommendations:
                        logger.warning(
                            "Ignoring invalid or duplicate portfolio recommendation id %r for %s",
                            plan_id,
                            payload["segment_key"],
                        )
                        continue
                    recommendations[plan_id] = recommendation

            group_source = "LLM_GENERATED" if advice is not None else "DETERMINISTIC_FALLBACK"
            group_summaries.append(
                {
                    "segment_key": payload["segment_key"],
                    "offer_scope": payload["offer_scope"],
                    "category": payload["category"],
                    "product_type": payload["product_type"],
                    "summary": (
                        advice.segment_summary
                        if advice is not None
                        else _fallback_segment_summary(payload)
                    ),
                    "source": group_source,
                }
            )

            for plan in payload["plans"]:
                recommendation = recommendations.get(plan["omantel_plan_id"])
                source = "LLM_GENERATED"
                if recommendation is not None and recommendation.decision == "KEEP" and plan.get("score_level") == "HIGH":
                    logger.warning(
                        "Ignoring KEEP for High score-level plan %s; deterministic fallback used",
                        plan["omantel_plan_id"],
                    )
                    recommendation = None
                if recommendation is None:
                    recommendation = _fallback_recommendation(plan)
                    source = "DETERMINISTIC_FALLBACK"
                rows.append(
                    {
                        "segment_key": payload["segment_key"],
                        "offer_scope": payload["offer_scope"],
                        "category": payload["category"],
                        "product_type": payload["product_type"],
                        **plan,
                        **recommendation.model_dump(exclude={"omantel_plan_id"}),
                        "why_it_matters": _calculated_rationale(plan),
                        "analysis_source": source,
                    }
                )

        rows.sort(key=_plan_order)
        for priority, row in enumerate(rows, start=1):
            row["priority"] = priority

        result = {
            "run_id": run_id,
            "analysis_version": ANALYSIS_VERSION,
            "minimum_risk": minimum_risk,
            "positive_risk_comparisons": len(positive_records),
            "affected_omantel_plans": len(rows),
            "threat_ranked_plans": sum(1 for row in rows if row.get("ranking_basis") == "THREAT"),
            "score_level_counts": {
                level: sum(1 for row in rows if row.get("score_level") == level)
                for level in ("HIGH", "MEDIUM", "LOW")
            },
            "risky_segments": len(segment_payloads),
            "groups": group_summaries,
            "rows": rows,
        }
        update_workflow_span(
            workflow_span,
            {
                "risky_segments": len(segment_payloads),
                "affected_omantel_plans": len(rows),
                "recommendations": [
                    {
                        "omantel_plan_id": row["omantel_plan_id"],
                        "decision": row["decision"],
                        "why_it_matters": row["why_it_matters"],
                        "suggested_action": row["suggested_action"],
                        "analysis_source": row["analysis_source"],
                    }
                    for row in rows
                ],
            },
            settings=settings,
        )
        return result
