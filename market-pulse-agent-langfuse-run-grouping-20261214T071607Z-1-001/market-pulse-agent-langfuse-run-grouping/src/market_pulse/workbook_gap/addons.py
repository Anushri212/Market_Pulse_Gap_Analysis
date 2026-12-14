"""Add-on comparison (prepaid, postpaid, HBB): add-on profiles and Omantel-centric add-on pairing. No LLM.

Scope: Omantel add-ons (``type = Addon``; prepaid: active ATL rows, postpaid: ``product_flag`` = ATL rows, HBB:
``offer_scope`` = ATL rows) against a competitor's ``addon_plans``. Every add-on is mapped to an add-on *type* (IDD, DATA, VOICE,
SMS, ROAMING, COMBO; HBB: VOICE, OTT_SERIES, OTT_SPORT, GAMING, SECURITY, WIFI_COVERAGE -- read from
``sub_product_type``, since HBB ``product_type`` is the technology) through ``categories.<cat>.addons.types.<TYPE>.catalogue_types``
in ``config/gap_workbook.yaml``. A catalogue type that is not listed is its own
add-on type (e.g. ``TOURIST``) scored with ``addons.default_type`` -- like main
plans, every product type is compared, same type with same type. Only a blank
product type is out of scope (or every unlisted type, when ``default_type`` is
not configured).

Pairing, per Omantel add-on and competitor:

1. A manual override (``addons.overrides``) always wins.
2. Candidates = competitor add-ons of the same type. When the type has
   ``unlimited_on``, an Unlimited add-on only pairs with an Unlimited one and a
   limited one only with a limited one (a blank / 0 amount is limited). IDD
   also needs the same destination country, ROAMING the same zone (``match_on``).
3. IDD fallback: no pack for the exact country -> a multi-country pack whose
   group (``destination_groups``, e.g. ``ibp``) contains the country
   (method ``fallback``, confidence MEDIUM).
4. Validity / price limits (``addons.pairing``): the competitor add-on must be in
   the same validity bucket (daily / short / weekly / monthly / long) and priced
   within +/-``price_tolerance`` of the Omantel price, with a minimum of
   ``min_price_tolerance_omr``. Among the remaining, the nearest price wins, then
   the nearest validity, then the cheaper add-on. MB / minutes never limit the
   match (they are what is compared); a main amount more than
   ``unit_ratio_warning`` times the other keeps the pair but at MEDIUM confidence.

Values follow the add-on type's parameters. Cost per unit is in Baisa
(1 OMR = 1000 Bz): price x 1000 / amount; an Unlimited amount costs 0; a
missing or zero amount leaves the cost blank (scored neutral).
"""

from __future__ import annotations

import logging
import re
from typing import Any, Iterable, Optional, Sequence, Union
from pathlib import Path

from market_pulse.workbook_gap import capabilities
from market_pulse.workbook_gap.config import AddonConfig, CategoryConfig
from market_pulse.workbook_gap.loaders import (
    _normalise_text,
    _text,
    is_blank,
    omantel_hbb_rows,
    omantel_postpaid_rows,
    omantel_prepaid_rows,
    parse_number,
    parse_value,
    validity_group,
)
from market_pulse.workbook_gap.config import clean_sub_type
from market_pulse.workbook_gap.pairing import PairingResult, PlanPair, warn_missing_sub_types
from market_pulse.workbook_gap.scoring import UNLIMITED, PlanProfile, Value

logger = logging.getLogger(__name__)

PLAN_ROLE = "ADDON"

_EPSILON = 1e-9

#: amount key behind each cost-per-unit key
_COST_BASIS = {
    "IDD": {"cost_per_minute": "idd_minutes"},
    "VOICE": {"cost_per_minute": "voice_minutes"},
    "DATA": {"cost_per_gb": "data_gb"},
    "ROAMING": {"cost_per_gb": "roaming_data_gb"},
    "SMS": {"cost_per_sms": "sms_count"},
    "COMBO": {"cost_per_gb": "data_gb", "cost_per_minute": "voice_minutes", "cost_per_sms": "sms_count"},
}
#: cost-per-unit basis for any product type without its own entry (``default_type`` add-ons)
_DEFAULT_COST_BASIS = {"cost_per_gb": "data_gb", "cost_per_minute": "voice_minutes", "cost_per_sms": "sms_count"}


# --------------------------------------------------------------------------
# Value helpers
# --------------------------------------------------------------------------


