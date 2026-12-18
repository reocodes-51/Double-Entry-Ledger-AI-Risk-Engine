"""200-concurrent-worker stress test & zero-drift verifier (mirrors k6_ledger_test.js)."""
import argparse
import asyncio
import statistics
import time
import uuid

import httpx


async def run_stress(base_url: str, in_process: bool, workers: int, per_worker: int) -> None:
    if in_process:
        from app.database import init_db
        from app.ledger.service import ensure_genesis_account
        from app.database import SessionLocal
        from app.main import app
        from app.risk.detector import risk_engine

        init_db()
        with SessionLocal() as db:
            ensure_genesis_account(db)
        risk_engine.ensure_loaded()
        client_ctx = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://testserver",
            timeout=30.0,
        )
    else:
        client_ctx = httpx.AsyncClient(base_url=base_url, timeout=30.0)

    async with client_ctx as client:
        accounts = []
        for i in range(10):
            r = await client.post(
                "/api/v1/accounts",
                json={
                    "name": f"stress-acc-{i}",
                    "account_type": "USER_WALLET",
                    "initial_balance_cents": 10_000_000,
                },
            )
            r.raise_for_status()
            accounts.append(r.json()["id"])

        latencies_ms: list[float] = []
        errors = 0

        async def worker(worker_id: int) -> None:
            nonlocal errors
            for j in range(per_worker):
                src = accounts[(worker_id + j) % len(accounts)]
                dst = accounts[(worker_id + j + 1) % len(accounts)]
                t0 = time.perf_counter()
                try:
                    resp = await client.post(
                        "/api/v1/transfers",
                        headers={"Idempotency-Key": f"stress-{worker_id}-{j}-{uuid.uuid4()}"},
                        json={
                            "source_account_id": src,
                            "destination_account_id": dst,
                            "amount_cents": 250,
                            "description": "200-worker stress test",
                            "bypass_risk_block": True,
                        },
                    )
                    if resp.status_code != 201:
                        errors += 1
                except Exception:
                    errors += 1
                finally:
                    latencies_ms.append((time.perf_counter() - t0) * 1000.0)

        t_start = time.perf_counter()
        await asyncio.gather(*(worker(i) for i in range(workers)))
        elapsed = time.perf_counter() - t_start

        rec = (await client.get("/api/v1/ledger/reconcile")).json()
        latencies_ms.sort()
        p50 = statistics.median(latencies_ms)
        p95 = latencies_ms[int(0.95 * len(latencies_ms)) - 1]
        p99 = latencies_ms[int(0.99 * len(latencies_ms)) - 1]

        print(f"Workers: {workers} | Total Requests: {len(latencies_ms)} | Errors: {errors}")
        print(f"Elapsed: {elapsed:.2f}s | p50: {p50:.2f}ms | p95: {p95:.2f}ms | p99: {p99:.2f}ms")
        print(f"Reconciliation: is_balanced={rec['is_balanced']} | total_balance_drift_cents={rec['total_balance_drift_cents']}")
        assert rec["is_balanced"] and rec["total_balance_drift_cents"] == 0, "Balance drift detected!"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--url", default="http://127.0.0.1:8000")
    parser.add_argument("--in-process", action="store_true")
    parser.add_argument("--workers", type=int, default=200)
    parser.add_argument("--per-worker", type=int, default=5)
    args = parser.parse_args()
    asyncio.run(run_stress(args.url, args.in_process, args.workers, args.per_worker))
