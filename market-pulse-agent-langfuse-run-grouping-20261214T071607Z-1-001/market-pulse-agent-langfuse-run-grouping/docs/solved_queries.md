# Solved Queries

Data and business questions raised while aligning Market Pulse with the business gap-analysis workbooks
(`Omantel_Prepaid_Gap_Analysis_ATL_V1.1.0.xlsx`, `Omantel_Postpaid_Gap_Analysis_ATL_V1.0.3.xlsx`,
`Omantel_HBB_Gap_Analysis_V1.0.3.xlsx`), and how each was resolved.

---

## Q1. Ooredoo prepaid: roaming minutes empty in the JSON

**Date resolved:** 2026-11-01

**Issue:** In the new Ooredoo prepaid file
(`data/competitors/ooredoo/prepaid_ooredoo_derived_features_updated.json`), the fields
`roaming_minutes_overall` and `roaming_minutes_coverage_advantage` existed but were empty for all 7 plans.
The prepaid workbook scores roaming minutes (weight 6%) and treats an empty value as 0, so Ooredoo would
have been under-scored.

**Clarification:** The values were missing only in the **JSON file**. The Excel workbook
(`Plan Data` sheet, rows 26–29) has them.

**Resolution:** Filled the JSON from the workbook (both `master_plans` and `ooredoo_plans` lists):

| Plan | `roaming_minutes_overall` | `roaming_minutes_coverage_advantage` | Workbook source |
|---|---|---|---|
| Hala+ OMR 11 | 300 | GCC Roaming | Plan Data!G26, P26 |
| Hala+ OMR 13 | 400 | GCC Roaming | Plan Data!G27, P27 |
| Hala+ OMR 19 | Unlimited | GCC Roaming | Plan Data!G28, P28 |
| Hala+ OMR 26 | Unlimited | GCC Roaming | Plan Data!G29, P29 |

Hala+ OMR 5, Hala+ OMR 8 and Hala OMR 16 left empty: the workbook has 0 minutes / "None" coverage for
these, which matches how an empty value is read.

The previous version of the file is kept as `prepaid_ooredoo_derived_features_updated_backup.json`.

---

## Q2. Ooredoo prepaid: Hala+ 3 and Hala+ 5 Weekly missing from the JSON

**Date resolved:** 2026-11-01

**Issue:** The new Ooredoo prepaid JSON had 7 plans. The prepaid workbook (`Plan Data` sheet, rows 22–29)
uses 8 Ooredoo plans, including **Hala+ 3** and **Hala+ 5 Weekly**, which were not in the JSON. The workbook
compares them with Hayyak 3 and Hayyak 6, so those comparisons could not be scored.

**Resolution:** Added both plans to the JSON (both `master_plans` and `ooredoo_plans`) using the workbook
values. Plan counts updated from 7 to 9.

| Plan (JSON name) | Price | Validity | Local data | Local voice | Tier | Roaming / IDD | Workbook source |
|---|---|---|---|---|---|---|---|
| Hala+ OMR 3 (1 week) | 3 | 7 days | 3 GB | 50 min | 1-Low | None | Plan Data row 22 |
| Hala+ OMR 5 (1 week) | 5 | 7 days | 8 GB | 50 min | 1-Low | None | Plan Data row 24 |

Both plans also exist with identical values in the older file `prepaid_ooredoo_derived_features_updated_old.txt`;
their original `plan_id`s (`8f6858101a54`, `b83ad110e23b`) were reused for traceability.

---

## Q3. Ooredoo prepaid: wrong local voice tier label on Hala+ 5

**Date resolved:** 2026-11-01

**Issue:** In the Ooredoo prepaid JSON, **Hala+ OMR 5** (4 weeks) has `local_voice_minutes: 100` but
`local_voice_minutes_advantage: "1-Low"`. Under the workbook's tier rule (`How It Works` B30–B31), 100 minutes
is **"2-Medium"**, and the workbook shows 2-Medium (`Plan Data` row 23).

Tier rule (prepaid):

| Local voice minutes | Tier |
|---|---|
| < 100 | 1-Low |
| 100 – 249 | 2-Medium |
| 250 + | 3-High |
| Unlimited | 4-Unlimited |

**Decision (option B):** The JSON tier label is **ignored**. The code always derives the tier from
`local_voice_minutes` using the cut-offs above (configurable, default 100 / 250). The JSON was left unchanged.

**Implementation note:** When building the prepaid scoring, compute the tier from minutes and do not read
`local_voice_minutes_advantage`. Add a test that Hala+ OMR 5 (100 min) resolves to 2-Medium.

---

## Q4. Role of the Excel workbooks (guiding principle)

**Date resolved:** 2026-11-01

**Clarification from the business owner:** The Excel workbooks are a **manually built example of the expected
output**, not the data source and not the full plan list.

| Source | Role |
|---|---|
| Excel workbooks | Specification: which parameters and weights, how plans are paired and compared, and how the result is displayed |
| Competitor JSON + Omantel catalogues | The real data that flows through the pipeline |
| HTML report | The output; to be redesigned to follow the Excel's comparison and layout |

**Consequences:**

1. Every plan in the data goes through the pipeline. Plans absent from the Excel (e.g. **Hala OMR 16**,
   90-day data plan) are **kept**. The pairing rules decide their partner; if there is no fair partner, the plan
   is listed under "plans with no fair match", as the Excel does.
2. When Excel and JSON values differ, the **JSON (data) wins**. Value differences are not raised as issues.
   *Refined by Q12:* for the **Omantel** catalogue, the business considers the Excel more accurate, so the
   catalogue is updated from the Excel.
3. ~~The current HTML report parameters/layout are to be replaced by the Excel-style comparison.~~
   **Corrected 2026-11-03:** the Excel defines *how to compare* (parameters, weights, pairing, scoring). The
   **existing business report** (`scripts/report_template.html`, `reports/market_pulse_business_report.html`) keeps its
   layout, sections and plain-English explanations; only its parameters, values and comparison results change to the
   Excel method. The Excel-style page `reports/market_pulse_gap_report.html` was a misreading of this point and is kept
   only as an internal check against the Excel.

---

## Q5. Competitive threat threshold: 10, not 0

**Date resolved:** 2026-11-01

**Issue:** All three workbooks use a threat threshold of **10** (`How It Works` settings). The config had an
uncommitted change to **0**, which makes any negative score a threat.

**Example (postpaid workbook):** Omantel Baqati 22 vs Vodafone BLACK 24, score −7.43 ("Balanced").

| | Threshold 10 | Threshold 0 |
|---|---|---|
| Threat | 0 | 7.43 |
| Risk (exposure ≈ 38) | 0, LOW, not flagged | 2.81, LOW, flagged |

With 0, 5 of the 7 "Balanced" postpaid workbook pairs would carry a threat.

**Decision:** Use **10**.

**Why:**
1. Label and threat stay consistent: a "Balanced" pair (−10..+10) never carries a threat.
2. Scores of a few points are mostly data noise (blanks read as 0, benefit valuations, small price gaps).
3. Fewer, more meaningful warnings.
4. Matches the workbooks (the agreed output specification, see Q4).

The original concern (small competitor advantages hidden) is covered by the new HTML: the pair score,
▼ markers in the gap matrix and "biggest gap" still show them; they just don't raise a threat.

**Changes made:**
- `config/risk_scoring.yaml`: `competitive_threat_threshold: 10` (comment updated).
- `src/market_pulse/config/formula_config.py`: removed the docstring note about recalibration to 0.
  The validator still accepts 0 (`ge=0`) so the value can be tuned later.
