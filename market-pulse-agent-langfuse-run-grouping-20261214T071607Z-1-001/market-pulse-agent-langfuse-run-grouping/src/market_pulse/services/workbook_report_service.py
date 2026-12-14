"""Business report for a workbook-method run (docs/solved_queries.md Q28).

One HTML + JSON for the whole run: every completed ATL competitor run and every
category, MERGED BY COMPETITOR (case-insensitive trimmed name; the first
submitted spelling is displayed). Per competitor and category the latest
completed submission wins (and the override is logged). BTL competitor runs of
the same run keep the legacy pipeline and are added to the same report through
the existing legacy dataset builder; both scopes then carry an ``· ATL`` /
``· BTL`` suffix, exactly like a legacy ATL+BTL report.

The numbers equal what ``scripts/generate_business_report.py --workbook``
produces from the same data: the stage results hold the very records the engine
builds.
"""

from __future__ import annotations

import copy
import json
import logging
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

from market_pulse.config.settings import Settings
from market_pulse.schemas.runs import STAGE_NAMES, CompetitorRun
from market_pulse.services import business_report_service as brs
from market_pulse.storage.file_repository import FileRunRepository
from market_pulse.workbook_gap import business_dataset as bd
from market_pulse.workbook_gap.config import load_gap_config

logger = logging.getLogger(__name__)


def competitor_key(name: str) -> str:
    """Merge key of a competitor name: trimmed, case-insensitive."""

    return name.strip().lower()


@dataclass
class WorkbookSelection:
    """Which completed submissions feed the report."""

    run_id: str
    #: competitor key -> display spelling (the first submitted)
    display: dict[str, str] = field(default_factory=dict)
    #: (competitor key, category) -> the competitor run that supplies it
    sources: dict[tuple[str, str], CompetitorRun] = field(default_factory=dict)
    #: legacy BTL specs ``(run_id, competitor_run_id, name, "BTL")``
    btl_specs: list[tuple] = field(default_factory=list)
    #: submissions that failed and are NOT in the report (listed, never dropped silently; Q29)
    failed: list[dict[str, Any]] = field(default_factory=list)


def _covered_categories(run_id: str, cr: CompetitorRun, repo: FileRunRepository) -> list[str]:
    stage = brs._stage_result(run_id, cr.competitor_run_id, "narrative_generation", repo)
    return list(stage.get("categories", []))


