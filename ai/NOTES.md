# NIDAN AI/ML Gap Analysis & Technical Notes

## 1. Gap Analysis (Against `origin/main` at `770bee2`)

### Frozen Contract & Backend State
- **API & Pydantic Models (`backend/app/models/`)**: Already implements `Alert`, `RiskScores` (`h24`, `h72`, `h7d`, `eceZone`), `Rul` (`p10Days`, `medianDays`, `p90Days`, `coverage`, `heldOutN`), `Explanation` (`physics`, `model`, `precedents`), `RankingInputs`, `DataTrust`, `ModelVersions`, and `ModelHealth`.
- **Ingest Contract (`backend/app/routes/ingest.py`)**: Exposes `POST /v1/ingest/telemetry` (canonical/CCSP/RDPMS, max 5000 samples per batch) and `POST /v1/ingest/model-run` (`ModelRunPublishRequest` -> `ModelRunPublishResponse`), enforcing `h24 <= h72 <= h7d`, `p10Days <= medianDays <= p90Days`, `critical_rule` (`h24 > 0.5 or clusterRoot`), `warning_rule` (`h72 > 0.3`), `block_pairing`, and `F1..F12` mode regex.
- **Database & Idempotency (`backend/db/0001_init.sql`, `backend/app/services/postgres_repo.py`)**: Enforces append-only `risk_assessment`, `alert_event`, and `audit_log` triggers, unique `snapshot.as_of`, and idempotency on `(snapshot_id, code_version, params_hash)`. Failed publishes record a `model_run` with `status='failed'`.
- **Frontend (`Nidan-Frontend/src/lib/api.ts`)**: Frozen REST + WS contract; switches between demo fixtures and live API via `VITE_DATA_SOURCE=api`.

### Gaps Filled by `ai/` (`nidan-ai`)
1. **Bench (`nidan_ai.bench`)**: No field telemetry dataset exists publicly; `NIDAN-Bench` (`nidan-bench/0.1`) provides a seeded, domain-randomised transmission-line generator with F1-F12 injectors, 12 canonical scenarios, and a SHA-256 manifest.
2. **Physics Twin (`nidan_ai.physics`)**: Implements the uniform lossy DC transmission line (`line.py`) and a 3-state Unscented Kalman Filter (`twin.py`) over `[log G_b, log r_eff, log feed_scale]` with Mahalanobis innovation gating.
3. **Canonical Ingestion & Features (`nidan_ai.data`)**: Strict UTC enforcement (rejects naive timestamps), leakage-safe windowing ending at `as_of`, Theil-Sen slopes, flicker rate, timing percentiles, step detector, and exact reuse of `backend/app/ingestion/qc.py` trust penalties and closed-set flags.
4. **Model Portfolio (`nidan_ai.models`)**:
   - **T1 (`anomaly.py`)**: Weather-conditioned context baseline, two-sided CUSUM/EWMA, deterministic NumPy autoencoder, Isolation Forest, persistence counter.
   - **T2 (`classifier.py`, `conformal.py`)**: Weighted `HistGradientBoostingClassifier` over first-release modes (`F1`, `F3`, `F5`, `F6`, `F12`), Mondrian/split conformal prediction sets, deterministic signed feature attributions.
   - **T3 (`graph.py`)**: Division-level heterogeneous graph (`weather_cell`, `shared_asset`, `route_dependency`, `work_history`), CPU graph-propagation risk model with explicit no-graph, Hawkes, and Bayesian-network ablations + station-level bootstrap CIs, plus deterministic common-cause clustering.
   - **T4 (`survival.py`, `conformal.py`)**: Right-censored Cox-Weibull survival with division frailty, log-time conformal RUL intervals, per-zone isotonic calibration with 3-point monotone projection.
   - **T5 (`dual_detection.py`)**: Track-circuit vs axle-counter discrepancy detector (explicitly `off` when axle-counter stream is unavailable).
5. **Explainer, Policy & Worker (`nidan_ai.explain`, `nidan_ai.policy`, `nidan_ai.worker`, `nidan_ai.eval`)**: Templated physics + model narratives with mandatory falsifiers, real-only SMMS precedent retrieval, deterministic policy levels/ranking, atomic `httpx` publisher with bounded backoff, model card/calibration SVG/metrics reporting, and `ai-ci` workflow.

