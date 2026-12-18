# Double-Entry Ledger & AI Risk Engine (`reocodes-51/Double-Entry-Ledger-AI-Risk-Engine`)

An ACID-compliant **Double-Entry Ledger** and real-time **scikit-learn AI Risk Engine** built with **FastAPI**, **SQLAlchemy**, **ordered row-level locking**, **idempotency keys**, and **k6** load-testing.

## Key Engineering Highlights

- **ACID Double-Entry Accounting**:
  - Every transfer writes balanced `DEBIT` and `CREDIT` postings (`SUM(debits) == SUM(credits)`), using integer minor units (`amount_cents`) to eliminate floating-point rounding drift.
  - `/api/v1/ledger/reconcile` verifies `0` balance drift across all accounts and journal entries.
- **Deadlock-Free Row-Level Locking (DSA)**:
  - `OrderedAccountLockManager` (`app/ledger/lock_manager.py`) enforces canonical lexicographical lock ordering on `account_id`s, eliminating Coffman's circular-wait condition under opposing concurrent transfers (`A -> B` and `B -> A`).
  - Supports PostgreSQL `SELECT ... FOR UPDATE` in production and SQLite WAL + ordered locks locally.
- **Idempotency Keys**:
  - `Idempotency-Key` header with SHA-256 canonical payload hashing: safe retries return cached responses (`idempotent_replay: true`), while mismatched payloads return `409 Conflict`.
- **DSA Real-Time Graph & Streaming Features (`app/ledger/graph_dsa.py`)**:
  - **Sliding-Window Velocity** (`collections.deque` with $O(1)$ amortized eviction)
  - **Directed Transfer Graph** with bounded DFS cycle detection (detects round-trip / wash-trading loops)
  - **Welford's Online Algorithm** ($O(1)$ streaming mean & variance for amount z-score)
- **scikit-learn AI Risk Engine (`app/risk/`)**:
  - Ensemble of `RandomForestClassifier` + `IsolationForest` trained on 6,000 synthetic double-entry transfers (`96.5%` accuracy, `0.934` ROC-AUC on held-out test set).
  - Scores every transfer in real time and assigns `ALLOW`, `REVIEW`, or `BLOCK`.

## Quickstart (Local)

```powershell
# 1. Activate virtual environment
.\.venv\Scripts\Activate.ps1

# 2. (Optional) Seed demo accounts & transfers
python -m scripts.seed_demo

# 3. Start API & Interactive Dashboard
uvicorn app.main:app --reload --port 8000
```

Open **http://127.0.0.1:8000** for the live dashboard or **http://127.0.0.1:8000/docs** for Swagger API docs.

## Testing & Load Testing

```powershell
# Run pytest suite
pytest -v

# Run 200-concurrent-worker Python stress test (while server is running)
python -m scripts.stress_test

# Run k6 200-VU load test (with k6 installed or via docker compose --profile loadtest up)
k6 run loadtest/k6_ledger_test.js
```
