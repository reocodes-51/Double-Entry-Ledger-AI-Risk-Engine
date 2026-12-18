import json
from pathlib import Path
import threading

import joblib
import numpy as np

from app.config import settings
from app.risk.features import vectorize_features
from app.risk.train import train_and_save_model


class RiskEngine:
    """Real-time scikit-learn anomaly & fraud risk scorer."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._bundle: dict | None = None

    def ensure_loaded(self) -> dict:
        with self._lock:
            if self._bundle is not None:
                return self._bundle
            model_file = Path(settings.model_path)
            if not model_file.exists():
                train_and_save_model(model_path=model_file, metrics_path=settings.metrics_path)
            self._bundle = joblib.load(model_file)
            return self._bundle

    def retrain(self) -> dict:
        with self._lock:
            metrics = train_and_save_model(
                model_path=settings.model_path,
                metrics_path=settings.metrics_path,
            )
            self._bundle = joblib.load(settings.model_path)
            return metrics

    def get_metrics(self) -> dict:
        metrics_file = Path(settings.metrics_path)
        if metrics_file.exists():
            return json.loads(metrics_file.read_text(encoding="utf-8"))
        bundle = self.ensure_loaded()
        return bundle["metrics"]

    def score(self, feature_dict: dict[str, float]) -> dict:
        bundle = self.ensure_loaded()
        vec = np.array([vectorize_features(feature_dict)], dtype=float)

        rf_prob = float(bundle["classifier"].predict_proba(vec)[0, 1])
        # IsolationForest decision_function: >0 is normal, <0 is outlier
        iso_raw = float(bundle["isolation_forest"].decision_function(vec)[0])
        iso_risk = float(np.clip(0.5 - iso_raw, 0.0, 1.0))

        # Weighted ensemble: 80% supervised RF probability + 20% unsupervised IsolationForest
        risk_score = round(float(np.clip(0.80 * rf_prob + 0.20 * iso_risk, 0.0, 1.0)), 4)

        reasons: list[str] = []
        if feature_dict["balance_depletion_ratio"] >= 0.70:
            reasons.append("High balance depletion ratio (>=70%)")
        if feature_dict["velocity_5m"] >= 5.0:
            reasons.append("Elevated 5-minute transfer velocity")
        if feature_dict["amount_zscore"] >= 2.5:
            reasons.append("Transfer amount is a statistical outlier (z >= 2.5)")
        if feature_dict["cycle_detected"] >= 1.0:
            reasons.append("Directed graph cycle / round-trip pattern detected")
        if feature_dict["is_new_counterparty"] >= 1.0 and feature_dict["off_hours_flag"] >= 1.0:
            reasons.append("Off-hours transfer to new counterparty")

        if risk_score >= settings.risk_block_threshold:
            decision = "BLOCK"
            is_anomaly = True
        elif risk_score >= settings.risk_review_threshold:
            decision = "REVIEW"
            is_anomaly = True
        else:
            decision = "ALLOW"
            is_anomaly = False

        if not reasons and is_anomaly:
            reasons.append("Multi-feature anomaly detected by scikit-learn ensemble")

        return {
            "risk_score": risk_score,
            "is_anomaly": is_anomaly,
            "decision": decision,
            "reasons": reasons,
            "features": feature_dict,
        }


risk_engine = RiskEngine()
