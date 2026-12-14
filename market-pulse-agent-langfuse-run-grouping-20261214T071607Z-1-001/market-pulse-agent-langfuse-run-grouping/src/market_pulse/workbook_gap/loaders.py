"""Turn the real data files into comparable :class:`PlanProfile` objects.

Inputs (never edited by this package): the Omantel catalogues (CSV), the
competitor ``*_derived_features_updated.json`` files and the Omantel
performance CSV. Derivations follow the workbooks' ``Plan Data`` sheets and
the approved decisions in ``docs/solved_queries.md``:

* tiers / ranks are ALWAYS derived from raw values (Q3); ``*_advantage``
  labels in the JSON are ignored;
* prepaid / postpaid blanks resolve to 0 (the blank is remembered in
  ``blank_keys`` for the n/l marker); HBB blanks stay ``None`` (Neutral);
* roaming data GB = ``intl_roaming_data_gb`` when present (> 0), else
  ``gcc_roaming_data_gb`` (Q21).
"""

from __future__ import annotations

import csv
import json
import logging
import re
from pathlib import Path
from typing import Any, Iterable, Optional, Union

from market_pulse.workbook_gap.benefits import BenefitConfig, plan_benefit
from market_pulse.workbook_gap.config import CategoryConfig, GapWorkbookConfig, Tiers, ValidityGroups, clean_sub_type
from market_pulse.workbook_gap.scoring import UNLIMITED, PlanProfile, UsageRecord, Value

logger = logging.getLogger(__name__)

#: Catalogue sentinel meaning "unlimited" (voice minutes / data).
UNLIMITED_SENTINEL = 999999

_BLANK_TEXT = {"", "[null]", "null", "none", "not listed", "not confirmed", "n/a", "na", "-", "—"}


# --------------------------------------------------------------------------
# Generic value parsing
# --------------------------------------------------------------------------


def is_blank(value: Any) -> bool:
    """True for None / empty / "[NULL]" / "Not listed" / "Not confirmed" / NaN."""

    if value is None:
        return True
    if isinstance(value, float) and value != value:
        return True
    if isinstance(value, str):
        return value.strip().lower() in _BLANK_TEXT - {"none"}
    return False


def parse_value(value: Any) -> Value:
    """Number, ``"Unlimited"`` or ``None`` (blank). Handles "1,000", "500 GB", 999999 sentinels."""

    if is_blank(value):
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return UNLIMITED if value >= UNLIMITED_SENTINEL else float(value)
    text = str(value).strip()
    if text.lower().startswith("unlimited"):
        return UNLIMITED
    match = re.search(r"-?\d[\d,]*\.?\d*", text)
    if not match:
        return None
    number = float(match.group(0).replace(",", ""))
    return UNLIMITED if number >= UNLIMITED_SENTINEL else number


def parse_number(value: Any) -> Optional[float]:
    """Plain number or ``None`` ("Unlimited" counts as ``None`` here)."""

    parsed = parse_value(value)
    return parsed if isinstance(parsed, float) else None


def _text(*values: Any) -> Optional[str]:
    """Join the non-blank display texts with ``; `` (``None`` when all are blank)."""

    parts = [str(v).strip() for v in values if not is_blank(v) and str(v).strip().lower() != "none"]
    return "; ".join(parts) or None


def _num0(value: Value) -> Value:
    """Blank resolves to 0 (prepaid / postpaid Q6)."""

    return 0.0 if value is None else value


def _normalise_text(text: Any) -> str:
    """Lower-case coverage text; drop a leading ``N-`` prefix and spaces after commas."""

    if text is None:
        return "none"
    cleaned = re.sub(r"\s+", " ", str(text).strip().lower())
    cleaned = re.sub(r"^\d+\s*-\s*", "", cleaned)
    cleaned = re.sub(r",\s+", ",", cleaned)
    return cleaned or "none"


