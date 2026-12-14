"""Extract golden fixtures from the three business workbooks (DEV ONLY, needs openpyxl).

For each workbook this writes ``tests/fixtures/workbook_golden/<category>.json``
holding (a) the derived per-plan values from its ``Plan Data`` sheet, keyed by
the parameter keys of ``config/gap_workbook.yaml``, (b) the ``Omantel Usage``
figures, and (c) every comparison pair with the workbook's own score, position,
threat, exposure, risk and per-row advantage / points.

The golden tests feed the engine the workbook's own plan values, pairs and
usage and require that it reproduces every expected number.

Run:  ./.venv/bin/python scripts/extract_workbook_golden.py
"""

from __future__ import annotations

import json
import logging
import warnings
from pathlib import Path
from typing import Any

import openpyxl

logger = logging.getLogger("extract_workbook_golden")

REPO = Path(__file__).resolve().parents[1]
WORKBOOKS = REPO / "data" / "workbooks"
OUT = REPO / "tests" / "fixtures" / "workbook_golden"

# category -> (file, Plan Data first row, {parameter key: Plan Data column})
SPEC: dict[str, dict[str, Any]] = {
    "prepaid": {
        "file": "Omantel_Prepaid_Gap_Analysis_ATL_V1.1.0.xlsx",
        "first_row": 5,
        "columns": {
            "price": "C", "open_data": "D", "dedicated_data": "E", "roaming_data": "F",
            "roaming_minutes": "G", "intl_voice_minutes": "H", "validity": "J",
            "local_voice_tier": "L", "intl_calling_rank": "O", "roaming_voice_rank": "Q",
            "roaming_data_rank": "S", "local_voice_minutes": "K",
        },
    },
    "postpaid": {
        "file": "Omantel_Postpaid_Gap_Analysis_ATL_V1.0.3.xlsx",
        "first_row": 5,
        "columns": {
            "price": "D", "contract": "F", "local_data": "H", "gcc_roaming_flag": "J",
            "intl_roaming_data": "K", "bonus_data": "L", "local_voice_tier": "N",
            "idd_ibp_minutes": "P", "idd_gcc_minutes": "AE", "idd_global_minutes": "Q",
            "idd_coverage": "S", "roaming_minutes": "T", "roam_like_home": "V",
            "local_sms": "X", "data_rollover": "Z", "nontelco_benefits": "AF",
            "total_data": "G", "local_voice_minutes": "M", "omr_per_gb": "AD",
            "gift_card_value": "AA", "other_benefits": "AC",
        },
    },
    "hbb": {
        "file": "Omantel_HBB_Gap_Analysis_V1.0.3.xlsx",
        "first_row": 5,
        "columns": {
            "price": "C", "download": "H", "upload": "I", "data_allowance": "J",
            "contract_rank": "G", "technology_rank": "E", "fixed_line_rank": "L",
            "intl_discount": "M", "mesh_rank": "O", "entertainment": "P",
            "loyalty_points": "T", "installation_fee": "Q", "omr_per_100mbps": "R",
        },
    },
}


def clean(value: Any) -> Any:
    """Workbook cell -> number / "Unlimited" / None (blank, "Not listed", "n/a", ...)."""

    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if text.lower() == "unlimited":
        return "Unlimited"
    try:
        return float(text)
    except ValueError:
        return None


def extract_plans(ws, first_row: int, columns: dict[str, str]) -> dict[str, Any]:
    plans: dict[str, Any] = {}
    row = first_row
    while ws[f"B{row}"].value not in (None, ""):
        name = str(ws[f"B{row}"].value).strip()
        plans[name] = {
            "operator": str(ws[f"A{row}"].value).strip(),
            "values": {key: clean(ws[f"{col}{row}"].value) for key, col in columns.items()},
        }
        row += 1
    return plans


def extract_usage(ws) -> dict[str, Any]:
    usage: dict[str, Any] = {}
    row = 8
    while ws[f"A{row}"].value not in (None, ""):
        usage[str(ws[f"A{row}"].value).strip()] = {
            "customers": clean(ws[f"D{row}"].value),
            "revenue": clean(ws[f"E{row}"].value),
        }
        row += 1
    return usage


def extract_pairs(ws, rival: str) -> list[dict[str, Any]]:
    pairs: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for row in range(1, ws.max_row + 1):
        label = ws[f"A{row}"].value
        label = str(label).strip() if label is not None else ""
        if label == "Plan":
            current = {
                "rival": rival,
                "omantel": str(ws[f"C{row}"].value).strip(),
                "rival_plan": str(ws[f"D{row}"].value).strip(),
                "expected": {"rows": {}},
            }
            continue
        if current is None:
            continue
        if label.startswith("①"):
            current["expected"]["score"] = ws[f"C{row}"].value
            current["expected"]["position"] = ws[f"D{row}"].value
        elif label.startswith("②"):
            current["expected"]["threat"] = ws[f"C{row}"].value
        elif label.startswith("③"):
            value = ws[f"C{row}"].value
            current["expected"]["exposure"] = float(value) if isinstance(value, (int, float)) else None
        elif label.startswith("④"):
            value = ws[f"C{row}"].value
            level = ws[f"D{row}"].value
            current["expected"]["risk"] = float(value) if isinstance(value, (int, float)) else None
            current["expected"]["risk_level"] = level if level in ("LOW", "MEDIUM", "HIGH") else None
            pairs.append(current)
            current = None
        else:
            advantage, points = ws[f"G{row}"].value, ws[f"I{row}"].value
            if label and isinstance(advantage, (int, float)) and isinstance(points, (int, float)):
                current["expected"]["rows"][label] = {"advantage": float(advantage), "points": float(points)}
    return pairs


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    warnings.filterwarnings("ignore")
    OUT.mkdir(parents=True, exist_ok=True)
    for category, spec in SPEC.items():
        workbook = openpyxl.load_workbook(WORKBOOKS / spec["file"], data_only=True)
        payload: dict[str, Any] = {
            "workbook": spec["file"],
            "category": category,
            "plans": extract_plans(workbook["Plan Data"], spec["first_row"], spec["columns"]),
            "usage": extract_usage(workbook["Omantel Usage"]),
            "pairs": [],
        }
        for rival in ("Ooredoo", "Vodafone"):
            payload["pairs"].extend(extract_pairs(workbook[f"Omantel vs {rival}"], rival))
        target = OUT / f"{category}.json"
        target.write_text(json.dumps(payload, indent=1, ensure_ascii=False), encoding="utf-8")
        logger.info("%s: %d plans, %d pairs -> %s", category, len(payload["plans"]), len(payload["pairs"]), target)


if __name__ == "__main__":
    main()
