"""LLM-based gap-narrative generation for Step 6 (narrative_generation).

This is the only module that constructs an LLM client for Step 6's business
narrative generation. Deterministic report-shaping logic (``build_report_record``,
``build_no_match_report``, ``build_executive_summary``, and the eligibility
gating / batch orchestration of ``generate_narrative_report``) must not live
here; it belongs in ``market_pulse.services.narrative_service``.

Preserves, verbatim, the reference implementation's:
- narrative prompt (system + human text, including all 11 numbered strict
  rules and field definitions)
- structured output schema (``GapNarrative``) and invocation method
  (``method="json_schema"``, without ``strict=True`` -- matches Steps 2/3's
  pattern, differs from Step 1)
- the deterministic fallback text-construction logic (``fallback_narrative``),
  used whenever the LLM call fails, so a failed LLM call still produces a
  complete, usable narrative rather than a missing/error record

The reference implementation experimented with a local Ollama-backed
``ChatOpenAI`` client (``model="gpt-oss:20b"``, ``base_url="http://localhost:11434/v1"``).
Production instead always uses ``langchain_openai.ChatOpenAI`` against a
configurable OpenAI-compatible endpoint (see ``market_pulse.config.settings``),
reusing the same convention established for Steps 1-3's LLM modules.

Narrative source label: the reference hardcodes ``"GPT-OSS"`` as the success
label. That literal names a specific model tied to the notebook's Groq/Ollama
experiment and is no longer accurate once the provider/model is configurable
via ``Settings`` -- production uses ``"LLM_GENERATED"`` instead. The failure
label ``"DETERMINISTIC_FALLBACK"`` is unchanged (still accurate).

Local helper duplication: ``build_llm_facts``/``fallback_narrative`` need the
same small set of pure Step 4/5-shape readers (``metric_details``,
``competitor_advantage_metrics``, ``omantel_advantage_metrics``,
``capability_gap_names``, ``primary_attention_area``, ``clean_text``,
``clean_number``) that also live in
``market_pulse.services.narrative_service``. They are NOT imported from
there: ``narrative_service`` imports ``generate_narrative`` from this module
(services depend on llm, matching every other step's convention -- see
``plan_matching_service`` importing from ``llm.plan_matcher``), so an
``llm -> services`` import back would be circular. This module therefore
keeps its own small private copies, consistent with the project's
established per-module duplication convention (see e.g. Steps 4/5's own
copies of ``clean_text``/``clean_number``/``get_plan_role``/``get_product_type``).
"""

from __future__ import annotations

import json
import logging
import math
from typing import Any, Callable, Optional

from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI

from market_pulse.config.settings import Settings, get_settings
from market_pulse.llm.cache import (
    LLMResponseCache,
    NARRATIVE_GENERATION,
    invoke_structured_cached,
)
from market_pulse.llm.structured_output import structured_output_chain
from market_pulse.schemas.narrative import GapNarrative

logger = logging.getLogger(__name__)

Step4Item = dict[str, Any]
Step5Item = dict[str, Any]

# ReportChain.invoke({"facts": str}) -> GapNarrative
ReportChain = Callable[[dict[str, str]], GapNarrative]
_CACHE_PROMPT_VERSION = "gap-narrative-v2"


# ---------------------------------------------------------------------------
# Local helper copies (see module docstring for why these are not imported
# from narrative_service).
# ---------------------------------------------------------------------------


def _clean_text(value: Any) -> str:
    if value is None:
        return ""

    return str(value).strip()


def _clean_number(value: Any) -> Optional[float]:
    if value is None:
        return None

    try:
        value = float(value)

        if math.isnan(value):
            return None

        return value

    except Exception as exc:  # noqa: BLE001 - mirrors reference's defensive catch
        logger.debug("clean_number error: %s", exc)
        return None


METRICS = ["price", "data", "voice", "idd", "sms", "validity", "social_data", "intl_roaming_data", "gcc_roaming_minutes", "other_roaming_minutes", "total_data"]