def coverage_rank(text: Any, table: dict[str, int]) -> int:
    """Catalogue coverage text -> rank via the workbook lookup table (unknown text = 0, logged)."""

    key = _normalise_text(text)
    if key in table:
        return table[key]
    logger.warning("Coverage text %r is not in the rank table; scored as 0", text)
    return 0


def normalise_coverage_text(text: Any) -> str:
    """Display form of a coverage text: blank / "0-None" / "None" -> ``None``."""

    key = _normalise_text(text)
    return "None" if key == "none" else str(text).strip().lstrip("0123456789- ").strip() or "None"


def local_voice_tier(minutes: Value, tiers: Tiers) -> int:
    """Unlimited 4, >= high 3, >= medium 2, else 1 (prepaid: 0 min is also tier 1)."""

    if minutes == UNLIMITED:
        return 4
    value = float(minutes or 0)  # type: ignore[arg-type]
    if value >= tiers.high_from:
        return 3
    if value >= tiers.medium_from:
        return 2
    return 1


TIER_LABELS = {0: "0 - None", 1: "1 - Low", 2: "2 - Medium", 3: "3 - High", 4: "4 - Unlimited"}


def validity_group(days: Optional[float], groups: ValidityGroups) -> Optional[str]:
    """weekly / monthly / long (Q10)."""

    if days is None:
        return None
    if days <= groups.weekly_max_days:
        return "weekly"
    if days <= groups.monthly_max_days:
        return "monthly"
    return "long"


# --------------------------------------------------------------------------
# File readers
# --------------------------------------------------------------------------


