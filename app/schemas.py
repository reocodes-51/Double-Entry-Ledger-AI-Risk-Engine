from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field, model_validator


class AccountCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    account_type: Literal["USER_WALLET", "TREASURY", "ESCROW", "FEE_REVENUE"] = "USER_WALLET"
    currency: str = Field(default="USD", min_length=3, max_length=8)
    initial_balance_cents: int = Field(default=0, ge=0)
    allow_negative: bool = False


class AccountOut(BaseModel):
    id: str
    name: str
    account_type: str
    currency: str
    balance_cents: int
    allow_negative: bool
    version: int
    created_at: datetime

    model_config = {"from_attributes": True}


class TransferRequest(BaseModel):
    source_account_id: str = Field(..., min_length=1)
    destination_account_id: str = Field(..., min_length=1)
    amount_cents: int = Field(..., gt=0, description="Positive integer amount in cents")
    description: str = Field(default="Transfer", max_length=255)
    bypass_risk_block: bool = Field(default=False, description="Allow flagged transfer for simulation/testing")

    @model_validator(mode="after")
    def _distinct_accounts(self) -> "TransferRequest":
        if self.source_account_id == self.destination_account_id:
            raise ValueError("source_account_id and destination_account_id must be distinct")
        return self


class LedgerEntryOut(BaseModel):
    id: str
    transaction_id: str
    account_id: str
    direction: str
    amount_cents: int
    balance_after_cents: int
    created_at: datetime

    model_config = {"from_attributes": True}


class RiskResultOut(BaseModel):
    risk_score: float
    is_anomaly: bool
    decision: Literal["ALLOW", "REVIEW", "BLOCK"]
    reasons: list[str]
    features: dict[str, float]


class TransferResponse(BaseModel):
    transaction_id: str
    idempotency_key: str
    idempotent_replay: bool = False
    status: str
    amount_cents: int
    source_account_id: str
    destination_account_id: str
    source_balance_cents: int
    destination_balance_cents: int
    risk: RiskResultOut
    entries: list[LedgerEntryOut]
    created_at: datetime


class ReconciliationReport(BaseModel):
    total_accounts: int
    total_transactions: int
    total_entries: int
    total_debits_cents: int
    total_credits_cents: int
    global_imbalance_cents: int
    account_drift_count: int
    total_balance_drift_cents: int
    is_balanced: bool
    drifted_accounts: list[dict]


class RiskScoreRequest(BaseModel):
    source_account_id: str
    destination_account_id: str
    amount_cents: int = Field(..., gt=0)
    hour_of_day: int | None = Field(default=None, ge=0, le=23)
