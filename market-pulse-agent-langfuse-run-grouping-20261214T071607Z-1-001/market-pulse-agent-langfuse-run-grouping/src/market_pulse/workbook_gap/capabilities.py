"""Capability insights for workbook pairs (the legacy Step 3 rule, on the new catalogue fields).

For a paired main plan: which features the competitor plan includes that the Omantel plan does not,
and whether Omantel sells a separate add-on (same category) that gives that feature.

The rules are the legacy ones (``services/plan_matching_service``: ``get_capabilities``,
``find_separate_omantel_addons``, ``build_capability_insights``): the same four capabilities, a yes/no
check per plan (amount above 0, product type or a word in the plan name / extra benefits), and the
five cheapest Omantel add-ons. Only the field names differ: the competitor field names, which the
Omantel prepaid catalogue now uses too. Display only: pairing, score and risk do not change.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

from market_pulse.workbook_gap.loaders import parse_value
from market_pulse.workbook_gap.scoring import UNLIMITED, PlanProfile

CAPABILITIES = ("ROAMING", "IDD", "SOCIAL_DATA", "ENTERTAINMENT")
ENTERTAINMENT_TERMS = ("starz", "entertainment", "osn", "shahid", "anghami")
ADDON_LIMIT = 5

#: profile.notes key holding the plan's capabilities (sorted list)
NOTES_KEY = "capabilities"

_ROAMING_FIELDS = ("intl_roaming_data_gb", "gcc_roaming_data_gb", "roaming_minutes_overall", "roaming_minutes")


def _positive(value: Any) -> bool:
    parsed = parse_value(value)
    return parsed == UNLIMITED or (isinstance(parsed, float) and parsed > 0)


def plan_text(name: Any, extra_benefits: Any) -> str:
    """Plan name + extra benefits, lower case (the text the legacy rule searches)."""

    return " ".join(str(x).strip() for x in (name, extra_benefits) if x is not None and str(x).strip()).lower()


def raw_capabilities(plan: dict[str, Any], product_type: Optional[str] = None) -> list[str]:
    """Capabilities of one catalogue / competitor plan dict (competitor field names).

    ``product_type`` overrides the plan's own ``product_type`` (add-ons pass their add-on type).
    """

    kind = str(product_type or plan.get("product_type") or "").strip().upper()
    text = plan_text(plan.get("plan_name"), plan.get("extra_benefits"))
    found = set()
    if kind == "ROAMING" or any(_positive(plan.get(f)) for f in _ROAMING_FIELDS) or "roaming" in text or "roam like home" in text:
        found.add("ROAMING")
    if (
        kind == "IDD"
        or _positive(plan.get("intl_minutes"))
        or "international minutes" in text
        or "international calls" in text
        or " idd " in f" {text} "
    ):
        found.add("IDD")
    if _positive(plan.get("dedicated_data_gb")) or "social data" in text or "social pass" in text:
        found.add("SOCIAL_DATA")
    if any(term in text for term in ENTERTAINMENT_TERMS):
        found.add("ENTERTAINMENT")
    return sorted(found)


def plan_capabilities(plan: PlanProfile) -> Optional[set[str]]:
    """Capabilities stored on a profile, or ``None`` when the profile was built without them."""

    stored = (plan.notes or {}).get(NOTES_KEY)
    return None if stored is None else set(stored)


def separate_omantel_addons(addons: Iterable[PlanProfile], capability: str, limit: int = ADDON_LIMIT) -> list[dict[str, Any]]:
    """The cheapest Omantel add-ons that give ``capability`` (no price -> last)."""

    found = [
        {
            "plan_id": a.plan_id,
            "plan_name": a.name,
            "product_type": a.product_type,
            "price_omr": a.price,
            "validity_days": a.validity_days,
        }
        for a in addons
        if capability in (plan_capabilities(a) or set())
    ]
    found.sort(key=lambda x: x["price_omr"] if x["price_omr"] is not None else float("inf"))
    return found[:limit]


def capability_insights(
    omantel: PlanProfile, rival: PlanProfile, omantel_addons: list[PlanProfile]
) -> list[dict[str, Any]]:
    """Features in the competitor plan but missing from the paired Omantel plan, with Omantel add-ons.

    Empty when either plan, or any Omantel add-on, was built without capability data (e.g. an Omantel
    reference stored before this feature): an unknown is not reported as "missing" or "no add-on".
    """

    rival_caps = plan_capabilities(rival)
    omantel_caps = plan_capabilities(omantel)
    if rival_caps is None or omantel_caps is None or any(plan_capabilities(a) is None for a in omantel_addons):
        return []
    insights = []
    for capability in sorted(rival_caps - omantel_caps):
        offers = separate_omantel_addons(omantel_addons, capability)
        insights.append(
            {
                "capability": capability,
                "status": "MISSING_FROM_MATCHED_PLAN",
                "separate_omantel_offer_exists": bool(offers),
                "separate_omantel_offers": offers,
            }
        )
    return insights


def capability_gaps_text(insights: list[dict[str, Any]]) -> str:
    """The legacy ``Capability Gaps`` text (``narrative_service.format_capability_gaps``)."""

    parts = []
    for item in insights:
        status = "separate addon exists" if item["separate_omantel_offer_exists"] else "no addon found"
        parts.append(f"{item['capability']} (missing natively; {status})")
    return "; ".join(parts)
