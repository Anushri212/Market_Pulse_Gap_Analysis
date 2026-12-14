"""Deterministic pair scoring: advantage, share, points, score, threat, exposure, risk.

Pure functions, no I/O. They reproduce the formulas of the three business
workbooks (``data/workbooks``) row by row; every threshold and weight comes
from :mod:`market_pulse.workbook_gap.config`.

Value model
-----------
A plan's value for one parameter is a ``float``, the string ``"Unlimited"``
or ``None`` (blank / "Not listed"). Qualitative rows hold a numeric *rank*
(tier, coverage rank, days of validity, ...); only its sign of difference
matters.
"""

from __future__ import annotations

import logging
import math
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Optional, Union

from market_pulse.workbook_gap.config import (
    CategoryConfig,
    ExposureWeights,
    ParameterConfig,
    ScoringSettings,
)

logger = logging.getLogger(__name__)

UNLIMITED = "Unlimited"

Value = Union[float, str, None]


@dataclass
class PlanProfile:
    """One plan reduced to the workbook's comparable values.

    ``values`` maps parameter key -> value; ``display`` holds the text shown in
    the report for rank rows (e.g. ``"2 - Medium"``); ``blank_keys`` lists the
    parameters whose source was blank / "Not listed" (drives the n/l marker).
    The grouping fields are used by the pairing rules only.
    """

    operator: str
    name: str
    price: Optional[float]
    values: dict[str, Value] = field(default_factory=dict)
    display: dict[str, str] = field(default_factory=dict)
    blank_keys: set[str] = field(default_factory=set)
    plan_id: Optional[str] = None
    product_type: Optional[str] = None
    sub_product_type: Optional[str] = None  # catalogue text as given ("null"/blank -> None)
    validity_days: Optional[float] = None
    validity_group: Optional[str] = None
    contract_group: Optional[str] = None
    technology_group: Optional[str] = None
    download_mbps: Optional[float] = None
    notes: dict[str, Any] = field(default_factory=dict)
    extra_benefits: Optional[str] = None  # display-only free text (report)


@dataclass
class UsageRecord:
    """Average monthly customers / revenue of one Omantel plan."""

    customers: Optional[float] = None
    revenue: Optional[float] = None
    arpu: Optional[float] = None  # display only


@dataclass
class RowResult:
    """One parameter row of a pair block (Parameter ... Points)."""

    key: str
    label: str
    group: str
    better_if: str
    kind: str
    scored: bool
    omantel: Value
    rival: Value
    omantel_display: Optional[str]
    rival_display: Optional[str]
    delta: Optional[float]
    status: str  # ahead | behind | par | nl
    advantage: float
    share: float
    points: float
    nl: bool  # either side was blank / not listed


@dataclass
class PairResult:
    """Score, position, threat, exposure and risk of one Omantel-vs-rival pair."""

    category: str
    rival: str
    omantel_plan: str
    rival_plan: str
    rows: list[RowResult]
    score_raw: float
    score: float
    position: str
    threat: float
    exposure: Optional[float]
    risk: Optional[float]
    risk_level: Optional[str]
    nl_count: int
    biggest_gap: Optional[RowResult]
    biggest_strength: Optional[RowResult]
    method: str = "rule"
    notes: dict[str, Any] = field(default_factory=dict)


def round_half_up(value: float, decimals: Optional[int]) -> float:
    """Excel-style ROUND (half away from zero); ``None`` decimals = no rounding."""

    if decimals is None:
        return value
    quantum = Decimal(1).scaleb(-decimals)
    return float(Decimal(repr(value)).quantize(quantum, rounding=ROUND_HALF_UP))


