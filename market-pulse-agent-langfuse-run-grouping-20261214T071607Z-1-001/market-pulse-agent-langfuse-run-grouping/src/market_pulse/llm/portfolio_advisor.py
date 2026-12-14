"""Batched LLM recommendations for the report's executive decision view.

One invocation covers one risky ``category + product_type`` segment and may
return recommendations for several Omantel plans. All numeric comparison and
risk facts and the executive rationale are calculated upstream; this module
only asks the model to select and explain an action for consideration.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Optional

from langchain_core.prompts import ChatPromptTemplate
from langchain_openai import ChatOpenAI

from market_pulse.config.settings import Settings, get_settings
from market_pulse.llm.cache import (
    LLMResponseCache,
    PORTFOLIO_ANALYSIS,
    invoke_structured_cached,
)
from market_pulse.llm.structured_output import structured_output_chain
from market_pulse.schemas.portfolio import PortfolioSegmentAdvice

_CACHE_PROMPT_VERSION = "portfolio-advice-v5"


portfolio_advice_prompt = ChatPromptTemplate.from_messages(
    [
        (
            "system",
            """
You are the executive decision-support layer for Omantel's Market Pulse report.

You receive already-calculated comparisons between multiple competitor packs
and the Omantel plans they matched. One request covers one category and product
type and can contain several Omantel plans.

Return one recommendation for every omantel_plan_id in the input, exactly once.

STRICT RULES:
1. Use only the supplied facts. Never invent plans, competitors, features,
   customer behavior, internal constraints, financial outcomes, or numbers.
2. Do not recalculate or change similarity, gap, exposure, risk scores, or risk
   levels.
3. Treat low similarity as weak evidence. Prefer INVESTIGATE over a confident
   product change when comparability is weak or evidence is incomplete.
4. Explain material customer/revenue exposure when supplied. Do not imply that
   a positive but very small risk is urgent.
5. Preserve Omantel advantages as well as competitor advantages.
6. Suggested actions are options for business review, not guaranteed outcomes.
7. Keep suggested_action concise and business-friendly.
8. Use only these decisions: KEEP, MONITOR, ENHANCE, REPRICE, REPACKAGE,
   INVESTIGATE.
9. Do not mention a competitor or plan name unless it appears in the facts for
   that omantel_plan_id.
10. Do not predict or claim market-share loss, churn, retention, uptake,
    migration, revenue change, or customer behavior. Those outcomes are not in
    the supplied facts.
11. If a plan name appears to contain a quantity that conflicts with a
    structured metric_gaps value, trust metric_gaps and do not extract the
    quantity from the plan name.
12. Use a number only with its exact supplied field meaning. In particular,
    never describe one exposure score as another type of exposure.
13. Mention a percentage only when it is the exact supplied gap_pct, or an
    exact similarity_score converted to a percentage.
14. Plans ranked by the pair score carry score_level (HIGH: pair score -20 or
    lower, MEDIUM: -20 to -10, LOW: -10 to 0; a negative score means the
    competitor is ahead). Never return KEEP for a HIGH plan. Do not change the
    pair score or the score level.

OUTPUT FORMAT:

Return exactly one JSON object with these two fields at the top level:

- segment_summary: one short paragraph (at most 500 characters)
- recommendations: a list with one object per omantel_plan_id, each with:
  - omantel_plan_id: the id from the facts
  - decision: KEEP, MONITOR, ENHANCE, REPRICE, REPACKAGE, or INVESTIGATE
  - suggested_action: one short action (at most 500 characters)

Example:

{{"segment_summary": "...", "recommendations": [{{"omantel_plan_id": "USG_0000000", "decision": "MONITOR", "suggested_action": "..."}}]}}

Use these exact field names and no other fields.
Return the JSON object only, with no Markdown, headings, bold text,
code fence or other text.
""",
        ),
        (
            "human",
            """
RISKY SEGMENT FACTS:

{facts}
""",
        ),
    ]
)


logger = logging.getLogger(__name__)


def get_llm_client(settings: Optional[Settings] = None) -> ChatOpenAI:
    """Construct the configured OpenAI-compatible client for report advice."""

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


def get_portfolio_advice_chain(llm: Optional[ChatOpenAI] = None):
    """Build the prompt and structured-output chain."""

    llm = llm or get_llm_client()
    return structured_output_chain(
        portfolio_advice_prompt, llm, PortfolioSegmentAdvice, "portfolio segment advice"
    )


def generate_segment_advice(
    segment_facts: dict[str, Any],
    *,
    chain=None,
    cache: LLMResponseCache | None = None,
) -> PortfolioSegmentAdvice:
    """Generate one cached response for an entire risky segment."""

    request = {
        "facts": json.dumps(
            segment_facts,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    }
    return invoke_structured_cached(
        stage=PORTFOLIO_ANALYSIS,
        request=request,
        output_model=PortfolioSegmentAdvice,
        prompt_version=_CACHE_PROMPT_VERSION,
        invoke=lambda config=None: (
            (chain or get_portfolio_advice_chain()).invoke(request, config=config)
            if config is not None
            else (chain or get_portfolio_advice_chain()).invoke(request)
        ),
        cache=cache,
    )


def validation_feedback(exc: Exception) -> str:
    """Plain-language description of a schema-validation failure for the retry prompt.

    Length overruns are reported with the actual length, e.g. ``segment_summary was 612
    characters; it must be at most 500. Rewrite it shorter.``
    """

    errors = getattr(exc, "errors", None)
    problems = []
    if callable(errors):
        for err in errors():
            where = ".".join(str(part) for part in err.get("loc", ())) or "response"
            value = err.get("input")
            limit = (err.get("ctx") or {}).get("max_length")
            if err.get("type") == "string_too_long" and isinstance(value, str) and limit:
                problems.append(f"{where} was {len(value)} characters; it must be at most {limit}. Rewrite it shorter.")
            else:
                problems.append(f"{where}: {err.get('msg')}")
    if not problems:
        problems.append(str(exc)[:300])
    return "Your previous answer failed validation: " + " ".join(problems)


def generate_segment_advice_with_retry(
    segment_facts: dict[str, Any],
    *,
    attempts: int = 3,
    chain=None,
    cache: LLMResponseCache | None = None,
) -> PortfolioSegmentAdvice:
    """``generate_segment_advice`` that feeds a validation error back to the model and retries.

    The schema limits (e.g. 500 characters) are unchanged; after the last attempt the last
    error is raised so the caller can use its deterministic fallback.
    """

    facts = dict(segment_facts)
    last: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return generate_segment_advice(facts, chain=chain, cache=cache)
        except Exception as exc:  # noqa: BLE001 - retried with feedback, then re-raised
            last = exc
            logger.warning(
                "Portfolio advice attempt %d/%d failed for %s: %s",
                attempt, attempts, segment_facts.get("segment_key"), str(exc)[:120],
            )
            facts = {**segment_facts, "retry_feedback": validation_feedback(exc)}
    assert last is not None
    raise last
