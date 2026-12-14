# Business report: data inputs

The business report (`scripts/report_template.html`, the "Market Intelligence Hub"
design) is rendered by `services/business_report_service.render_report_html`.
It reads one JSON object, `window.MP_DATA`, which is the report dataset plus the
optional presentation inputs below.

## Template source

`scripts/report_template.html` is generated from the design export. Do not edit it
by hand. After a new design version, rebuild it and run the tests:

```
python scripts/build_report_template.py my_updates/<design>.html
python -m pytest tests/unit/test_report_template.py
```

The build removes the design's frozen sample data and every mock or estimated
figure, so the report shows only real data.

## Inputs filled automatically

| Field | Source |
|---|---|
| `records`, `no_match`, `competitors`, `portfolio_analysis`, `parameters`, ... | The run's stage results (the normal report dataset) |
| `scoring` | Per category, from `config/gap_workbook.yaml`: Par band, position and threat thresholds, exposure weights, risk cut-offs. Workbook runs only. Shown in the note under the Plan analysis "Score comparison" table. |
| `records[].metric_gaps.<row>.delta` / `.status` | The workbook's "Δ (Omantel − rival)" and Status (ahead / behind / par / nl) per row. Runs created before these fields existed get them worked out in the report with the same rules. |
| `competitor_portfolio` | Full scraped plan counts per competitor, read from the data folder when the report is generated: `{"<display name>": {"<prepaid/postpaid/hbb>\|<MAIN_PLAN/ADDON>\|<ATL/BTL>": count}}`. Competitors are `data.competitors` in `config/gap_workbook.yaml` (key = folder name, value = display name); files follow `data.competitor_file`. Main plans = the category's `competitor_plans_key` list, add-ons = `addon_plans`. A plan is BTL when its `offer_type` or `offer_scope` is `BTL`, otherwise ATL. A competitor without files is not shown; an unreadable file is skipped with a warning. Overview (Operators tracked, Portfolio breakdown) only. |
| `catalogue` | Every product per line type for the **Compare Products** tab, read from the data folder when the report is generated (`services/compare_catalogue.py`; exposed to the page as `window.MP_CATALOGUE`): `{"version": 1, "lines": [{"key", "label", "roles", "groups", "columns": [{"key", "label", "group", "numeric", "long"}], "rows": [[...]]}]}`. Prepaid, postpaid and home broadband (`home_internet`). Omantel = the active ATL rows of the prepaid / postpaid / HBB catalogue CSV (the same rows the Overview counts); competitors = every main plan and add-on in their `data.competitor_file` files. Values are shown as listed. Not included yet: the Omantel prepaid BTL file (older column layout). Compare Products only. |
| Add-on records (`records[].plan_role = "ADDON"`) | Prepaid add-on comparison (`categories.prepaid.addons` in `config/gap_workbook.yaml`). Active ATL Omantel add-ons (`type = Addon`) are paired with the competitor's `addon_plans` of the same add-on type (IDD / DATA / VOICE / SMS / ROAMING, mapped from `product_type`; `NV` = VOICE). IDD also needs the same destination (Omantel `idd_minutes_coverage`, competitor `idd_minutes_coverage_advantage`; `IDD minutes to X`, `1-X` and `x` all read as `x`); when no pack for that country exists, a multi-country pack from `destination_groups` (e.g. IBP) is used with confidence MEDIUM. ROAMING needs the same zone (GCC / Global). Unlimited pairs only with Unlimited, and limited only with limited, judged on each type's `unlimited_on` amount (data GB, minutes, SMS, roaming data GB); a blank or 0 amount counts as limited, and removing `unlimited_on` from a type switches the rule off for it. Validity and price never reject a match: nearest price, then nearest validity, then cheaper. Each type has its own parameters and weights; blanks score neutral. Score, threat, exposure (relative to the biggest Omantel add-on) and risk use the main-plan formulas. Unpaired add-ons appear in `no_match` with `plan_role = "ADDON"`. The report's Category filter (Main Plan / Addon) separates them; `parameters.prepaid_addons` lists the add-on parameters. |
| `records[].capability_insights` / `.capability_gaps` | Prepaid main-plan pairs (workbook runs). The legacy Step 3 rule (`workbook_gap/capabilities.py`) on the competitor field names: four yes/no capabilities per plan: ROAMING (roaming data / minutes > 0, type ROAMING, or "roaming" / "roam like home" in name or `extra_benefits`), IDD (`intl_minutes` > 0, type IDD, or "international minutes" / "international calls" / "IDD"), SOCIAL_DATA (`dedicated_data_gb` > 0, or "social data" / "social pass"), ENTERTAINMENT (Starz / OSN / Shahid / Anghami / "entertainment"). A capability of the competitor plan that the Omantel plan lacks is listed with the 5 cheapest Omantel prepaid add-ons that have it (none = "no addon found"). `capability_gaps` is the legacy text (`ROAMING (missing natively; separate addon exists); ...`). Display only: pairing, score and risk do not change. Shown in Plan analysis ("Where they win" / "What to consider"), the Compare tab and the Decisions cards; also given to the narrative and portfolio advice. Empty for postpaid, HBB, add-on pairs and Omantel references prepared before this feature. |
| `records[].coverage_gap` | Postpaid IDD add-on pairs (`match_on: coverage`). `intl_global_coverage` read as a country list on both sides (aliases / groups in `categories.postpaid.addons`); `omantel_countries` / `competitor_countries`, the countries only one side covers (`competitor_only`, `omantel_only`) and a sentence (`text`). Display only: the "Countries covered" row has weight 0. Shown in the add-on plan panel ("Where they win" / "Where we win"), given to the narrative. `null` for other add-on types. |
| `records[].match_similarity` | Workbook pairs except HBB. The legacy Step 3 similarity (0-1, `workbook_gap/similarity.py`) of the pair the rules chose; display only, pairing / score / risk unchanged. Also added to `pairing_rule` ("· Similarity 87%"); below 0.40 the pair's `pairing_confidence` is `LOW` and the text says "weak match, check this pair" (Pairing column shows High / Medium / Low). `similarity_score` stays empty for workbook runs. |
| `no_match[].price_omr` / `.validity_days` | Workbook runs: price and validity of each unmatched plan (both sides), so catalogue rows that share a name can be told apart. Portfolio Gaps shows competitor and Omantel unmatched plans in the one "Unmatched Plan" table (column "Unmatched Side"; Omantel rows once per competitor) and one chart per side by product type. Runs created before this field show "—" as price. |
| `omantel_portfolio` | Omantel catalogue counts, keyed `"<prepaid/postpaid/hbb>\|<MAIN_PLAN/ADDON>\|<ATL/BTL>"`. Prepaid: every row of the ATL catalogue, `type` Master / Addon (BTL from the BTL catalogue); an older-layout catalogue that still has `product_status` / `offer_type` counts only active rows of its channel. Postpaid: every row of the ATL catalogue, `type` Basic_Plan / Addon. HBB: `Status = 1`. Used for display only. |

