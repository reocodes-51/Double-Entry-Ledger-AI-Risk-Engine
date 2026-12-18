from datetime import datetime, timezone
import hashlib
import json

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import settings
from app.ledger.graph_dsa import graph_tracker
from app.ledger.lock_manager import account_lock_manager
from app.models import Account, IdempotencyRecord, JournalTransaction, LedgerEntry, RiskAssessment
from app.risk.detector import risk_engine
from app.risk.features import build_feature_dict
from app.schemas import (
    AccountCreate,
    LedgerEntryOut,
    ReconciliationReport,
    RiskResultOut,
    TransferRequest,
    TransferResponse,
)

GENESIS_ACCOUNT_ID = "00000000-0000-0000-0000-000000000001"


class LedgerError(Exception):
    status_code: int = 400


class AccountNotFoundError(LedgerError):
    status_code = 404


class InsufficientFundsError(LedgerError):
    status_code = 422


class CurrencyMismatchError(LedgerError):
    status_code = 400


class IdempotencyConflictError(LedgerError):
    status_code = 409


class RiskBlockedError(LedgerError):
    status_code = 403

    def __init__(self, risk_result: dict) -> None:
        self.risk_result = risk_result
        super().__init__(f"Transfer blocked by AI Risk Engine (score={risk_result['risk_score']})")


