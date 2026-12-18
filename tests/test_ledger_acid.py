from concurrent.futures import ThreadPoolExecutor
import uuid

from app.ledger.service import (
    InsufficientFundsError,
    IdempotencyConflictError,
    create_account,
    execute_transfer,
    reconcile_ledger,
)
from app.schemas import AccountCreate, TransferRequest


def test_double_entry_transfer_and_reconciliation(client):
    a1 = client.post("/api/v1/accounts", json={"name": "Alice", "initial_balance_cents": 100_000}).json()
    a2 = client.post("/api/v1/accounts", json={"name": "Bob", "initial_balance_cents": 25_000}).json()

    resp = client.post(
        "/api/v1/transfers",
        headers={"Idempotency-Key": "tx-basic-001"},
        json={
            "source_account_id": a1["id"],
            "destination_account_id": a2["id"],
            "amount_cents": 30_000,
            "description": "Test payment",
        },
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["source_balance_cents"] == 70_000
    assert body["destination_balance_cents"] == 55_000
    assert len(body["entries"]) == 2
    directions = {e["direction"] for e in body["entries"]}
    assert directions == {"DEBIT", "CREDIT"}

    rec = client.get("/api/v1/ledger/reconcile").json()
    assert rec["is_balanced"] is True
    assert rec["total_balance_drift_cents"] == 0
    assert rec["global_imbalance_cents"] == 0


def test_idempotency_replay_and_conflict(client):
    a1 = client.post("/api/v1/accounts", json={"name": "Sender", "initial_balance_cents": 50_000}).json()
    a2 = client.post("/api/v1/accounts", json={"name": "Receiver", "initial_balance_cents": 10_000}).json()

    payload = {
        "source_account_id": a1["id"],
        "destination_account_id": a2["id"],
        "amount_cents": 5_000,
        "description": "Idempotent order",
    }
    first = client.post("/api/v1/transfers", headers={"Idempotency-Key": "idem-same-1"}, json=payload)
    assert first.status_code == 201
    assert first.json()["idempotent_replay"] is False

    # Exact retry must replay cached response and NOT double-debit
    replay = client.post("/api/v1/transfers", headers={"Idempotency-Key": "idem-same-1"}, json=payload)
    assert replay.status_code == 201
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["transaction_id"] == first.json()["transaction_id"]

    # Check balance only debited once
    acc1 = client.get(f"/api/v1/accounts/{a1['id']}").json()["account"]
    assert acc1["balance_cents"] == 45_000

    # Same key with different amount must return 409 Conflict
    conflict = client.post(
        "/api/v1/transfers",
        headers={"Idempotency-Key": "idem-same-1"},
        json={**payload, "amount_cents": 9_999},
    )
    assert conflict.status_code == 409


def test_acid_rollback_on_insufficient_funds(test_db_session):
    a1 = create_account(test_db_session, AccountCreate(name="LowBal", initial_balance_cents=1_000))
    a2 = create_account(test_db_session, AccountCreate(name="Peer", initial_balance_cents=2_000))

    try:
        execute_transfer(
            test_db_session,
            TransferRequest(
                source_account_id=a1.id,
                destination_account_id=a2.id,
                amount_cents=5_000,
            ),
            idempotency_key="tx-fail-001",
        )
        assert False, "Expected InsufficientFundsError"
    except InsufficientFundsError:
        pass

    rec = reconcile_ledger(test_db_session)
    assert rec.is_balanced is True
    assert rec.total_balance_drift_cents == 0


def test_concurrent_opposing_transfers_no_deadlock_zero_drift(client):
    a1 = client.post("/api/v1/accounts", json={"name": "HotA", "initial_balance_cents": 1_000_000}).json()
    a2 = client.post("/api/v1/accounts", json={"name": "HotB", "initial_balance_cents": 1_000_000}).json()

    def do_transfer(i: int):
        src, dst = (a1["id"], a2["id"]) if i % 2 == 0 else (a2["id"], a1["id"])
        r = client.post(
            "/api/v1/transfers",
            headers={"Idempotency-Key": f"conc-{i}-{uuid.uuid4()}"},
            json={
                "source_account_id": src,
                "destination_account_id": dst,
                "amount_cents": 500,
                "description": "Opposing concurrent transfer",
                "bypass_risk_block": True,
            },
        )
        return r.status_code

    with ThreadPoolExecutor(max_workers=24) as pool:
        statuses = list(pool.map(do_transfer, range(60)))

    assert all(s == 201 for s in statuses)
    rec = client.get("/api/v1/ledger/reconcile").json()
    assert rec["is_balanced"] is True
    assert rec["total_balance_drift_cents"] == 0
