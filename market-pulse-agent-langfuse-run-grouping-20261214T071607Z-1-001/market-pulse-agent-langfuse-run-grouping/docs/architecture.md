# Market Pulse – Production Architecture

## 1. Purpose

This document defines how the existing Market Pulse reference implementation (`reference/step_1.py` through `reference/step_6.py`) must be converted into a production API application.

The objective is to productionize the existing logic, not redesign it.

The reference implementation remains the source of truth for:
- normalization logic
- plan classification logic
- matching logic
- similarity rules
- gap formulas
- weights
- commercial position logic
- threat / exposure / risk logic
- LLM prompts and narrative behavior

Do not change those business rules unless explicitly requested.

---

## 2. High-Level Processing Flow

The existing processing flow is:

```text
STEP 1
Competitor normalization and enrichment
        ↓
STEP 2
Omantel normalization and enrichment
        ↓
STEP 3
Competitor ↔ Omantel comparable-plan matching
        ↓
STEP 4
Competitive gap analysis
        ↓
STEP 5
Threat / business exposure / risk analysis
        ↓
STEP 6
LLM-generated business narratives
```

In production, these should become internal services/modules.

Do not expose them as six unrelated public APIs.

The public API should be organized around:
- Runs
- Competitor runs
- Status
- Stage results

---

## 3. Core Execution Model

### 3.1 Run

A `run_id` represents one complete Market Pulse analysis cycle.

Example:

```text
RUN-1001
```

One run can contain multiple competitors.

Example:

```text
RUN-1001
├── Ooredoo
├── Vodafone
├── Friendi
└── Renna
```

All competitors submitted for the same market-analysis cycle must use the same `run_id`.

---

### 3.2 Competitor Run

Each competitor submitted under a run receives its own `competitor_run_id`.

Example:

```text
RUN-1001
├── CR-001 → Ooredoo
├── CR-002 → Vodafone
└── CR-003 → Friendi
```

The `competitor_run_id` is required because:
- one competitor can fail without affecting the others
- one competitor can be retried independently
- the UI can track each competitor separately
- intermediate outputs can be stored independently
- debugging is easier

---

## 4. Multi-Competitor Processing

The preferred Version 1 approach is:

1. Create one run.
2. Prepare/load the Omantel reference once.
3. Submit competitors one by one using the same `run_id`.
4. Process each competitor independently.
5. Store every intermediate stage result.
6. Mark the overall run complete when all expected competitors are complete.

Example:

```text
Create RUN-1001
        ↓
Prepare Omantel reference
        ↓
POST Ooredoo
        ↓
Step 1 → Step 3 → Step 4 → Step 5 → Step 6
        ↓
POST Vodafone using RUN-1001
        ↓
Step 1 → Step 3 → Step 4 → Step 5 → Step 6
        ↓
POST Friendi using RUN-1001
        ↓
Step 1 → Step 3 → Step 4 → Step 5 → Step 6
        ↓
RUN-1001 COMPLETED
```

The caller may loop through competitors and call the API repeatedly using the same `run_id`.

The backend should not require all competitors to be submitted in one request.

A future batch endpoint may be added later, but it is not required for Version 1.

---

## 5. Important Step 2 Rule

Step 2 prepares the normalized/enriched Omantel source-of-truth catalogue.

It is shared reference data for competitor analysis.

Do not unnecessarily rerun Step 2 separately for every competitor if the same Omantel reference applies.

Preferred behavior:

```text
RUN-1001
        ↓
Omantel reference prepared once
        ↓
Ooredoo ─┐
Vodafone ├── use the same prepared Omantel reference
Friendi ─┘
```

The implementation may:
- prepare Step 2 once per run, or
- reuse a previously prepared valid Omantel reference version

The exact persistence mechanism may evolve, but the business behavior above must remain.

---

## 6. Public API Design

Use a run-oriented API.

### 6.1 Create Run

```http
POST /runs
```

Example response:

```json
{
  "run_id": "RUN-1001",
  "status": "CREATED"
}
```

---

### 6.2 Submit Competitor

```http
POST /runs/{run_id}/competitors
```

The request should support either:

#### Option A – path/location

```json
{
  "competitor": "ooredoo",
  "data_path": "/input/ooredoo.json"
}
```

#### Option B – inline JSON

```json
{
  "competitor": "ooredoo",
  "data": {
    "...": "competitor crawler output"
  }
}
```