def _first_positive(*values: Value) -> Value:
    """First Unlimited / positive number; else 0 when any value was given; else ``None``."""

    seen = False
    for value in values:
        if value is None:
            continue
        seen = True
        if value == UNLIMITED or (isinstance(value, float) and value > 0):
            return value
    return 0.0 if seen else None


def _sum(*values: Value) -> Value:
    """Unlimited if any is Unlimited; ``None`` if all are blank; else the sum."""

    present = [v for v in values if v is not None]
    if not present:
        return None
    if any(v == UNLIMITED for v in present):
        return UNLIMITED
    return float(sum(present))  # type: ignore[arg-type]


def cost_per_unit(price: Optional[float], amount: Value) -> Optional[float]:
    """Price in Baisa per unit; Unlimited amount -> 0; blank / zero amount or no price -> ``None``."""

    if price is None:
        return None
    if amount == UNLIMITED:
        return 0.0
    if not isinstance(amount, float) or amount <= 0:
        return None
    return price * 1000.0 / amount


def normalise_destination(text: Any, addons: AddonConfig) -> Optional[str]:
    """``"IDD minutes to INDIA"`` / ``"1-India"`` / ``"india"`` -> ``"india"``; aliases applied; blank -> ``None``."""

    if is_blank(text):
        return None
    key = _normalise_text(text)
    key = re.sub(r"^idd minutes to\s+", "", key).strip()
    if key in ("", "none"):
        return None
    aliases = {_normalise_text(k): v.strip().lower() for k, v in addons.destination_aliases.items()}
    return aliases.get(key, key)


def normalise_zone(text: Any) -> Optional[str]:
    """Roaming coverage text -> ``gcc`` / ``global`` / other lower-case text; blank -> ``None``."""

    if is_blank(text):
        return None
    key = _normalise_text(text)
    if key in ("", "none"):
        return None
    key = re.sub(r"\s+roaming$", "", key).strip()
    if key in ("world", "worldwide", "international"):
        return "global"
    return key


def destination_label(key: Optional[str], addons: AddonConfig) -> Optional[str]:
    """Display text of a destination key (``ibp`` -> ``IBP (India, Bangladesh, Pakistan)``)."""

    if not key:
        return None
    if key in addons.destination_groups:
        members = ", ".join(m.title() for m in addons.destination_groups[key])
        return f"{key.upper()} ({members})"
    return key.upper() if len(key) <= 3 else key.title()


def zone_label(key: Optional[str]) -> Optional[str]:
    if not key:
        return None
    return key.upper() if key == "gcc" else key.title()


# --------------------------------------------------------------------------
# IDD coverage as country lists (``match_on: coverage``, postpaid)
# --------------------------------------------------------------------------


def parse_coverage(text: Any, addons: AddonConfig) -> Optional[dict[str, Any]]:
    """Coverage text -> ``{"countries": [...], "count": n, "worldwide": bool}``; blank -> ``None``.

    ``"India, Bangladesh & Pakistan"`` -> three named countries (``destination_aliases`` and
    ``destination_groups`` applied per name, e.g. ``KSA`` -> saudi arabia, ``IBP`` -> its three
    countries); ``"198 countries"`` -> a count without names; ``"Global"`` / ``"Worldwide"`` ->
    worldwide. A leading ``"Zone 2:"`` label is dropped.
    """

    if is_blank(text):
        return None
    cleaned = re.sub(r"\s+", " ", str(text).strip().lower())
    cleaned = re.sub(r"^zone\s*\w*\s*:\s*", "", cleaned)
    cleaned = re.sub(r"^idd minutes to\s+", "", cleaned)
    if cleaned in ("", "none"):
        return None
    if re.search(r"\b(global|worldwide|world)\b", cleaned):
        return {"countries": [], "count": None, "worldwide": True}
    counted = re.fullmatch(r"(\d+)\s*\+?\s*countries", cleaned)
    if counted:
        return {"countries": [], "count": int(counted.group(1)), "worldwide": False}
    aliases = {_normalise_text(k): v.strip().lower() for k, v in addons.destination_aliases.items()}
    groups = {k.strip().lower(): [m.strip().lower() for m in v] for k, v in addons.destination_groups.items()}
    found: set[str] = set()
    for part in re.split(r"\s*(?:,|&|/|;|\band\b)\s*", cleaned):
        part = part.strip(" .")
        if part:
            key = aliases.get(_normalise_text(part), part)
            found.update(groups.get(key, [key]))
    if not found:
        return None
    return {"countries": sorted(found), "count": len(found), "worldwide": False}