def _metric_details(step4_item: Step4Item, metric: str) -> dict[str, Any]:
    return (step4_item.get("metric_gaps", {}) or {}).get(metric, {}) or {}


def _competitor_advantage_metrics(step4_item: Step4Item) -> list[str]:
    return [
        metric.upper()
        for metric in METRICS
        if _metric_details(step4_item, metric).get("position") == "COMPETITOR_ADVANTAGE"
    ]


def _omantel_advantage_metrics(step4_item: Step4Item) -> list[str]:
    return [
        metric.upper()
        for metric in METRICS
        if _metric_details(step4_item, metric).get("position") == "OMANTEL_ADVANTAGE"
    ]


def _capability_gap_names(step4_item: Step4Item) -> list[str]:
    gaps = step4_item.get("capability_gaps", []) or []

    return [
        _clean_text(item.get("capability")).upper()
        for item in gaps
        if _clean_text(item.get("capability"))
    ]


def _primary_attention_area(step4_item: Step4Item) -> str:
    weighted = step4_item.get("weighted_position", {}) or {}
    contributions = weighted.get("weighted_contributions", {}) or {}

    negative: dict[str, float] = {}

    for metric, value in contributions.items():
        value = _clean_number(value)

        if value is not None and value < 0:
            negative[metric.upper()] = value

    if negative:
        return min(negative, key=negative.get)

    capabilities = _capability_gap_names(step4_item)

    if capabilities:
        return capabilities[0]

    return "BALANCED"


# ---------------------------------------------------------------------------
# Prompt / structured output
# ---------------------------------------------------------------------------

report_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """
You are the reporting explanation layer for
Omantel's Market Pulse Agent.

You receive factual, already-calculated results
comparing one Ooredoo plan with one matched
Omantel plan.

Your job is ONLY to explain the findings clearly
for a telecom product/campaign team.

STRICT RULES:

1. Use only the facts provided.
2. Do not recalculate scores.
3. Do not change risk levels.
4. Do not invent missing benefits.
5. Do not invent internal Omantel business reasons.
6. Do not claim why Omantel originally designed
   or priced a product in a certain way.
7. You may explain WHAT measurable factors drive
   the competitive gap.
8. Mention Omantel advantages as well as
   competitor advantages.
9. Explain why the issue matters using customer
   or revenue exposure when provided.
10. A separate addon does not mean the matched
    product has native parity.
11. Keep each field concise and business-friendly.

Definitions:

gap_summary:
One short overall comparison.

key_issue:
The main measurable competitive issue.

business_explanation:
A short explanation of what drives the gap and
why it matters commercially.

OUTPUT FORMAT:

Return exactly one JSON object with these three string fields
at the top level:

{{"gap_summary": "...", "key_issue": "...", "business_explanation": "..."}}

Use these exact field names and no other fields.
Return the JSON object only, with no Markdown, headings, bold text,
code fence or other text.
""",
        ),
        (
            "human",
            """
FACTUAL ANALYSIS:

{facts}
""",
        ),
    ]
)


def get_llm_client(settings: Optional[Settings] = None) -> ChatOpenAI:
    """Construct the OpenAI-compatible chat client used for narrative generation.

    Configuration (model name, temperature, retries, API key, base URL) is
    sourced from ``market_pulse.config.settings`` -- never hardcoded or
    prompted for interactively. This reuses the same Settings-driven
    convention as Steps 1-3's LLM modules, rather than the reference
    notebook's local Ollama experiment.
    """

    settings = settings or get_settings()

    return ChatOpenAI(
        model=settings.openai_model,
        temperature=settings.openai_temperature,
        max_retries=settings.openai_max_retries,
        timeout=settings.openai_timeout_seconds,
        max_tokens=settings.openai_max_output_tokens,
        api_key=settings.openai_api_key or None,
        base_url=settings.openai_base_url,
    )


def get_report_chain(llm: Optional[ChatOpenAI] = None) -> ReportChain:
    """Build the narrative chain: prompt | structured-output LLM.

    Note: like Steps 2/3's chains, the reference does NOT pass ``strict=True``
    here. Preserve that difference.
    """

    llm = llm or get_llm_client()

    return structured_output_chain(report_prompt, llm, GapNarrative, "gap narrative", log=logger)