def read_csv_rows(path: Union[str, Path]) -> list[dict[str, str]]:
    """Read a CSV (UTF-8 with/without BOM, LF or CRLF) into dict rows."""

    with open(path, encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def read_competitor_plans(path: Union[str, Path], plans_key: str) -> list[dict[str, Any]]:
    """Main plans of a competitor ``*_derived_features_updated.json`` file."""

    with open(path, encoding="utf-8") as handle:
        payload = json.load(handle)
    envelope = payload[0] if isinstance(payload, list) and payload else payload
    if not isinstance(envelope, dict) or plans_key not in envelope:
        raise ValueError(f"{path}: expected an envelope with a {plans_key!r} list")
    return list(envelope[plans_key])


def competitor_path(config: GapWorkbookConfig, category: CategoryConfig, operator: str, root: Path) -> Path:
    """Path of ``<root>/data/competitors/<operator>/<category>_<operator>_derived_features_updated.json``."""

    return root / config.data.competitor_file.format(operator=operator, category=category.competitor_category)


# --------------------------------------------------------------------------
# Prepaid
# --------------------------------------------------------------------------


def _prepaid_profile(
    category: CategoryConfig,
    *,
    operator: str,
    name: str,
    plan_id: Optional[str],
    product_type: Optional[str],
    price: Optional[float],
    validity_days: Optional[float],
    open_data: Value,
    dedicated: Value,
    roaming_data: Value,
    roaming_minutes: Value,
    intl_minutes: Value,
    local_minutes: Value,
    intl_cov_text: Any,
    roam_voice_text: Any,
    roam_data_text: Any,
    extra_benefits: Optional[str] = None,
    sub_product_type: Any = None,
) -> PlanProfile:
    """Build the prepaid ``Plan Data`` row (blank -> 0, remembered for the n/l marker)."""

    assert category.tiers is not None
    tables = category.rank_tables
    blank = {
        key
        for key, raw in (
            ("open_data", open_data),
            ("dedicated_data", dedicated),
            ("roaming_data", roaming_data),
            ("roaming_minutes", roaming_minutes),
            ("intl_voice_minutes", intl_minutes),
            ("local_voice_minutes", local_minutes),
            ("local_voice_tier", local_minutes),
        )
        if raw is None
    }
    for key, text in (
        ("intl_calling_rank", intl_cov_text),
        ("roaming_voice_rank", roam_voice_text),
        ("roaming_data_rank", roam_data_text),
    ):
        if is_blank(text):
            blank.add(key)

    local = _num0(local_minutes)
    tier = local_voice_tier(local, category.tiers)
    intl_rank = coverage_rank(intl_cov_text, tables["intl_calling"])
    rv_rank = coverage_rank(roam_voice_text, tables["roaming"])
    rd_rank = coverage_rank(roam_data_text, tables["roaming"])

    values: dict[str, Value] = {
        "price": price,
        "open_data": _num0(open_data),
        "dedicated_data": _num0(dedicated),
        "roaming_data": _num0(roaming_data),
        "roaming_minutes": _num0(roaming_minutes),
        "intl_voice_minutes": _num0(intl_minutes),
        "validity": validity_days if validity_days is not None else 0.0,
        "local_voice_tier": float(tier),
        "intl_calling_rank": float(intl_rank),
        "roaming_voice_rank": float(rv_rank),
        "roaming_data_rank": float(rd_rank),
        "local_voice_minutes": local,
    }
    display = {
        "validity": f"{validity_days:g} days" if validity_days is not None else "n/l",
        "local_voice_tier": TIER_LABELS[tier],
        "intl_calling_rank": normalise_coverage_text(intl_cov_text),
        "roaming_voice_rank": normalise_coverage_text(roam_voice_text),
        "roaming_data_rank": normalise_coverage_text(roam_data_text),
    }
    return PlanProfile(
        operator=operator,
        name=name,
        price=price,
        values=values,
        display=display,
        blank_keys=blank,
        plan_id=plan_id,
        product_type=product_type,
        sub_product_type=clean_sub_type(sub_product_type),
        validity_days=validity_days,
        validity_group=validity_group(validity_days, category.pairing.validity_groups),
        extra_benefits=extra_benefits,
    )


#: columns the Omantel prepaid catalogue must have (the competitor field names)
PREPAID_REQUIRED_COLUMNS = ("type", "plan_id", "plan_name", "price_omr", "validity_days")


#: columns the Omantel postpaid catalogue must have (the competitor field names)
POSTPAID_REQUIRED_COLUMNS = ("type", "plan_id", "plan_name", "price_omr", "validity_days", "Contract")


def _omantel_rows(
    csv_path: Union[str, Path], plan_type: str, label: str, required: tuple[str, ...]
) -> list[dict[str, Any]]:
    """Omantel catalogue rows of one ``type``, shaped like competitor JSON plans.

    The catalogue uses the competitor field names (``plan_name``, ``price_omr``, ``local_data_gb`` ...).
    Every row counts (no active / inactive or ATL / BTL column): ATL / BTL is decided by which catalogue
    file is read. Blank cells become None, like a JSON null. A catalogue without the required columns
    is an error -- it would otherwise load zero plans and silently compare nothing.
    """

    rows = read_csv_rows(csv_path)
    if rows:
        missing = [c for c in required if c not in rows[0]]
        if missing:
            raise ValueError(
                f"Omantel {label} catalogue {csv_path} is missing column(s) {missing}; "
                "it must use the competitor field names (plan_id, plan_name, price_omr, validity_days, ...)."
            )
    return [
        {k: (v.strip() if isinstance(v, str) and v.strip() else None) for k, v in row.items()}
        for row in rows
        if (row.get("type") or "").strip().lower() == plan_type
    ]


def omantel_prepaid_rows(csv_path: Union[str, Path], plan_type: str) -> list[dict[str, Any]]:
    """Omantel prepaid catalogue rows of one ``type`` (``master`` / ``addon``)."""

    return _omantel_rows(csv_path, plan_type, "prepaid", PREPAID_REQUIRED_COLUMNS)


def omantel_postpaid_rows(csv_path: Union[str, Path], plan_type: str) -> list[dict[str, Any]]:
    """Omantel postpaid catalogue rows of one ``type`` (``basic_plan`` / ``addon``)."""

    return _omantel_rows(csv_path, plan_type, "postpaid", POSTPAID_REQUIRED_COLUMNS)


def omantel_prepaid_profiles(category: CategoryConfig, csv_path: Union[str, Path]) -> list[PlanProfile]:
    """Omantel prepaid main plans (``type`` = Master), read with exactly the competitor rules (Q25)."""

    return competitor_prepaid_profiles(category, "omantel", omantel_prepaid_rows(csv_path, "master"))


def competitor_prepaid_profiles(
    category: CategoryConfig, operator: str, plans: Iterable[dict[str, Any]]
) -> list[PlanProfile]:
    """Competitor main prepaid plans (``*_advantage`` labels ignored except coverage text)."""

    from market_pulse.workbook_gap.capabilities import NOTES_KEY, raw_capabilities  # avoids an import cycle

    profiles = []
    for plan in plans:
        intl = parse_number(plan.get("intl_roaming_data_gb"))
        gcc = parse_number(plan.get("gcc_roaming_data_gb"))
        roaming_data: Value = intl if intl else gcc if gcc else (0.0 if intl is not None or gcc is not None else None)
        flexi = parse_number(plan.get("flexi_minutes"))
        intl_min = parse_number(plan.get("intl_minutes"))
        intl_voice: Value = None if flexi is None and intl_min is None else (flexi or 0.0) + (intl_min or 0.0)
        profiles.append(
            _prepaid_profile(
                category,
                operator=operator,
                name=str(plan["plan_name"]).strip(),
                plan_id=plan.get("plan_id"),
                product_type=(plan.get("product_type") or "").upper() or None,
                price=parse_number(plan.get("price_omr")),
                validity_days=parse_number(plan.get("validity_days")),
                open_data=parse_value(plan.get("local_data_gb")),
                dedicated=parse_value(plan.get("dedicated_data_gb")),
                roaming_data=roaming_data,
                roaming_minutes=parse_value(plan.get("roaming_minutes_overall")),
                intl_minutes=intl_voice,
                local_minutes=parse_value(plan.get("local_voice_minutes")),
                intl_cov_text=plan.get("idd_minutes_coverage_advantage"),
                roam_voice_text=plan.get("roaming_minutes_coverage_advantage"),
                roam_data_text=plan.get("roaming_data_coverage_advantage"),
                extra_benefits=_text(plan.get("extra_benefits")),
                sub_product_type=plan.get("sub_product_type"),
            )
        )
        profiles[-1].notes[NOTES_KEY] = raw_capabilities(plan)  # capability insights (display only)
    return profiles


# --------------------------------------------------------------------------
# Postpaid
# --------------------------------------------------------------------------


def contract_group(text: Any) -> str:
    """Normalise contract text: ``no contract`` / ``12 months`` / ``24 months`` / ``unknown``."""

    if is_blank(text):
        return "unknown"
    cleaned = re.sub(r"[-_]+", " ", str(text).strip().lower())
    cleaned = re.sub(r"\bmonths?\b", "months", cleaned)
    return re.sub(r"\s+", " ", cleaned)


def idd_coverage_value(text: Any) -> Value:
    """Countries covered ("100+ countries" = 100); "Global" = Unlimited; blank = 0."""

    if is_blank(text):
        return 0.0
    cleaned = str(text).strip()
    if "global" in cleaned.lower():
        return UNLIMITED
    match = re.match(r"\s*(\d+)", cleaned.replace("+", ""))
    return float(match.group(1)) if match else 0.0


def sms_rank(text: Any) -> int:
    """Unlimited 2, a bundle (number > 0) 1, pay-per-use / not listed 0."""

    if is_blank(text):
        return 0
    if str(text).strip().lower() == "unlimited":
        return 2
    if isinstance(text, (int, float)):
        return 1 if text > 0 else 0
    number = parse_number(text) if re.fullmatch(r"\s*[\d.,]+\s*", str(text)) else None
    return 1 if number and number > 0 else 0


def rollover_rank(text: Any) -> int:
    """Yes 2, paid add-on 1, not listed 0."""

    if is_blank(text):
        return 0
    lowered = str(text).strip().lower()
    return 2 if lowered == "yes" else 1 if lowered.startswith("paid") else 0


def roam_like_home_rank(text: Any) -> int:
    """Internet and voice 2, Flexi internet 1, not listed 0."""

    lowered = "" if is_blank(text) else str(text).strip().lower()
    return 2 if lowered == "internet and voice" else 1 if lowered == "flexi internet" else 0


def _postpaid_profile(
    category: CategoryConfig,
    benefits: BenefitConfig,
    *,
    operator: str,
    name: str,
    benefit_name: str,
    plan_id: Optional[str],
    product_type: Optional[str],
    price: Optional[float],
    contract_text: Any,
    local_data: Value,
    gcc_roaming: Value,
    intl_roaming: Value,
    bonus: Value,
    local_voice: Value,
    idd_ibp: Value,
    idd_gcc: Value,
    idd_global: Value,
    coverage_text: Any,
    roaming_minutes: Value,
    rlh_text: Any,
    sms_text: Any,
    rollover_text: Any,
    gift_card: Value,
    other_text: Any,
    total_data: Value,
    extra_benefits: Optional[str] = None,
    sub_product_type: Any = None,
) -> PlanProfile:
    """Build the postpaid ``Plan Data`` row (blank -> 0; benefits from ``benefit_values.yaml``)."""

    assert category.tiers is not None
    if price is not None and operator != "omantel" and category.rival_prices_include_vat:
        price = price / category.vat_divisor

    blank = {
        key
        for key, raw in (
            ("local_data", local_data),
            ("intl_roaming_data", intl_roaming),
            ("bonus_data", bonus),
            ("local_voice_tier", local_voice),
            ("idd_ibp_minutes", idd_ibp),
            ("idd_gcc_minutes", idd_gcc),
            ("idd_global_minutes", idd_global),
            ("roaming_minutes", roaming_minutes),
            ("gcc_roaming_flag", gcc_roaming),
        )
        if raw is None
    }
    for key, text in (("idd_coverage", coverage_text), ("roam_like_home", rlh_text), ("local_sms", sms_text), ("data_rollover", rollover_text)):
        if is_blank(text):
            blank.add(key)

    contract = contract_group(contract_text)
    voice = _num0(local_voice)
    if voice == UNLIMITED:
        tier = 4
    elif float(voice) >= category.tiers.high_from:  # type: ignore[arg-type]
        tier = 3
    elif float(voice) >= category.tiers.medium_from:  # type: ignore[arg-type]
        tier = 2
    elif float(voice) > 0:  # type: ignore[arg-type]
        tier = 1
    else:
        tier = 0

    benefit = plan_benefit(benefits, operator, benefit_name)
    total = _num0(total_data)
    omr_per_gb: Value = None
    if isinstance(total, float) and total > 0 and price is not None:
        omr_per_gb = price / total

    rlh_rank = roam_like_home_rank(rlh_text)
    sms = sms_rank(sms_text)
    rollover = rollover_rank(rollover_text)
    other_listed = 0.0 if is_blank(other_text) or str(other_text).strip().lower() == "none" else 1.0

    values: dict[str, Value] = {
        "price": price,
        "contract": 2.0 if contract == "no contract" else 1.0,
        "local_data": _num0(local_data),
        "gcc_roaming_flag": 0.0 if gcc_roaming is None else 1.0,
        "intl_roaming_data": _num0(intl_roaming),
        "bonus_data": _num0(bonus),
        "local_voice_tier": float(tier),
        "idd_ibp_minutes": _num0(idd_ibp),
        "idd_gcc_minutes": _num0(idd_gcc),
        "idd_global_minutes": _num0(idd_global),
        "idd_coverage": idd_coverage_value(coverage_text),
        "roaming_minutes": _num0(roaming_minutes),
        "roam_like_home": float(rlh_rank),
        "local_sms": float(sms),
        "data_rollover": float(rollover),
        "nontelco_benefits": benefit.monthly_value,
        "total_data": total,
        "local_voice_minutes": voice,
        "omr_per_gb": omr_per_gb,
        "gift_card_value": _num0(gift_card),
        "other_benefits": other_listed,
    }
    display = {
        "contract": "No contract" if contract == "no contract" else (contract if contract != "unknown" else "12 months (assumed)"),
        "gcc_roaming_flag": "Yes" if gcc_roaming is not None else "Not listed",
        "local_voice_tier": TIER_LABELS[tier],
        "roam_like_home": {2: "Internet and voice", 1: "Flexi internet", 0: "Not listed"}[rlh_rank],
        "local_sms": str(sms_text) if not is_blank(sms_text) else "Not listed",
        "data_rollover": str(rollover_text) if not is_blank(rollover_text) else "Not listed",
        "idd_coverage": str(coverage_text).strip() if not is_blank(coverage_text) else "Not listed",
        "other_benefits": str(other_text).strip() if other_listed else "None",
    }
    return PlanProfile(
        operator=operator,
        name=name,
        price=price,
        values=values,
        display=display,
        blank_keys=blank,
        plan_id=plan_id,
        product_type=product_type,
        contract_group=contract,
        notes={
            "benefit_picked": benefit.picked_text,
            "benefit_value": benefit.monthly_value,
            "benefit_unpriced": benefit.unpriced,
        },
        extra_benefits=extra_benefits,
        sub_product_type=clean_sub_type(sub_product_type),
    )


def is_postpaid_atl(row: dict[str, Any]) -> bool:
    """Omantel postpaid catalogue scope: ``product_flag`` = ATL only (BTL, DUPLICATE_ID, blank are out).

    A catalogue without a ``product_flag`` column at all (older files) keeps every row.
    """

    if "product_flag" not in row:
        return True
    return str(row.get("product_flag") or "").strip().upper() == "ATL"


def omantel_postpaid_profiles(
    category: CategoryConfig, csv_path: Union[str, Path], benefits: BenefitConfig
) -> list[PlanProfile]:
    """Omantel postpaid main plans (``type`` = Basic_Plan), read with exactly the competitor rules.

    The catalogue uses the competitor field names; non-telco benefits are looked up by ``plan_name``
    in ``config/benefit_values.yaml``, as for a competitor.
    """

    return competitor_postpaid_profiles(category, benefits, "omantel", omantel_postpaid_rows(csv_path, "basic_plan"))


def competitor_postpaid_profiles(
    category: CategoryConfig, benefits: BenefitConfig, operator: str, plans: Iterable[dict[str, Any]]
) -> list[PlanProfile]:
    """Competitor main postpaid plans."""

    profiles = []
    for plan in plans:
        name = str(plan["plan_name"]).strip()
        profiles.append(
            _postpaid_profile(
                category,
                benefits,
                operator=operator,
                name=name,
                benefit_name=name,
                plan_id=plan.get("plan_id"),
                product_type=(plan.get("product_type") or "").upper() or None,
                price=parse_number(plan.get("price_omr")),
                contract_text=plan.get("Contract", plan.get("contract")),
                local_data=parse_value(plan.get("local_data_gb")),
                gcc_roaming=parse_value(plan.get("gcc_roaming_data_gb")),
                intl_roaming=parse_value(plan.get("intl_roaming_data_gb")),
                bonus=parse_value(plan.get("bonus_data_gb")),
                local_voice=parse_value(plan.get("local_voice_minutes")),
                idd_ibp=parse_value(plan.get("idd_ibp_minutes")),
                idd_gcc=parse_value(plan.get("intl_gcc_minutes")),
                idd_global=parse_value(plan.get("idd_global_minutes")),
                coverage_text=plan.get("intl_global_coverage"),
                roaming_minutes=parse_value(plan.get("roaming_minutes")),
                rlh_text=plan.get("roaming_like_home"),
                sms_text=plan.get("local_sms"),
                rollover_text=plan.get("data_rollover"),
                gift_card=parse_value(plan.get("gift_card_value")),
                other_text=plan.get("extra_benefits"),
                total_data=parse_value(plan.get("total_data_gb")),
                extra_benefits=_text(plan.get("extra_benefits")),
                sub_product_type=plan.get("sub_product_type"),
            )
        )
    return profiles


# --------------------------------------------------------------------------
# Home broadband
# --------------------------------------------------------------------------


def technology_group(text: Any) -> Optional[str]:
    """fibre / 5g / 4g (``Fiber``, ``5G FWA``, ``4G FWA`` normalised)."""

    if is_blank(text):
        return None
    lowered = str(text).strip().lower().replace("fiber", "fibre")
    lowered = re.sub(r"\s*fwa$", "", lowered)
    return lowered


def fixed_line_rank(text: Any) -> Optional[int]:
    """Unlimited 3, Free (qty unstated) 2, a bundle 1, none 0; not listed = ``None``."""

    if is_blank(text):
        return None
    if isinstance(text, (int, float)):
        return 1 if text > 0 else 0
    lowered = str(text).strip().lower()
    if lowered == "unlimited":
        return 3
    if lowered.startswith("free"):
        return 2
    number = parse_number(text)
    if number is None:
        return None
    return 1 if number > 0 else 0


def _hbb_profile(
    category: CategoryConfig,
    *,
    operator: str,
    name: str,
    plan_id: Optional[str],
    price: Optional[float],
    technology: Any,
    contract: Any,
    download: Value,
    upload: Value,
    data_allowance: Value,
    fixed_line: Any,
    intl_discount: Value,
    mesh: Any,
    entertainment: Value,
    programme: Any,
    points: Value,
    installation_fee: Value,
    notes: Optional[dict[str, Any]] = None,
    extra_benefits: Optional[str] = None,
) -> PlanProfile:
    """Build the HBB ``Plan Data`` row ("Not listed" stays ``None`` = Neutral)."""

    tech_group = technology_group(technology)
    contract_norm = contract_group(contract)
    if contract_norm == "unknown":
        contract_value: Value = None
    else:
        contract_value = float(category.rank_tables["contract"].get(contract_norm, 0))
    tech_value: Value = None if tech_group is None else float(category.rank_tables["technology"].get(tech_group, 0))
    fl_rank = fixed_line_rank(fixed_line)
    mesh_text = None if is_blank(mesh) else str(mesh).strip().lower()
    mesh_value: Value = 1.0 if mesh_text == "yes" else 0.0 if mesh_text == "no" else None

    multiplier = category.loyalty_multipliers.get(str(programme).strip(), 1.0) if programme else 1.0
    loyalty: Value = points * multiplier if isinstance(points, float) else None

    omr_per_100: Value = None
    if isinstance(download, float) and download > 0 and price is not None:
        omr_per_100 = price / download * 100

    values: dict[str, Value] = {
        "price": price,
        "download": download,
        "upload": upload,
        "data_allowance": data_allowance,
        "contract_rank": contract_value,
        "technology_rank": tech_value,
        "fixed_line_rank": None if fl_rank is None else float(fl_rank),
        "intl_discount": intl_discount,
        "mesh_rank": mesh_value,
        "entertainment": entertainment,
        "loyalty_points": loyalty,
        "installation_fee": installation_fee,
        "omr_per_100mbps": omr_per_100,
    }
    blank = {k for k, v in values.items() if v is None}
    display = {
        "contract_rank": str(contract).strip() if not is_blank(contract) else "Not listed",
        "technology_rank": str(technology).strip() if not is_blank(technology) else "Not listed",
        "fixed_line_rank": str(fixed_line).strip() if not is_blank(fixed_line) else "Not listed",
        "mesh_rank": str(mesh).strip() if not is_blank(mesh) else "Not listed",
    }
    return PlanProfile(
        operator=operator,
        name=name,
        price=price,
        values=values,
        display=display,
        blank_keys=blank,
        plan_id=plan_id,
        contract_group=contract_norm,
        technology_group=tech_group,
        download_mbps=download if isinstance(download, float) else None,
        notes=notes or {},
        extra_benefits=extra_benefits,
    )


def omantel_hbb_rows(csv_path: Union[str, Path], plan_type: str) -> list[dict[str, Any]]:
    """Omantel HBB catalogue rows of one ``type`` (``basic_plan`` / ``addon``), ``offer_scope`` ATL only.

    ``data/omantel/HBB_PRODUCT_CATALOGUE.csv`` (2026-12-10) uses the competitor HBB column
    names (``plan_name``, ``download_mbps``, ``fixed_line_minutes`` ...), so the rows are read
    by the same functions as the competitor plans. ``price_omr`` is parsed to a number like
    the competitor JSON values. Rows are kept as listed (no de-duplication).
    """

    rows = []
    for row in read_csv_rows(csv_path):
        if (row.get("type") or "").strip().lower() != plan_type:
            continue
        if (row.get("offer_scope") or "ATL").strip().upper() != "ATL":
            continue
        rows.append({**row, "price_omr": parse_number(row.get("price_omr"))})
    return rows


def omantel_hbb_profiles(category: CategoryConfig, csv_path: Union[str, Path]) -> list[PlanProfile]:
    """Omantel HBB main plans (``type`` = Basic_Plan, ATL), read with exactly the competitor rules."""

    return competitor_hbb_profiles(category, "omantel", omantel_hbb_rows(csv_path, "basic_plan"))


def competitor_hbb_profiles(
    category: CategoryConfig, operator: str, plans: Iterable[dict[str, Any]]
) -> list[PlanProfile]:
    """Competitor main HBB plans; duplicated plan names get the contract/price appended."""

    profiles = []
    seen: dict[str, int] = {}
    plan_list = list(plans)
    for plan in plan_list:
        base = str(plan.get("excel_plan_id") or plan["plan_name"]).strip()
        seen[base] = seen.get(base, 0) + 1
    for plan in plan_list:
        base = str(plan.get("excel_plan_id") or plan["plan_name"]).strip()
        name = base if seen[base] == 1 else f"{base} [{plan.get('contract')}, OMR {plan.get('price_omr'):g}]"
        profiles.append(
            _hbb_profile(
                category,
                operator=operator,
                name=name,
                plan_id=plan.get("plan_id"),
                price=parse_number(plan.get("price_omr")),
                technology=plan.get("technology"),
                contract=plan.get("contract"),
                download=parse_value(plan.get("download_mbps")),
                upload=parse_value(plan.get("upload_mbps")),
                data_allowance=parse_value(plan.get("data_allowance")),
                fixed_line=plan.get("fixed_line_minutes"),
                intl_discount=parse_value(plan.get("intl_call_discount")),
                mesh=plan.get("free_wifi_mesh"),
                entertainment=parse_value(plan.get("entertainment_count")),
                programme=plan.get("loyalty_program"),
                points=parse_value(plan.get("loyalty_points")),
                installation_fee=parse_value(plan.get("installation_fee")),
                extra_benefits=_text(plan.get("extra_benefits"), plan.get("entertainment_services")),
            )
        )
    return profiles


# --------------------------------------------------------------------------
# Usage (performance data)
# --------------------------------------------------------------------------


def load_usage_by_product_id(performance_csv: Union[str, Path]) -> dict[str, UsageRecord]:
    """Average active customers / monthly revenue per Omantel product id.

    Reuses the Step 5 aggregation (ATL window from ``config/risk_scoring.yaml``).
    """

    from market_pulse.services.risk_analysis_service import (
        aggregate_performance_records,
        load_performance_records_from_csv,
    )

    records = load_performance_records_from_csv(performance_csv)
    summaries, _latest = aggregate_performance_records(records)
    usage: dict[str, UsageRecord] = {}
    for (product_id, _name), summary in summaries.items():
        if product_id in usage:
            continue
        usage[product_id] = UsageRecord(
            customers=summary.get("avg_active_users_6m"),
            revenue=summary.get("avg_monthly_revenue_6m"),
            arpu=summary.get("avg_product_arpu_6m"),
        )
    return usage