def _country_name(name: str) -> str:
    return name.upper() if len(name) <= 3 else name.title()


def coverage_label(coverage: Optional[dict[str, Any]]) -> str:
    """``"Worldwide"`` / ``"198 countries"`` / ``"3 countries (Bangladesh, India, Pakistan)"``."""

    if not coverage:
        return "not listed"
    if coverage["worldwide"]:
        return "Worldwide"
    if not coverage["countries"]:
        return f"{coverage['count']} countries"
    names = ", ".join(_country_name(c) for c in coverage["countries"])
    return f"{coverage['count']} {'country' if coverage['count'] == 1 else 'countries'} ({names})"


def coverage_covers(rival: Optional[dict[str, Any]], omantel: Optional[dict[str, Any]]) -> Optional[str]:
    """``"same"`` / ``"wider"`` when the rival pack covers every Omantel country; else ``None``.

    Worldwide covers everything; a count without names ("100 countries") covers a named list
    or a smaller count ("wider") but never "Worldwide"; a named list never covers a bare count
    (which countries are in it is unknown).
    """

    if not rival or not omantel:
        return None
    if omantel["worldwide"]:
        return "same" if rival["worldwide"] else None
    if rival["worldwide"]:
        return "wider"
    if not rival["countries"]:  # count only
        if rival["count"] < omantel["count"]:
            return None
        return "same" if not omantel["countries"] and rival["count"] == omantel["count"] else "wider"
    if not omantel["countries"]:
        return None
    om, rv = set(omantel["countries"]), set(rival["countries"])
    if not om <= rv:
        return None
    return "same" if om == rv else "wider"


def _coverage(plan: PlanProfile) -> Optional[dict[str, Any]]:
    return (plan.notes or {}).get("coverage")


def coverage_gap(omantel: PlanProfile, rival: PlanProfile, rival_label: str) -> Optional[dict[str, Any]]:
    """Countries one side covers and the other does not (display only; ``None`` without coverage data)."""

    om, rv = _coverage(omantel), _coverage(rival)
    if not om or not rv:
        return None
    only_rival = sorted(set(rv["countries"]) - set(om["countries"]))
    only_omantel = sorted(set(om["countries"]) - set(rv["countries"]))
    parts = [f"Countries covered: Omantel {coverage_label(om)}; {rival_label} {coverage_label(rv)}."]
    if om["countries"] and rv["countries"]:
        if only_rival:
            parts.append(
                f"{rival_label} also covers {len(only_rival)} "
                f"{'country' if len(only_rival) == 1 else 'countries'} Omantel's pack does not: "
                + ", ".join(_country_name(c) for c in only_rival) + "."
            )
        if only_omantel:
            parts.append(
                f"Omantel also covers {len(only_omantel)} {'country' if len(only_omantel) == 1 else 'countries'} "
                f"{rival_label}'s pack does not: " + ", ".join(_country_name(c) for c in only_omantel) + "."
            )
    return {
        "omantel_countries": om["count"] if not om["worldwide"] else None,
        "competitor_countries": rv["count"] if not rv["worldwide"] else None,
        "omantel_worldwide": om["worldwide"],
        "competitor_worldwide": rv["worldwide"],
        "competitor_only": only_rival,
        "omantel_only": only_omantel,
        "text": " ".join(parts),
    }


# --------------------------------------------------------------------------
# Profiles
# --------------------------------------------------------------------------


