"""JSON round trip for :class:`PlanProfile` (stage results are stored as JSON)."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from market_pulse.workbook_gap.scoring import PlanProfile


def profile_to_dict(profile: PlanProfile) -> dict[str, Any]:
    """JSON-safe dict of a plan profile (``blank_keys`` -> sorted ``not_listed`` list)."""

    data = asdict(profile)
    data["not_listed"] = sorted(data.pop("blank_keys"))
    return data


def profile_from_dict(data: dict[str, Any]) -> PlanProfile:
    """Inverse of :func:`profile_to_dict`."""

    payload = dict(data)
    payload["blank_keys"] = set(payload.pop("not_listed", []))
    return PlanProfile(**payload)
