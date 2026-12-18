from contextlib import asynccontextmanager
import json
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Query
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import desc, select
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db, init_db
from app.ledger.graph_dsa import graph_tracker
from app.ledger.service import (
    GENESIS_ACCOUNT_ID,
    LedgerError,
    RiskBlockedError,
    create_account,
    ensure_genesis_account,
    execute_transfer,
    reconcile_ledger,
)
from app.models import Account, JournalTransaction, LedgerEntry, RiskAssessment
from app.risk.detector import risk_engine
from app.risk.features import build_feature_dict
from app.schemas import (
    AccountCreate,
    AccountOut,
    LedgerEntryOut,
    ReconciliationReport,
    RiskResultOut,
    RiskScoreRequest,
    TransferRequest,
    TransferResponse,
)

STATIC_DIR = Path(__file__).resolve().parent / "static"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with next(get_db()) as db:
        ensure_genesis_account(db)
    risk_engine.ensure_loaded()
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description="ACID Double-Entry Ledger with Ordered Row-Level Locking, Idempotency Keys, and scikit-learn AI Risk Engine.",
    lifespan=lifespan,
)

if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.exception_handler(RiskBlockedError)
async def _risk_blocked_handler(_request, exc: RiskBlockedError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": str(exc), "risk": exc.risk_result},
    )


@app.exception_handler(LedgerError)
async def _ledger_error_handler(_request, exc: LedgerError):
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


@app.get("/", include_in_schema=False)
def serve_dashboard():
    index_file = STATIC_DIR / "index.html"
    if not index_file.exists():
        return {"message": settings.app_name, "docs": "/docs"}
    return FileResponse(str(index_file))


@app.get("/health")
def health_check():
    metrics = risk_engine.get_metrics()
    return {
        "status": "ok",
        "service": settings.app_name,
        "model_accuracy": metrics.get("accuracy"),
        "model_roc_auc": metrics.get("roc_auc"),
    }


@app.post("/api/v1/accounts", response_model=AccountOut, status_code=201)
def api_create_account(payload: AccountCreate, db: Session = Depends(get_db)):
    return create_account(db, payload)


@app.get("/api/v1/accounts", response_model=list[AccountOut])
def api_list_accounts(
    include_genesis: bool = Query(default=False),
    db: Session = Depends(get_db),
):
    stmt = select(Account).order_by(Account.created_at.desc())
    if not include_genesis:
        stmt = stmt.where(Account.id != GENESIS_ACCOUNT_ID)
    return db.execute(stmt).scalars().all()


@app.get("/api/v1/accounts/{account_id}")
def api_get_account(account_id: str, db: Session = Depends(get_db)):
    acc = db.get(Account, account_id)
    if acc is None:
        raise HTTPException(status_code=404, detail=f"Account '{account_id}' not found")
    entries = db.execute(
        select(LedgerEntry)
        .where(LedgerEntry.account_id == account_id)
        .order_by(desc(LedgerEntry.created_at))
        .limit(50)
    ).scalars().all()
    return {
        "account": AccountOut.model_validate(acc),
        "recent_entries": [LedgerEntryOut.model_validate(e) for e in entries],
    }


@app.post("/api/v1/transfers", response_model=TransferResponse, status_code=201)
def api_execute_transfer(
    payload: TransferRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    db: Session = Depends(get_db),
):
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(status_code=400, detail="Missing required 'Idempotency-Key' header")
    return execute_transfer(db, payload, idempotency_key.strip())


@app.get("/api/v1/transactions")
def api_list_transactions(limit: int = Query(default=25, ge=1, le=200), db: Session = Depends(get_db)):
    txs = db.execute(
        select(JournalTransaction).order_by(desc(JournalTransaction.created_at)).limit(limit)
    ).scalars().all()
    tx_ids = [t.id for t in txs]
    entries_by_tx: dict[str, list[LedgerEntryOut]] = {tid: [] for tid in tx_ids}
    if tx_ids:
        entries = db.execute(
            select(LedgerEntry).where(LedgerEntry.transaction_id.in_(tx_ids))
        ).scalars().all()
        for e in entries:
            entries_by_tx[e.transaction_id].append(LedgerEntryOut.model_validate(e))

    return [
        {
            "id": t.id,
            "idempotency_key": t.idempotency_key,
            "tx_type": t.tx_type,
            "description": t.description,
            "status": t.status,
            "risk_score": t.risk_score,
            "created_at": t.created_at,
            "entries": entries_by_tx.get(t.id, []),
        }
        for t in txs
    ]


@app.get("/api/v1/ledger/reconcile", response_model=ReconciliationReport)
def api_reconcile_ledger(db: Session = Depends(get_db)):
    return reconcile_ledger(db)


@app.post("/api/v1/risk/score", response_model=RiskResultOut)
def api_score_risk(payload: RiskScoreRequest, db: Session = Depends(get_db)):
    source = db.get(Account, payload.source_account_id)
    source_bal = source.balance_cents if source is not None else 100_000
    graph_feats = graph_tracker.peek_features(
        payload.source_account_id,
        payload.destination_account_id,
        payload.amount_cents,
    )
    feats = build_feature_dict(
        amount_cents=payload.amount_cents,
        source_balance_cents=source_bal,
        graph_features=graph_feats,
        hour_of_day=payload.hour_of_day,
    )
    return RiskResultOut(**risk_engine.score(feats))


@app.get("/api/v1/risk/metrics")
def api_risk_metrics():
    return risk_engine.get_metrics()


@app.post("/api/v1/risk/retrain")
def api_retrain_risk():
    return risk_engine.retrain()


@app.get("/api/v1/risk/assessments")
def api_list_risk_assessments(limit: int = Query(default=25, ge=1, le=200), db: Session = Depends(get_db)):
    rows = db.execute(
        select(RiskAssessment).order_by(desc(RiskAssessment.created_at)).limit(limit)
    ).scalars().all()
    return [
        {
            "id": r.id,
            "transaction_id": r.transaction_id,
            "source_account_id": r.source_account_id,
            "destination_account_id": r.destination_account_id,
            "amount_cents": r.amount_cents,
            "risk_score": r.risk_score,
            "is_anomaly": r.is_anomaly,
            "decision": r.decision,
            "reasons": json.loads(r.reasons_json),
            "features": json.loads(r.features_json),
            "created_at": r.created_at,
        }
        for r in rows
    ]