def _addon_profile(
    category: CategoryConfig,
    *,
    operator: str,
    name: str,
    plan_id: Optional[str],
    addon_type: str,
    catalogue_type: str,
    price: Optional[float],
    validity_days: Optional[float],
    amounts: dict[str, Value],
    destination_text: Any,
    zone_text: Any,
    extra_benefits: Optional[str],
    sub_product_type: Any = None,
    coverage_text: Any = None,
) -> PlanProfile:
    addons = category.addons
    assert addons is not None
    type_cfg = addons.type_config(addon_type)

    coverage = parse_coverage(coverage_text, addons) if type_cfg.match_on == "coverage" else None
    destination = normalise_destination(destination_text, addons)
    zone = normalise_zone(zone_text)
    computed: dict[str, Value] = dict(amounts)
    computed["price"] = price
    computed["validity_days"] = validity_days
    for cost_key, amount_key in _COST_BASIS.get(addon_type, _DEFAULT_COST_BASIS).items():
        computed[cost_key] = cost_per_unit(price, amounts.get(amount_key))
    computed["destination"] = 1.0 if destination else None
    computed["roaming_zone"] = 1.0 if zone else None
    if coverage:
        computed["countries_covered"] = UNLIMITED if coverage["worldwide"] else float(coverage["count"])

    values = {p.key: computed.get(p.key) for p in type_cfg.parameters}
    display: dict[str, str] = {}
    if destination:
        display["destination"] = destination_label(destination, addons) or ""
    if zone:
        display["roaming_zone"] = zone_label(zone) or ""
    if coverage:
        display["countries_covered"] = (
            "Worldwide" if coverage["worldwide"] else f"{coverage['count']} {'country' if coverage['count'] == 1 else 'countries'}"
        )

    match_key = None
    if type_cfg.match_on == "destination":
        match_key = destination
    elif type_cfg.match_on == "roaming_zone":
        match_key = zone

    return PlanProfile(
        operator=operator,
        name=name,
        price=price,
        values=values,
        display=display,
        blank_keys={k for k, v in values.items() if v is None},
        plan_id=plan_id,
        product_type=addon_type,
        validity_days=validity_days,
        validity_group=validity_group(validity_days, category.pairing.validity_groups),
        notes={
            "plan_role": PLAN_ROLE,
            "catalogue_type": catalogue_type,
            "match_key": match_key,
            **({"coverage": coverage} if type_cfg.match_on == "coverage" else {}),
        },
        extra_benefits=extra_benefits,
        sub_product_type=clean_sub_type(sub_product_type),
    )


def omantel_prepaid_addon_profiles(category: CategoryConfig, csv_path: Union[str, Path]) -> list[PlanProfile]:
    """Omantel prepaid add-ons (``type`` = Addon), read with exactly the competitor add-on rules."""

    addons = category.addons
    if addons is None or not addons.enabled:
        return []
    return competitor_prepaid_addon_profiles(category, "omantel", omantel_prepaid_rows(csv_path, "addon"))


def omantel_postpaid_addon_profiles(category: CategoryConfig, csv_path: Union[str, Path]) -> list[PlanProfile]:
    """Omantel postpaid add-ons (``type`` = Addon), read with exactly the competitor add-on rules."""

    addons = category.addons
    if addons is None or not addons.enabled:
        return []
    return competitor_prepaid_addon_profiles(category, "omantel", omantel_postpaid_rows(csv_path, "addon"))


def _hbb_addon_type(addons: AddonConfig, sub_product_type: Any) -> tuple[str, Optional[str]]:
    """``(catalogue type, add-on type)`` of an HBB add-on: read from ``sub_product_type``.

    HBB ``product_type`` is the access technology (FIBRE / 5G_FWA / ...), so the kind of
    add-on (voice, OTT, gaming, Wi-Fi coverage, ...) comes from ``sub_product_type``.
    """

    catalogue_type = "" if is_blank(sub_product_type) else str(sub_product_type).strip()
    return catalogue_type, addons.type_of(catalogue_type)


def omantel_hbb_addon_profiles(category: CategoryConfig, csv_path: Union[str, Path]) -> list[PlanProfile]:
    """Omantel HBB add-ons (``type = Addon``, ``offer_scope`` ATL) from ``HBB_PRODUCT_CATALOGUE.csv``.

    The catalogue uses the competitor HBB column names, so the rows are read with exactly the
    competitor add-on rules: add-on type from ``sub_product_type``, minutes ``fixed_line_minutes``.
    """

    return competitor_hbb_addon_profiles(category, "omantel", omantel_hbb_rows(csv_path, "addon"))


