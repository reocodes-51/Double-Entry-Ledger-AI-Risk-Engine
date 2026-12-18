"""Seed demo accounts and sample double-entry transfers."""
from app.database import SessionLocal, init_db
from app.ledger.service import create_account, ensure_genesis_account, execute_transfer
from app.risk.detector import risk_engine
from app.schemas import AccountCreate, TransferRequest


def seed() -> None:
    init_db()
    risk_engine.ensure_loaded()
    with SessionLocal() as db:
        ensure_genesis_account(db)
        alice = create_account(db, AccountCreate(name="Alice Operating", initial_balance_cents=250_000))
        bob = create_account(db, AccountCreate(name="Bob Merchant", initial_balance_cents=120_000))
        escrow = create_account(db, AccountCreate(name="Escrow Settlement", account_type="ESCROW", initial_balance_cents=500_000))

        execute_transfer(
            db,
            TransferRequest(
                source_account_id=alice.id,
                destination_account_id=bob.id,
                amount_cents=15_000,
                description="Invoice #1042 settlement",
            ),
            idempotency_key="seed-tx-001",
        )
        execute_transfer(
            db,
            TransferRequest(
                source_account_id=escrow.id,
                destination_account_id=alice.id,
                amount_cents=40_000,
                description="Escrow milestone release",
            ),
            idempotency_key="seed-tx-002",
        )
        print("Seeded 3 accounts and 2 double-entry transfers.")


if __name__ == "__main__":
    seed()
