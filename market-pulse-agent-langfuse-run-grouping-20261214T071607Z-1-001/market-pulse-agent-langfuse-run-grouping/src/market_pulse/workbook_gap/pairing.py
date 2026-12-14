"""Omantel-centric, deterministic plan pairing (Q7-Q10, Q24, Q25). No LLM.

For every in-scope Omantel plan and one competitor:

1. A manual override from config always wins.
2. Candidates = competitor main plans of the same *hard group* (product type
   and, for prepaid, validity group; for HBB the technology). When the
   category's ``sub_type_matching`` is on, also the same ``sub_product_type``
   (after its ``equivalents``); a plan without a sub type is never paired.
3. Keep candidates whose price is within +/- ``price_tolerance`` of the
   Omantel price. Prefer the same *soft group* (contract type); if none is
   left and ``fallback_across_soft_group`` is set, take the nearest plan of any
   other contract group within the same price limit.
4. Pick the nearest price (HBB: nearest download speed, price when a speed is
   missing); a tie goes to the cheaper plan. A competitor plan may be shared
   by several Omantel plans (Q8).

Omantel plans without a partner, and competitor plans never chosen, are
reported as "no fair match".
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Optional, Sequence

from market_pulse.workbook_gap.config import PairingRules, SubTypeMatching
from market_pulse.workbook_gap.scoring import PlanProfile

logger = logging.getLogger(__name__)

_EPSILON = 1e-9


@dataclass
class PlanPair:
    """One Omantel plan paired with one competitor plan."""

    omantel: PlanProfile
    rival: PlanProfile
    method: str  # override | rule | fallback


@dataclass
class PairingResult:
    """Pairs plus the "no fair match" lists for one competitor."""

    rival_key: str
    pairs: list[PlanPair] = field(default_factory=list)
    unpaired_omantel: list[tuple[PlanProfile, str]] = field(default_factory=list)  # (plan, reason)
    unused_rival: list[PlanProfile] = field(default_factory=list)


def warn_missing_sub_types(omantel_plans: Sequence[PlanProfile], sub_types: SubTypeMatching, what: str) -> None:
    """Log loudly when sub-type matching is on but no Omantel plan carries a sub type.

    Typical cause: an Omantel reference prepared (and saved in the run) before the
    ``sub_product_type`` column existed -- every Omantel plan would then be unmatched.
    """

    if sub_types.enabled and omantel_plans and all(sub_types.key(p.sub_product_type) is None for p in omantel_plans):
        logger.warning(
            "sub_product_type matching is on but none of the %d Omantel %s has a sub_product_type; "
            "all of them will be 'no fair match' (Omantel reference prepared before the column existed? "
            "start a new run)", len(omantel_plans), what,
        )


def _group_value(plan: PlanProfile, group: str) -> Optional[str]:
    value = getattr(plan, group, None)
    return None if value is None else str(value)


def _within_price(omantel: PlanProfile, rival: PlanProfile, tolerance: float) -> bool:
    if omantel.price is None or rival.price is None or omantel.price <= 0:
        return False
    return abs(rival.price - omantel.price) / omantel.price <= tolerance + _EPSILON


def _sort_key(omantel: PlanProfile, rival: PlanProfile, distance: str) -> tuple[float, float, float]:
    """Smaller is better; the last element makes a tie go to the cheaper plan."""

    price = rival.price if rival.price is not None else float("inf")
    price_gap = abs(price - (omantel.price or 0.0))
    if distance == "speed_then_price" and omantel.download_mbps is not None and rival.download_mbps is not None:
        return (0.0, abs(rival.download_mbps - omantel.download_mbps), price)
    return (1.0 if distance == "speed_then_price" else 0.0, price_gap, price)


def pick_partner(
    omantel: PlanProfile, rivals: Sequence[PlanProfile], rules: PairingRules
) -> tuple[Optional[PlanProfile], str, str]:
    """Return ``(partner, method, reason)``; ``partner`` is ``None`` when there is no fair match."""

    hard = [
        r
        for r in rivals
        if all(_group_value(r, g) == _group_value(omantel, g) and _group_value(omantel, g) is not None for g in rules.hard_groups)
    ]
    if not hard:
        return None, "", "no competitor plan of the same " + " / ".join(rules.hard_groups)

    if rules.sub_types.enabled:
        key = rules.sub_types.key(omantel.sub_product_type)
        if key is None:
            return None, "", "the Omantel plan has no sub_product_type in the catalogue"
        hard = [r for r in hard if rules.sub_types.key(r.sub_product_type) == key]
        if not hard:
            return None, "", (
                "no competitor plan of the same " + " / ".join(rules.hard_groups) + f" / sub_product_type ({key})"
            )

    priced = [r for r in hard if _within_price(omantel, r, rules.price_tolerance)]
    if not priced:
        return None, "", f"no same-group plan within +/-{rules.price_tolerance:.0%} of the Omantel price"

    method = "rule"
    pool = priced
    if rules.soft_group:
        same_soft = [r for r in priced if _group_value(r, rules.soft_group) == _group_value(omantel, rules.soft_group)]
        if same_soft:
            pool = same_soft
        elif rules.fallback_across_soft_group:
            method = "fallback"
        else:
            return None, "", f"no plan with the same {rules.soft_group} within the price limit"

    best = min(pool, key=lambda r: _sort_key(omantel, r, rules.distance))
    return best, method, ""


def pair_plans(
    omantel_plans: Sequence[PlanProfile],
    rival_plans: Sequence[PlanProfile],
    rules: PairingRules,
    rival_key: str,
) -> PairingResult:
    """Pair every Omantel plan with at most one plan of one competitor."""

    result = PairingResult(rival_key=rival_key)
    by_name = {p.name: p for p in rival_plans}
    overrides = {
        o.omantel_plan: o.rival_plan for o in rules.overrides if o.rival.lower() == rival_key.lower()
    }
    warn_missing_sub_types(omantel_plans, rules.sub_types, "plans")
    used: set[str] = set()

    for omantel in omantel_plans:
        override = overrides.get(omantel.name)
        if override is not None:
            partner = by_name.get(override)
            if partner is None:
                logger.warning("Override %s -> %s: competitor plan not found; falling back to rules", omantel.name, override)
            else:
                result.pairs.append(PlanPair(omantel, partner, "override"))
                used.add(partner.name)
                continue
        partner, method, reason = pick_partner(omantel, rival_plans, rules)
        if partner is None:
            result.unpaired_omantel.append((omantel, reason))
            continue
        result.pairs.append(PlanPair(omantel, partner, method))
        used.add(partner.name)

    result.unused_rival = [p for p in rival_plans if p.name not in used]
    return result