def competitor_hbb_addon_profiles(
    category: CategoryConfig, operator: str, plans: Iterable[dict[str, Any]]
) -> list[PlanProfile]:
    """A competitor's HBB add-ons (``addon_plans``); add-on type from ``sub_product_type``, minutes ``fixed_line_minutes``."""

    addons = category.addons
    if addons is None or not addons.enabled:
        return []
    profiles = []
    skipped: dict[str, int] = {}
    for plan in plans:
        if str(plan.get("offer_type") or plan.get("offer_scope") or "ATL").strip().upper() == "BTL":
            continue
        catalogue_type, addon_type = _hbb_addon_type(addons, plan.get("sub_product_type"))
        if addon_type is None:
            skipped[catalogue_type or "(blank)"] = skipped.get(catalogue_type or "(blank)", 0) + 1
            continue
        profiles.append(
            _addon_profile(
                category,
                operator=operator,
                name=str(plan["plan_name"]).strip(),
                plan_id=plan.get("plan_id"),
                addon_type=addon_type,
                catalogue_type=catalogue_type,
                price=parse_number(plan.get("price_omr")),
                validity_days=parse_number(plan.get("validity_days")),
                amounts={"voice_minutes": parse_value(plan.get("fixed_line_minutes"))},
                destination_text=None,
                zone_text=None,
                extra_benefits=_text(plan.get("extra_benefits")),
                sub_product_type=catalogue_type,
            )
        )
    if skipped:
        logger.info("%s HBB add-ons outside the add-on types (not compared): %s", operator, skipped)
    return profiles


def competitor_prepaid_addon_profiles(
    category: CategoryConfig, operator: str, plans: Iterable[dict[str, Any]]
) -> list[PlanProfile]:
    """A competitor's add-ons (``addon_plans``) whose product type maps to an add-on type.

    Used for prepaid and postpaid (competitors and, as both catalogues use the competitor field
    names, Omantel). Postpaid files name the roaming minutes ``roaming_minutes`` (prepaid:
    ``roaming_minutes_overall``) and split IDD minutes into ``idd_ibp_minutes`` / ``intl_gcc_minutes`` /
    ``idd_global_minutes`` (an add-on fills one of them); the postpaid IDD coverage is the country
    list in ``intl_global_coverage`` (no roaming zone is read for postpaid).
    """

    postpaid = category.key == "postpaid"

    addons = category.addons
    if addons is None or not addons.enabled:
        return []
    profiles = []
    skipped: dict[str, int] = {}
    for plan in plans:
        if str(plan.get("offer_type") or plan.get("offer_scope") or "ATL").strip().upper() == "BTL":
            continue
        catalogue_type = str(plan.get("product_type") or "").strip()
        addon_type = addons.type_of(catalogue_type)
        if addon_type is None:
            skipped[catalogue_type or "(blank)"] = skipped.get(catalogue_type or "(blank)", 0) + 1
            continue
        flexi = parse_value(plan.get("flexi_minutes"))
        idd_columns = [parse_value(plan.get("intl_minutes"))]
        if postpaid:  # international minutes = IDD, in whichever postpaid IDD column is filled
            idd_columns += [parse_value(plan.get(c)) for c in ("idd_ibp_minutes", "intl_gcc_minutes", "idd_global_minutes")]
        amounts: dict[str, Value] = {
            "idd_minutes": _first_positive(*idd_columns, flexi),
            "voice_minutes": _first_positive(parse_value(plan.get("local_voice_minutes")), flexi),
            "data_gb": _sum(parse_value(plan.get("local_data_gb")), parse_value(plan.get("dedicated_data_gb"))),
            "sms_count": parse_value(plan.get("sms_count", plan.get("local_sms"))),
            "roaming_data_gb": _first_positive(
                parse_value(plan.get("intl_roaming_data_gb")), parse_value(plan.get("gcc_roaming_data_gb"))
            ),
            "roaming_minutes": (
                _first_positive(parse_value(plan.get("roaming_minutes_overall")), parse_value(plan.get("roaming_minutes")))
                if postpaid
                else parse_value(plan.get("roaming_minutes_overall"))
            ),
        }
        profiles.append(
            _addon_profile(
                category,
                operator=operator,
                name=str(plan["plan_name"]).strip(),
                plan_id=plan.get("plan_id"),
                addon_type=addon_type,
                catalogue_type=catalogue_type,
                price=parse_number(plan.get("price_omr")),
                validity_days=parse_number(plan.get("validity_days")),
                amounts=amounts,
                destination_text=None if postpaid else plan.get("idd_minutes_coverage_advantage"),
                zone_text=None if postpaid else (
                    plan.get("roaming_data_coverage_advantage") or plan.get("roaming_minutes_coverage_advantage")
                ),
                extra_benefits=_text(plan.get("extra_benefits")),
                sub_product_type=plan.get("sub_product_type"),
                coverage_text=plan.get("intl_global_coverage") if postpaid else None,
            )
        )
        if not postpaid:  # prepaid: capability insights (display only)
            profiles[-1].notes[capabilities.NOTES_KEY] = capabilities.raw_capabilities(plan, addon_type)
    if skipped:
        logger.info("%s add-ons outside the add-on types (not compared): %s", operator, skipped)
    return profiles


