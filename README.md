# Double-Entry Ledger & AI Risk Engine

A transaction processing system built with FastAPI and SQLAlchemy, combining ACID-compliant double-entry accounting, concurrency-safe balance updates, idempotent APIs, and a machine learning-based risk assessment engine.

The system maintains financial consistency through balanced journal entries and ordered account locking, while analyzing transactions in real time to identify potentially suspicious activity.

## Features

### 1. Double-Entry Ledger

- Every transfer generates two journal entries: one `DEBIT` and one `CREDIT`.
- Maintains the accounting invariant: `Total Debits = Total Credits`.
- Stores transaction amounts as integer minor units (`amount_cents`) to avoid floating-point precision issues.
- Provides a reconciliation endpoint at `/api/v1/ledger/reconcile` to verify ledger consistency and detect balance discrepancies.

### 2. Concurrency Control and Deadlock Prevention

The ledger uses an ordered row-level locking mechanism to handle simultaneous transfers safely.

- `OrderedAccountLockManager` acquires account locks in canonical lexicographical order.
- Prevents circular-wait conditions when opposing transfers occur concurrently.
- Supports PostgreSQL `SELECT ... FOR UPDATE` for database-level row locking.
- Uses SQLite WAL mode with ordered application-level locks for local development.

### 3. Idempotent Transaction Processing

The transfer API supports idempotency through the `Idempotency-Key` request header.

- Generates a SHA-256 hash from the canonical request payload.
- Returns the previously stored response when an identical request is retried.
- Rejects reuse of an idempotency key with a different payload using `409 Conflict`.
- Prevents duplicate transaction processing during retries.

### 4. Real-Time Transaction Analytics

The ledger includes streaming algorithms and graph-based analysis in `app/ledger/graph_dsa.py`.

- **Sliding Window Velocity:** Uses `collections.deque` for efficient transaction-window management with O(1) amortized eviction.
- **Transfer Graph:** Maintains a directed graph of account transfers and uses bounded DFS to identify potential circular transaction patterns.
- **Online Statistics:** Implements Welford's algorithm to calculate streaming mean and variance for transaction amount analysis.

### 5. Machine Learning Risk Engine

The risk assessment module uses scikit-learn to evaluate incoming transactions.

- Combines `RandomForestClassifier` and `IsolationForest`.
- Trained on 6,000 synthetic double-entry transfer records.
- Reports 96.5% accuracy and 0.934 ROC-AUC on the held-out test set.
- Evaluates transactions in real time using transaction-related features.
- Assigns one of three risk decisions:
  - `ALLOW` – Transaction passes the risk assessment.
  - `REVIEW` – Transaction requires further inspection.
  - `BLOCK` – Transaction is rejected based on the configured risk policy.

## Technology Stack

| Component | Technology |
|---|---|
| Backend | Python, FastAPI |
| Database ORM | SQLAlchemy |
| Database | SQLite, PostgreSQL |
| Machine Learning | scikit-learn |
| Algorithms | DFS, Sliding Window, Welford's Algorithm |
| Concurrency | Row-Level Locking, Ordered Locks |
| Transaction Safety | ACID, Idempotency Keys |
| Testing | pytest |
| Load Testing | k6, Python Threading |
| API Documentation | Swagger / OpenAPI |

## Getting Started

### Prerequisites

- Python 3.10+
- Git
- k6 (optional, for load testing)

### 1. Clone the Repository

```bash
git clone https://github.com/reocodes-51/Double-Entry-Ledger-AI-Risk-Engine.git

cd Double-Entry-Ledger-AI-Risk-Engine
```

### 2. Create and Activate a Virtual Environment

Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

Linux / macOS:

```bash
python -m venv .venv
source .venv/bin/activate
```

### 3. Install Dependencies

```bash
pip install -r requirements.txt
```

### 4. Seed Demo Data (Optional)

```bash
python -m scripts.seed_demo
```

This initializes demo accounts and sample transfers for exploring the application.

### 5. Start the Application

```bash
uvicorn app.main:app --reload --port 8000
```

The application will be available at:

- Dashboard: http://127.0.0.1:8000
- Swagger API Documentation: http://127.0.0.1:8000/docs

## Testing

Run the test suite:

```bash
pytest -v
```

Run the Python concurrency stress test (with the API server running):

```bash
python -m scripts.stress_test
```

Run the k6 load test:

```bash
k6 run loadtest/k6_ledger_test.js
```

Alternatively, if Docker Compose is configured with the load-testing profile:

```bash
docker compose --profile loadtest up
```

The load-testing setup is designed to evaluate API behavior under concurrent transaction workloads, including simultaneous account transfers.

## Project Structure

```text
Double-Entry-Ledger-AI-Risk-Engine/
│
├── app/
│   ├── ledger/
│   │   ├── lock_manager.py
│   │   └── graph_dsa.py
│   │
│   ├── risk/
│   │
│   └── main.py
│
├── scripts/
│   ├── seed_demo.py
│   └── stress_test.py
│
├── loadtest/
│   └── k6_ledger_test.js
│
├── requirements.txt
└── README.md
```

## Engineering Considerations

This project focuses on several challenges commonly encountered in financial transaction systems:

- Maintaining consistent account balances across concurrent transactions.
- Preventing duplicate processing when clients retry API requests.
- Preserving accounting invariants through double-entry journal records.
- Detecting unusual transaction patterns using graph algorithms and statistical analysis.
- Combining supervised classification with unsupervised anomaly detection.
- Evaluating application behavior under concurrent workloads.

## Author

**Rajyavardhan Singh Rathore**

GitHub: [reocodes-51](https://github.com/reocodes-51)