# ---------------------------------------------------------------------------
# Facts payload / deterministic fallback
# ---------------------------------------------------------------------------


def build_llm_facts(step4_item: Step4Item, step5_item: Step5Item) -> dict[str, Any]:
    """Build the JSON-serializable facts payload sent to the LLM.

    Mirrors the reference's ``build_llm_facts`` exactly.
    """

    metrics: dict[str, Any] = {}

    for metric in METRICS:
        details = _metric_details(step4_item, metric)

        metrics[metric] = {
            "competitor": details.get("competitor"),
            "omantel": details.get("omantel"),
            "gap_pct": details.get("gap_pct"),
            "position": details.get("position"),
        }

    capability_gaps = []

    for item in step4_item.get("capability_gaps", []) or []:
        capability_gaps.append(
            {
                "capability": item.get("capability"),
                "status": item.get("status"),
                "separate_omantel_offer_exists": item.get("separate_omantel_offer_exists"),
            }
        )

    weighted_position = step4_item.get("weighted_position", {}) or {}

    facts: dict[str, Any] = {
        "competitor_plan": step4_item.get("competitor_plan"),
        "omantel_plan": step4_item.get("omantel_plan"),
        "product_type": step4_item.get("product_type"),
        "metric_gaps": metrics,
        "competitor_advantages": _competitor_advantage_metrics(step4_item),
        "omantel_advantages": _omantel_advantage_metrics(step4_item),
        "primary_attention_area": _primary_attention_area(step4_item),
        "capability_gaps": capability_gaps,
        "commercial_position_score": weighted_position.get("commercial_position_score"),
        "commercial_position": weighted_position.get("overall_position"),
        "competitive_threat_score": step5_item.get("competitive_threat_score"),
        "customer_exposure_score": step5_item.get("customer_exposure_score"),
        "revenue_exposure_score": step5_item.get("revenue_exposure_score"),
        "business_exposure_score": step5_item.get("business_exposure_score"),
        "risk_score": step5_item.get("risk_score"),
        "risk_level": step5_item.get("risk_level"),
    }

    # Only targeted (BTL) offers carry the scope, so ATL facts -- and therefore
    # the ATL prompt payload and LLM cache keys -- are unchanged.
    if step4_item.get("offer_scope") == "BTL":
        facts["offer_scope"] = "BTL"

    return facts


def fallback_narrative(step4_item: Step4Item, step5_item: Step5Item) -> dict[str, str]:
    """Deterministic, LLM-free narrative construction.

    Mirrors the reference's ``fallback_narrative`` exactly (including the
    exact conditional-append structure and punctuation/spacing) -- used
    whenever the LLM call fails, so a failed LLM call still produces a
    complete, usable narrative.
    """

    competitor = _clean_text(step4_item.get("competitor_plan"))
    omantel = _clean_text(step4_item.get("omantel_plan"))

    competitor_gaps = _competitor_advantage_metrics(step4_item)
    omantel_gaps = _omantel_advantage_metrics(step4_item)
    capabilities = _capability_gap_names(step4_item)

    issues = competitor_gaps + capabilities

    if issues:
        issue_text = ", ".join(issues)
    else:
        issue_text = "no major measured gap"

    if omantel_gaps:
        oman_strength = (
            " Omantel retains an advantage in " + ", ".join(omantel_gaps) + "."
        )
    else:
        oman_strength = ""

    risk_level = _clean_text(step5_item.get("risk_level"))
    exposure = _clean_number(step5_item.get("business_exposure_score"))

    gap_summary = (
        f"{competitor} is compared with {omantel}; the main measured issue is "
        f"{issue_text}."
    )

    key_issue = _primary_attention_area(step4_item)

    business_explanation = f"The competitive position is driven by {issue_text}." + oman_strength

    if risk_level:
        business_explanation += f" The current risk level is {risk_level}."

    if exposure is not None:
        business_explanation += f" Business exposure is {exposure:.1f}/100."

    return {
        "gap_summary": gap_summary,
        "key_issue": key_issue,
        "business_explanation": business_explanation,
    }


