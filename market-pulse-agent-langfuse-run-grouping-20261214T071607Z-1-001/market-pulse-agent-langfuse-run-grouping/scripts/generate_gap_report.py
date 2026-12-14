"""Generate the workbook-style gap report from the real data.

Writes ``reports/market_pulse_gap_report.html`` (self-contained) and
``reports/market_pulse_gap_report.json`` (all computed numbers).

Run:  ./.venv/bin/python scripts/generate_gap_report.py
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from market_pulse.workbook_gap.config import REPO_ROOT, load_gap_config
from market_pulse.workbook_gap.report import build_report_data, write_reports

logger = logging.getLogger("generate_gap_report")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", default=None, help="Path to gap_workbook.yaml (default: config/gap_workbook.yaml)")
    parser.add_argument("--html", default=str(REPO_ROOT / "reports" / "market_pulse_gap_report.html"))
    parser.add_argument("--json", default=str(REPO_ROOT / "reports" / "market_pulse_gap_report.json"))
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s [%(name)s] %(message)s")
    config = load_gap_config(args.config)
    data = build_report_data(config)
    write_reports(data, Path(args.html), Path(args.json))

    for key, cat in data["categories"].items():
        k = cat["kpis"]
        logger.info(
            "%s: %d pairs | Omantel ahead %d, balanced %d, rival ahead %d | HIGH %d, MEDIUM %d",
            key, k["pairs"], k["omantel_ahead"], k["balanced"], k["rival_ahead"], k["high"], k["medium"],
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
