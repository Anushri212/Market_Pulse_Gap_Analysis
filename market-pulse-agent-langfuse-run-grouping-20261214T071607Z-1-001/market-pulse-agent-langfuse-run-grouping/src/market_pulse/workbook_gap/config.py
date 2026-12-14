"""Loading/validation of ``config/gap_workbook.yaml``.

The YAML mirrors the settings, weights and pairing rules of the three business
workbooks. This module turns it into typed, validated models and merges the
shared ``settings:`` block into every category.
"""

from __future__ import annotations

import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal, Optional, Union

import yaml
from pydantic import BaseModel, Field, ValidationError, model_validator

logger = logging.getLogger(__name__)

REPO_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_CONFIG_PATH = REPO_ROOT / "config" / "gap_workbook.yaml"

CATEGORIES = ("prepaid", "postpaid", "hbb")


class ExposureWeights(BaseModel):
    """60 % customers + 40 % revenue (How It Works settings)."""

    customer_weight: float = Field(ge=0.0)
    revenue_weight: float = Field(ge=0.0)


class RiskCutoffs(BaseModel):
    """Risk level cut-offs: LOW < medium_from <= MEDIUM < high_from <= HIGH."""

    medium_from: float
    high_from: float

    @model_validator(mode="after")
    def _ordered(self) -> "RiskCutoffs":
        if self.high_from < self.medium_from:
            raise ValueError("risk.high_from must be >= risk.medium_from")
        return self


class ScoringSettings(BaseModel):
    """Per-category scoring settings (shared defaults merged with overrides)."""

    par_band: float = Field(ge=0.0, le=1.0)
    position_threshold: float = Field(ge=0.0)
    threat_threshold: float = Field(ge=0.0)
    exposure: ExposureWeights
    risk: RiskCutoffs
    blank_rule: Literal["zero", "neutral"]
    score_decimals: Optional[int] = Field(default=None, ge=0)
    risk_decimals: Optional[int] = Field(default=None, ge=0)


class ParameterConfig(BaseModel):
    """One comparison row (a line of the workbook's Weights sheet)."""

    key: str
    label: str
    group: str
    better_if: Literal["higher", "lower", "better", "shorter"]
    kind: Literal["numeric", "rank", "info"]
    weight: float = Field(ge=0.0)
    scored: bool

    @property
    def lower_is_better(self) -> bool:
        return self.better_if == "lower"


class ValidityGroups(BaseModel):
    """Prepaid validity groups: weekly <= weekly_max_days < monthly <= monthly_max_days < long."""

    weekly_max_days: int = 10
    monthly_max_days: int = 45


class PairOverride(BaseModel):
    """Manual pair (the workbook's yellow dropdown): always wins over the rules."""

    rival: str
    omantel_plan: str
    rival_plan: str


_NULL_SUB_TYPES = {"", "null", "none", "nan", "n/a", "na", "-"}


def clean_sub_type(text: Any) -> Optional[str]:
    """Trimmed ``sub_product_type`` text for display; ``None`` for blank / "null" / "None"."""

    if text is None:
        return None
    value = str(text).strip()
    return None if value.lower() in _NULL_SUB_TYPES else value


def normalise_sub_type(text: Any) -> Optional[str]:
    """Comparable form of a sub type: lower-case, spaces / hyphens -> ``_``; ``None`` when missing."""

    value = clean_sub_type(text)
    if value is None:
        return None
    return re.sub(r"[\s\-]+", "_", value.lower()).strip("_") or None


class SubTypeMatching(BaseModel):
    """``sub_product_type`` as an extra pairing key (same product type AND same sub type)."""

    enabled: bool = False
    #: sub type -> the sub type it counts as for matching (one direction; e.g.
    #: ``data_voice_sms_combo: data_voice_combo``). The original label is still displayed.
    equivalents: dict[str, str] = {}

    @model_validator(mode="after")
    def _normalise_equivalents(self) -> "SubTypeMatching":
        cleaned: dict[str, str] = {}
        for raw_from, raw_to in self.equivalents.items():
            source, target = normalise_sub_type(raw_from), normalise_sub_type(raw_to)
            if source is None or target is None:
                raise ValueError(f"sub type equivalent {raw_from!r}: {raw_to!r} must name two sub types")
            cleaned[source] = target
        self.equivalents = cleaned
        return self

    def key(self, text: Any) -> Optional[str]:
        """Matching key of a sub type (after the equivalents); ``None`` when missing."""

        value = normalise_sub_type(text)
        if value is None:
            return None
        return self.equivalents.get(value, value)


class PairingRules(BaseModel):
    """Omantel-centric pairing rules (Q7-Q10, Q24)."""

    hard_groups: list[str]
    soft_group: Optional[str] = None
    fallback_across_soft_group: bool = False
    distance: Literal["price", "speed_then_price"] = "price"
    price_tolerance: float = Field(default=0.30, ge=0.0)
    validity_groups: ValidityGroups = ValidityGroups()
    overrides: list[PairOverride] = []
    #: set from the category's ``sub_type_matching`` (main plans)
    sub_types: SubTypeMatching = SubTypeMatching()


