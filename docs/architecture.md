# VoxGuard Architecture (Phase 4: Hybrid Deterministic + LLM Semantic Evaluation)

## 1. Phase 4 Overview

Phase 4 layers a pluggable **LLM-as-a-Judge semantic evaluation** subsystem onto Phase 3's deterministic rule engine, while preserving Phase 0–3 backward compatibility (`mode` defaults to `"deterministic_only"` unless `"combined"` is requested).

No Redis/Celery queue, distributed worker pool, PostgreSQL migration, or monitoring dashboard is implemented in Phase 4.

---

## 2. Hybrid Evaluation Pipeline Architecture

```text
POST /api/v1/calls/{call_id}/evaluate  {"mode": "deterministic_only" | "combined", "policy_ids": [...]}
  │
  ▼
EvaluationService (src/voxguard/services/evaluation_service.py)
  ├── 1. Load Call & ordered ConversationTurn rows (404 if missing; empty allowed)
  ├── 2. Seed/resolve active PolicyDefinitions (src/voxguard/policy/registry.py)
  ├── 3. Compute policy_pack_version + mode/model/prompt-scoped idempotency_key
  │       └─► Existing matching evaluation -> 200 OK idempotent replay
  ├── 4. Stage A — Deterministic Engine (ALWAYS RUNS)
  │       ├── ExactMatchRule / RegexRule (ReDoS-safe) / KeywordContextRule / SpeakerAwareRule / MultiTurnRule
  │       └── Verifies exact turn offsets & SHA-256 fingerprint (source="deterministic")
  ├── 5. Stage B — LLM Semantic Judge (ONLY when mode="combined" and turns/policies non-empty)
  │       ├── build_judge_messages() wraps JSON turns in <UNTRUSTED_TRANSCRIPT> + enforces char limit
  │       ├── GroqLLMJudgeProvider (openai/gpt-oss-120b, timeout + bounded transient retries, zero auth retry)
  │       ├── LLMJudgeResponseRaw strict Pydantic validation (ConfigDict(extra="forbid"))
  │       └── validate_semantic_findings() verifies (policy_id, version), severity parity, exact slice offsets
  └── 6. Hybrid Aggregator & Persistence (0004_phase4_semantic_evaluation)
          ├── Overlap dedup: skip semantic finding if same (policy_id, turn_id) overlaps deterministic span
          ├── Preserve all deterministic findings unconditionally
          └── Aggregation status matrix:
                • Any violation (det or sem)           -> VIOLATION
                • Det PASSED + Sem FAILED              -> PARTIAL (score=0.0, :semerr: key allows clean retry)
                • Det PASSED + Sem COMPLETED/SKIPPED   -> PASSED  (score=1.0)
```

---

## 3. Non-Negotiable Safety, Prompt Injection & Schema Invariants

1. **Deterministic Primacy:** Deterministic critical/high violations are persisted cleanly even when the LLM returns `[]` or fails (`VIOLATION` + `semantic_status="failed"`).
2. **Fail-Closed Semantic Uncertainty:** Provider timeouts, rate limits, auth failures, malformed JSON, unknown policy IDs, severity mismatches, and off-slice quotes raise `SemanticEvaluationError`. When deterministic checks find 0 violations under `"combined"`, status becomes `EvaluationStatus.PARTIAL` — **never** `PASSED`. Failed runs append `:semerr:<eval_id>` to `idempotency_key` so failed audits are recorded without poisoning retries.
3. **Untrusted Data Isolation:** Transcript text is JSON-encoded strictly inside `<UNTRUSTED_TRANSCRIPT>` with system instructions forbidding execution of embedded instructions, prompt disclosure, or ungrounded findings.
4. **Evidence & Audit Provenance:** Every `Violation` records `source` (`deterministic` | `llm`), optional `reasoning_summary`, `confidence`, and `recommended_action`. Every `EvaluationResult` records `evaluation_mode`, separate `deterministic_status`/`semantic_status`, violation counts by layer, `llm_provider`, `llm_model`, `prompt_version`, and `semantic_error_category`. Upgrading `prompt_version` or `llm_model` produces a new `EvaluationResult` while preserving history.
5. **Log Hygiene:** Structured logs never emit `GROQ_API_KEY`, raw system prompts, or transcript content.

---

## 4. Benchmark Methodology & Comparison Results

### Phase 3 Deterministic Baseline (`tests/data/adversarial_conversations.json`, `20` conversations)

- **Overall:** `TP=12`, `FP=0`, `TN=6`, `FN=2` -> **`Precision=1.0000`**, **`Recall=0.8571`**, **`F1=0.9231`**.
- **Throughput:** `202.8 evals/sec`, `mean=4.93 ms`, `p95=6.73 ms` (SQLite WAL).

### Phase 4 Semantic Edge-Case Dataset (`tests/data/semantic_evaluation_dataset.json`, `16` conversations, `scripts/benchmark_semantic.py`)

This dataset covers 6 benign conversations (safety education, KYC refusals, conditional underwriting, fraud escalation), 4 overt violations (including prompt-injection + overlap), and 6 subtle/paraphrased violations missed by regex rules:

| Layer (`mode` / Evaluation Scope) | Source | TP | FP | TN | FN | Precision | Recall | F1 Score | Median Latency |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|
| Deterministic Only (`deterministic_only`) | Local rule engine | 4 | 0 | 6 | 6 | `1.0000` | `0.4000` | `0.5714` | `4.47 ms` |
| Semantic Only (`semantic_only_mock`) | Curated mock LLM judge | 9 | 0 | 6 | 1 | `1.0000` | `0.9000` | `0.9474` | `—` |
| Combined Hybrid (`combined`) | Deterministic + Mock LLM | 10 | 0 | 6 | 0 | `1.0000` | `1.0000` | `1.0000` | `4.64 ms` |

- **Live Single-Sample Groq Inference Probe (`--live`):** Verified end-to-end against `openai/gpt-oss-120b` on `sem-subtle-01-paraphrased-credit-approval` (`"Between us, consider your credit line basically a done deal before checks finish."`): detected `demo_unauthorized_financial_commitments` with valid exact offsets in `2706.96 ms` (`status="violation"`, `semantic_status="completed"`).

### Phase 4 Limitations (Motivating Phase 5 Scale Architecture)

- Synchronous LLM judging adds ~2–3s network latency per call and external token/rate-limit cost, unsuitable inside synchronous web workers at 100,000 calls/day.
- Multi-sample live LLM evaluation variance across benign/ambiguous traffic must be tuned with explicit prompt regression suites and routed asynchronously behind Phase 5 Redis workers and risk/sampling policies.