# --------------------------------------------------------------------------
# Pairing
# --------------------------------------------------------------------------


def _match_key(plan: PlanProfile) -> Optional[str]:
    return (plan.notes or {}).get("match_key")


def _tier(plan: PlanProfile, addons: AddonConfig) -> Optional[str]:
    """``unlimited`` / ``limited`` when the add-on type has ``unlimited_on``; else ``None``.

    A blank or 0 amount counts as limited. Worked out from the values (not stored), so
    Omantel add-on references saved by older runs follow the rule too.
    """

    try:
        type_cfg = addons.type_config(plan.product_type or "")
    except KeyError:
        return None
    if type_cfg.unlimited_on is None:
        return None
    return "unlimited" if plan.values.get(type_cfg.unlimited_on) == UNLIMITED else "limited"


def _sort_key(omantel: PlanProfile, rival: PlanProfile) -> tuple[float, float, float]:
    """Nearest price, then nearest validity, then the cheaper add-on."""

    price = rival.price if rival.price is not None else float("inf")
    price_gap = abs(price - (omantel.price or 0.0))
    if omantel.validity_days is not None and rival.validity_days is not None:
        validity_gap = abs(rival.validity_days - omantel.validity_days)
    else:
        validity_gap = float("inf")
    return (price_gap, validity_gap, price)


def _bucket_text(addons: AddonConfig, days: Optional[float]) -> str:
    bucket = addons.pairing.bucket_of(days)
    if bucket is None:
        return "unknown validity"
    return f"{bucket.name} validity ({bucket.label})" if bucket.label else f"{bucket.name} validity"


def _same_validity_bucket(omantel: PlanProfile, rival: PlanProfile, addons: AddonConfig) -> bool:
    if not addons.pairing.validity_buckets:
        return True
    om_bucket = addons.pairing.bucket_of(omantel.validity_days)
    return om_bucket is not None and addons.pairing.bucket_of(rival.validity_days) == om_bucket


def _within_price(omantel: PlanProfile, rival: PlanProfile, addons: AddonConfig) -> bool:
    if addons.pairing.price_tolerance is None:
        return True
    if omantel.price is None or rival.price is None:
        return False
    limit = addons.pairing.price_limit(omantel.price)
    return limit is not None and abs(rival.price - omantel.price) <= limit + _EPSILON


def _apply_bucket_limits(
    omantel: PlanProfile, pool: list[PlanProfile], addons: AddonConfig, addon_type: str
) -> tuple[list[PlanProfile], str]:
    """Keep candidates in the same validity bucket and within the price tolerance; else a reason."""

    if addons.pairing.validity_buckets:
        if addons.pairing.bucket_of(omantel.validity_days) is None:
            return [], "the Omantel add-on has no validity in the catalogue"
        pool = [r for r in pool if _same_validity_bucket(omantel, r, addons)]
        if not pool:
            return [], f"no competitor {addon_type} add-on with {_bucket_text(addons, omantel.validity_days)}"
    if addons.pairing.price_tolerance is not None:
        if omantel.price is None:
            return [], "the Omantel add-on has no price in the catalogue"
        pool = [r for r in pool if _within_price(omantel, r, addons)]
        if not pool:
            limit = addons.pairing.price_limit(omantel.price) or 0.0
            return [], (
                f"no competitor {addon_type} add-on with {_bucket_text(addons, omantel.validity_days)} "
                f"priced within +/-{limit:.2f} OMR of {omantel.price:g} OMR"
            )
    return pool, ""


def _unit_ratio(omantel: PlanProfile, rival: PlanProfile, addons: AddonConfig) -> Optional[float]:
    """Larger / smaller of the add-on's main amount (``unlimited_on``); ``None`` when not comparable."""

    try:
        key = addons.type_config(omantel.product_type or "").unlimited_on
    except KeyError:
        return None
    if key is None:
        return None
    a, b = omantel.values.get(key), rival.values.get(key)
    if not isinstance(a, float) or not isinstance(b, float) or a <= 0 or b <= 0:
        return None  # blank, zero or Unlimited (a string) on either side
    return max(a, b) / min(a, b)