# ---------------------------------------------------------------------------
# Orchestration
# ---------------------------------------------------------------------------


def generate_narrative(
    step4_item: Step4Item,
    step5_item: Step5Item,
    chain: Optional[ReportChain] = None,
    cache: LLMResponseCache | None = None,
) -> tuple[dict[str, str], str]:
    """Generate a gap narrative for one matched competitor/Omantel pair.

    Tries the LLM chain first; on ANY failure (network, schema validation,
    provider error, etc.) falls back to ``fallback_narrative`` so this
    function always returns a complete, usable narrative -- never raises for
    an LLM failure. This graceful-degradation behavior mirrors the
    reference's ``try/except`` in its main narrative-generation loop exactly.

    Returns ``(narrative_dict, narrative_source)`` where ``narrative_source``
    is ``"LLM_GENERATED"`` on success or ``"DETERMINISTIC_FALLBACK"`` on
    failure (see module docstring for the ``"GPT-OSS"`` -> ``"LLM_GENERATED"``
    rename rationale).
    """

    facts = build_llm_facts(step4_item, step5_item)

    try:
        request = {"facts": json.dumps(facts, ensure_ascii=False, indent=2)}
        narrative = invoke_structured_cached(
            stage=NARRATIVE_GENERATION,
            request=request,
            output_model=GapNarrative,
            prompt_version=_CACHE_PROMPT_VERSION,
            invoke=lambda config=None: (
                (chain or get_report_chain()).invoke(request, config=config)
                if config is not None
                else (chain or get_report_chain()).invoke(request)
            ),
            cache=cache,
        )

        return narrative.model_dump(), "LLM_GENERATED"

    except Exception as exc:  # noqa: BLE001 - intentional graceful-degradation boundary
        logger.warning("LLM fallback used: %s", exc)

        return fallback_narrative(step4_item, step5_item), "DETERMINISTIC_FALLBACK"


# ---------------------------------------------------------------------------
# Workbook-style comparisons (Prepaid / Postpaid / Home Broadband)
# ---------------------------------------------------------------------------
# The prompt, the ``GapNarrative`` schema, the structured-output chain, the
# Redis cache and Langfuse tracing are exactly the ones above. Only the FACTS
# change: instead of the Step 4 metric table they describe the workbook
# parameters (value on each side, advantage, points), the pair score, threat and
# exposure/risk -- or an explicit "no usage data" statement.

_WORKBOOK_CACHE_PROMPT_VERSION = "gap-narrative-workbook-v2"

_OPERATORS = ("Ooredoo", "Vodafone")


def _build_workbook_prompt() -> ChatPromptTemplate:
    """The shared narrative prompt made operator-neutral for the workbook path only.

    Same rules, definitions and output format; only the hard-coded competitor name is
    replaced by ``{competitor}`` and one sentence says to use that name. The old
    ``report_prompt`` is not modified.
    """

    system_template = report_prompt.messages[0].prompt.template  # type: ignore[attr-defined]
    system_template = system_template.replace("one Ooredoo plan", "one {competitor} plan")
    system_template = system_template.replace(
        "Definitions:",
        "Always refer to the competitor by its name, {competitor}; never name any other operator.\n\nDefinitions:",
        1,
    )
    return ChatPromptTemplate.from_messages([("system", system_template), report_prompt.messages[1]])


def get_workbook_report_chain(llm: Optional[ChatOpenAI] = None) -> ReportChain:
    """Narrative chain for workbook pairs (operator-neutral prompt, same schema)."""

    llm = llm or get_llm_client()
    return structured_output_chain(_build_workbook_prompt(), llm, GapNarrative, "gap narrative", log=logger)


def _workbook_labels(record: dict[str, Any], position: str) -> list[str]:
    return [
        str(g.get("short_label") or g.get("label"))
        for g in (record.get("metric_gaps") or {}).values()
        if g.get("scored") and g.get("position") == position
    ]


