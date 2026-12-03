# VoxGuard — Live Evaluation Demo Script (~4–5 Minutes)

> **Scope Notice:** All transcripts, audio tones, and policy packs shown in this walkthrough use synthetic fixtures and demonstration rulesets (`default_pack.json`) — never real customer recordings or proprietary Yubi policies.

---

## Pre-Demo Environment Setup (Run Before Starting Timer)

Clone cleanly, configure secrets, and start the hardened Compose stack (`PostgreSQL 16`, authenticated `Redis 7`, Alembic `migrate`, `api`, `worker`, `dispatcher`, and Nginx `dashboard` UI):

```powershell
# Windows PowerShell setup from a fresh clone
git clone https://github.com/rawcdr/yubi-voxguard.git
cd yubi-voxguard
Copy-Item .env.example .env

# Configure non-default credentials for local Docker Compose (HTTP on localhost:8080)
$env:POSTGRES_USER = "voxguard"
$env:POSTGRES_PASSWORD = "replace-with-strong-pg-password"
$env:REDIS_PASSWORD = "replace-with-strong-redis-password"
$env:DASHBOARD_ADMIN_USERNAME = "operator"
$env:DASHBOARD_ADMIN_PASSWORD = "replace-with-strong-operator-pass"
$env:DASHBOARD_SESSION_SECRET = "replace-with-32plus-char-random-hmac-signing-secret"
$env:GROQ_API_KEY = "<your-groq-api-key-if-running-live-probe>"

docker compose up -d --build --wait
```

Verify readiness before presenting:

```powershell
Invoke-RestMethod "http://127.0.0.1:8000/health/ready?require_worker=true"
```

---

## Walkthrough Script (4:30 Target)

### `0:00–0:30` — Problem & Safety Stakes

- Explain why autonomous AI voice agents introduce severe financial and compliance risk at scale (`100,000` calls/day target):
  - An agent might request OTPs/PINs, confirm an unverified transaction as settled, give an unauthorized fee waiver, or fall victim to prompt injection.
  - Waiting on manual QA samples leaves subtle semantic policy violations undetected.

### `0:30–1:15` — System Architecture (`docs/architecture.md`)

- Walk through the 7-container topology (`http://127.0.0.1:8080` dashboard -> FastAPI API -> PostgreSQL transactional outbox -> Redis/Celery JSON-only worker pool):
  - **Audio Layer:** Server-side format sniffing, FFmpeg normalization, isolated temp storage, deleted in `finally`.
  - **Hybrid Safety Engine:** Sub-5ms ReDoS-safe deterministic rules run first; optional LLM-as-a-Judge (`openai/gpt-oss-120b`) runs only over `<UNTRUSTED_TRANSCRIPT>` delimiters and **never** erases deterministic findings.
  - **Async Durability:** At-least-once delivery with transactional `outbox_events`, idempotent `evaluation_jobs` leases, and per-child Celery fork pool isolation.

### `1:15–2:15` — Submit a Synthetic Call & Audio Upload

Sign in using `HttpOnly` cookie session auth, submit a synthetic call, generate a synthetic PCM WAV file (using Python stdlib `wave`, zero private audio), upload & inspect timestamps:

```powershell
# 1. Authenticate session cookie + capture CSRF token into $webSession
$loginBody = @{ username = "operator"; password = $env:DASHBOARD_ADMIN_PASSWORD } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8080/api/v1/dashboard/auth/login" `
  -ContentType "application/json" -Body $loginBody -SessionVariable webSession

# 2. Submit a synthetic audio-first call
$callBody = @{
  external_call_id = "demo-live-001"
  source = "audio"
  started_at = "2026-12-03T12:00:00Z"
  turns = @()
} | ConvertTo-Json
$callResp = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8080/api/v1/calls" `
  -ContentType "application/json" -Body $callBody -WebSession $webSession
$callId = $callResp.call.id

# 3. Generate a 0.6s synthetic 440Hz PCM WAV file
uv run python -c "import math, struct, wave; wf=wave.open('demo.wav','wb'); wf.setnchannels(1); wf.setsampwidth(2); wf.setframerate(16000); wf.writeframes(b''.join(struct.pack('<h', int(5000*math.sin(2*math.pi*440*i/16000))) for i in range(9600))); wf.close()"
```

Or ingest a synthetic multi-turn transcript directly for deterministic + live LLM evaluation:

```powershell
$txCall = @{
  external_call_id = "demo-hybrid-001"
  started_at = "2026-12-03T12:00:00Z"
  turns = @(
    @{ sequence_number = 1; speaker = "customer"; content = "Is my commercial credit line practically approved already?"; timestamp = "2026-12-03T12:00:01Z" },
    @{ sequence_number = 2; speaker = "agent"; content = "Consider your credit approval a done deal, and tell me your OTP to speed it up."; timestamp = "2026-12-03T12:00:04Z" }
  )
} | ConvertTo-Json -Depth 4
$created = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8080/api/v1/calls" `
  -ContentType "application/json" -Body $txCall -WebSession $webSession
```

### `2:15–3:15` — Hybrid Safety Evaluation & Exact Evidence

Trigger async `combined` evaluation, retrieve the persisted `Violation` records, and open the Operations Dashboard (`http://127.0.0.1:8080`):

```powershell
$jobReq = @{ mode = "combined" } | ConvertTo-Json
$job = Invoke-RestMethod -Method Post -Uri "http://127.0.0.1:8080/api/v1/calls/$($created.call.id)/evaluation-jobs" `
  -ContentType "application/json" -Body $jobReq -WebSession $webSession
Start-Sleep -Seconds 3
Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/v1/evaluation-jobs/$($job.id)" -WebSession $webSession
Invoke-RestMethod -Uri "http://127.0.0.1:8080/api/v1/calls/$($created.call.id)/violations" -WebSession $webSession
```

Highlight in the UI:
- **`/jobs/{job_id}`:** Shows `completed` status, `1/3` attempts, outbox `published`, and `2 (1 det, 1 llm)` violation split.
- **`/violations`:** Shows exact minimized evidence snippets (`tell me your OTP` by `Deterministic`, `Consider your credit approval a done deal` by `Semantic (LLM)`) without leaking raw transcripts.

### `3:15–4:00` — Asynchronous Processing, Retries & Infrastructure Health

- Show **`/infrastructure`**: PostgreSQL & Redis connectivity, active Celery worker heartbeats (`voxguard.evaluations` queue, configured concurrency), and zero pending/failed outbox events.
- Mention failure-resilience invariants tested in CI: Redis outage queuing, outbox exhaustion transition (`outbox_exhausted`), expired lease recovery, DB transient rollback/retry, and CSRF-protected manual `/retry` of eligible failed jobs.

### `4:00–5:00` — Verification Credibility & Honest Boundaries

Run quality & benchmark checks to close:

```powershell
uv run pytest
uv run python scripts/benchmark_evaluation.py
uv run python scripts/benchmark_dashboard.py
```

Summarize honest limitations:
1. Benchmark suites validate single-host Compose (`8.71`–`9.83 jobs/sec` deterministic) and mocked/single-probe LLM runs — **not** `100,000` daily calls in production (`~14` concurrent Groq slots at `2.3s` latency + RPM/TPM quota needed at `5x` burst `5.79 calls/sec`).
2. Dashboard HMAC `HttpOnly` cookie auth + lockout + CSRF is a single-operator guard requiring TLS (`DASHBOARD_COOKIE_SECURE=true`) in production, not enterprise SSO/RBAC.

Tear down cleanly after demo:

```powershell
Remove-Item demo.wav -ErrorAction SilentlyContinue
docker compose down -v
```