def pick_addon_partner(
    omantel: PlanProfile, rivals: Sequence[PlanProfile], addons: AddonConfig
) -> tuple[Optional[PlanProfile], str, str]:
    """Return ``(partner, method, reason)``; ``partner`` is ``None`` when there is no fair match."""

    addon_type = omantel.product_type or ""
    same_type = [r for r in rivals if r.product_type == addon_type]
    if not same_type:
        return None, "", f"no competitor {addon_type} add-on"

    sub_types = addons.pairing.sub_types
    if sub_types.enabled:
        sub_key = sub_types.key(omantel.sub_product_type)
        if sub_key is None:
            return None, "", "the Omantel add-on has no sub_product_type in the catalogue"
        same_type = [r for r in same_type if sub_types.key(r.sub_product_type) == sub_key]
        if not same_type:
            return None, "", f"no competitor {addon_type} add-on with sub_product_type {sub_key}"

    type_cfg = addons.type_config(addon_type)
    key = _match_key(omantel)
    if type_cfg.match_on in ("destination", "roaming_zone") and not key:
        what = "destination" if type_cfg.match_on == "destination" else "roaming zone"
        return None, "", f"the Omantel add-on has no {what} in the catalogue"
    if type_cfg.match_on == "coverage" and _coverage(omantel) is None:
        return None, "", "the Omantel add-on has no coverage (intl_global_coverage) in the catalogue"

    tier = _tier(omantel, addons)
    if tier is not None:
        same_type = [r for r in same_type if _tier(r, addons) == tier]
        if not same_type:
            return None, "", f"no {tier} competitor {addon_type} add-on (Unlimited pairs only with Unlimited)"

    method = "rule"
    pool = same_type
    if type_cfg.match_on == "coverage":
        # Packs covering exactly the Omantel countries first; else packs covering them and more
        # (method ``fallback``, confidence MEDIUM). Same validity / price limits either way.
        om_cov = _coverage(omantel)
        same = [r for r in same_type if coverage_covers(_coverage(r), om_cov) == "same"]
        limited, reason = _apply_bucket_limits(omantel, same, addons, addon_type) if same else ([], "")
        if not limited:
            wider = [r for r in same_type if coverage_covers(_coverage(r), om_cov) == "wider"]
            if wider:
                widened, wider_reason = _apply_bucket_limits(omantel, wider, addons, addon_type)
                if widened:
                    limited, method = widened, "fallback"
                elif not reason:
                    reason = wider_reason
        if not limited:
            return None, "", reason or f"no competitor {addon_type} add-on covering {coverage_label(om_cov)}"
        pool = limited
    elif type_cfg.match_on is not None:
        pool = [r for r in same_type if _match_key(r) == key]
        if pool:
            limited, reason = _apply_bucket_limits(omantel, pool, addons, addon_type)
        else:
            limited, reason = [], ""
        if not limited and type_cfg.match_on == "destination":
            # IDD fallback: a multi-country pack covering the country (same validity / price limits)
            group_pool = [r for r in same_type if key in addons.destination_groups.get(_match_key(r) or "", [])]
            if group_pool:
                grouped, group_reason = _apply_bucket_limits(omantel, group_pool, addons, addon_type)
                if grouped:
                    limited, method = grouped, "fallback"
                elif not reason:
                    reason = group_reason
        if not limited:
            if reason:
                return None, "", reason
            shown = destination_label(key, addons) if type_cfg.match_on == "destination" else zone_label(key)
            return None, "", f"no competitor {addon_type} add-on for {shown}"
        pool = limited
    else:
        pool, reason = _apply_bucket_limits(omantel, pool, addons, addon_type)
        if not pool:
            return None, "", reason

    best = min(pool, key=lambda r: _sort_key(omantel, r))
    return best, method, ""


def pair_addons(
    omantel_addons: Sequence[PlanProfile],
    rival_addons: Sequence[PlanProfile],
    addons: AddonConfig,
    rival_key: str,
) -> PairingResult:
    """Pair every Omantel add-on with at most one add-on of one competitor (a rival add-on may be shared)."""

    result = PairingResult(rival_key=rival_key)
    by_name = {p.name: p for p in rival_addons}
    overrides = {o.omantel_plan: o.rival_plan for o in addons.overrides if o.rival.lower() == rival_key.lower()}
    used: set[str] = set()
    warn_missing_sub_types(omantel_addons, addons.pairing.sub_types, "add-ons")

    for omantel in omantel_addons:
        override = overrides.get(omantel.name)
        if override is not None:
            partner = by_name.get(override)
            if partner is None:
                logger.warning("Add-on override %s -> %s: competitor add-on not found; using the rules", omantel.name, override)
            else:
                result.pairs.append(PlanPair(omantel, partner, "override"))
                used.add(partner.name)
                continue
        partner, method, reason = pick_addon_partner(omantel, rival_addons, addons)
        if partner is None:
            result.unpaired_omantel.append((omantel, reason))
            continue
        result.pairs.append(PlanPair(omantel, partner, method))
        used.add(partner.name)

    result.unused_rival = [p for p in rival_addons if p.name not in used]
    return result