At least one supported input source must be provided.

Do not require both.

Example response:

```json
{
  "run_id": "RUN-1001",
  "competitor_run_id": "CR-001",
  "competitor": "ooredoo",
  "status": "PROCESSING"
}
```

---

### 6.2a Workbook method and Home Broadband (Q28)

New runs use the **workbook method** for ATL offers (deterministic, Omantel-centric; see
`docs/solved_queries.md` Q1-Q28). `POST /runs` stores `analysis_method` on the run:

```json
{"run_id": "RUN-1001", "status": "CREATED", "analysis_method": "workbook"}
```

`POST /runs` accepts an optional body `{"analysis_method": "legacy"}` to create a run that keeps the old
Step 1-6 pipeline; the default for new runs is `DEFAULT_ANALYSIS_METHOD` (`workbook`). `run.json` files without
the field are read as `legacy` and keep their old pipeline and old report unchanged.

`POST /runs/{run_id}/competitors` accepts three category keys in `data` or `data_path`:
each uses the wrapped crawler envelope `[{"<plans key>": [...], "addon_plans": [...]}]` (plans key: `master_plans` for
`prepaid`, `basic_plans` for `postpaid` and `home_internet`). At least one of the three is required; a
missing category is an empty envelope; a malformed envelope is a 422 at submission time. `home_internet` is ATL-only
and workbook-only (422 with `offer_scope: "BTL"` or on a legacy run).

```json
{
  "competitor": "Ooredoo",
  "data_path": {"home_internet": "data/competitors/ooredoo/home_internet_ooredoo_derived_features_updated.json"}
}
```

A competitor may be submitted **once per category under the same run** (Ooredoo prepaid -> CR-001, Ooredoo
postpaid -> CR-002, Ooredoo HBB -> CR-003). Each submission is an independent, retryable competitor run.

**Mixed runs.** BTL submissions always use the legacy Step 1-6 pipeline (the workbook engine is ATL-only). A run
may contain both: the report includes both (BTL through the existing legacy dataset builder); the competitors are
then labelled `Name · ATL` / `Name · BTL`, as in a legacy ATL+BTL report. Nothing is dropped silently.

**Stage results of a workbook run** keep the five stage names and the `StageResult` wrapper; the result body is
grouped by category (`prepaid` / `postpaid` / `home_internet`):

| Stage | Result |
|---|---|
| `competitor_normalization` | plan profiles (values, display text, `not_listed` fields), counts, product types |
| `plan_matching` | Omantel-centric `pairs` (with `pairing_rule` / `pairing_confidence`) + `no_fair_match` (both sides) |
| `gap_analysis` | per pair: score, position, advantages, `metric_gaps` (value, advantage %, points, n/l) |
| `risk_analysis` | threat / exposure / risk; `NOT_SCORED` + `rank_by: "threat"` when there is no usage data (HBB) |
| `narrative_generation` | the report records with LLM narratives (operator-name check, deterministic fallback, cache) and the no-match report |

The shared Omantel reference (`omantel_normalization`) is prepared once per run under the existing lock and holds
the prepaid, postpaid **and HBB** profiles (scope rules Q20 / Q25).

**Report.** `POST /runs/{run_id}/report` for a workbook run builds ONE HTML + JSON
(`reports/{run_id}/market_pulse_business_report.{html,json}`) for all completed competitor runs and all categories,
**merged by competitor** (case-insensitive, trimmed name; the first submitted spelling is shown). If two completed
submissions cover the same competitor and category, the latest completed one is used and the override is logged.
While any competitor run is `CREATED`/`PROCESSING` the API answers **409**, and also when no competitor run has
completed at all. A **failed** submission never blocks the report (Q29): the report is built from the completed runs
and the failed ones are listed in `failed_submissions` (competitor, category, `competitor_run_id`, failed stage,
error) in the dataset JSON, in a "Not included in this report" banner in the HTML, and in the report job and
`GET /runs/{run_id}` responses. A failed attempt later resubmitted successfully is not listed. The numbers equal those of
`scripts/generate_business_report.py --workbook`.

---

### 6.3 Get Run Status

```http
GET /runs/{run_id}
```

Example:

```json
{
  "run_id": "RUN-1001",
  "status": "PROCESSING",
  "competitors": [
    {
      "competitor_run_id": "CR-001",
      "competitor": "ooredoo",
      "status": "COMPLETED"
    },
    {
      "competitor_run_id": "CR-002",
      "competitor": "vodafone",
      "status": "PROCESSING"
    }
  ]
}
```