---

## 2. Physics Twin Identifiability Note (Phase A1)

With terminal-only measurements (feed-end voltage $V_s$ and relay-end current $I_r$), a uniform transmission line with unknown distributed ballast conductance $G_b = 1/R_b$ and lumped series rail/bond resistance $r_{\text{eff}}$ is **not uniquely separable** from a single steady-state current sample: an increase in series resistance and a decrease in ballast resistance both reduce relay current.

NIDAN addresses this explicitly (spec Sec. 7.3):
1. **Effective parameterisation**: The UKF estimates *effective* ballast conductance $G_b$ (and reports *effective* $r_{\text{eff}}$ and supply scale), never claiming a unique physical soil or joint decomposition.
2. **Design priors**: Initial states and process-noise covariances are anchored to design parameters (`length_km`, `rail_ohm_km`, `dry_ballast_ohm_km`, `feed_v`, `source_ohm`, `relay_ohm`) from asset master data.
3. **Uncertainty propagation**: Posterior covariance $P$ (delta-method $\sigma(G_b) \approx G_b \sqrt{P_{00}}$) and single-snapshot inversion sensitivity (`invert_ballast_with_uncertainty`) are emitted into feature vectors and assessment narratives.
4. **Honest language**: Explanations always state *"effective ballast conductance"* and include a falsifier specifying a field measurement (e.g., 0.5 ohm shunt test or drop-away timing check) that would disprove the hypothesis. Full separation requires a second mid-line voltage tap or AC/AF phase-of-impedance telemetry.

---

## 3. Assurance Follow-up (A13 / A15)

- **Shadow registry** (`eval/shadow.py`): a version-pointer registry records one observation per
  run with its `as_of`, ECE, conformal coverage, mean set size, RUL coverage, division coverage
  gap, PSI, contract validity and vital-write count. Observations are deduplicated by timestamp
  and retained for 30 snapshots; `first_seen_at`/`last_seen_at` drive the >= 28-day window.
- **Seven promotion gates**: calibration (ECE <= 0.05), coverage (conformal 0.88-0.92, strictly
  enforced), subgroup parity (max-min division coverage gap <= 0.04), drift (PSI <= 0.20),
  shadow period, zero vital writes, and full Pydantic contract validity. All must pass before
  `--promote-check` flips a candidate from `shadow` to `active`; a subsequent failure demotes it
  and restores `previous_active_version`.
- **Explicit conformal coverage exception (GATE FAILURE, NOT WAIVED)**:
  - Full 12-scenario held-out gate (`nidan-bench/0.1`, seeds 42/43 train+calibrate, seed 99 test,
    alpha 0.09, held_out_n=174): measured coverage `0.9483`, mean set size `1.000`, above the
    `0.88-0.92` target band. The gate row records `pass: false`.
  - Rationale: every conformal set is already a singleton and top-1 accuracy is `0.9483`.
    Widening a non-empty conformal set is a superset operation and can only increase coverage,
    so no alpha or set-widening rule can bring this split into the upper half of the band. The
    original exception rule silently accepted any coverage >= 0.88 when sets were near-singleton;
    that rule has been removed. The measured value and set size are published without claiming
    the target.
  - Sign-off: **PENDING - S&T R&D assurance owner sign-off**. Promotion remains blocked for any
    observation with out-of-band coverage. The same disposition is written into every generated
    model card and into model-health gate rows.
  - The A6 worker bundle uses a smaller scenario subset with coverage `0.9167` (in band), so its
    runtime gate passes strictly; this does not retroactively pass the full-gate failure.
- **Graph honesty**: `build_model_health` marks the propagation graph `Shadow` unless its
  station-bootstrap PR-AUC and P@k confidence intervals both exclude zero; `activeModels`
  counts only truly active models. `GraphRiskModel.fit` additionally supports a deterministic
  MLP backend and `work_history` neighbours for ablation experiments, but the shipped default
  remains the linear CPU model.
