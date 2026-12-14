"""Product catalogue for the report's Compare Products tab (``window.MP_CATALOGUE``).

Display only; never used in any score. One entry per line type (prepaid, postpaid, home_internet) holding
every Omantel and competitor product of that line, with the catalogue values exactly as listed:

* Omantel: the ATL catalogue CSV of the line (the same active rows the Overview counts);
* competitors: every main plan and add-on of each ``*_derived_features_updated.json`` file.

The shape is the one the Compare tab of design V2.0.8 reads::

    {"version": 1, "lines": [{"key", "label", "source", "roles", "groups", "filters",
      "constants", "columns": [{"key", "label", "group", "numeric", "long"}], "rows": [[...]]}]}

Rows are lists in column order. Home broadband uses the column names its Omantel catalogue
shares with the competitor files. The Omantel prepaid BTL file (older column layout) is not included.
"""

from __future__ import annotations

from typing import Any, Iterable, Optional

GROUPS = [
    "Product", "Price & validity", "Data & speed", "Voice & SMS",
    "Roaming & international", "Benefits & extras", "Other details",
]
ROLES = {
    "operator": "operator", "name": "plan_name", "id": "plan_id", "type": "type", "price": "price_omr",
    "scope": "offer_scope", "ptype": "product_type", "validity": "validity_days",
}
FILTERS = ["operator", "type", "sub_product_type", "product_type"]

# (key, label, group, numeric, long) -- column order and grouping of design V2.0.8
_PRODUCT = [
    ("operator", "Operator", "Product", False, False),
    ("offer_scope", "Offer Scope", "Product", False, False),
    ("type", "Type", "Product", False, False),
    ("sub_product_type", "Sub Product Type", "Product", False, False),
    ("product_type", "Product Type", "Product", False, False),
    ("plan_name", "Plan Name", "Product", False, False),
]
PREPAID_COLUMNS = _PRODUCT + [
    ("price_omr", "Price (OMR)", "Price & validity", True, False),
    ("validity_days", "Validity (days)", "Price & validity", True, False),
    ("local_data_gb", "Local Data (GB)", "Data & speed", True, False),
    ("gcc_roaming_data_gb", "GCC Roaming Data (GB)", "Roaming & international", True, False),
    ("dedicated_data_gb", "Dedicated Data (GB)", "Data & speed", True, False),
    ("local_voice_minutes", "Local Voice Minutes", "Voice & SMS", True, False),
    ("local_voice_minutes_advantage", "Local Voice Minutes Advantage", "Voice & SMS", False, False),
    ("flexi_minutes", "Flexi Minutes", "Voice & SMS", True, False),
    ("intl_minutes", "Intl Minutes", "Voice & SMS", True, False),
    ("idd_minutes_coverage_advantage", "IDD Minutes Coverage Advantage", "Voice & SMS", False, True),
    ("roaming_minutes_overall", "Roaming Minutes Overall", "Roaming & international", True, False),
    ("roaming_minutes_coverage_advantage", "Roaming Minutes Coverage Advantage", "Roaming & international", False, False),
    ("intl_roaming_data_gb", "Intl Roaming Data (GB)", "Roaming & international", True, False),
    ("roaming_data_coverage_advantage", "Roaming Data Coverage Advantage", "Roaming & international", False, False),
    ("extra_benefits", "Extra Benefits", "Benefits & extras", False, True),
    ("plan_id", "Plan ID", "Product", False, False),
]
POSTPAID_COLUMNS = _PRODUCT + [
    ("price_omr", "Price (OMR)", "Price & validity", True, False),
    ("Contract", "Contract", "Price & validity", False, False),
    ("validity_days", "Validity (days)", "Price & validity", True, False),
    ("local_data_gb", "Local Data (GB)", "Data & speed", True, False),
    ("gcc_roaming_data_gb", "GCC Roaming Data (GB)", "Roaming & international", True, False),
    ("total_data_gb", "Total Data (GB)", "Data & speed", True, False),
    ("bonus_data_gb", "Bonus Data (GB)", "Benefits & extras", True, False),
    ("intl_roaming_data_gb", "Intl Roaming Data (GB)", "Roaming & international", True, False),
    ("local_voice_minutes", "Local Voice Minutes", "Voice & SMS", True, False),
    ("idd_ibp_minutes", "IDD Ibp Minutes", "Voice & SMS", True, False),
    ("intl_gcc_minutes", "Intl GCC Minutes", "Roaming & international", True, False),
    ("intl_global_coverage", "Intl Global Coverage", "Voice & SMS", False, True),
    ("roaming_minutes", "Roaming Minutes", "Roaming & international", True, False),
    ("roaming_like_home", "Roaming Like Home", "Roaming & international", False, False),
    ("gift_card_value", "Gift Card Value", "Other details", True, False),
    ("extra_benefits", "Extra Benefits", "Benefits & extras", False, True),
    ("contract_rank", "Contract Rank", "Price & validity", True, False),
    ("idd_global_minutes", "IDD Global Minutes", "Voice & SMS", True, False),
    ("roam_like_home_rank", "Roam Like Home Rank", "Other details", True, False),
    ("data_rollover", "Data Rollover", "Data & speed", False, False),
    ("data_rollover_rank", "Data Rollover Rank", "Data & speed", True, False),
    ("other_benefits_rank", "Other Benefits Rank", "Benefits & extras", True, False),
    ("non_telco_benefits", "Non Telco Benefits", "Benefits & extras", False, True),
    ("non_telco_benefits_price", "Non Telco Benefits Price", "Price & validity", True, False),
    ("plan_id", "Plan ID", "Product", False, False),
]
# Home broadband: the column names shared by the Omantel catalogue (2026-12-10) and the
# competitor home_internet files
HBB_COLUMNS = _PRODUCT + [
    ("price_omr", "Price (OMR)", "Price & validity", True, False),
    ("contract", "Contract", "Price & validity", False, False),
    ("validity_days", "Validity (days)", "Price & validity", True, False),
    ("installation_fee", "Installation Fee (OMR)", "Price & validity", True, False),
    ("technology", "Technology", "Data & speed", False, False),
    ("download_mbps", "Download (Mbps)", "Data & speed", True, False),
    ("upload_mbps", "Upload (Mbps)", "Data & speed", True, False),
    ("data_allowance", "Data Allowance (GB)", "Data & speed", True, False),
    ("fixed_line_minutes", "Fixed-line Minutes", "Voice & SMS", True, False),
    ("intl_call_discount", "Intl Call Discount", "Voice & SMS", False, False),
    ("free_wifi_mesh", "Free Wi-Fi Mesh", "Benefits & extras", False, False),
    ("entertainment_count", "Entertainment Services", "Benefits & extras", True, False),
    ("loyalty_program", "Loyalty Programme", "Benefits & extras", False, False),
    ("loyalty_points", "Loyalty Points", "Benefits & extras", True, False),
    ("extra_benefits", "Extra Benefits", "Benefits & extras", False, True),
    ("market_segment", "Market Segment", "Other details", False, False),
    ("contract_rank", "Contract Rank", "Other details", True, False),
    ("technology_rank", "Technology Rank", "Other details", True, False),
    ("fixed_line_rank", "Fixed-line Rank", "Other details", True, False),
    ("mesh_rank", "Mesh Rank", "Other details", True, False),
    ("plan_id", "Plan ID", "Product", False, False),
]
LINE_COLUMNS = {"prepaid": PREPAID_COLUMNS, "postpaid": POSTPAID_COLUMNS, "home_internet": HBB_COLUMNS}
LINE_LABELS = {"prepaid": "Prepaid", "postpaid": "Postpaid", "home_internet": "Home Broadband"}
# line key -> category key in config/gap_workbook.yaml (competitor file and plans key)
CONFIG_CATEGORY = {"prepaid": "prepaid", "postpaid": "postpaid", "home_internet": "hbb"}