def discover_workbook_selection(run_id: str, repo: FileRunRepository) -> WorkbookSelection:
    """Validate readiness and pick the submissions to report on (``ValueError`` -> HTTP 409)."""

    if not re.fullmatch(r"RUN-[A-Za-z0-9_-]+", run_id):
        raise ValueError("Invalid run ID.")
    if repo.get_run(run_id) is None:
        raise FileNotFoundError(f"Run {run_id!r} not found.")
    competitors = repo.list_competitor_runs(run_id)
    if not competitors:
        raise ValueError(f"Run {run_id!r} has no completed competitors.")

    unfinished = [cr.competitor_run_id for cr in competitors if cr.status in ("CREATED", "PROCESSING")]
    if unfinished:
        raise ValueError("Unfinished competitor runs: " + ", ".join(sorted(unfinished)))

    selection = WorkbookSelection(run_id)
    atl = [cr for cr in competitors if cr.offer_scope == "ATL"]
    btl = [cr for cr in competitors if cr.offer_scope == "BTL"]

    groups: dict[str, list[CompetitorRun]] = {}
    for cr in sorted(atl, key=lambda c: (c.created_at, c.competitor_run_id)):
        groups.setdefault(competitor_key(cr.competitor), []).append(cr)
    failed_atl: list[tuple[str, CompetitorRun]] = []
    for key, group in groups.items():
        selection.display[key] = group[0].competitor.strip()
        for cr in group:
            if cr.status == "FAILED":
                failed_atl.append((key, cr))
        for cr in (c for c in group if c.status == "COMPLETED"):  # oldest first, so the latest completed one wins
            for category in _covered_categories(run_id, cr, repo):
                previous = selection.sources.get((key, category))
                if previous is not None:
                    logger.warning(
                        "run=%s | %s %s submitted more than once: using the latest completed run %s instead of %s",
                        run_id, selection.display[key], category, cr.competitor_run_id, previous.competitor_run_id,
                    )
                selection.sources[(key, category)] = cr

    selected = {cr.competitor_run_id: cr for cr in selection.sources.values()}
    for cr in selected.values():
        for stage in STAGE_NAMES:
            brs._stage_result(run_id, cr.competitor_run_id, stage, repo)
    omantel = repo.get_omantel_stage_result(run_id, "ATL")
    if selected and (omantel is None or omantel.status != "COMPLETED" or omantel.result is None):
        raise ValueError("Omantel ATL reference is not ready for reporting.")

    btl_groups: dict[str, list[CompetitorRun]] = {}
    for cr in btl:
        btl_groups.setdefault(competitor_key(cr.competitor), []).append(cr)
    failed_btl: list[CompetitorRun] = []
    for group in btl_groups.values():
        completed = [cr for cr in group if cr.status == "COMPLETED"]
        failed_btl.extend(cr for cr in group if cr.status == "FAILED")
        if not completed:
            continue
        latest = max(completed, key=lambda c: (c.created_at, c.competitor_run_id))
        for stage in STAGE_NAMES:
            brs._stage_result(run_id, latest.competitor_run_id, stage, repo)
        selection.btl_specs.append((run_id, latest.competitor_run_id, latest.competitor.strip().title(), "BTL"))
    if selection.btl_specs:
        brs._omantel_count(run_id, repo, "BTL")

    if not selection.sources and not selection.btl_specs:
        raise ValueError(f"Run {run_id!r} has no completed competitor runs to report on.")

    # Failed submissions never block the report; they are listed (a later completed submission of
    # the same competitor and category supersedes a failed attempt).
    for key, cr in failed_atl:
        categories = cr.submitted_categories or ["unknown"]
        for category in categories:
            if (key, category) in selection.sources:
                continue
            selection.failed.append(_failed_entry(run_id, cr, selection.display[key], category, repo))
    for cr in failed_btl:
        for category in cr.submitted_categories or ["unknown"]:
            selection.failed.append(_failed_entry(run_id, cr, f"{cr.competitor.strip()} · BTL", category, repo))
    for entry in selection.failed:
        logger.warning("run=%s | Not included in the report: %s", run_id, entry["message"])
    return selection


def _failed_entry(run_id: str, cr: CompetitorRun, display: str, category: str, repo: FileRunRepository) -> dict[str, Any]:
    stage = next(
        (name for name in STAGE_NAMES
         if (sr := repo.get_stage_result(run_id, cr.competitor_run_id, name)) is not None and sr.status == "FAILED"),
        None,
    )
    if stage is None and cr.status == "FAILED":
        omantel = repo.get_omantel_stage_result(run_id, cr.offer_scope)
        stage = "omantel_normalization" if omantel is not None and omantel.status == "FAILED" else "unknown"
    error = (cr.error or "unknown error")[:500]
    return {
        "competitor": display,
        "category": category,
        "offer_scope": cr.offer_scope,
        "competitor_run_id": cr.competitor_run_id,
        "failed_stage": stage,
        "error": error,
        "message": f"{display} {category} — failed at {stage}: {error}",
    }


def _relabel(items: list[dict[str, Any]], label: str) -> list[dict[str, Any]]:
    out = copy.deepcopy(items)
    for item in out:
        item["competitor"] = label
    return out


