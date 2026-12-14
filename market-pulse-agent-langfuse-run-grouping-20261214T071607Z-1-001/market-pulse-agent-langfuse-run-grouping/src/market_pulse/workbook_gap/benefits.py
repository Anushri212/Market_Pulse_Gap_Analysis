"""Monthly OMR value of postpaid non-telco benefits (``config/benefit_values.yaml``, Q18).

Each plan lists options (cash vouchers, purchase discounts, free subscriptions,
...). Every option gets a monthly OMR value from its type and the plan counts
its ``picks`` most valuable options (best-pick rule), exactly as the workbook's
"Benefit Values" sheet does.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional, Union

import yaml

logger = logging.getLogger(__name__)

OPTION_TYPES = (
    "cash_voucher",
    "purchase_discount",
    "free_subscription",
    "subscription_discount",
    "free_subscription_plus_voucher",
    "not_valued",
)


@dataclass
class PickedBenefit:
    """One option that counted towards a plan's value."""

    option: str
    offer: str
    value: float


@dataclass
class BenefitResult:
    """Monthly value of a plan's best-pick benefits."""

    monthly_value: float
    picked: list[PickedBenefit] = field(default_factory=list)
    unpriced: bool = False  # some option refers to a service whose price is still unknown

    @property
    def picked_text(self) -> str:
        """Human text like ``Shahid VIP: Free Subscription (2.99); App purchase: 2 OMR discount (1.00)``."""

        return "; ".join(f"{p.option}: {p.offer} ({p.value:.2f})" for p in self.picked) or "None"


@dataclass
class BenefitConfig:
    """Parsed ``benefit_values.yaml``."""

    shares: dict[str, float]
    prices: dict[str, Optional[float]]
    plans: dict[str, dict[str, dict[str, Any]]]
    strong_from: float = 4.0
    good_from: float = 2.5

    def _by_product_id(self) -> dict[str, tuple[str, str]]:
        index: dict[str, tuple[str, str]] = {}
        for operator, plans in self.plans.items():
            for name, body in plans.items():
                if body.get("product_id"):
                    index[str(body["product_id"])] = (operator, name)
        return index

    def omantel_name(self, product_id: str) -> Optional[str]:
        """Friendly Omantel plan name (e.g. ``Baqati 22``) for a catalogue product id."""

        hit = self._by_product_id().get(str(product_id))
        return hit[1] if hit else None


def load_benefit_config(path: Union[str, Path]) -> BenefitConfig:
    """Read ``config/benefit_values.yaml``."""

    with open(path, encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}
    levels = raw.get("levels", {})
    return BenefitConfig(
        shares={k: float(v) for k, v in (raw.get("shares") or {}).items()},
        prices={k: (None if v is None else float(v)) for k, v in (raw.get("retail_prices_omr") or {}).items()},
        plans=raw.get("plans") or {},
        strong_from=float(levels.get("strong_from", 4)),
        good_from=float(levels.get("good_from", 2.5)),
    )


def _price(config: BenefitConfig, service: Optional[str]) -> Optional[float]:
    return config.prices.get(service) if service else None


def option_value(option: dict[str, Any], config: BenefitConfig) -> float:
    """Monthly OMR value of one option (price null counts as 0)."""

    kind = option.get("type")
    face = float(option.get("face_value") or 0)
    price = _price(config, option.get("service")) or 0.0
    shares = config.shares
    if kind == "cash_voucher":
        return face * shares.get("cash_voucher", 1.0)
    if kind == "purchase_discount":
        return face * shares.get("purchase_discount", 0.5)
    if kind == "free_subscription":
        return price
    if kind == "subscription_discount":
        return float(option.get("discount_pct") or 0) * price * shares.get("subscription_discount", 0.5)
    if kind == "free_subscription_plus_voucher":
        return price + face * shares.get("cash_voucher", 1.0)
    if kind == "not_valued":
        return 0.0
    raise ValueError(f"Unknown benefit option type {kind!r}; expected one of {OPTION_TYPES}")


def plan_benefit(config: BenefitConfig, operator: str, plan_name: str) -> BenefitResult:
    """Best-pick monthly value for ``operator``'s plan; 0 when the plan is not listed."""

    body = (config.plans.get(operator.lower()) or {}).get(plan_name)
    if body is None:
        logger.debug("No benefit entry for %s / %s; value 0", operator, plan_name)
        return BenefitResult(0.0)

    options = body.get("options") or []
    picks = int(body.get("picks", 0))
    valued = [(option_value(o, config), o) for o in options]
    unpriced = any(
        o.get("service") and config.prices.get(o["service"]) is None for o in options
    )
    top = sorted(valued, key=lambda pair: pair[0], reverse=True)[:picks]
    picked = [PickedBenefit(o.get("option", ""), o.get("offer", ""), v) for v, o in top if v > 0]
    return BenefitResult(sum(p.value for p in picked), picked, unpriced and picks > 0)