class Tiers(BaseModel):
    """Local-voice tier cut-offs in minutes."""

    medium_from: float
    high_from: float


class AddonTypeConfig(BaseModel):
    """One add-on type (IDD, DATA, VOICE, ...): which catalogue types belong to it and its parameters."""

    catalogue_types: list[str] = []
    #: destination / roaming_zone: the same key on both sides (prepaid); coverage: the competitor pack
    #: covers every country of the Omantel pack (country lists, postpaid IDD)
    match_on: Optional[Literal["destination", "roaming_zone", "coverage"]] = None
    #: amount parameter whose Unlimited / limited status must be the same on both sides (``None`` = no such rule)
    unlimited_on: Optional[str] = None
    parameters: list[ParameterConfig]

    @model_validator(mode="after")
    def _unique_keys(self) -> "AddonTypeConfig":
        keys = [p.key for p in self.parameters]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate add-on parameter keys")
        if self.unlimited_on is not None and self.unlimited_on not in keys:
            raise ValueError(f"unlimited_on {self.unlimited_on!r} is not one of the add-on type's parameters")
        if not any(p.scored and p.weight > 0 for p in self.parameters):
            raise ValueError("an add-on type needs at least one scored parameter with a weight")
        return self


class ValidityBucket(BaseModel):
    """One add-on validity bucket: validity up to ``max_days`` (``None`` = no upper limit)."""

    name: str
    label: str = ""
    max_days: Optional[float] = None


class AddonPairing(BaseModel):
    """Add-on partner limits: same validity bucket and price within a tolerance."""

    #: buckets in increasing ``max_days`` order; the last one should have no upper limit
    validity_buckets: list[ValidityBucket] = []
    #: relative price tolerance (0.30 = +/-30 % of the Omantel price)
    price_tolerance: Optional[float] = Field(default=None, ge=0)
    #: absolute minimum tolerance in OMR, so very cheap packs are not over-restricted
    min_price_tolerance_omr: float = Field(default=0.0, ge=0)
    #: units on one side more than this many times the other -> pair kept but confidence MEDIUM
    unit_ratio_warning: Optional[float] = Field(default=None, gt=1)
    #: set from the category's ``sub_type_matching`` (add-ons)
    sub_types: SubTypeMatching = SubTypeMatching()

    @model_validator(mode="after")
    def _ordered_buckets(self) -> "AddonPairing":
        limits = [b.max_days for b in self.validity_buckets]
        finite = [x for x in limits if x is not None]
        if finite != sorted(finite) or (None in limits and limits.index(None) != len(limits) - 1):
            raise ValueError("validity_buckets must be in increasing max_days order; only the last may be open-ended")
        return self

    def bucket_of(self, validity_days: Optional[float]) -> Optional[ValidityBucket]:
        """Validity bucket of a day count; ``None`` when the validity is unknown or no buckets are set."""

        if validity_days is None or not self.validity_buckets:
            return None
        for bucket in self.validity_buckets:
            if bucket.max_days is None or validity_days <= bucket.max_days + 1e-9:
                return bucket
        return None

    def price_limit(self, omantel_price: float) -> Optional[float]:
        """Allowed absolute price difference in OMR (``None`` = no price limit)."""

        if self.price_tolerance is None:
            return None
        return max(self.price_tolerance * omantel_price, self.min_price_tolerance_omr)


class AddonConfig(BaseModel):
    """Add-on comparison of one category (prepaid): pairing keys, parameters per add-on type."""

    enabled: bool = True
    competitor_plans_key: str = "addon_plans"
    settings: ScoringSettings
    destination_groups: dict[str, list[str]] = {}
    destination_aliases: dict[str, str] = {}
    overrides: list[PairOverride] = []
    #: validity-bucket / price-tolerance limits on add-on partners (default: no limits)
    pairing: AddonPairing = AddonPairing()
    types: dict[str, AddonTypeConfig]
    #: parameters for any catalogue product type not listed under ``types`` (like main plans: every
    #: product type is compared, same type with same type). ``None`` = unlisted types are skipped.
    default_type: Optional[AddonTypeConfig] = None

    @model_validator(mode="after")
    def _catalogue_types_unique(self) -> "AddonConfig":
        seen: dict[str, str] = {}
        for name, body in self.types.items():
            for raw in body.catalogue_types:
                key = raw.strip().upper()
                if key in seen:
                    raise ValueError(f"catalogue type {raw!r} is listed under both {seen[key]} and {name}")
                seen[key] = name
        return self

    def type_of(self, catalogue_type: Optional[str]) -> Optional[str]:
        """Add-on type of a catalogue product type (``NV`` -> ``VOICE``); ``None`` when out of scope.

        A product type not listed under ``types`` is its own add-on type (upper-cased, e.g.
        ``tourist`` -> ``TOURIST``) when ``default_type`` is configured; a blank type is out of scope.
        """

        key = (catalogue_type or "").strip().upper()
        if not key:
            return None
        for name, body in self.types.items():
            if key in (t.strip().upper() for t in body.catalogue_types):
                return name
        return key if self.default_type is not None else None

    def type_config(self, addon_type: str) -> AddonTypeConfig:
        """Parameters / pairing settings of an add-on type (listed type, else ``default_type``)."""

        body = self.types.get(addon_type)
        if body is not None:
            return body
        if self.default_type is not None and addon_type:
            return self.default_type
        raise KeyError(f"No add-on type {addon_type!r}")


