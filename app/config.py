from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


BASE_DIR = Path(__file__).resolve().parent.parent


class Settings(BaseSettings):
    app_name: str = "Double-Entry Ledger & AI Risk Engine"
    database_url: str = f"sqlite:///{(BASE_DIR / 'ledger.db').as_posix()}"
    model_path: str = str(BASE_DIR / "models_artifacts" / "risk_model.joblib")
    metrics_path: str = str(BASE_DIR / "models_artifacts" / "metrics.json")
    risk_review_threshold: float = 0.60
    risk_block_threshold: float = 0.85
    block_high_risk_transfers: bool = True
    lock_timeout_seconds: float = 5.0

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")


settings = Settings()