def _value(raw: Any, numeric: bool) -> Any:
    """Catalogue value as listed: blank -> None; numeric columns parse numbers, text stays text."""
    if raw is None:
        return None
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        if numeric:
            try:
                number = float(text)
            except ValueError:
                return text  # e.g. "Unlimited"
            return int(number) if number.is_integer() else number
        return text
    if isinstance(raw, float) and raw.is_integer():
        return int(raw)
    return raw


def build_line(line: str, products: Iterable[dict[str, Any]], source: str = "") -> Optional[dict[str, Any]]:
    """One catalogue line from product dicts (keys = column keys); ``None`` when empty."""
    columns = LINE_COLUMNS[line]
    rows = [[_value(p.get(key), numeric) for key, _, _, numeric, _ in columns] for p in products]
    if not rows:
        return None
    return {
        "key": line,
        "label": LINE_LABELS[line],
        "source": source,
        "roles": dict(ROLES),
        "groups": list(GROUPS),
        "filters": list(FILTERS),
        "constants": [{"label": "Category", "value": line}],
        "columns": [
            {"key": key, "label": label, "group": group, "numeric": numeric, "long": long_text}
            for key, label, group, numeric, long_text in columns
        ],
        "rows": rows,
    }


def build_catalogue(lines: dict[str, list[dict[str, Any]]], sources: dict[str, str] | None = None) -> Optional[dict[str, Any]]:
    """``{"version": 1, "lines": [...]}`` for the line types that have products; ``None`` if none."""
    sources = sources or {}
    built = [build_line(line, lines.get(line) or [], sources.get(line, "")) for line in LINE_COLUMNS]
    built = [b for b in built if b is not None]
    return {"version": 1, "lines": built} if built else None