- Tests: default-value assertions updated to 10 (`test_formula_config.py`, `test_threat_threshold.py`).

**Follow-up:** When the new scoring is built, make the threshold configurable **per category**
(prepaid / postpaid / HBB), default 10 for each.

---

## Q6. How a blank (not listed) value is scored

**Date resolved:** 2026-11-02

**Issue:** The current code **drops** a parameter when either side is blank and re-scales the remaining weights.
The workbooks instead keep every weight fixed: prepaid/postpaid read a blank as **0**; HBB treats it as
**Neutral** (row scores 0).

**Illustrative example** (Price 50 %, Data 30 %, Roaming minutes 20 %; advantages +20 %, −50 %, Omantel roaming blank vs Ooredoo 300):

| Method | Score | Result |
|---|---|---|
| Drop row and rescale (current code) | −6.25 | Balanced |
| Blank = 0 (prepaid / postpaid workbooks) | −25 | Ooredoo ahead, threat 25 |
| Neutral (HBB workbook) | −5 | Balanced |

**Decision:**

| Category | Blank handling |
|---|---|
| Prepaid | Blank = 0, weight kept |
| Postpaid | Blank = 0, weight kept |
| HBB | Neutral: row scores 0, weight kept. Lower-is-better rows (Price, Installation fee) are **always** Neutral (a missing fee is not a free fee) |

Weights are **never re-scaled** for blanks in the new scoring.

**Safeguard:** The HTML marks every parameter scored from a blank with an **"n/l" (not listed)** marker and shows a
count of n/l rows per pair, so data gaps (like Q1) are visible rather than hidden inside a −100 %.

**Implementation note:** Make the rule a per-category setting (`zero` / `neutral`) in config. The existing
drop-and-rescale path stays untouched for the current reference scoring; the new rule applies to the new
workbook-style scoring.

---

## Q7. How plans are paired: start from Omantel, fixed rules

**Date resolved:** 2026-11-02

**Issue:** The current code is **competitor-centric**: for each competitor plan, the LLM picks the best Omantel
plan. Omantel plans that no competitor picks are never analysed, and the LLM chose pairs the business would not
(e.g. RED 9 → Hayyak Plus 9, Hala+ 19 → Hayyak Plus 18). The workbooks are **Omantel-centric**: each Omantel plan
gets one partner per competitor, chosen by fixed rules.

**Decision:** Follow the workbooks.

1. **Start from Omantel:** every Omantel plan is paired with at most one plan per competitor.
2. **Fixed rules, no LLM** (deterministic and explainable):

   | Category | Rule |
   |---|---|
   | Prepaid | same validity (1 week / 4 weeks …), then nearest price |
   | Postpaid | same contract type (no contract / 12 months), then nearest price |
   | HBB | same technology (Fibre / 5G), then same contract, then nearest download speed (price if speed not given) |

   Example (prepaid workbook): Hayyak 3 → Hala+ 3; Hayyak 6 → Hala+ 5 Weekly; Hayyak 8 → Hala+ 8.

3. **Manual overrides** in config (like the workbook's yellow dropdowns), so the business can correct any pair,
   e.g. `Hayyak 21 → Hala+ 19`. An override always wins over the rule.
4. **No fair match:** Omantel plans with no fair partner, and competitor plans that no Omantel plan was paired with
   (e.g. Hala OMR 16, 90-day data plan), are listed in a "no fair match" section of the HTML. Nothing is dropped silently.

**Still to settle (detail):** whether one competitor plan may partner two Omantel plans (the HBB workbook allows it,
prepaid/postpaid appear one-to-one), tie-break when two rivals are equally close in price, and how far apart in
price/validity a pair may be before it counts as "no fair match".

**Implementation note:** Add as a new pairing mode alongside the existing Step 3 matcher (which stays for the
current reference path). Golden test: the rules reproduce the workbook pairs.

---

## Q8. One competitor plan may partner more than one Omantel plan

**Date resolved:** 2026-11-02

**Issue:** When two Omantel plans have the same closest competitor plan, should that competitor plan be usable
only once (one-to-one) or shared? The HBB workbook allows sharing; the prepaid/postpaid workbook pairs look
one-to-one.

**Illustrative example:** Hayyak 13 and Hayyak 16 both have Hala+ 13 as a close partner. One-to-one would force
Hayyak 16 onto Hala+ 19 (or leave it unpaired if Ooredoo runs out of plans); sharing lets both compare with Hala+ 13.

**Decision (option B):** **Sharing allowed, for all three categories.** Each Omantel plan simply takes its own
nearest partner under the Q7 rules, regardless of whether another Omantel plan already uses it.

**Why:** every Omantel plan gets its honest closest partner; no plan is left out because a partner was "used up";
one rule for all categories. A shared pair that looks wrong is fixed with the manual override list (Q7).

**Caveat / follow-up:** with sharing, a few prepaid/postpaid pairs may differ from the workbook pairs. When built,
compare the generated pairs with every workbook pair and report the differences for business review.

---

## Q9. Tie-break when two competitor plans are equally close in price

**Date resolved:** 2026-11-02

**Issue:** The nearest-price rule (Q7) needs a tie-breaker when two competitor plans are the same distance away.

**Illustrative example:** Hayyak 16 (16 OMR) — Hala+ 13 (13 OMR, 3 cheaper) vs Hala+ 19 (19 OMR, 3 dearer).

**Options considered:** A) cheaper plan wins; B) dearer plan wins; C) closer on a second parameter (data / speed).
The prepaid workbook appears to use A, the postpaid workbook appears to lean to B.

**Decision (option A):** **The cheaper competitor plan wins, for all three categories.**
In the example, Hayyak 16 is paired with Hala+ 13.

**Why:** customers leaving for a cheaper offer is the main competitive risk, so that is the most useful
comparison; one simple, explainable rule; ties are rare and any disagreement is fixed with the manual override list (Q7).

**Follow-up:** when built, compare the generated pairs with the workbook pairs (together with Q8) and report differences.

---

## Q10. When a partner is too far away: "no fair match" limits

**Date resolved:** 2026-11-02

**Issue:** The nearest plan can still be a poor comparison. A line is needed for "no fair match".

**Examples:**
- Hayyak 15 (15 OMR, 84 days) vs Hala OMR 16 (16 OMR, 90 days): is 84 days the same validity as 90?
- Baiti Fibre 1 Gbps (~100 OMR) vs Ooredoo Fibre 1 Gbps no-contract (250 OMR): 2.5× the price.

**Decision:** two limits, both configurable.

1. **Validity groups (prepaid):** plans are "same validity" when in the same group.

   | Group | Validity |
   |---|---|
   | Weekly | up to 10 days |
   | Monthly | 11 – 45 days |
   | Long | more than 45 days |

   Hayyak 15 (84 days) and Hala OMR 16 (90 days) are both "Long" and may be paired.
   Postpaid (contract type) and HBB (technology, contract) already use their own groups (Q7).

2. **Price limit:** the partner's price must be within **±30 %** of the Omantel plan's price; otherwise the
   Omantel plan has no fair partner from that competitor and is listed under "no fair match".

   | Pair | Price difference | Result |
   |---|---|---|
   | Hayyak 21 (21) vs Hala+ 26 (26) — workbook pair | +24 % | fair match |
   | Hayyak 6 (6) vs Hala+ 5 Weekly (5) — workbook pair | −17 % | fair match |
   | Baiti 1 Gbps (~100) vs Ooredoo 1 Gbps no-contract (250) | +150 % | no fair match |