- **Memory-repo parity**: `backend/app/services/memory_repo.py` now propagates `explanation`,
  `ranking`, `modelVersions` and block info from a new `risk_assessment` onto the existing
  in-memory alert, so fixture-mode read-back matches the PostgreSQL publish path. This adds no
  endpoint and no hardware write path.
- **Read-only DB source**: `--source db` accepts `NIDAN_AI_READONLY_DATABASE_URL`,
  `NIDAN_AI_DATABASE_URL` or `DATABASE_URL` and issues `set transaction read only` plus SELECTs.

---

## 4. Live Publish and Frontend API-Mode Proof (follow-up audit)

- **Live publish**: `ai-integration-ci` starts a real FastAPI server against PostgreSQL 16 and
  Redis 7, applies `db/0001_init.sql`, `db/seed.sql`, Alembic baseline, registers the synthetic
  bench circuits as asset master rows (CI fixture only), then runs
  `python scripts/verify_live_publish.py --base-url http://127.0.0.1:8000 --database-url "$DATABASE_URL" --strict-health-signature --out-dir artifacts/live-publish`.
  The script drives the real `nidan_ai.worker.run --publish` CLI twice: first publish must
  return `modelRunId`, `snapshotId`, at least one assessment and `idempotentReplay=false`;
  replay must return the same IDs, `assessmentsWritten=0` and `idempotentReplay=true`, with an
  unchanged `risk_assessment` row count and alert inventory. It then reads back `/v1/alerts`
  (headline and calibrated risk) and `/v1/models/health` (signature). Deferred alerts are a
  human workflow hold: `publish_model_run` intentionally leaves them on their current
  assessment, so the verifier records them under `deferredAlertsPreserved` instead of expecting
  the new explanation/ranking to overwrite them.
- **Liveness probe**: the real backend route is `/healthz`, not `/v1/health`; CI waits on the
  route the application actually exposes.
- **Frontend API mode**: the same job runs `bun install --frozen-lockfile`, `bunx tsc --noEmit`,
  `bun run lint`, `bunx vitest run` and `bun run build` with `VITE_DATA_SOURCE=api` and
  `VITE_API_BASE_URL=http://127.0.0.1:8000`. `src/test/api-live-shape.test.tsx` validates live
  `/v1/alerts` and `/v1/models/health` against the frontend's own fixture-derived shapes and
  renders a published alert through the existing `ExplanationCard` screen component. No UI code
  and no `src/lib/api.ts` change was needed.
- **Frozen-contract alias corrected (additive)**: `backend/app/models/alerts.py` now gives
  `RiskScores.h7d` an explicit `Field(alias="h7d")`, matching `RiskAssessmentInput` in the
  ingest route and the frontend `Alert` interface. The backend read model therefore serialises
  `h7d` (not `h7D`); `CamelModel.populate_by_name=True` keeps field-name construction and all
  existing inputs working. The live-shape check now asserts `alert.risk.h7d` directly, with no
  test-only alias fallback. No UI component or `src/lib/api.ts` change was needed.
- **Performance**: batched T1 isolation-forest scoring and twin-result reuse for cloned
  benchmark circuits keep the 500-circuit CPU scoring gate under 60 s (measured 38.19 s locally
  after the change).

---

## 5. Local Verification Notes (29 Nov 2026)

### Performance gate is hardware-dependent

- `ai/tests/test_worker_and_publish.py::test_500_circuit_cpu_scoring_under_60s` is a
  **local-only benchmark**. `ai-ci` deselects slow tests (`-m "not slow"`), so CI does not
  enforce the 60 s threshold.
- The 60 s budget was calibrated on the Ubuntu CI-equivalent host, where it measured 38.19 s.
  On a Windows 11 host (Python 3.14.2, same seed 42, 500 circuits) the same gate measured
  79.12 s; the non-slow suite took 215 s there versus 108 s in CI. This is host speed, not a
  regression: all 49 non-slow tests pass on both hosts.
- Do not weaken the assertion to hide a slow host. Record the hardware in any performance
  report and treat a failure as a prompt to profile.

### Line endings

- The repository now normalises text files to LF through `.gitattributes`. On a Windows host
  with `core.autocrlf=true`, committed LF files otherwise check out as CRLF and Prettier/ESLint
  reports false `Delete CR` errors even though the blobs and CI are clean.