def build_run_workbook_dataset(
    run_id: str,
    selection: WorkbookSelection,
    repo: FileRunRepository,
    settings: Settings,
    advisor: Optional[Callable[[dict[str, Any]], Any]] = None,
) -> dict[str, Any]:
    """Merge the selected stage results into the single report dataset."""

    from market_pulse.services.portfolio_analysis_service import build_portfolio_analysis

    config = load_gap_config()
    has_btl = bool(selection.btl_specs)
    competitors: list[dict[str, Any]] = []
    records: list[dict[str, Any]] = []
    no_match: list[dict[str, Any]] = []

    with_data = {k for (k, _c) in selection.sources}
    for key, display in ((k, d) for k, d in selection.display.items() if k in with_data):
        label = f"{display} · ATL" if has_btl else display
        comp_records: list[dict[str, Any]] = []
        plans: dict[str, int] = {}
        types: Counter = Counter()
        match: Counter = Counter()
        for category, cr in ((c, selection.sources[(k, c)]) for (k, c) in selection.sources if k == key):
            narrative = brs._stage_result(run_id, cr.competitor_run_id, "narrative_generation", repo)
            normalization = brs._stage_result(run_id, cr.competitor_run_id, "competitor_normalization", repo)
            matching = brs._stage_result(run_id, cr.competitor_run_id, "plan_matching", repo)
            comp_records.extend(_relabel([r for r in narrative["records"] if r["category"] == category], label))
            no_match.extend(_relabel([r for r in narrative["no_match_report"] if r["category"] == category], label))
            plans[category] = normalization["categories"][category]["plan_count"]
            types.update(normalization["categories"][category]["product_type_counts"])
            match.update(matching["categories"][category]["match_status_counts"])
        records.extend(comp_records)
        competitors.append(bd.competitor_summary(label, run_id, comp_records, plans, types, match))

    omantel_atl = brs.repo_omantel_atl_count(run_id, repo)
    omantel_btl: Optional[int] = None
    free_offers = None
    for spec in selection.btl_specs:
        label = f"{spec[2]} · BTL"
        summary, btl_records, btl_no_match = brs.build_competitor_dataset(
            spec[0], spec[1], spec[2], repo=repo, offer_scope="BTL", label=label
        )
        competitors.append(summary)
        records.extend(btl_records)
        no_match.extend(btl_no_match)
        count = brs._omantel_count(run_id, repo, "BTL")
        omantel_btl = count if omantel_btl is None else max(omantel_btl, count)
    if has_btl:
        free_offers = brs._load_btl_free_offers(settings)

    kwargs: dict[str, Any] = {"advisor": advisor if advisor is not None else bd.retrying_advisor()}
    portfolio = build_portfolio_analysis(
        records, run_id=run_id, minimum_risk=settings.portfolio_analysis_minimum_risk, settings=settings, **kwargs
    )
    dataset: dict[str, Any] = {
        "mode": "workbook",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "run_id": run_id,
        "settings_file": bd.SETTINGS_FILE,
        "omantel_atl_products": omantel_atl,
        "omantel_btl_products": omantel_btl if has_btl else None,
        "categories": bd.category_list(config),
        "parameters": bd.category_parameters(config),
        "scoring": bd.category_scoring(config),
        "competitors": competitors,
        "portfolio_analysis": portfolio,
        "records": records,
        "no_match": no_match,
        "failed_submissions": selection.failed,
    }
    if has_btl:
        dataset["btl_free_offers"] = free_offers
    return dataset


def generate_workbook_run_report(
    run_id: str, repo: FileRunRepository, settings: Settings, *, advisor: Optional[Callable] = None
) -> Path:
    """Build the merged dataset and write HTML + JSON under ``<reports_dir>/<run_id>/``."""

    selection = discover_workbook_selection(run_id, repo)
    output_path = (Path(settings.reports_dir) / run_id / "market_pulse_business_report.html").resolve()
    try:
        with brs.llm_trace(name="run_report", settings=settings, run_id=run_id):
            dataset = build_run_workbook_dataset(run_id, selection, repo, settings, advisor)
        # Catalogue / portfolio counts and customer base go into the saved JSON too, not only the HTML.
        dataset = {**dataset, **brs.report_extras(dataset, settings)}
        brs.write_dataset_report(dataset, output_path)
        output_path.with_suffix(".json").write_text(
            json.dumps(dataset, indent=1, ensure_ascii=False, default=str), encoding="utf-8"
        )
        repo.save_portfolio_analysis(run_id, {
            "run_id": run_id,
            "generated_at": dataset["generated_at"],
            "competitor_run_ids": sorted({cr.competitor_run_id for cr in selection.sources.values()}),
            "result": dataset["portfolio_analysis"],
        })
    finally:
        brs.flush_langfuse(settings)
    return output_path