**Order of rules:** same group (validity / contract / technology) → within ±30 % price → nearest price (or speed for
HBB) → tie: cheaper wins (Q9). Manual overrides (Q7) bypass all limits.

**Follow-up:** when built, check every workbook pair against both limits and report any that fall outside.

---

## Q11. Exposure is measured within the same category

**Date resolved:** 2026-11-02

**Issue:** Exposure (0–100) = 60 % × customers ÷ biggest plan's customers + 40 % × revenue ÷ biggest plan's revenue.
The workbooks take "biggest plan" **within the same category**; the current code takes the biggest product in the
**whole performance file** (prepaid and postpaid mixed).

**Effect today:**

| Plan | Workbook (same category) | Current code (whole file) |
|---|---|---|
| Hayyak 5 (prepaid) | 100 | 84.95 (revenue divided by a postpaid plan's revenue) |
| Baqati 11 (postpaid) | 100 | 61.65 (customers divided by a prepaid plan's customers) |

Mixing categories lowers exposure, and therefore risk, across the board.

**Decision:** Measure exposure **within the same category**: prepaid vs prepaid, postpaid vs postpaid, HBB vs HBB.
The 60 % customers / 40 % revenue weights are unchanged.

**HBB:** no usage data yet → exposure and risk show **"n/a"**; the threat (score gap) is still shown, as in the
HBB workbook. HBB usage data must be kept separate from mobile data (own file or clearly tagged rows).

**Implementation note:** the "biggest plan" maximum is computed per category in Step 5. Add a test that the biggest
plan in each category scores 100.

---

## Q12. Omantel prepaid catalogue updated from the Excel (coverage + minutes columns)

**Date resolved:** 2026-11-02

**Issue:** The prepaid workbook scores three coverage parameters (International Calling Coverage, Roaming Voice
Coverage, Roaming Data Coverage) and uses international and local voice minutes. The Omantel catalogue
(`data/omantel/PREPAID_PRODUCT_CATALOG.csv`) had no coverage columns.

**Decision:** The business considers the Excel almost fully correct, so the Omantel catalogue is **updated from the
Excel** (`Plan Data` sheet, rows 5–14), adding new columns where needed. (This refines Q4 for the Omantel catalogue.)

**Plan mapping (Excel → catalogue `product_id`):**

| Excel plan | Catalogue product | product_id |
|---|---|---|
| Hayyak 3 | Hayyak Plus 3 | USG_1171440 |
| Hayyak 5 | Hayyak Plus 5 | USG_1171450 |
| Hayyak 6 | Hayyak Plus 6 | USG_1171460 |
| Hayyak Unlimited Voice | Hayyak Voice Only | USG_1121350 |
| Hayyak 8 | Hayyak Plus 8 | USG_1171470 |
| Hayyak 11 | Hayyak Plus 11 | USG_1171480 |
| Hayyak 13 | Hayyak Plus 13 | USG_1171490 |
| Hayyak 15 | Hayyak Long Validity - 12 weeks | USG_1170860 |
| Hayyak 16 | Hayyak Plus 16 | USG_1171500 |
| Hayyak 21 | Hayyak Plus 21 | USG_1171510 |

**New columns added** (filled for the 10 plans above; blank for all other catalogue rows):

| Column | Excel source | Values |
|---|---|---|
| `intl_voice_minutes` | H "International voice minutes" | 35 … 650 (the plan's flexi minutes); Voice Only = 0 |
| `local_voice_minutes` | K "Local voice minutes" | 35 … 650; Voice Only = "Unlimited" |
| `idd_minutes_coverage` | N | "IDD minutes to IBP" for all 10 |
| `roaming_minutes_coverage` | P | "GCC Roaming" for all 10 |
| `roaming_data_coverage` | R | "None" for all 10 |

**Existing values changed** (Excel wins):

| Plan | Field | Before | After |
|---|---|---|---|
| Hayyak Plus 3 | `data` / `unit_in_mb` | 1.5 GB / 1536 | **2.5 GB / 2560** |
| Hayyak Long Validity - 12 weeks | `data` / `unit_in_mb` | 9 GB / 9216 | **25 GB / 25600** |

All other Excel values (price, validity, social data, roaming minutes) already matched the catalogue.
Nothing else in the file changed. Backup: `data/omantel/PREPAID_PRODUCT_CATALOG_backup.csv`.

**Points to watch:**
- Excel shows Roaming Data Coverage "None" for Hayyak Plus 8–21, although the catalogue lists a GCC Roaming Pass
  (1–2 GB, column `gcc_roaming_data_gb`, left unchanged). Kept as per Excel; may need business confirmation later.
- Coverage ranks (IBP 1, GCC 1, …) are derived in code from these texts using the Excel lookup tables (as Q3 does for tiers).
- Catalogue plans not in the Excel have blank coverage columns, read as "None" / 0 under Q6.

---

## Q13. Omantel postpaid catalogue updated from the Excel

**Date resolved:** 2026-11-02

**Issue:** The Omantel postpaid catalogue (`data/omantel/POSTPAID_PRODUCT_CATALOG.csv`) showed **0 voice minutes** for
Baqati 14–38 (the Excel has Unlimited; about −23 points per pair), lacked most workbook parameters (bonus data,
IDD split, roaming minutes, rollover, SMS, gift value), and did not contain **Baqati Al Ufuq** at all.

**Decision:** Update the catalogue from the Excel (same approach as Q12). Source: sheet
**"Postpaid ATL Plans Unified"** (the as-listed values; the "Plan Data" sheet only derives ranks/scores from it,
which the code will do itself, as in Q3).

**Plan mapping:**

| Excel plan | Catalogue product | product_id |
|---|---|---|
| Baqati 11 | baqati 11-no contract | USG_1274460 |
| Baqati 14 | baqati 14-12 months | USG_1274470 |
| Baqati 18 | baqati 18-12 months | USG_1274480 |
| Baqati 22 | baqati 22-12 months | USG_1274490 |
| Baqati 28 | baqati 28-12 months | USG_1274500 |
| Baqati 38 | baqati 38-12 months | USG_1274510 |
| Baqati Al Ufuq | **new row:** baqati al ufuq-12 months | `EXCEL_BAQATI_AL_UFUQ` (placeholder) |

**Existing columns changed** (same meaning as the Excel; "Unlimited" uses the loader's existing sentinels):

| Column | Change |
|---|---|
| `units_minutes` | Baqati 14/18/22/28/38: **0 → 999999 (Unlimited)** |
| `gcc_roaming_data_gb` | filled: 20 / 24 / 30 / 50 / 75 / 100 (GCC data, included in local data) |
| `intl_roaming_data_gb` | filled: 0 / 1 / 3 / 6 / 7 / 10 |

Price, local data (`unit_in_mb`) and contract already matched the Excel for all 6 existing plans.

**New columns added** (filled for the 7 Baqati plans; blank for add-ons):
`contract`, `total_data_gb`, `local_data_gb`, `bonus_data_gb`, `local_voice_minutes`, `idd_ibp_minutes`,
`idd_gcc_minutes`, `idd_global_minutes`, `idd_global_coverage`, `roaming_minutes`, `roam_like_home`, `local_sms`,
`data_rollover`, `gift_card_value`, `other_benefits`. Excel "Not listed" is written as blank (read as 0 under Q6).

| Plan | Price | Local / Bonus / Total GB | Voice | IDD global min (coverage) | Roaming min | Rollover | Gift value |
|---|---|---|---|---|---|---|---|
| Baqati 11 | 11 | 20 / 0 / 20 | 1000 | 25 (72 countries) | 0 | Paid add-on (OMR 2/month) | 0 |
| Baqati 14 | 14 | 24 / 6 / 31 | Unlimited | 50 (72) | 10 | Yes | 1 |
| Baqati 18 | 18 | 30 / 10 / 43 | Unlimited | 75 (72) | 25 | Yes | 1 |
| Baqati 22 | 22 | 50 / 20 / 76 | Unlimited | 100 (72) | 50 | Yes | 2 |
| Baqati 28 | 28 | 75 / 20 / 102 | Unlimited | 200 (72) | 75 | Yes | 3 |
| Baqati 38 | 38 | 100 / 50 / 160 | Unlimited | 300 (72) | 100 | Yes | 4 |
| Baqati Al Ufuq | 99 | Unlimited / 0 / Unlimited | Unlimited | 500 (72) | 500 | — | 0 |

Local SMS: "Pay-per-use (9 Bz/SMS)" for Baqati 11–38, "Unlimited" for Al Ufuq. Roam Like Home: not listed for any Omantel plan.

**Verified:** only the 6 Baqati rows changed and one row was added; the pipeline's own Omantel loader now reads
Baqati 14–38 as unlimited voice and Al Ufuq as unlimited data / voice / SMS. Omantel normalisation tests pass.
Backup: `data/omantel/POSTPAID_PRODUCT_CATALOG_backup.csv`.

**Points to watch:**
- **Al Ufuq `product_id` is a placeholder** (`EXCEL_BAQATI_AL_UFUQ`). The real product ID is needed to link
  performance data (customers / revenue); until then its exposure and risk show "n/a".
- `other_benefits` keeps the Excel gift-box text. Its OMR value ("Non-telco benefits", 5 % weight) comes from the
  Excel's Benefit Values table, which is a separate open item (benefit valuation table).

---

## Q14. Omantel HBB catalogue updated from the Excel

**Date resolved:** 2026-11-02

**Issue:** The Omantel HBB catalogue (`data/hbb/omantel_HBB.csv`) was missing 7 of the 12 scored HBB parameters
(upload speed, fixed-line minutes, international call discount, free Wi-Fi mesh, entertainment, loyalty points,
installation fee), and did not contain the Hayyak Baiti 5G Prepaid plan.

**Decision:** Update the catalogue from the Excel (same approach as Q12/Q13). Source: sheet **"HBB Plans Unified"**
(14 Omantel plans, checked 26-Oct-2026, prices ex-VAT).

**HBB-specific rule:** in this Excel, **"Not listed" means unknown, not zero**. The text "Not listed" /
"Not confirmed" is therefore **kept as text** (not blanked), so the Neutral rule (Q6) can recognise it.
Rows not in the Excel get `[NULL]` in the new columns, matching the file's existing convention.

**Plan mapping (Excel short ID → catalogue `ID`):**

| Excel plan | Catalogue product | ID |
|---|---|---|
| Baiti Fibre 100M 12M | 100 Mbps Premium - 27 RO | 1 |
| Baiti Fibre 200M 12M | 200 Mbps Premium | 3 |
| Baiti Fibre 350M 12M | 350 Mbps Premium | 5 |
| Baiti Fibre 500M 12M | 500 Mbps Premium | 7 |
| Baiti Fibre 1G 12M | 1 Gbps Premium - 12 Months | 10 |
| Baiti Fibre 200M 24M | 200 Mbps - 28 OMR - 24 Months | 4 |
| Baiti Fibre 400M 24M | 400 Mbps Premium - 30 RO | 6 |
| Baiti Fibre 700M 24M | 700 Mbps Premium - 35 RO | 8 |
| Baiti Fibre 1G 24M | 1 Gbps Premium - 40 RO - 24 Months | 9 |
| Baiti Fibre 2G 24M | 2 Gbps Premium - 100 RO - 24 Months | 11 |
| Baiti 5G 50M | Wireless 50Mbps - 26 OMR | 16 |
| Baiti 5G 100M | Wireless Unlimited 100Mbps - 30 OMR | 13 |
| Baiti 5G 200M | Wireless Unlimited 200Mbps - 35 OMR | 14 |
| Hayyak Baiti 5G Prepaid 100M | **new row:** Hayyak Baiti 5G Prepaid - 100 Mbps | 51 |

**Existing values changed** (Excel wins):

| Plan | Field | Before | After | Excel note |
|---|---|---|---|---|
| Wireless 50Mbps - 26 OMR | `Contract_Duration` | 12 Months | **24 Months** | |
| Wireless 50Mbps - 26 OMR | `Data_Type` | Unlimited | **500 GB** | "Card specifies 500 GB despite generic unlimited headline" |

Price, download speed, contract and data matched the Excel for all other 12 existing plans.

**New row:** Hayyak Baiti 5G Prepaid - 100 Mbps: 5G, 100 Mbps, 35 OMR per 30 days, contract "Prepaid", 1000 GB,
Status 1. `Product_ID` unknown (`[NULL]`).

**New columns added:** `Excel_Plan_ID`, `Upload_Mbps`, `Fixed_Line_Minutes`, `Intl_Call_Discount_Pct`,
`Free_WiFi_Mesh`, `Entertainment`, `Entertainment_Count`, `Loyalty_Programme`, `Loyalty_Points`,
`Installation_Fee_OMR`, `Data_Quality_Flag`, `Source_Notes`.

| Plan | Upload | Fixed-line min | Intl discount % | Mesh | Ent. count | Loyalty (Makasib) | Install fee |
|---|---|---|---|---|---|---|---|
| Fibre 100M 12M | 25 | 500 | 15 | No | 0 | 280 | 15 |
| Fibre 200M 12M | 50 | 500 | 15 | No | 1 | 300 | 15 |
| Fibre 350M 12M | 87 | Free (qty unstated) | 20 | No | 1 | 350 | 15 |
| Fibre 500M 12M | 125 | Free (qty unstated) | 20 | No | 1 | 400 | 15 |
| Fibre 1G 12M | 256 | Free (qty unstated) | 40 | Yes | 1 | 1000 | 15 |
| Fibre 200M 24M | 50 | 500 | 15 | Not confirmed | 0 | 280 | 15 |
| Fibre 400M 24M | 100 | 500 | 15 | No | 1 | 300 | 15 |
| Fibre 700M 24M | 200 | Free (qty unstated) | 20 | No | 1 | Not listed | 15 |
| Fibre 1G 24M | 265 | Free (qty unstated) | 25 | No | 1 | 400 | 15 |
| Fibre 2G 24M | 512 | Free (qty unstated) | 40 | Yes | 1 | 1000 | 15 |
| 5G 50M | 6 | Not listed | Not listed | Not confirmed | 0 | Not listed | 15 |
| 5G 100M | 15 | Not listed | Not listed | No | 1 | 300 | 15 |
| 5G 200M | 50 | Not listed | Not listed | No | 1 | 350 | 15 |
| 5G Prepaid 100M | 25 | Not listed | Not listed | Not confirmed | 0 | Not listed | Not listed |

**Verified:** only the 5G 50M row changed in its original columns and one row was added; CRLF line endings and
the file's "no newline at end" format were preserved. Backup: `data/hbb/omantel_HBB_backup.csv`.

**Points to watch:**
- The Excel's `Data-quality flag` / `Source_Notes` record known doubts, kept in the catalogue for reference, e.g.
  Fibre 12-month plans: "12-month card vs 24-month terms for new customers"; 5G installation fee is outdoor-only.
- **Home Fiber Medium** (ID 12, active) is not in the Excel; its new columns are `[NULL]`. Scope to be confirmed.
- No pipeline code reads the HBB catalogue yet (HBB is a new category); these columns are the input for that work.

---

## Q15. Vodafone files rebuilt in the new format, filled from the Excel

**Date resolved:** 2026-11-03

**Issue:** The Vodafone ATL data was only in the old format (`prepaid_vodafone_v1.txt`, `postpaid_vodafone_v1.txt`)
and lacked most workbook parameters (e.g. no roaming for RED 7–20; RED 25 roaming 4 GB vs 34 GB in the Excel).
No normalized Vodafone HBB file existed (only raw `data/hbb/ATL_Vodafone_HBB.txt`).

**Decision:** Same approach as Ooredoo (Q1–Q2) and Omantel (Q12–Q14): build Vodafone files in the **same format as
the new Ooredoo files**, take plan values from the Excel where the Excel has the plan, and keep everything else
from the old files.

**New files** (`data/competitors/vodafone/`; the old `*_v1.txt` files are kept unchanged as the backup, and the
`*_btl*` files are BTL and untouched):

| File | Plans | Source |
|---|---|---|
| `prepaid_vodafone_derived_features_updated.json` | 13 master + 2 add-ons | RED 5–25 from Excel `Plan Data`; RED Data / Voice and add-ons converted from v1 |
| `postpaid_vodafone_derived_features_updated.json` | 5 basic + 12 add-ons | BLACK 12–36 from Excel `Postpaid ATL Plans Unified`; add-ons converted from v1 |
| `home_internet_vodafone_derived_features_updated.json` | 3 basic | Makani 24/29/34 from Excel `HBB Plans Unified`; plan IDs and benefits from the raw file |

All `plan_id`s are kept from the old files. Both mobile files pass the API's payload-shape check.

**Prepaid (RED 5–25), values from the Excel:**

| Plan | Local / dedicated GB | Local voice | Flexi + intl min | IDD coverage | Roaming min | Roaming GB | Roaming coverage |
|---|---|---|---|---|---|---|---|
| RED 5 | 6 / 0 | 120 | 30 | IBP + Philippines | — | — | None |
| RED 7 | 8 / 2 | 150 | 50 | IBP + Philippines | 10 | 1 | Global |
| RED 9 | 10 / 6 | 200 | 100 | IBP + Philippines | 60 | 5 | Global |
| RED 13 | 15 / 15 | 350 | 150 | IBP + Philippines | 100 | 10 | Global |
| RED 17 | 20 / 24 | Unlimited | 300 + 60 | Global | 150 | 15 | Global |
| RED 20 | 30 / 30 | Unlimited | 500 + 100 | Global | 200 | 20 | Global |
| RED 25 | 40 / 40 | Unlimited | 600 + 200 | Global | 300 | **34** (was 4) | Global |

Dedicated data = social + entertainment data. The Excel's "International voice minutes" equals flexi + intl minutes,
so the split from v1 is kept (`flexi_minutes`, `intl_minutes`). Vodafone roaming is worldwide, so roaming data is in
`intl_roaming_data_gb` (Ooredoo's is in `gcc_roaming_data_gb`); the scoring reads whichever is present.

**Postpaid (BLACK 12–36), values from the Excel:** contract "12-months", local / GCC / bonus / total data,
international roaming GB, local voice, IDD IBP / GCC / global minutes, IDD coverage "Global", Roam Like Home
"Internet and voice", SMS (Unlimited except BLACK 12), data rollover "Yes", gift card value 0. Three fields not in the
Ooredoo postpaid format were added because the Excel scores them: `idd_global_minutes`, `local_sms`, `data_rollover`.

**Removed: the 5 no-contract BLACK plans** (BLACK 12/16/20/24/36 without "Contract"). The Excel states
"Vodafone has no no-contract plan" (`Key Findings`, `How It Works`). They remain in `postpaid_vodafone_v1.txt` and can be
restored if needed. The contract plans are renamed from "BLACK 12 Contract" to "BLACK 12" etc., as in the Excel.

**Add-on correction:** the old file repeated pack minutes as both voice and international minutes. International
Zone 1–4 are now international-calling packs (`idd_global_minutes` only); Worldwide (3 days) is a roaming pack
(1 GB roaming data, 15 roaming minutes). Add-ons keep `validity_days`.

**HBB (Makani 24 / 29 / 34):** 5G FWA, 12 months, data 500 / 900 / Unlimited, installation fee 0 (plug & play),
entertainment 0, loyalty programme "Wafi Rewards" (points not listed). Download / upload speed, fixed-line minutes,
call discount, mesh and loyalty points are **not listed** by Vodafone, so they are left empty (Neutral rule, Q6).

**Points to watch:**
- Excel notes on Makani: "Uncapped 5G, no numeric speed"; Makani 34 "Unlimited with 1 TB fair-use in terms".
- The Excel counts BLACK 16–36 flexi minutes as both IDD IBP and IDD GCC (same pool, Flexi covers GCC). Kept as per Excel.
- When submitting Vodafone ATL runs, use the new `*_derived_features_updated.json` files (not `*_v1.txt`).

---

## Q16. Ooredoo postpaid and HBB files filled from the Excel

**Date resolved:** 2026-11-03

**Issue:** The Ooredoo postpaid and HBB JSON files differed from the Excel (e.g. O Plus 15 local data 10 vs 24 GB;
no IDD global minutes, SMS or rollover; HBB entertainment counts lower than the Excel) and the HBB file lacked the
three Ooredoo 4G plans.

**Decision:** Same approach as Q12–Q15, with one safeguard:

- Where the Excel **has a value**, the Excel wins.
- Where the Excel says **"Not listed"** but the JSON has a value, the **JSON value is kept** (not erased) and listed
  below for a business decision. Erasing them would silently count them as 0 against Ooredoo (Q6).

Sources: postpaid `Postpaid ATL Plans Unified` (14 Ooredoo plans); HBB `HBB Plans Unified` (13 Ooredoo plans).
Backups: `postpaid_ooredoo_derived_features_updated_backup_2026-11-03.json` and
`home_internet_ooredoo_derived_features_updated_backup.json` (the older `*_backup.json` for postpaid is the October version).

**Postpaid — main changes** (all 14 Excel plans matched by name; prices identical):

| Change | Plans |
|---|---|
| `local_data_gb` corrected / filled | O Plus 15 **10 → 24**, O Plus 30 **30 → 70**; filled for O 30, O 50, O 100, O Plus 50, O Plus 100 |
| `total_data_gb` corrected | O 30 **108 → 78** |
| `bonus_data_gb` filled | O Plus 30: 30 |
| `gcc_roaming_data_gb` filled | all 14 (equal to local data; GCC use included) |
| `idd_ibp_minutes` corrected | O Plus 50 **500 → 1000** |
| `intl_gcc_minutes` filled | O Plus 20: 500, O Plus 100: 1000 |
| **new** `idd_global_minutes` | all 14 (20 … 1000) |
| `intl_global_coverage` | O Plus series "110 countries" → **"100+ countries"** |
| `roaming_like_home` | O Plus 15 "Internet and voice" → **"Flexi internet"** |
| **new** `data_rollover` | O Plus series: "Yes" (O Plus 10: "Paid add-on (OMR 2/month)") |
| **new** `local_sms` | added (Excel: not listed for all Ooredoo plans) |

**Shahry 30 OMR** is not in the Excel and is left unchanged (new fields empty).

**HBB — main changes** (10 Excel plans matched to the JSON by technology / speed / contract; prices identical):

| Change | Plans |
|---|---|
| `entertainment_count` raised (Excel counts Himam and Go Play) | e.g. Fibre 800M 3 → 4, Fibre 100M 0 → 1, 5G 25 0 → 2, 5G 28 1 → 3, 5G 35 2 → 4 |
| **new** `entertainment_services` (text as listed) | all 10, e.g. "STARZPLAY; OSN; beIN STREAM; Himam" |
| `free_wifi_mesh` | Fibre 100M: empty → "No" |
| `loyalty_program` | "Nojoom" (was empty for fibre, "Nojoom Loyalty" for 5G) |
| **new** `excel_plan_id` | Excel short ID for traceability |
| **3 plans added** | Manzili 4G - OMR 25 (4G, 12 months, 30 Mbps, 600 GB, install 10); Manzili 4G Prepaid - 5 GB (9 OMR, 10 Mbps); Manzili 4G Prepaid - 75 GB (23 OMR, 10 Mbps). New `plan_id`s generated from the names. |

The 4 **no-contract fibre plans** (20M / 100M / 300M / 1G at 35 / 75 / 100 / 250 OMR) are not in the Excel but the Excel
does not say they don't exist (unlike Vodafone, Q15), so they are **kept** (Q4); the pairing rules (Q10, ±30 % price)
decide whether they get a partner.

**Kept — JSON has a value, Excel says "Not listed" (decision pending, see Q17):**

| File | Plans | Field | JSON value kept |
|---|---|---|---|
| Postpaid | O 10, O 15 | `idd_ibp_minutes` | 500 |
| Postpaid | O 10 | `intl_global_coverage` | 110 countries |
| Postpaid | O 10 / 15 / 20 / 25 / 30 / 50 / 100 | `gift_card_value` | 1 / 1 / 2 / 3 / 4 / 5 / 6 |
| Postpaid | O 25 / 30 / 50 / 100 | `intl_gcc_minutes` | 1000 |
| HBB | Fibre 400M 24M, Fibre 800M 24M | `data_allowance` | Unlimited |

**Verified:** postpaid file passes the API payload check; `basic_plans` and `ooredoo_plans` lists are identical in both files.

---

## Q17. JSON values kept where the Excel says "Not listed"

**Date resolved:** 2026-11-03

**Issue:** In 16 places (listed in Q16) the Ooredoo JSON has a value but the Excel says "Not listed": gift card value
on the no-contract O 10–100 plans, IBP minutes on O 10 / O 15, GCC minutes on O 25–100, IDD coverage on O 10, and
"Unlimited" data on HBB Fibre 400M / 800M (24 months). Because blanks count as 0 (Q6), erasing them would hand Omantel
points it may not deserve (e.g. −100 % on gift cards for every no-contract O plan).

**Decision (option A):** **Keep the JSON values.** The crawler found them on Ooredoo's site; the Excel most likely
did not record them.

**General rule (applies to all future Excel → data updates):** the Excel overrides a value only when it **has** a
value. "Not listed" in the Excel never erases a value that the data already has.

**Follow-up:** if the business later confirms that any of these benefits are not actually offered, clear that field
in the JSON and record it here.

---

## Q18. OMR value of postpaid non-telco benefits: `config/benefit_values.yaml`

**Date resolved:** 2026-11-03

**Issue:** The postpaid workbook scores "Non-telco benefits" (5 % weight) as the monthly OMR value of gift cards,
vouchers and free subscriptions. Each benefit needs an OMR value; the workbook computes them on its
"Benefit Values" sheet.

**Decision:** Copy the "Benefit Values" sheet into an editable config file, **`config/benefit_values.yaml`**. The code
computes each plan's value from it, exactly as the workbook does.

**What the file contains** (generated from the workbook, not typed by hand):

| Section | Content |
|---|---|
| `shares` | cash / voucher **1.0**, "X OMR" purchase discount **0.5**, subscription % discount **0.5** |
| `levels` | Strong from **4**, Good from **2.5** OMR/month (label only) |
| `retail_prices_omr` | OSN+ **3.2**, STARZPLAY **4.2**, Shahid VIP **2.99**; YouTube Premium, Omantel Entertainer, TOD Mobile, Yango / Otaxi **null** (price not found yet, counts as 0) |
| `plans` | every option per plan (Omantel Baqati 11–Al Ufuq with `product_id`, Vodafone BLACK 12–36, Ooredoo O / O Plus), with type, face value / discount % / service and the number of `picks` allowed |

**Value rules:** cash = face × 1.0; purchase discount = face × 0.5; free subscription = retail price;
subscription % discount = % × price × 0.5; free subscription + voucher = price + face × 1.0; not valued = 0.
The plan counts its `picks` most valuable options (Omantel Baqati 14/18: 1 pick; Baqati 22–38: 2 picks;
Vodafone / Ooredoo O Plus: 1 pick; Baqati 11 and Al Ufuq: 0).

**Examples:** Baqati 22 = Shahid VIP free (2.99) + App purchase 2 OMR discount (1.00) = **3.99**;
Vodafone BLACK 24 = OSN+ free (**3.20**); Ooredoo O Plus 25 = STARZPLAY free instead of the gift card (**4.20**).

**Verified:** recomputing every plan from the YAML reproduces the workbook's monthly value for all 19 workbook plans.

**Q17 addition:** the workbook gives the no-contract **O 10 – O 100** plans 0 picks (their gift cards are "Not listed"
there). Under Q17 their JSON gift cards are kept, so the YAML gives each **1 pick: gift card 1 / 1 / 2 / 3 / 4 / 5 / 6 OMR**,
marked with a comment and the original workbook value (0), so the block can be removed if the business confirms otherwise.

**Points to watch:**
- **Unpriced services** (YouTube Premium, Omantel Entertainer, TOD Mobile, Yango / Otaxi subscription) count as 0, so
  Omantel's gift box may be **undervalued**. Entering their prices in `retail_prices_omr` fixes this, with no code change.
- Shahid VIP 2.99: the workbook notes the same source page also says 1.99; to be confirmed.
- Deliberately not valued (workbook note): Vodafone Musafir (scored under roaming), Ooredoo O Plus 100 RO 200 device
  voucher (one-off), Omantel Al Ufuq VIP benefits.

---

## Q19–Q23. Remaining open points, decided on best judgment

**Date resolved:** 2026-11-03. The business owner asked for these to be decided on best judgment so the report can be
built; each can be revisited.

### Q19. Baqati Al Ufuq product ID
**Decision:** keep the placeholder `EXCEL_BAQATI_AL_UFUQ`. The plan is **scored** (threat shown), but it has no
performance data, so its exposure and risk show **"n/a"** (same behaviour as HBB without usage data). Replace the
placeholder with the real product ID when known; nothing else needs to change.

### Q20. Home Fiber Medium (HBB)
**Decision:** **excluded** from the ATL HBB analysis. It is active in the catalogue but not among the 14 advertised
Omantel plans the Excel author found on the website (checked 26-Oct-2026), and ATL analysis compares advertised plans.
Rule: Omantel HBB ATL scope = catalogue rows with an `Excel_Plan_ID` (the advertised plans). The row stays in the
catalogue unchanged.

### Q21. Hayyak GCC roaming data
**Issue:** the Excel shows Roaming Data Coverage "None" for Hayyak Plus 8–21 but counts the 20–30 roaming minutes from
the same "GCC Roaming Pass (1–2 GB + 20–30 min)", and it counts Ooredoo's GCC data as roaming data.
**Decision:** count the pass consistently. Roaming data = the catalogue's `gcc_roaming_data_gb` (1–2 GB), and
`roaming_data_coverage` set to **"GCC Roaming"** for Hayyak Plus 8, 11, 13, 16, 21 in
`data/omantel/PREPAID_PRODUCT_CATALOG.csv` (5 cells changed). This refines Q12's "points to watch".
**Scoring rule:** roaming data GB = `intl_roaming_data_gb` if present, else `gcc_roaming_data_gb` (Vodafone's roaming is
worldwide, Ooredoo's and Omantel's is GCC; the coverage rank tells them apart).

### Q22. Loyalty point value (HBB)
**Decision:** one Makasib point = one Nojoom point = one Wafi point (multiplier **1** each, the Excel default). Kept as
editable settings; no evidence yet that the programmes differ in value. Weight is only 3 %.

### Q23. Unpriced gift-box services (postpaid)
**Decision:** keep **null (counts as 0)** for YouTube Premium, Omantel Entertainer, TOD Mobile and Yango / Otaxi, as the
Excel does, rather than guessing prices. This is conservative (it may undervalue Omantel's gift box). The HTML marks
affected plans "some options unpriced — value may be higher". Prices can be added in `config/benefit_values.yaml`.

### Q24. Pairing also requires the same product type
**Decision:** before the Q7 / Q10 rules, plans are grouped by product type, so a combo plan is only paired with a combo
plan, a data-only plan with a data-only plan and a voice-only plan with a voice-only plan (e.g. Hayyak Voice Only ↔
RED Voice 7, not ↔ a Hala+ combo). Prevents nonsense pairs such as a 150 GB data-only bundle vs a Hala+ combo.
HBB uses technology instead (Q7).

### Q25. Omantel plans in scope (mobile)
**Decision:** Omantel prepaid scope = catalogue rows that are **active, ATL, Master** plans; Omantel postpaid scope =
**MAIN_PLAN** rows (Baqati 11–38 and Al Ufuq). Add-ons are not paired (the workbooks compare main plans only).
Competitor scope = the competitor's main plans (`master_plans` / `basic_plans`); add-ons are listed, not paired.

### Q26. Omantel prepaid plans not in the Excel: coverage / minutes derived
**Issue:** 14 active ATL Omantel prepaid plans are not in the Excel (e.g. Hayyak Plus 9 / 12 / 18, Hayyak Flex 5,
Hayyak 5 OR, Tourist plans, data-only bundles). Their new Q12 columns were empty, so under Q6 they scored 0 international
minutes and no coverage, which is unfair to Omantel.
**Decision:** derive them from the catalogue's own columns, following the pattern of the Excel's 10 Hayyak plans:
`local_voice_minutes` = `min` (else `min_flex`; 999999 = Unlimited); `intl_voice_minutes` = `min_flex` + `idd`
(only flexi minutes reach IBP); `idd_minutes_coverage` = "IDD minutes to IBP" if international minutes > 0 else "None";
`roaming_minutes_coverage` = "GCC Roaming" for combo / voice plans (the Excel gives it to every Hayyak combo / voice
plan) else "None"; `roaming_data_coverage` = "GCC Roaming" if `gcc_roaming_data_gb` > 0 else "None".
Backup: `data/omantel/PREPAID_PRODUCT_CATALOG_backup_2026-11-03.csv`.

### Pairing notes from the build
- The Q7–Q10 / Q24 rules reproduce **35 of 41** workbook pairs (all 16 HBB pairs, incl. the Baiti 2G 24M ↔ Ooredoo 1G
  12M contract fallback, and Baqati 11 ↔ BLACK 12 via the contract fallback). The 6 differences follow from the approved
  rules: Hayyak 16 → Hala+ 13, Baqati 14 → BLACK 12, Baqati 18 → BLACK 16, Baqati 22 → BLACK 20 (tie → cheaper, Q9);
  Hayyak 21 → Hala+ 19, Baqati 22 → O Plus 20 (nearest price). Any of them can be switched back with a manual override
  (`config/gap_workbook.yaml`, Q7).
- **Q10 vs Q24:** Hayyak Long Validity - 12 weeks (combo, 84 days) is not paired with Hala OMR 16 (data-only, 90 days),
  because Q24 requires the same product type. Q24 takes precedence; the Q10 example only illustrated the validity groups.

### Reference workbooks
The three business workbooks are kept in the project at `data/workbooks/` so the golden tests can always rebuild the
expected numbers from them.

---

## Q27. Home Broadband threats in "Where should Omantel act?"

**Date resolved:** 2026-11-03

**Decision (business owner):** Home Broadband pairs with a competitive threat (score below the threat threshold) are
included in the business report's action table. HBB has no usage data, so they are **ranked by threat** (not risk) in
their own block ("Home Broadband — ranked by threat (no usage data, risk n/a)") after the risk-ranked prepaid and
postpaid rows; risk shows n/a and no exposure or risk number is shown or sent to the LLM. Prepaid and postpaid keep
ranking by risk exactly as before. The portfolio advisor runs for the HBB segments with facts that state risk and
exposure are unavailable; the deterministic fallback is kept. The same rule applies to any Omantel plan without usage
data (e.g. Baqati Al Ufuq) that carries a threat. The run-based report path is unchanged.

---

## Q28. The run-oriented API uses the workbook method, including Home Broadband

**Date resolved:** 2026-11-04

**Issue:** The workbook-method analysis (Q1–Q27) was only available through `scripts/generate_business_report.py
--workbook`, which reads the data files directly and is not tied to a run ID. The API (`POST /runs/{run_id}/competitors`,
stage results, `POST /runs/{run_id}/report`) still accepted only prepaid / postpaid and ran the old Step 1–6 method.

**Decision (business owner):** build the API integration so a run works end to end with the workbook method:

1. **Submission:** `POST /runs/{run_id}/competitors` accepts a third category key `home_internet` (in `data` or
   `data_path`) with the `basic_plans` / `addon_plans` envelope; at least one of `prepaid` / `postpaid` /
   `home_internet` is required; a missing category is zero plans; a malformed envelope is rejected with 422.
2. **One competitor, several submissions:** a competitor may be submitted per category (e.g. Ooredoo prepaid, then
   postpaid, then HBB under the same run ID). Each submission gets its own `competitor_run_id` and is processed and
   retryable independently.
3. **Processing:** the existing stage names and `StageResult` wrapper are kept; the stages hold the workbook results
   (normalized plan profiles, Omantel-centric pairs + no-fair-match, parameter comparison, threat / exposure / risk,
   LLM narratives), grouped by category.
4. **Omantel reference:** prepared once per run and reused (as today), now including the HBB catalogue.
5. **Report:** `POST /runs/{run_id}/report` builds ONE HTML for the whole run: all completed competitor runs, all
   categories, **merged by competitor** (three Ooredoo submissions appear as one Ooredoo with three categories).
   If a competitor run is still processing, the API returns **409 "not ready"** (current behaviour).
6. Old runs keep producing the old-method report; nothing existing breaks.

---

## Q29. Failed submissions do not block a workbook report

**Date resolved:** 2026-11-04

**Decision:** for workbook runs, a failed competitor submission must not invalidate the completed ones (CLAUDE.md
section 12). `POST /runs/{run_id}/report` builds the report from the completed competitor runs and **lists the failed
submissions explicitly** (competitor, category, competitor_run_id, failed stage, error) in the dataset
(`failed_submissions`), in a "Not included in this report" banner at the top of the HTML, and in the report job /
`GET /runs/{run_id}` response. The report answers **409 only** while a competitor run is still `CREATED`/`PROCESSING`,
or when no completed competitor run exists at all. A failed attempt that was later resubmitted successfully (same
competitor and category) is not listed. Legacy runs keep their old behaviour. Related polish: the advisor retry feeds
the validation error back to the model (the 500-character limit is unchanged), fallback segment summaries are
basis-aware for threat-ranked HBB plans, and workbook reports show parameter labels instead of snake_case keys.


---

## Q30. Omantel postpaid catalogue in the competitor structure; IDD add-ons paired by country coverage

**Date resolved:** 2026-12-07

**Decision (business owner):**
1. The Omantel postpaid catalogue uses the competitor field names and is read with exactly the competitor rules:
   main plans `type = Basic_Plan`, add-ons `type = Addon`; no `product_flag` (ATL and BTL are separate files).
   A catalogue without the required columns is an error, not zero plans. Non-telco benefits are looked up by
   `plan_name` in `config/benefit_values.yaml`.
2. **Local SMS** is removed from the postpaid main-plan parameters (SMS has no importance for postpaid; neither
   side lists it). The other weights re-scale automatically.
3. Postpaid add-ons, both sides: IDD minutes come from whichever of `idd_ibp_minutes` / `intl_gcc_minutes` /
   `idd_global_minutes` is filled. IDD packs are paired by **country coverage** (`intl_global_coverage` read as a
   country list, no LLM): a competitor pack must cover every Omantel country -- the same countries first (HIGH),
   else a pack covering them and more (MEDIUM). "Global" covers everything; "N countries" (no names) covers a
   named list of up to N. Validity bucket and price limits still apply.
4. **Option A:** "Countries covered" is shown (informative, weight 0) with the countries only one side covers;
   IDD add-on weights are unchanged.

**Open data points (business):** the new catalogue leaves Baqati 14-38 bonus data, international roaming data,
roaming minutes, IDD coverage and gift card value blank (scored as 0); `plan_id`s are not yet the `USG_` IDs of
`PRODUCT_PERFORMANCE.csv` (postpaid risk NOT_SCORED until they are); new plans in scope: Family Plan, Erada & Aman,
5G BAQATI Data Only (Family Plan price assumed monthly). Previous catalogue: `data/omantel/POSTPAID_PRODUCT_CATALOG_1.csv`.


---

## Q31. Legacy similarity score on workbook pairs (display and weak-match flag only)

**Date resolved:** 2026-12-07

**Decision (business owner):** show the legacy Step 3 similarity on every workbook pair without changing the
pairing, the score or the risk, and without any report-template change. The Pairing column keeps High / Medium;
a pair below 0.40 becomes **Low** ("weak match, check this pair").

**How:** `workbook_gap/similarity.py` applies the legacy `calculate_similarity` formula and weights
(per metric `1 - |a-b| / max(a,b)`, Unlimited vs limited = 0, blank metrics skipped and weights re-scaled) to
the pair the rules already chose, so the plans are always of the same kind (type, validity group, sub type,
zone / destination / coverage). Legacy fields read from the workbook values: prepaid main plans COMBO weights
on open data and local voice minutes; postpaid main plans price + local data, validity always 1; add-ons the
weights of their type (ROAMING on roaming data GB and roaming minutes). HBB has no legacy weights: no score.
The score goes in `match_similarity` and at the end of `pairing_rule` ("· Similarity 87%"); `similarity_score`
stays empty because the template and the portfolio advice read it as the legacy pairing similarity.

**Effect:** a LOW pair also lowers the portfolio advice's evidence confidence for that plan when it is the only
material comparison (fallback decision INVESTIGATE). On the 2026-12-07 data no pair is below 0.40 (87 pairs:
67 at 0.70 or more, 20 at 0.40-0.70). Known limit (legacy): a blank amount is skipped, so the score can look
high when the main amount is missing. New runs only.

## Omantel HBB catalogue in the competitor column layout (2026-12-10)

**Change:** `data/omantel/HBB_PRODUCT_CATALOGUE.csv` now uses the competitor HBB column names (`plan_name`,
`download_mbps`, `fixed_line_minutes`, `offer_scope` ...); the previous file is kept as `HBB_PRODUCT_CATALOGUE_1.csv`.
Omantel HBB main plans (`type` Basic_Plan) and add-ons (`type` Addon) are read with exactly the competitor
functions (`loaders.omantel_hbb_rows`), `offer_scope` = ATL only. The `Excel_Plan_ID` scope rule above no longer applies.

**Decisions (user):** Family Plan rows stay main plans (no technology, so they have no pairing group and show as
unmatched); duplicate products are kept as listed; `entertainment_count` and `free_wifi_mesh` will be filled in the
file later (blank = Not listed, Neutral). The Compare Products tab now lists Home Broadband (`home_internet`).
Weights, ranks and pairing rules are unchanged.

## Score level vs risk score in the report UI (2026-12-11)

The High / Medium / Low / No risk bands are taken from the pair score (`commercial_position_score`:
High <= -20, Medium <= -10, Low < 0, No risk >= 0), so they are now called **Score Level**:

- Filters: "Risk Level" became "Score Level" (chip "Score level: ...").
- Overview, Operators tracked: the card note no longer shows "avg risk" or the high count.
- Plan Analysis, "Plan-by-plan analysis" chart: a histogram of the pair score in bins of 10, coloured and
  boxed by score level (it used to show the risk score).
- Plan Comparison table: Score, Score Level, then Risk (the risk score) as the last column.

Patches are in `scripts/build_report_template.py` (the "Score level vs risk score" block). No change to the
scoring. The decision tab, plan detail Risk card, subscriber-base colours and CSV export still use the
risk score; they wait for the user's decision.

## Decisions tab on the pair score / score level (2026-12-11)

"Where should Omantel act first?" (`services/portfolio_analysis_service.py`, `portfolio-advice-v4`):

- **Which plans:** every Omantel plan with at least one comparison whose pair score
  (`commercial_position_score`) is below 0, i.e. the competitor is ahead. The Low band (-10 to 0) is included.
- **Headline:** the comparison with the lowest pair score (shown as Main Threat).
- **Score level:** High <= -20 (Act first), Medium -20 to -10 (Review soon), Low -10 to 0 (Monitor), which drives
  the tiles and the Act tag.
- **Order:** score level, then lowest pair score, then most active customers.
- **Decision text:** still from the LLM, once per segment (fixed-rule fallback). The prompt (`portfolio-advice-v5`)
  forbids KEEP for a High plan, and the code also replaces a KEEP on a High plan with the fallback decision.
- Risk stays as information (`headline_risk_score` = highest risk among the comparisons).
- Records without a pair score (older runs) keep the previous risk/threat rule.
- RUN-25EDDEDF: 40 plans (10 High / 9 Medium / 21 Low) in 8 segments, previously 17 plans.
- **Filters (2026-12-14):** a comparison counts as in view only for its own Omantel plan (key: competitor + competitor
  plan id + Omantel plan id + pair score). Each row's score level and Main Threat are recalculated from its in-view
  comparisons scoring below 0; a row with none is dropped. So Score Level "No risk" gives an empty Decisions tab, and a
  competitor or level filter shows the level of the comparisons in view. Priority numbers stay those of the whole run.