def _compute_request_hash(payload: TransferRequest) -> str:
    canonical = json.dumps(
        {
            "source_account_id": payload.source_account_id,
            "destination_account_id": payload.destination_account_id,
            "amount_cents": payload.amount_cents,
            "description": payload.description,
        },
        sort_keys=True,
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def ensure_genesis_account(db: Session) -> Account:
    genesis = db.get(Account, GENESIS_ACCOUNT_ID)
    if genesis is None:
        genesis = Account(
            id=GENESIS_ACCOUNT_ID,
            name="System Genesis Treasury",
            account_type="TREASURY",
            currency="USD",
            balance_cents=0,
            allow_negative=True,
            version=1,
        )
        db.add(genesis)
        db.commit()
        db.refresh(genesis)
    return genesis


def create_account(db: Session, payload: AccountCreate) -> Account:
    ensure_genesis_account(db)
    account = Account(
        name=payload.name,
        account_type=payload.account_type,
        currency=payload.currency.upper(),
        balance_cents=0,
        allow_negative=payload.allow_negative,
        version=1,
    )
    db.add(account)
    db.flush()

    if payload.initial_balance_cents > 0:
        with account_lock_manager.acquire_ordered([GENESIS_ACCOUNT_ID, account.id], timeout=settings.lock_timeout_seconds):
            genesis = db.get(Account, GENESIS_ACCOUNT_ID)
            assert genesis is not None
            genesis.balance_cents -= payload.initial_balance_cents
            genesis.version += 1
            account.balance_cents += payload.initial_balance_cents
            account.version += 1

            tx = JournalTransaction(
                idempotency_key=f"init-{account.id}",
                request_hash=hashlib.sha256(account.id.encode("utf-8")).hexdigest(),
                tx_type="DEPOSIT",
                description=f"Initial funding for {account.name}",
                status="POSTED",
                risk_score=0.0,
            )
            db.add(tx)
            db.flush()

            db.add_all([
                LedgerEntry(
                    transaction_id=tx.id,
                    account_id=GENESIS_ACCOUNT_ID,
                    direction="DEBIT",
                    amount_cents=payload.initial_balance_cents,
                    balance_after_cents=genesis.balance_cents,
                ),
                LedgerEntry(
                    transaction_id=tx.id,
                    account_id=account.id,
                    direction="CREDIT",
                    amount_cents=payload.initial_balance_cents,
                    balance_after_cents=account.balance_cents,
                ),
            ])

    db.commit()
    db.refresh(account)
    return account


def _check_idempotency(db: Session, key: str, req_hash: str) -> TransferResponse | None:
    record = db.get(IdempotencyRecord, key)
    if record is None:
        return None
    if record.request_hash != req_hash:
        raise IdempotencyConflictError(
            f"Idempotency-Key '{key}' was already used with a different transfer payload."
        )
    data = json.loads(record.response_body)
    data["idempotent_replay"] = True
    return TransferResponse(**data)


def execute_transfer(
    db: Session,
    payload: TransferRequest,
    idempotency_key: str,
) -> TransferResponse:
    req_hash = _compute_request_hash(payload)

    # Fast-path idempotency check before acquiring locks
    cached = _check_idempotency(db, idempotency_key, req_hash)
    if cached is not None:
        return cached

    with account_lock_manager.acquire_ordered(
        [payload.source_account_id, payload.destination_account_id],
        timeout=settings.lock_timeout_seconds,
    ):
        # Double-check idempotency inside lock to prevent duplicate concurrent execution
        cached = _check_idempotency(db, idempotency_key, req_hash)
        if cached is not None:
            return cached

        ordered_ids = sorted([payload.source_account_id, payload.destination_account_id])
        stmt = select(Account).where(Account.id.in_(ordered_ids)).order_by(Account.id)
        if db.bind is not None and db.bind.dialect.name != "sqlite":
            stmt = stmt.with_for_update()

        accounts = {acc.id: acc for acc in db.execute(stmt).scalars().all()}
        source = accounts.get(payload.source_account_id)
        dest = accounts.get(payload.destination_account_id)

        if source is None:
            raise AccountNotFoundError(f"Source account '{payload.source_account_id}' not found")
        if dest is None:
            raise AccountNotFoundError(f"Destination account '{payload.destination_account_id}' not found")
        if source.currency != dest.currency:
            raise CurrencyMismatchError(f"Currency mismatch: {source.currency} vs {dest.currency}")
        if not source.allow_negative and source.balance_cents < payload.amount_cents:
            raise InsufficientFundsError(
                f"Insufficient funds in '{source.id}': balance={source.balance_cents}, requested={payload.amount_cents}"
            )

        # AI Risk Scoring with DSA graph & streaming features
        graph_feats = graph_tracker.peek_features(source.id, dest.id, payload.amount_cents)
        feature_dict = build_feature_dict(
            amount_cents=payload.amount_cents,
            source_balance_cents=source.balance_cents,
            graph_features=graph_feats,
        )
        risk = risk_engine.score(feature_dict)

        if risk["decision"] == "BLOCK" and settings.block_high_risk_transfers and not payload.bypass_risk_block:
            blocked_audit = RiskAssessment(
                transaction_id=None,
                source_account_id=source.id,
                destination_account_id=dest.id,
                amount_cents=payload.amount_cents,
                risk_score=risk["risk_score"],
                is_anomaly=risk["is_anomaly"],
                decision="BLOCK",
                reasons_json=json.dumps(risk["reasons"]),
                features_json=json.dumps(risk["features"]),
            )
            db.add(blocked_audit)
            db.commit()
            raise RiskBlockedError(risk)

        try:
            source.balance_cents -= payload.amount_cents
            source.version += 1
            dest.balance_cents += payload.amount_cents
            dest.version += 1

            tx_status = "FLAGGED" if risk["decision"] == "REVIEW" else "POSTED"
            tx = JournalTransaction(
                idempotency_key=idempotency_key,
                request_hash=req_hash,
                tx_type="TRANSFER",
                description=payload.description,
                status=tx_status,
                risk_score=risk["risk_score"],
            )
            db.add(tx)
            db.flush()

            debit_entry = LedgerEntry(
                transaction_id=tx.id,
                account_id=source.id,
                direction="DEBIT",
                amount_cents=payload.amount_cents,
                balance_after_cents=source.balance_cents,
            )
            credit_entry = LedgerEntry(
                transaction_id=tx.id,
                account_id=dest.id,
                direction="CREDIT",
                amount_cents=payload.amount_cents,
                balance_after_cents=dest.balance_cents,
            )
            # Double-entry invariant check
            assert debit_entry.amount_cents == credit_entry.amount_cents

            db.add_all([debit_entry, credit_entry])
            db.flush()

            assessment = RiskAssessment(
                transaction_id=tx.id,
                source_account_id=source.id,
                destination_account_id=dest.id,
                amount_cents=payload.amount_cents,
                risk_score=risk["risk_score"],
                is_anomaly=risk["is_anomaly"],
                decision=risk["decision"],
                reasons_json=json.dumps(risk["reasons"]),
                features_json=json.dumps(risk["features"]),
            )
            db.add(assessment)

            response = TransferResponse(
                transaction_id=tx.id,
                idempotency_key=idempotency_key,
                idempotent_replay=False,
                status=tx.status,
                amount_cents=payload.amount_cents,
                source_account_id=source.id,
                destination_account_id=dest.id,
                source_balance_cents=source.balance_cents,
                destination_balance_cents=dest.balance_cents,
                risk=RiskResultOut(**risk),
                entries=[
                    LedgerEntryOut.model_validate(debit_entry),
                    LedgerEntryOut.model_validate(credit_entry),
                ],
                created_at=tx.created_at or datetime.now(timezone.utc),
            )

            db.add(
                IdempotencyRecord(
                    key=idempotency_key,
                    request_hash=req_hash,
                    status_code=201,
                    response_body=response.model_dump_json(),
                )
            )
            db.commit()
        except Exception:
            db.rollback()
            raise

        # Update in-memory DSA tracker only after ACID commit succeeds
        graph_tracker.record_transfer(source.id, dest.id, payload.amount_cents)
        return response


def reconcile_ledger(db: Session) -> ReconciliationReport:
    """Verify zero balance drift across all accounts and global double-entry sum."""
    accounts = db.execute(select(Account)).scalars().all()
    total_transactions = db.execute(select(func.count(JournalTransaction.id))).scalar_one()
    total_entries = db.execute(select(func.count(LedgerEntry.id))).scalar_one()

    entry_sums = db.execute(
        select(
            LedgerEntry.account_id,
            LedgerEntry.direction,
            func.coalesce(func.sum(LedgerEntry.amount_cents), 0),
        ).group_by(LedgerEntry.account_id, LedgerEntry.direction)
    ).all()

    debits_by_acc: dict[str, int] = {}
    credits_by_acc: dict[str, int] = {}
    total_debits = 0
    total_credits = 0

    for acc_id, direction, total in entry_sums:
        val = int(total or 0)
        if direction == "DEBIT":
            debits_by_acc[acc_id] = val
            total_debits += val
        elif direction == "CREDIT":
            credits_by_acc[acc_id] = val
            total_credits += val

    drifted_accounts: list[dict] = []
    total_drift = 0
    for acc in accounts:
        expected_balance = credits_by_acc.get(acc.id, 0) - debits_by_acc.get(acc.id, 0)
        drift = acc.balance_cents - expected_balance
        if drift != 0:
            total_drift += abs(drift)
            drifted_accounts.append({
                "account_id": acc.id,
                "name": acc.name,
                "stored_balance_cents": acc.balance_cents,
                "ledger_computed_cents": expected_balance,
                "drift_cents": drift,
            })

    global_imbalance = total_debits - total_credits
    is_balanced = (global_imbalance == 0) and (total_drift == 0)

    return ReconciliationReport(
        total_accounts=len(accounts),
        total_transactions=int(total_transactions),
        total_entries=int(total_entries),
        total_debits_cents=total_debits,
        total_credits_cents=total_credits,
        global_imbalance_cents=global_imbalance,
        account_drift_count=len(drifted_accounts),
        total_balance_drift_cents=total_drift,
        is_balanced=is_balanced,
        drifted_accounts=drifted_accounts,
    )