---

### 6.4 List Competitors in a Run

```http
GET /runs/{run_id}/competitors
```

Return all competitor runs belonging to the overall run.

---

### 6.5 Get Competitor Status

```http
GET /runs/{run_id}/competitors/{competitor_run_id}
```

Example:

```json
{
  "run_id": "RUN-1001",
  "competitor_run_id": "CR-001",
  "competitor": "ooredoo",
  "status": "PROCESSING",
  "stages": {
    "competitor_normalization": "COMPLETED",
    "plan_matching": "COMPLETED",
    "gap_analysis": "COMPLETED",
    "risk_analysis": "PROCESSING",
    "narrative_generation": "PENDING"
  }
}
```

---

### 6.6 Get Stage Result

```http
GET /runs/{run_id}/competitors/{competitor_run_id}/results/{stage}
```

Examples:

```text
/results/competitor_normalization
/results/plan_matching
/results/gap_analysis
/results/risk_analysis
/results/narrative_generation
```

This endpoint exists so the UI can show intermediate outputs as soon as they are available.

---

## 7. Internal Stage Mapping

Use production-friendly internal names.

Suggested mapping:

| Reference Step | Internal stage |
|---|---|
| Step 1 | `competitor_normalization` |
| Step 2 | `omantel_normalization` |
| Step 3 | `plan_matching` |
| Step 4 | `gap_analysis` |
| Step 5 | `risk_analysis` |
| Step 6 | `narrative_generation` |

Step 2 is shared and may be represented at the run/reference level rather than inside every competitor run.

---

## 8. Intermediate Result Storage

Every meaningful stage output must be stored.

Logical hierarchy:

```text
Run
└── Competitor Run
    └── Stage Results
```

Example logical structure:

```text
runs/
└── RUN-1001/
    ├── omantel/
    │   └── normalized.json
    │
    ├── ooredoo/
    │   ├── normalized.json
    │   ├── matches.json
    │   ├── gaps.json
    │   ├── risk.json
    │   └── narratives.json
    │
    └── vodafone/
        ├── normalized.json
        ├── matches.json
        ├── gaps.json
        ├── risk.json
        └── narratives.json
```

This is a logical model only.

The implementation may use:
- database storage
- object storage
- file storage

Do not tightly couple business logic to one storage technology.

Use a repository/storage abstraction where practical.

---

## 9. Suggested Data Records

### Run

Suggested minimum fields:

```text
run_id
status
created_at
started_at
completed_at
error
```

Optional:

```text
expected_competitor_count
completed_competitor_count
omantel_reference_id
```

---

### Competitor Run

Suggested minimum fields:

```text
competitor_run_id
run_id
competitor
status
input_type
input_location
created_at
started_at
completed_at
error
```

---

### Stage Result

Suggested minimum fields:

```text
run_id
competitor_run_id
stage
status
result_location or result_payload
started_at
completed_at
error
```

---

## 10. Status Values

Keep statuses simple.

### Run / Competitor Run

```text
CREATED
PROCESSING
COMPLETED
FAILED
PARTIAL
```

### Stage

```text
PENDING
PROCESSING
COMPLETED
FAILED
```

Do not silently convert failures into successful empty results.

---

## 11. Failure and Retry Behavior

A competitor failure must not automatically fail every competitor in the same overall run.

Example:

```text
RUN-1001

Ooredoo   → COMPLETED
Vodafone  → FAILED
Friendi   → COMPLETED

Run status → PARTIAL
```

A failed competitor should be retryable independently.

Do not rerun already completed competitors unless explicitly requested.

Do not overwrite successful historical outputs without preserving traceability.

---

## 12. Project Structure

Use this structure as the target unless a small adjustment is clearly necessary:

```text
market-pulse/
│
├── CLAUDE.md
│
├── reference/
│   ├── step_1.py
│   ├── step_2.py
│   ├── step_3.py
│   ├── step_4.py
│   ├── step_5.py
│   └── step_6.py
│
├── docs/
│   └── architecture.md
│
├── .claude/
│   └── agents/
│       ├── implementer.md
│       └── verifier.md
│
├── src/
│   └── market_pulse/
│       ├── api/
│       ├── schemas/
│       ├── services/
│       ├── orchestration/
│       ├── storage/
│       ├── llm/
│       └── config/
│
├── tests/
│   ├── unit/
│   ├── integration/
│   └── fixtures/
│
├── pyproject.toml
├── .env.example
└── README.md
```

