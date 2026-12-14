"""Legacy similarity score (Step 3) shown on workbook pairs: display and weak-match flag only.

The pair is still chosen by the workbook rules; this only says how alike the two
plans are. Formula and weights are the legacy ``calculate_similarity``
(``services/plan_matching_service.py``): per metric ``1 - |a - b| / max(a, b)``,
Unlimited on both sides = 1, on one side only = 0, a blank metric is skipped and
the remaining weights are re-scaled. The legacy fields are read from the
workbook values:

* prepaid main plans: COMBO weights on open data and local voice minutes;
* postpaid main plans: price + local data, validity always 1 (legacy BASE_PLAN rule);
* add-ons: the legacy weights of their type (DATA / VOICE / IDD / SMS; ROAMING and
  COMBO use the COMBO weights, roaming on roaming data GB and roaming minutes);
* HBB: no legacy weights, so no score.

Below ``WEAK_BELOW`` the pair is a weak match: confidence LOW and a note in the
pairing text. Stored in ``match_similarity`` (not ``similarity_score``, which the
report and portfolio advice read as the legacy pairing similarity).
"""

from __future__ import annotations

from typing import Optional

from market_pulse.services.plan_matching_service import numeric_similarity
from market_pulse.workbook_gap.scoring import UNLIMITED, PlanProfile

#: legacy Step 3 cut-off: below it the pair is a weak match
WEAK_BELOW = 0.40

#: add-on type -> (amount key, price weight, amount weight); validity weight 0.10
_SINGLE_METRIC = {
    "DATA": ("data_gb", 0.45, 0.45),
    "VOICE": ("voice_minutes", 0.40, 0.50),
    "IDD": ("idd_minutes", 0.40, 0.50),
    "SMS": ("sms_count", 0.40, 0.50),
}


def _metric(a, b) -> Optional[float]:
    if a == UNLIMITED and b == UNLIMITED:
        return 1.0
    if a == UNLIMITED or b == UNLIMITED:
        other = b if a == UNLIMITED else a
        return None if other is None else 0.0
    return numeric_similarity(a, b)


def _weighted(parts: list[tuple[Optional[float], float]]) -> Optional[float]:
    available = [(score, weight) for score, weight in parts if score is not None]
    if not available:
        return None
    total = sum(weight for _, weight in available)
    return round(sum(score * weight for score, weight in available) / total, 4)


def pair_similarity(category_key: str, plan_role: str, omantel: PlanProfile, rival: PlanProfile) -> Optional[float]:
    """Legacy similarity (0..1) of one workbook pair; ``None`` for HBB or when nothing is comparable."""

    if category_key == "hbb":
        return None
    om, rv = omantel.values, rival.values
    price = numeric_similarity(omantel.price, rival.price)
    if plan_role != "ADDON" and category_key == "postpaid":
        return _weighted([(price, 0.45), (_metric(om.get("local_data"), rv.get("local_data")), 0.45), (1.0, 0.10)])
    validity = numeric_similarity(omantel.validity_days, rival.validity_days)
    if plan_role != "ADDON":
        return _weighted([
            (price, 0.35), (_metric(om.get("open_data"), rv.get("open_data")), 0.35),
            (_metric(om.get("local_voice_minutes"), rv.get("local_voice_minutes")), 0.20), (validity, 0.10),
        ])
    addon_type = (omantel.product_type or "").upper()
    if addon_type in _SINGLE_METRIC:
        key, price_weight, amount_weight = _SINGLE_METRIC[addon_type]
        return _weighted([(price, price_weight), (_metric(om.get(key), rv.get(key)), amount_weight), (validity, 0.10)])
    data_key, voice_key = ("roaming_data_gb", "roaming_minutes") if addon_type == "ROAMING" else ("data_gb", "voice_minutes")
    return _weighted([
        (price, 0.35), (_metric(om.get(data_key), rv.get(data_key)), 0.35),
        (_metric(om.get(voice_key), rv.get(voice_key)), 0.20), (validity, 0.10),
    ])


def is_weak(similarity: Optional[float]) -> bool:
    """True when the score exists and is below the legacy cut-off."""

    return similarity is not None and similarity < WEAK_BELOW


def with_similarity(rule_text: str, confidence: str, similarity: Optional[float]) -> tuple[str, str]:
    """Pairing text with the similarity added; confidence LOW for a weak match."""

    if similarity is None:
        return rule_text, confidence
    percent = f"{similarity * 100:.0f}%"
    if is_weak(similarity):
        return f"{rule_text} · Similarity {percent}: weak match, check this pair", "LOW"
    return f"{rule_text} · Similarity {percent}", confidence
