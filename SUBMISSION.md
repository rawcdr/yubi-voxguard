# Yubi Engineering Campus Challenge — Technical Submission

> **Status:** Phase 0 (Repository & Service Foundation) Complete. Feature implementation, benchmarks, and evaluation metrics will be populated in subsequent phases.

## 1. Project & Team Overview

- **Project Name:** VoxGuard
- **Problem Statement:** Problem Statement 4 – AI Voice Agent Safety & Invariant Verification
- **Repository:** `yubi-voxguard`

## 2. Problem Understanding & Target Scale

- **Objective:** Continuously audit autonomous voice agents operating at a target scale of 100,000 daily calls to detect policy violations and safety breaches.
- **Key Risks Addressed:** *(To be detailed in Phase 1)*

## 3. System Architecture

- **Current State (Phase 0):** Minimal FastAPI service skeleton with typed Pydantic Settings configuration, secret-redacting logging, `/health` endpoint, automated tests, CI checks, and non-root Docker packaging.
- **Target Architecture (Phase 1+):** *(Placeholder for ingestion, STT, invariant verification engine, LLM safety judge, storage, and dashboard diagrams)*

## 4. Safety Invariants & Verification Methodology

- *(Placeholder — to be defined and implemented in subsequent phases)*

## 5. Scalability & Throughput Design (100,000 Calls/Day)

- *(Placeholder — to be designed and benchmarked in subsequent phases)*

## 6. Tech Stack & Implementation Details

- **Language & Runtime:** Python 3.11+ (`3.13` verified locally)
- **Web Framework:** FastAPI + Uvicorn
- **Configuration & Validation:** Pydantic + Pydantic Settings + `python-dotenv`
- **AI SDK (Configured for Phase 1+):** `groq`
- **Tooling:** `uv`, `pytest`, `httpx`, `ruff`, `mypy`, Docker, GitHub Actions

## 7. Evaluation & Benchmarks

- *(No benchmarks run in Phase 0; real measured results will be added only after Phase 1+ implementation and load testing)*

## 8. Trade-offs, Limitations & Future Work

- *(Placeholder — to be updated as phases progress)*

## 9. Setup & Reproduction Instructions

See [README.md](./README.md) for Phase 0 setup, execution, and verification commands.