def addon_rule_text(addons: AddonConfig, pair: PlanPair) -> tuple[str, str]:
    """Human text of the add-on pairing rule actually used, and its confidence (HIGH / MEDIUM)."""

    omantel, rival = pair.omantel, pair.rival
    addon_type = omantel.product_type or ""
    rules = addons.pairing
    limits: list[str] = []
    if rules.sub_types.enabled:
        limits.append(f"same sub type ({rules.sub_types.key(omantel.sub_product_type)})")
    if rules.validity_buckets:
        limits.append(f"same {_bucket_text(addons, omantel.validity_days)}")
    if rules.price_tolerance is not None and omantel.price is not None:
        limits.append(
            f"price within +/-{rules.price_tolerance:.0%} (min {rules.min_price_tolerance_omr:g} OMR)"
        )
    if limits:
        tail = "; ".join(limits) + "; nearest price, then nearest validity"
    else:
        tail = "nearest price, then nearest validity (price and validity do not limit the match)"
    tier = _tier(omantel, addons)
    if tier is not None:
        tail = f"both {tier}; {tail}"
    if pair.method == "override":
        return "Manual add-on override (config/gap_workbook.yaml)", "HIGH"

    confidence = "HIGH"
    ratio = _unit_ratio(omantel, rival, addons)
    if rules.unit_ratio_warning is not None and ratio is not None and ratio > rules.unit_ratio_warning:
        confidence = "MEDIUM"
        tail = f"{tail}; check: main amount differs {ratio:.1f}x"
    try:
        match_on = addons.type_config(addon_type).match_on
    except KeyError:
        match_on = None
    if match_on == "destination":
        country = destination_label(_match_key(omantel), addons)
        if pair.method == "fallback":
            group = destination_label(_match_key(rival), addons)
            return (
                f"Same add-on type ({addon_type}); no {country} pack, so the multi-country pack {group} that covers it; {tail}",
                "MEDIUM",
            )
        return f"Same add-on type ({addon_type}) and destination ({country}); {tail}", confidence
    if match_on == "roaming_zone":
        return f"Same add-on type ({addon_type}) and roaming zone ({zone_label(_match_key(omantel))}); {tail}", confidence
    if match_on == "coverage":
        countries = coverage_label(_coverage(omantel))
        if pair.method == "fallback":
            return (
                f"Same add-on type ({addon_type}); no pack for exactly the same countries, so a pack covering all "
                f"Omantel countries ({countries}) and more; {tail}",
                "MEDIUM",
            )
        return f"Same add-on type ({addon_type}) and the same countries ({countries}); {tail}", confidence
    return f"Same add-on type ({addon_type}); {tail}", confidence


def is_direct(plan: PlanProfile, other_side: Sequence[PlanProfile], addons: AddonConfig) -> bool:
    """True when the other side has an add-on of the same type (and destination / zone, and Unlimited / limited tier)."""

    sub_types = addons.pairing.sub_types
    if sub_types.enabled and sub_types.key(plan.sub_product_type) is None:
        return False

    def same_sub(p: PlanProfile) -> bool:
        return not sub_types.enabled or sub_types.key(p.sub_product_type) == sub_types.key(plan.sub_product_type)

    def same_scope(p: PlanProfile) -> bool:
        try:
            match_on = addons.type_config(plan.product_type or "").match_on
        except KeyError:
            match_on = None
        if match_on == "coverage":  # either pack covers the other's countries
            a, b = _coverage(p), _coverage(plan)
            return coverage_covers(a, b) is not None or coverage_covers(b, a) is not None
        return _match_key(p) == _match_key(plan)

    return any(
        p.product_type == plan.product_type and same_scope(p) and _tier(p, addons) == _tier(plan, addons)
        and same_sub(p)
        for p in other_side
    )
