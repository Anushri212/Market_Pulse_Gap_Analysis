"""Workbook-method pipeline for the run-oriented API (docs/solved_queries.md Q28).

Keeps the run / competitor-run / stage model of ``orchestration.pipeline`` (same
``STAGE_NAMES``, same ``StageResult`` wrapper, same Omantel-reference lock and
status fields) but the stages hold the deterministic workbook results, grouped
by category (``prepaid`` / ``postpaid`` / ``home_internet``):

* ``competitor_normalization`` - the competitor's plan profiles (incl. ``not_listed`` fields)
* ``plan_matching`` - Omantel-centric pairs and the no-fair-match lists (both sides)
* ``gap_analysis`` - per pair: score, position, advantages, parameter comparison
* ``risk_analysis`` - threat / exposure / risk (``NOT_SCORED`` + ``rank_by: threat`` without usage data)
* ``narrative_generation`` - the report records with LLM narratives (operator-name check, fallback, cache)

The shared Omantel reference (prepaid + postpaid + HBB catalogues, scope rules Q20 / Q25)
is prepared once per run and reused. BTL competitor runs never come here: they keep
the legacy Step 1-6 pipeline.
"""

from __future__ import annotations

import logging
from collections import Counter
from pathlib import Path
from typing import Any, Optional

from market_pulse.config.settings import Settings
from market_pulse.llm.narrative_generator import generate_workbook_narrative
from market_pulse.orchestration import pipeline as legacy
from market_pulse.schemas.runs import CompetitorRun, StageResult, utcnow
from market_pulse.storage.file_repository import FileRunRepository
from market_pulse.workbook_gap import business_dataset as bd
from market_pulse.workbook_gap import loaders
from market_pulse.workbook_gap.benefits import load_benefit_config
from market_pulse.workbook_gap.config import REPO_ROOT, GapWorkbookConfig, load_gap_config
from market_pulse.workbook_gap.report import TAB_ORDER
from market_pulse.workbook_gap.scoring import PlanProfile, UsageRecord, score_pair
from market_pulse.workbook_gap.serialization import profile_from_dict, profile_to_dict

logger = logging.getLogger(__name__)

#: engine category key -> settings attribute holding the Omantel catalogue path
_OMANTEL_PATH_SETTING = {
    "prepaid": "omantel_prepaid_csv_path",
    "postpaid": "omantel_postpaid_csv_path",
    "hbb": "omantel_hbb_csv_path",
}