class CategoryConfig(BaseModel):
    """Everything needed to analyse one category."""

    key: str = ""
    label: str
    competitor_category: str
    competitor_plans_key: str
    settings: ScoringSettings
    parameters: list[ParameterConfig]
    pairing: PairingRules
    tiers: Optional[Tiers] = None
    rank_tables: dict[str, dict[str, int]] = {}
    loyalty_multipliers: dict[str, float] = {}
    rival_prices_include_vat: bool = False
    vat_divisor: float = 1.05
    addons: Optional[AddonConfig] = None
    #: ``sub_product_type`` matching for this category's main plans AND add-ons (``None`` = off)
    sub_type_matching: Optional[SubTypeMatching] = None

    @model_validator(mode="after")
    def _share_sub_type_matching(self) -> "CategoryConfig":
        """One setting drives both main-plan and add-on pairing."""

        if self.sub_type_matching is not None:
            self.pairing.sub_types = self.sub_type_matching
            if self.addons is not None:
                self.addons.pairing.sub_types = self.sub_type_matching
        return self

    def addon_category(self, addon_type: str) -> "CategoryConfig":
        """This category with the add-on type's parameters and the add-on settings (for ``score_pair``)."""

        if self.addons is None:
            raise KeyError(f"No add-on type {addon_type!r} in category {self.key!r}")
        try:
            type_cfg = self.addons.type_config(addon_type)
        except KeyError:
            raise KeyError(f"No add-on type {addon_type!r} in category {self.key!r}") from None
        return self.model_copy(
            update={
                "parameters": type_cfg.parameters,
                "settings": self.addons.settings,
                "competitor_plans_key": self.addons.competitor_plans_key,
                "addons": None,
            }
        )

    @model_validator(mode="after")
    def _unique_keys(self) -> "CategoryConfig":
        keys = [p.key for p in self.parameters]
        if len(keys) != len(set(keys)):
            raise ValueError("duplicate parameter keys")
        return self

    @property
    def scored_parameters(self) -> list[ParameterConfig]:
        return [p for p in self.parameters if p.scored]

    @property
    def total_scored_weight(self) -> float:
        return sum(p.weight for p in self.parameters if p.scored)

    def share(self, parameter: ParameterConfig) -> float:
        """Weight / total scored weight (0 for unscored rows)."""
        total = self.total_scored_weight
        if not parameter.scored or total <= 0:
            return 0.0
        return parameter.weight / total


class DataPaths(BaseModel):
    """Input file locations (relative to the repo root)."""

    prepaid_catalogue: str
    postpaid_catalogue: str
    hbb_catalogue: str
    performance: str
    benefit_values: str
    competitor_file: str
    competitors: dict[str, str]


class GapWorkbookConfig(BaseModel):
    """The whole ``gap_workbook.yaml``."""

    data: DataPaths
    categories: dict[str, CategoryConfig]

    def category(self, key: str) -> CategoryConfig:
        if key not in self.categories:
            raise KeyError(f"Unknown category {key!r}; expected one of {sorted(self.categories)}")
        return self.categories[key]


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_gap_config(path: Union[str, Path, None] = None) -> GapWorkbookConfig:
    """Read and validate the gap-workbook YAML (shared settings merged per category)."""

    config_path = Path(path) if path else DEFAULT_CONFIG_PATH
    with open(config_path, encoding="utf-8") as handle:
        raw = yaml.safe_load(handle) or {}

    shared = raw.get("settings", {})
    categories: dict[str, Any] = {}
    for key, body in (raw.get("categories") or {}).items():
        body = dict(body)
        body["key"] = key
        body["settings"] = _merge(shared, body.get("settings") or {})
        if isinstance(body.get("addons"), dict):
            addons = dict(body["addons"])
            addons["settings"] = _merge(body["settings"], addons.get("settings") or {})
            body["addons"] = addons
        categories[key] = body

    try:
        config = GapWorkbookConfig(data=raw.get("data", {}), categories=categories)
    except ValidationError as exc:
        raise ValueError(f"Invalid gap workbook config {config_path}: {exc}") from exc

    logger.info("Loaded gap workbook config from %s (%s)", config_path, ", ".join(config.categories))
    return config


@lru_cache(maxsize=1)
def get_gap_config() -> GapWorkbookConfig:
    """Cached accessor for the default config file."""

    return load_gap_config()