def build_workbook_facts(record: dict[str, Any]) -> dict[str, Any]:
    """JSON-serialisable facts for one workbook pair (a dataset record)."""

    parameters = []
    for g in (record.get("metric_gaps") or {}).values():
        if not g.get("scored"):
            continue
        parameters.append(
            {
                "parameter": g.get("label"),
                "better_if": g.get("better_if"),
                "omantel": g.get("omantel"),
                "competitor": g.get("competitor"),
                "advantage_for_omantel_pct": g.get("gap_pct"),
                "points": g.get("points"),
                "share_of_score_pct": g.get("share_pct"),
                "not_listed_on_a_side": bool(g.get("nl")),
            }
        )

    scored = record.get("risk_status") == "SCORED"
    facts: dict[str, Any] = {
        "competitor": record.get("competitor"),
        "competitor_plan": record.get("competitor_plan"),
        "omantel_plan": record.get("omantel_plan"),
        "category": record.get("category"),
        "product_type": record.get("product_type"),
        "how_paired": record.get("pairing_rule"),
        "parameters": parameters,
        "competitor_advantages": _workbook_labels(record, "COMPETITOR_ADVANTAGE"),
        "omantel_advantages": _workbook_labels(record, "OMANTEL_ADVANTAGE"),
        "primary_attention_area": record.get("primary_attention_label") or "BALANCED",
        "commercial_position_score": record.get("commercial_position_score"),
        "commercial_position": record.get("overall_position"),
        "competitive_threat_score": record.get("competitive_threat_score"),
    }
    # Capability insights (legacy fact shape). Only added when there are some, so the facts -- and
    # the LLM cache key -- of pairs without any stay exactly as before.
    if record.get("capability_insights"):
        facts["capability_gaps"] = [
            {
                "capability": item.get("capability"),
                "status": item.get("status"),
                "separate_omantel_offer_exists": item.get("separate_omantel_offer_exists"),
                "separate_omantel_offers": [
                    {"plan_name": o.get("plan_name"), "price_omr": o.get("price_omr")}
                    for o in item.get("separate_omantel_offers") or []
                ],
            }
            for item in record["capability_insights"]
        ]
    # IDD add-on country coverage (postpaid); only when known, same cache-key reasoning as above.
    if (record.get("coverage_gap") or {}).get("text"):
        facts["country_coverage"] = record["coverage_gap"]["text"]
    if scored:
        facts.update(
            {
                "customer_exposure_score": record.get("customer_exposure_score"),
                "revenue_exposure_score": record.get("revenue_exposure_score"),
                "business_exposure_score": record.get("business_exposure_score"),
                "risk_score": record.get("risk_score"),
                "risk_level": record.get("risk_level"),
            }
        )
    else:
        facts["usage_data"] = (
            "No usage data for this Omantel plan: exposure and risk are not calculated "
            "(the competitive threat above is still valid)."
        )
    return facts


def fallback_workbook_narrative(record: dict[str, Any]) -> dict[str, str]:
    """Deterministic, LLM-free narrative for a workbook pair."""

    competitor = _clean_text(record.get("competitor_plan"))
    omantel = _clean_text(record.get("omantel_plan"))
    gaps = _workbook_labels(record, "COMPETITOR_ADVANTAGE")
    strengths = _workbook_labels(record, "OMANTEL_ADVANTAGE")
    issue_text = ", ".join(gaps) if gaps else "no major measured gap"

    explanation = f"The competitive position is driven by {issue_text}."
    if strengths:
        explanation += " Omantel retains an advantage in " + ", ".join(strengths) + "."
    score = _clean_number(record.get("commercial_position_score"))
    if score is not None:
        explanation += f" The pair score is {score:+.1f}."
    if record.get("risk_status") == "SCORED":
        explanation += f" The current risk level is {record.get('risk_level')}."
        exposure = _clean_number(record.get("business_exposure_score"))
        if exposure is not None:
            explanation += f" Business exposure is {exposure:.1f}/100."
    else:
        explanation += " No usage data is available, so exposure and risk are not calculated."

    return {
        "gap_summary": f"{competitor} is compared with {omantel}; the main measured issue is {issue_text}.",
        "key_issue": _clean_text(record.get("primary_attention_label")) or "BALANCED",
        "business_explanation": explanation,
    }