## Optional input: customer base (demographics)

File: `data/omantel/CUSTOMER_BASE.json`. Override the location with the
`CUSTOMER_BASE_JSON_PATH` environment variable. If the file is missing, the Customer
Base tab shows subscribers, revenue and ARPU, but no region, gender or
age-on-network split. If the file exists but has the wrong shape, report generation
fails with an error.

```json
{
  "generated_at": "2026-11-01T00:00:00Z",
  "products": [
    {
      "plan_id": "USG_1171510",
      "plan": "Hayyak Plus 21",
      "subscribers": 3152,
      "regions":   [{"name": "Muscat", "subscribers": 1180}],
      "gender":    [{"name": "Male", "subscribers": 2010}],
      "aon_bands": [{"band": "0-6m", "subscribers": 420}]
    }
  ]
}
```

- `plan_id` must equal the report's `omantel_plan_id` for that product.
- Use the governorate names the Oman map uses: Muscat, North Al Batinah,
  South Al Batinah, Ad Dakhiliyah, Dhofar, North Ash Sharqiyah,
  South Ash Sharqiyah, Ad Dhahirah, Al Buraimi, Al Wusta, Musandam.
- `aon_bands` uses the bands `0-6m`, `6-12m`, `1-2y`, `2-5y`, `5y+`.