def _is_number(value: Value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and not math.isnan(value)


def numeric_advantage(omantel: Value, rival: Value, lower_is_better: bool = False) -> float:
    """clamp((O - R) / max(|O|,|R|), -1, 1); reversed for lower-is-better rows.

    "Unlimited" beats any number (both Unlimited = 0); both 0 = 0.
    """

    if omantel == UNLIMITED and rival == UNLIMITED:
        return 0.0
    if omantel == UNLIMITED:
        return 1.0
    if rival == UNLIMITED:
        return -1.0
    if not (_is_number(omantel) and _is_number(rival)):
        return 0.0
    denominator = max(abs(omantel), abs(rival))  # type: ignore[arg-type]
    if denominator == 0:
        return 0.0
    raw = (rival - omantel) / denominator if lower_is_better else (omantel - rival) / denominator  # type: ignore[operator]
    return max(-1.0, min(1.0, raw))


def rank_advantage(omantel: Value, rival: Value) -> float:
    """+1 if Omantel ranks higher, -1 lower, 0 equal (sign of the difference)."""

    o = float(omantel) if _is_number(omantel) else 0.0  # type: ignore[arg-type]
    r = float(rival) if _is_number(rival) else 0.0  # type: ignore[arg-type]
    return float((o > r) - (o < r))


def _status(advantage: float, neutral_blank: bool, par_band: float) -> str:
    if neutral_blank:
        return "nl"
    if abs(advantage) <= par_band:
        return "par"
    return "ahead" if advantage > 0 else "behind"


def score_row(
    parameter: ParameterConfig,
    share: float,
    omantel: PlanProfile,
    rival: PlanProfile,
    settings: ScoringSettings,
) -> RowResult:
    """Score one parameter row under the category's blank rule."""

    o_value = omantel.values.get(parameter.key)
    r_value = rival.values.get(parameter.key)
    nl = (
        o_value is None
        or r_value is None
        or parameter.key in omantel.blank_keys
        or parameter.key in rival.blank_keys
    )
    either_missing = o_value is None or r_value is None

    # Neutral: a blank side makes the row score 0 (weight kept). Lower-is-better rows
    # (price, installation fee) are always neutral: a missing fee is not a free fee.
    neutral_blank = either_missing and (settings.blank_rule == "neutral" or parameter.lower_is_better)

    if neutral_blank:
        advantage = 0.0
    else:
        o_eff = 0.0 if o_value is None else o_value
        r_eff = 0.0 if r_value is None else r_value
        if parameter.kind == "rank" or (parameter.kind == "info" and parameter.better_if in ("better", "shorter")):
            advantage = rank_advantage(o_eff, r_eff)
        else:
            advantage = numeric_advantage(o_eff, r_eff, parameter.lower_is_better)

    delta: Optional[float] = None
    if parameter.kind != "rank" and _is_number(o_value) and _is_number(r_value):
        delta = float(o_value) - float(r_value)  # type: ignore[arg-type]

    return RowResult(
        key=parameter.key,
        label=parameter.label,
        group=parameter.group,
        better_if=parameter.better_if,
        kind=parameter.kind,
        scored=parameter.scored,
        omantel=o_value,
        rival=r_value,
        omantel_display=omantel.display.get(parameter.key),
        rival_display=rival.display.get(parameter.key),
        delta=delta,
        status=_status(advantage, neutral_blank, settings.par_band),
        advantage=advantage,
        share=share,
        points=advantage * share * 100,
        nl=nl,
    )


def usage_for(omantel: list[PlanProfile], usage_by_id: dict[str, UsageRecord]) -> dict[str, UsageRecord]:
    """Usage of the in-scope Omantel plans, keyed by plan ID.

    Keyed by ID, not name: several catalogue plans can share a name, and a plan without an ID (or with
    an ID that has no usage) must stay unscored instead of borrowing a same-named plan's usage.
    """

    return {p.plan_id: usage_by_id[p.plan_id] for p in omantel if p.plan_id and p.plan_id in usage_by_id}


def plan_usage(plan: PlanProfile, usage_by_plan_id: dict[str, UsageRecord]) -> Optional[UsageRecord]:
    """The usage of one Omantel plan (None without a plan ID or usage data)."""

    return usage_by_plan_id.get(plan.plan_id) if plan.plan_id else None


def usage_maxima(usage: dict[str, UsageRecord]) -> tuple[Optional[float], Optional[float]]:
    """The biggest plan's customers and revenue within one category (Q11)."""

    customers = [u.customers for u in usage.values() if u.customers is not None]
    revenue = [u.revenue for u in usage.values() if u.revenue is not None]
    return (max(customers) if customers else None, max(revenue) if revenue else None)


def business_exposure(
    usage: Optional[UsageRecord],
    max_customers: Optional[float],
    max_revenue: Optional[float],
    weights: ExposureWeights,
) -> Optional[float]:
    """60 % customers + 40 % revenue, each / the category's biggest plan, x 100 (0-100).

    Customers only when revenue is unavailable; ``None`` when there is no usage data.
    """

    if usage is None or usage.customers is None or not max_customers:
        return None
    customer_exposure = min(100.0, usage.customers / max_customers * 100)
    if usage.revenue is None or not max_revenue:
        return customer_exposure
    revenue_exposure = min(100.0, usage.revenue / max_revenue * 100)
    return weights.customer_weight * customer_exposure + weights.revenue_weight * revenue_exposure


def risk_level(risk: Optional[float], settings: ScoringSettings) -> Optional[str]:
    """LOW / MEDIUM / HIGH from the risk number (``None`` when exposure is unknown)."""

    if risk is None:
        return None
    if risk >= settings.risk.high_from:
        return "HIGH"
    if risk >= settings.risk.medium_from:
        return "MEDIUM"
    return "LOW"


def position_label(score: float, rival_label: str, settings: ScoringSettings) -> str:
    """Omantel ahead / <Rival> ahead / Balanced."""

    if score > settings.position_threshold:
        return "Omantel ahead"
    if score < -settings.position_threshold:
        return f"{rival_label} ahead"
    return "Balanced"


def score_pair(
    category: CategoryConfig,
    omantel: PlanProfile,
    rival: PlanProfile,
    rival_label: str,
    usage: Optional[UsageRecord] = None,
    maxima: tuple[Optional[float], Optional[float]] = (None, None),
    method: str = "rule",
) -> PairResult:
    """Score one Omantel-vs-rival pair exactly as the workbook comparison blocks do."""

    settings = category.settings
    rows = [score_row(p, category.share(p), omantel, rival, settings) for p in category.parameters]

    score_raw = sum(r.points for r in rows)
    score = round_half_up(score_raw, settings.score_decimals)
    position = position_label(score, rival_label, settings)

    threat = min(100.0, -score) if score < -settings.threat_threshold else 0.0
    exposure = business_exposure(usage, maxima[0], maxima[1], settings.exposure)
    risk = None if exposure is None else round_half_up(threat * exposure / 100, settings.risk_decimals)

    scored_rows = [r for r in rows if r.scored]
    gaps = [r for r in scored_rows if r.points < 0]
    strengths = [r for r in scored_rows if r.points > 0]

    return PairResult(
        category=category.key,
        rival=rival_label,
        omantel_plan=omantel.name,
        rival_plan=rival.name,
        rows=rows,
        score_raw=score_raw,
        score=score,
        position=position,
        threat=threat,
        exposure=exposure,
        risk=risk,
        risk_level=risk_level(risk, settings),
        nl_count=sum(1 for r in scored_rows if r.nl),
        biggest_gap=min(gaps, key=lambda r: r.points) if gaps else None,
        biggest_strength=max(strengths, key=lambda r: r.points) if strengths else None,
        method=method,
    )