_RISK_WORDS = ("HIGH", "MEDIUM", "LOW")


def check_workbook_narrative(narrative: dict[str, str], facts: dict[str, Any]) -> list[str]:
    """Factual-consistency problems of an LLM narrative against the calculated facts.

    Flags (a) a risk level that contradicts ``risk_level`` (or any risk level when
    there is no usage data), (b) invented exposure/risk numbers when there is no
    usage data, and (c) claiming Omantel is ahead overall when the position is a
    competitor advantage (or the reverse).
    """

    import re

    text = " ".join(str(narrative.get(k, "")) for k in ("gap_summary", "key_issue", "business_explanation"))
    lowered = text.lower()
    problems: list[str] = []

    level = facts.get("risk_level")
    stated = {w for w in _RISK_WORDS if re.search(rf"\b{w.lower()}[- ]risk\b|risk level (?:is|of|:)?\s*{w.lower()}\b", lowered)}
    if level is None and "usage_data" in facts and stated:
        problems.append("states a risk level although there is no usage data")
    elif level is not None and stated - {str(level)}:
        problems.append(f"states risk level {sorted(stated - {str(level)})} but the calculated level is {level}")

    if "usage_data" in facts and re.search(r"(exposure|risk score)\s*(?:score)?\s*(?:is|of|at|:)?\s*\d", lowered):
        problems.append("quotes an exposure/risk number although there is no usage data")

    competitor = str(facts.get("competitor") or "")
    wrong = [
        op for op in _OPERATORS
        if op.lower() != competitor.lower() and re.search(rf"\b{op.lower()}\b", lowered)
    ]
    if wrong:
        problems.append(f"names {wrong} but the competitor is {competitor or 'unknown'}")

    position = facts.get("commercial_position")
    if position == "COMPETITOR_ADVANTAGE" and re.search(r"omantel (?:is|remains) (?:overall )?(?:ahead|leading)|omantel leads overall", lowered):
        problems.append("claims Omantel is ahead overall but the competitor is ahead")
    if position == "OMANTEL_ADVANTAGE" and re.search(r"(?:competitor|rival) (?:is|remains) (?:overall )?(?:ahead|leading)", lowered):
        problems.append("claims the competitor is ahead overall but Omantel is ahead")
    return problems


def generate_workbook_narrative(
    record: dict[str, Any],
    chain: Optional[ReportChain] = None,
    cache: LLMResponseCache | None = None,
) -> tuple[dict[str, str], str]:
    """LLM narrative for one workbook pair; deterministic fallback on any failure.

    Returns ``(narrative, source)`` with source ``LLM_GENERATED`` or
    ``DETERMINISTIC_FALLBACK`` (also used when the LLM text contradicts the facts).
    """

    facts = build_workbook_facts(record)
    try:
        request = {"facts": json.dumps(facts, ensure_ascii=False, indent=2), "competitor": str(facts.get("competitor") or "the competitor")}
        narrative = invoke_structured_cached(
            stage=NARRATIVE_GENERATION,
            request=request,
            output_model=GapNarrative,
            prompt_version=_WORKBOOK_CACHE_PROMPT_VERSION,
            invoke=lambda config=None: (
                (chain or get_workbook_report_chain()).invoke(request, config=config)
                if config is not None
                else (chain or get_workbook_report_chain()).invoke(request)
            ),
            cache=cache,
        )
        result = narrative.model_dump()
        problems = check_workbook_narrative(result, facts)
        if problems:
            raise ValueError("narrative inconsistent with facts: " + "; ".join(problems))
        return result, "LLM_GENERATED"
    except Exception as exc:  # noqa: BLE001 - intentional graceful-degradation boundary
        logger.warning("LLM fallback used for %s: %s", record.get("omantel_plan"), exc)
        return fallback_workbook_narrative(record), "DETERMINISTIC_FALLBACK"