---

## 13. Module Responsibilities

### `api/`
Public FastAPI routes/controllers.

Responsibilities:
- validate API requests
- call orchestration/application services
- return API responses
- never contain business formulas

### `schemas/`
Pydantic request/response/domain models.

### `services/`
Productionized business logic corresponding to Steps 1–6.

Examples:

```text
competitor_normalization_service.py
omantel_normalization_service.py
plan_matching_service.py
gap_analysis_service.py
risk_analysis_service.py
narrative_service.py
```

### `orchestration/`
Controls stage order and run/competitor processing.

It should know:

```text
Step 1
→ Step 3
→ Step 4
→ Step 5
→ Step 6
```

for each competitor after the Omantel reference is available.

### `storage/`
Persistence for:
- runs
- competitor runs
- stage results
- reference/result locations

### `llm/`
Groq / GPT-OSS integration and LLM-specific adapters.

Do not spread LLM client initialization throughout business modules.

### `config/`
Environment/configuration loading.

Secrets must not be hard-coded.

---

## 14. Reference Implementation Rules

Everything under `reference/` is read-only.

Do not modify those files.

Before implementing a step:

1. Read the relevant reference step.
2. Identify its required inputs.
3. Identify its produced outputs.
4. Identify deterministic calculations.
5. Identify LLM calls.
6. Identify useful validations/tests.
7. Implement equivalent production behavior.
8. Verify compatibility with the next step.

Do not:
- change formulas
- change weights
- change thresholds
- change matching rules
- change risk logic
- invent new business classifications
- introduce embeddings or BM25
- combine base plans and add-ons into synthetic products
- replace deterministic code with LLM reasoning
- remove existing meaningful output fields without explicit approval

---

## 15. Notebook Code Handling

The reference files originate from Jupyter development.

Do not copy notebook-only behavior into production.

Remove/replace:
- `print()` debugging
- `display()`
- `df.head()` used only for inspection
- sample/manual verification cells
- exploratory code
- temporary local test datasets
- notebook-specific path assumptions

Preserve useful validations by converting them into automated tests.

Examples:
- score range validation
- required output fields
- selected match must belong to candidate set
- no invalid NaN JSON
- expected status/position values
- formula regression tests

---

## 16. Testing Strategy

For each step:

```text
Implement
    ↓
Unit tests
    ↓
Reference/regression comparison
    ↓
Verifier review
    ↓
PASS
    ↓
Next step
```

Do not proceed to the next step until the verifier returns PASS.

Where deterministic output exists, tests should compare against known expected values.

Where LLM output is involved:
- mock LLM calls in unit tests where practical
- validate schema and factual consistency
- do not require exact wording unless the reference requires it

---

## 17. UI / Analytics Requirement

The UI must be able to observe progress and retrieve intermediate results.

Therefore the backend must store and expose:
- run status
- competitor status
- per-stage status
- per-stage result

The UI should not need to rerun the pipeline just to display previously computed results.

Analytics/read endpoints must read stored results.

---

## 18. Version 1 Non-Goals

Do not introduce these unless explicitly requested:

- microservices
- Kafka/event streaming
- Celery/distributed queues
- vector databases
- embeddings
- BM25
- synthetic base-plan + add-on bundles
- automatic business-rule redesign
- unnecessary agent frameworks inside the API
- separate public API endpoint for every internal Python function

Keep Version 1 simple and modular.

---

## 19. Required Development Workflow

Implement Steps 1–6 sequentially.

For each step:

```text
Reference Step
      ↓
Implementer Agent
      ↓
Production Code
      ↓
Automated Tests
      ↓
Verifier Agent
      ↓
PASS?
  ├── NO → Implementer fixes → Verify again
  └── YES → Continue to next step
```

Do not implement multiple reference steps at once unless explicitly requested.

---

## 20. Definition of Done

A step is complete only when:

1. Production code exists under `src/`.
2. Relevant tests exist and pass.
3. Inputs/outputs are compatible with the pipeline.
4. Reference business behavior is preserved.
5. No reference file was modified.
6. The verifier returns `PASS`.

The full Market Pulse productionization is complete only when Steps 1–6 pass verification and the run-oriented API can process multiple competitors under the same `run_id`.