def _path(value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() else REPO_ROOT / path


# ---------------------------------------------------------------------------
# Shared Omantel reference
# ---------------------------------------------------------------------------


def _load_omantel_profiles(config: GapWorkbookConfig, settings: Settings) -> dict[str, list[PlanProfile]]:
    benefits = load_benefit_config(REPO_ROOT / config.data.benefit_values)
    return {
        bd.REPORT_CATEGORY[key]: bd.omantel_profiles(
            config, key, _path(getattr(settings, _OMANTEL_PATH_SETTING[key])), benefits
        )
        for key in TAB_ORDER
    }


def _load_omantel_addon_profiles(config: GapWorkbookConfig, settings: Settings) -> dict[str, list[PlanProfile]]:
    """Omantel add-ons per report category (prepaid and postpaid)."""

    out: dict[str, list[PlanProfile]] = {}
    for key in TAB_ORDER:
        if bd.addons_enabled(config.category(key)):
            out[bd.REPORT_CATEGORY[key]] = bd.omantel_addon_profiles(
                config, key, _path(getattr(settings, _OMANTEL_PATH_SETTING[key]))
            )
    return out


def workbook_omantel_addons(
    run_id: str, repo: FileRunRepository, settings: Settings, config: GapWorkbookConfig
) -> dict[str, list[PlanProfile]]:
    """The run's Omantel add-ons: from the stored reference, or (older references) from the catalogue."""

    existing = repo.get_omantel_stage_result(run_id, "ATL")
    if existing is not None and isinstance(existing.result, dict) and "addons" in existing.result:
        return {cat: [profile_from_dict(p) for p in plans] for cat, plans in existing.result["addons"].items()}
    logger.info(
        "%s | Omantel reference has no add-ons (prepared before add-on support); reading the catalogue",
        legacy._ctx(run_id, stage="omantel_normalization"),
    )
    return _load_omantel_addon_profiles(config, settings)


def ensure_workbook_omantel_reference(
    run_id: str, repo: FileRunRepository, settings: Settings, config: Optional[GapWorkbookConfig] = None
) -> dict[str, list[PlanProfile]]:
    """Prepare (or reuse) the run's shared Omantel reference: prepaid + postpaid + HBB profiles."""

    config = config or load_gap_config()
    ctx = legacy._ctx(run_id, stage="omantel_normalization")

    with legacy._omantel_prep_lock:
        existing = repo.get_omantel_stage_result(run_id, "ATL")
        if existing is not None and existing.status == "COMPLETED" and isinstance(existing.result, dict):
            logger.info("%s | Reusing previously prepared Omantel reference", ctx)
            return {cat: [profile_from_dict(p) for p in plans] for cat, plans in existing.result["categories"].items()}

        started_at = utcnow()
        repo.save_omantel_stage_result(
            StageResult(run_id=run_id, stage="omantel_normalization", status="PROCESSING", started_at=started_at), "ATL"
        )
        logger.info("%s | Preparing Omantel reference (workbook method)", ctx)
        try:
            profiles = _load_omantel_profiles(config, settings)
            addon_profiles = _load_omantel_addon_profiles(config, settings)
            if not any(profiles.values()):
                raise RuntimeError("The Omantel catalogues contain no in-scope plans (prepaid, postpaid and HBB are all empty).")
        except Exception as exc:  # noqa: BLE001 - a broken reference must block this run
            logger.error("%s | Failed to prepare Omantel reference: %s", ctx, exc, exc_info=True)
            repo.save_omantel_stage_result(
                StageResult(run_id=run_id, stage="omantel_normalization", status="FAILED",
                            started_at=started_at, completed_at=utcnow(), error=str(exc)), "ATL",
            )
            run = repo.get_run(run_id)
            if run is not None:
                run.omantel_reference_status = "FAILED"
                repo.save_run(run)
            raise

        repo.save_omantel_stage_result(
            StageResult(
                run_id=run_id, stage="omantel_normalization", status="COMPLETED",
                result={
                    "method": "workbook",
                    "categories": {cat: [profile_to_dict(p) for p in plans] for cat, plans in profiles.items()},
                    "addons": {cat: [profile_to_dict(p) for p in plans] for cat, plans in addon_profiles.items()},
                    "counts": {cat: len(plans) for cat, plans in profiles.items()},
                    "errors": [],
                },
                started_at=started_at, completed_at=utcnow(),
            ),
            "ATL",
        )
        run = repo.get_run(run_id)
        if run is not None:
            run.omantel_reference_status = "COMPLETED"
            repo.save_run(run)
        logger.info("%s | Omantel reference prepared: %s", ctx, {c: len(p) for c, p in profiles.items()})
        return profiles


# ---------------------------------------------------------------------------
# Per-competitor pipeline
# ---------------------------------------------------------------------------


def _envelope_plans(raw: Any, plans_key: str) -> list[dict[str, Any]]:
    envelope = raw[0] if isinstance(raw, list) and raw else {}
    plans = envelope.get(plans_key) if isinstance(envelope, dict) else None
    return list(plans or [])


def _profiles_with_errors(
    config: GapWorkbookConfig, category_key: str, operator: str, plans: list[dict[str, Any]], benefits: Any
) -> tuple[list[PlanProfile], list[dict[str, Any]]]:
    """Profiles of the plans that can be read; a plan that raises is reported, never dropped silently."""

    profiles: list[PlanProfile] = []
    errors: list[dict[str, Any]] = []
    for index, plan in enumerate(plans):
        try:
            profiles.extend(bd.competitor_profiles(config, category_key, operator, [plan], benefits))
        except Exception as exc:  # noqa: BLE001 - recorded per plan
            errors.append({"plan": plan.get("plan_name") if isinstance(plan, dict) else f"[{index}]", "error": str(exc)[:500]})
    return profiles, errors


def process_competitor_workbook(
    run_id: str,
    competitor_run_id: str,
    competitor: str,
    raws: dict[str, Any],
    repo: FileRunRepository,
    settings: Settings,
) -> None:
    """Run the workbook pipeline for one competitor submission (never raises)."""

    cache_before = legacy.get_llm_cache_stats()
    cr: Optional[CompetitorRun] = repo.get_competitor_run(run_id, competitor_run_id)
    if cr is None:
        logger.error("%s | CompetitorRun not found; aborting", legacy._ctx(run_id, competitor_run_id))
        return

    cr.status = "PROCESSING"
    cr.started_at = utcnow()
    repo.save_competitor_run(cr)

    current_stage = "competitor_normalization"
    ctx = lambda stage=None: legacy._ctx(run_id, competitor_run_id, stage or current_stage)  # noqa: E731
    save = lambda status, started, result=None, error=None: legacy._save_stage(  # noqa: E731
        repo, run_id, competitor_run_id, current_stage, status, started, result=result, error=error
    )

    try:
        config = load_gap_config()
        benefits = load_benefit_config(REPO_ROOT / config.data.benefit_values)
        operator = competitor.strip().lower()
        label = competitor.strip()

        # --- Stage 1: competitor_normalization -------------------------------
        started = utcnow()
        save("PROCESSING", started)
        profiles: dict[str, list[PlanProfile]] = {}
        addon_profiles: dict[str, list[PlanProfile]] = {}
        norm: dict[str, Any] = {}
        errors: list[dict[str, Any]] = []
        submitted = 0
        for key in TAB_ORDER:
            cat = bd.REPORT_CATEGORY[key]
            category = config.category(key)
            plans = _envelope_plans(raws.get(cat), category.competitor_plans_key)
            addons = _envelope_plans(raws.get(cat), "addon_plans")
            submitted += len(plans)
            cat_profiles, cat_errors = _profiles_with_errors(config, key, operator, plans, benefits)
            errors.extend({**e, "category": cat} for e in cat_errors)
            profiles[cat] = cat_profiles
            norm[cat] = {
                "plan_count": len(cat_profiles),
                "submitted_plan_count": len(plans),
                "addon_plan_count": len(addons),
                "product_type_counts": dict(Counter(bd.product_type_of(p) for p in cat_profiles)),
                "profiles": [profile_to_dict(p) for p in cat_profiles],
            }
            if bd.addons_enabled(category):
                assert category.addons is not None
                raw_addons = _envelope_plans(raws.get(cat), category.addons.competitor_plans_key)
                try:
                    addon_profiles[cat] = bd.competitor_addon_profiles(config, key, operator, raw_addons)
                except Exception as exc:  # noqa: BLE001 - add-ons never block the main-plan analysis
                    logger.error("%s | Could not read %s add-ons: %s", ctx(), cat, exc, exc_info=True)
                    errors.append({"plan": "(add-ons)", "error": str(exc)[:500], "category": cat})
                    addon_profiles[cat] = []
                norm[cat]["addon_compared_count"] = len(addon_profiles[cat])
                norm[cat]["addon_type_counts"] = dict(Counter(p.product_type for p in addon_profiles[cat]))
                norm[cat]["addon_profiles"] = [profile_to_dict(p) for p in addon_profiles[cat]]
        if errors and not any(profiles.values()):
            raise RuntimeError(f"All {len(errors)} plan(s) of competitor {competitor!r} could not be read; first error: {errors[0]['error']}")
        save("COMPLETED", started, {"method": "workbook", "categories": norm, "errors": errors})
        logger.info("%s | Normalization complete: %s (%d errors)", ctx(), {c: v["plan_count"] for c, v in norm.items()}, len(errors))

        # --- Shared Omantel reference ---------------------------------------
        current_stage = "omantel_normalization"
        omantel = ensure_workbook_omantel_reference(run_id, repo, settings, config)
        # Loaded even when the competitor sent no add-ons: capability insights look up Omantel add-ons.
        omantel_addons = workbook_omantel_addons(run_id, repo, settings, config)

        def addon_outcome(cat: str, category: Any, usage: dict[str, UsageRecord]) -> Optional[bd.AddonOutcome]:
            if cat not in addon_profiles or not omantel_addons.get(cat):
                return None
            return bd.analyse_competitor_addons(category, omantel_addons[cat], addon_profiles[cat], operator, label, usage)

        # --- Stage 2: plan_matching ------------------------------------------
        current_stage = "plan_matching"
        started = utcnow()
        save("PROCESSING", started)
        matching: dict[str, Any] = {}
        match_counts: dict[str, Counter] = {}
        for key in TAB_ORDER:
            cat = bd.REPORT_CATEGORY[key]
            category = config.category(key)
            outcome = bd.analyse_competitor_category(category, omantel[cat], profiles[cat], operator, label, {})
            match_counts[cat] = outcome.match_counts
            pairs = []
            for pair, _result, _usage in outcome.scored:
                rule, confidence, similarity = bd.rule_with_similarity(category, pair)
                pairs.append({
                    "omantel_plan": pair.omantel.name, "omantel_plan_id": pair.omantel.plan_id,
                    "competitor_plan": pair.rival.name, "competitor_plan_id": pair.rival.plan_id,
                    "pairing_rule": rule, "pairing_confidence": confidence, "pairing_method": pair.method,
                    "match_similarity": similarity,
                })
            matching[cat] = {
                "pairs": pairs,
                "no_fair_match": bd.outcome_no_match(outcome, label),
                "match_status_counts": dict(outcome.match_counts),
            }
            a_outcome = addon_outcome(cat, category, {})
            if a_outcome is not None:
                assert category.addons is not None
                a_pairs = []
                for pair, _result, _usage, _cat in a_outcome.scored:
                    rule, confidence, similarity = bd.rule_with_similarity(
                        category, pair, bd.addons_mod.PLAN_ROLE, bd.addons_mod.addon_rule_text(category.addons, pair)
                    )
                    a_pairs.append({
                        "omantel_plan": pair.omantel.name, "omantel_plan_id": pair.omantel.plan_id,
                        "competitor_plan": pair.rival.name, "competitor_plan_id": pair.rival.plan_id,
                        "addon_type": pair.omantel.product_type,
                        "pairing_rule": rule, "pairing_confidence": confidence, "pairing_method": pair.method,
                        "match_similarity": similarity,
                    })
                matching[cat]["addon_pairs"] = a_pairs
                matching[cat]["addon_no_fair_match"] = bd.addon_no_match(a_outcome, label)
                matching[cat]["addon_match_status_counts"] = dict(a_outcome.match_counts)
        save("COMPLETED", started, {"method": "workbook", "categories": matching})
        logger.info("%s | Matching complete: %s", ctx(), {c: len(v["pairs"]) for c, v in matching.items()})

        # --- Stage 3: gap_analysis (score / position / parameters; no usage) --
        current_stage = "gap_analysis"
        started = utcnow()
        save("PROCESSING", started)
        gaps: dict[str, Any] = {}
        for key in TAB_ORDER:
            cat = bd.REPORT_CATEGORY[key]
            category = config.category(key)
            outcome = bd.analyse_competitor_category(category, omantel[cat], profiles[cat], operator, label, {})
            rows = []
            for record in bd.outcome_records(outcome, label):
                rows.append({k: record[k] for k in (
                    "omantel_plan_id", "omantel_plan", "competitor_plan_id", "competitor_plan", "category", "product_type",
                    "commercial_position_score", "overall_position", "primary_attention_area", "primary_attention_label",
                    "competitor_advantages", "omantel_advantages", "not_listed_count", "metric_gaps",
                )})
            gaps[cat] = {"pairs": rows}
            a_outcome = addon_outcome(cat, category, {})
            if a_outcome is not None:
                gaps[cat]["addon_pairs"] = [{k: record[k] for k in (
                    "omantel_plan_id", "omantel_plan", "competitor_plan_id", "competitor_plan", "category", "product_type",
                    "plan_role", "commercial_position_score", "overall_position", "primary_attention_area",
                    "primary_attention_label", "competitor_advantages", "omantel_advantages", "not_listed_count", "metric_gaps",
                )} for record in bd.addon_records(a_outcome, label)]
        save("COMPLETED", started, {"method": "workbook", "categories": gaps})

        # --- Stage 4: risk_analysis (threat / exposure / risk) ---------------
        current_stage = "risk_analysis"
        started = utcnow()
        save("PROCESSING", started)
        try:
            usage_by_id = loaders.load_usage_by_product_id(_path(settings.omantel_performance_csv_path))
        except Exception as exc:  # noqa: BLE001 - same fallback as the legacy pipeline
            logger.warning("%s | Could not load Omantel performance data (%s); exposure and risk will be n/a", ctx(), exc)
            usage_by_id = {}
        records: list[dict[str, Any]] = []
        no_match: list[dict[str, Any]] = []
        risk: dict[str, Any] = {}
        for key in TAB_ORDER:
            cat = bd.REPORT_CATEGORY[key]
            category = config.category(key)
            usage_by_plan_id = bd.usage_for(omantel[cat], usage_by_id)
            outcome = bd.analyse_competitor_category(category, omantel[cat], profiles[cat], operator, label, usage_by_plan_id)
            cat_records = bd.outcome_records(outcome, label, omantel_addons=omantel_addons.get(cat))
            records.extend(cat_records)
            no_match.extend(bd.outcome_no_match(outcome, label))
            a_records: list[dict[str, Any]] = []
            a_outcome = addon_outcome(cat, category, bd.usage_for(omantel_addons.get(cat, []), usage_by_id))
            if a_outcome is not None:
                a_records = bd.addon_records(a_outcome, label)
                records.extend(a_records)
                no_match.extend(bd.addon_no_match(a_outcome, label))
            risk[cat] = {
                "max_customers": outcome.maxima[0],
                "max_revenue": outcome.maxima[1],
                "pairs": [{k: r[k] for k in (
                    "omantel_plan_id", "omantel_plan", "competitor_plan_id", "competitor_plan",
                    "competitive_threat_score", "avg_active_users_6m", "avg_product_arpu_6m", "avg_monthly_revenue_6m",
                    "customer_exposure_score", "revenue_exposure_score", "business_exposure_score",
                    "risk_score", "risk_level", "risk_status", "rank_by", "risk_reasons",
                )} for r in cat_records],
            }
            if a_outcome is not None:
                risk[cat]["addon_max_customers"] = a_outcome.maxima[0]
                risk[cat]["addon_max_revenue"] = a_outcome.maxima[1]
                risk[cat]["addon_pairs"] = [{k: r[k] for k in (
                    "omantel_plan_id", "omantel_plan", "competitor_plan_id", "competitor_plan", "product_type",
                    "competitive_threat_score", "avg_active_users_6m", "avg_product_arpu_6m", "avg_monthly_revenue_6m",
                    "customer_exposure_score", "revenue_exposure_score", "business_exposure_score",
                    "risk_score", "risk_level", "risk_status", "rank_by", "risk_reasons",
                )} for r in a_records]
        save("COMPLETED", started, {"method": "workbook", "categories": risk})
        logger.info("%s | Risk complete: %s", ctx(), dict(Counter(r["risk_status"] for r in records)))

        # --- Stage 5: narrative_generation ------------------------------------
        current_stage = "narrative_generation"
        started = utcnow()
        save("PROCESSING", started)
        bd.apply_narratives(records, generate_workbook_narrative)
        narrative_counts = Counter(r.get("narrative_source") for r in records)
        save("COMPLETED", started, {
            "method": "workbook",
            "competitor": label,
            "categories": [c for c in norm if norm[c]["plan_count"]],
            "records": records,
            "no_match_report": no_match,
            "executive_summary": {
                "competitor": label,
                "pairs": len(records),
                "narratives": dict(narrative_counts),
                "match_status_counts": {c: matching[c]["match_status_counts"] for c in matching},
            },
        })
        logger.info("%s | Narratives complete: %s", ctx(), dict(narrative_counts))

        cr.status = "COMPLETED"
        cr.completed_at = utcnow()
        repo.save_competitor_run(cr)

    except Exception as exc:  # noqa: BLE001 - background-task isolation boundary
        logger.error("%s | Stage failed: %s", ctx(), exc, exc_info=True)
        from market_pulse.schemas.runs import STAGE_NAMES

        if current_stage in STAGE_NAMES:
            stage_result = repo.get_stage_result(run_id, competitor_run_id, current_stage)
            legacy._save_stage(
                repo, run_id, competitor_run_id, current_stage, "FAILED",
                stage_result.started_at if stage_result else utcnow(), error=str(exc),
            )
        cr.status = "FAILED"
        cr.completed_at = utcnow()
        cr.error = str(exc)
        repo.save_competitor_run(cr)
    finally:
        delta = legacy._cache_stats_delta(cache_before, legacy.get_llm_cache_stats())
        logger.info("%s | LLM cache activity: %s", legacy._ctx(run_id, competitor_run_id, "llm_cache"), delta or {})
        legacy._refresh_run_aggregate(run_id, repo)
