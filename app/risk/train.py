import json
from pathlib import Path

import joblib
import numpy as np
from sklearn.ensemble import IsolationForest, RandomForestClassifier
from sklearn.metrics import accuracy_score, confusion_matrix, f1_score, precision_score, recall_score, roc_auc_score
from sklearn.model_selection import train_test_split
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from app.config import settings
from app.risk.features import FEATURE_NAMES


def generate_synthetic_dataset(n_samples: int = 6000, seed: int = 42) -> tuple[np.ndarray, np.ndarray]:
    """
    Generate realistic double-entry transfer features with normal & anomalous regimes:
    - Normal transfers (~82%): moderate amounts, low depletion, low velocity, rare cycles
    - Anomalous transfers (~18%): account-drain spikes, velocity bursts, wash cycles, off-hours new-peer
    """
    rng = np.random.default_rng(seed)
    n_anom = int(n_samples * 0.18)
    n_norm = n_samples - n_anom

    # Normal behavior
    norm_log_amt = rng.normal(loc=4.2, scale=1.0, size=n_norm).clip(0.5, 8.0)
    norm_depletion = rng.beta(a=1.5, b=8.0, size=n_norm).clip(0.001, 0.75)
    norm_velocity = rng.poisson(lam=1.2, size=n_norm).astype(float).clip(0, 6)
    norm_zscore = rng.normal(loc=0.0, scale=0.9, size=n_norm).clip(-2.5, 2.5)
    norm_out_deg = rng.poisson(lam=3.0, size=n_norm).astype(float).clip(0, 15)
    norm_in_deg = rng.poisson(lam=2.5, size=n_norm).astype(float).clip(0, 15)
    norm_new_peer = rng.binomial(n=1, p=0.22, size=n_norm).astype(float)
    norm_cycle = rng.binomial(n=1, p=0.02, size=n_norm).astype(float)
    norm_off_hours = rng.binomial(n=1, p=0.10, size=n_norm).astype(float)

    X_norm = np.column_stack([
        norm_log_amt,
        norm_depletion,
        norm_velocity,
        norm_zscore,
        norm_out_deg,
        norm_in_deg,
        norm_new_peer,
        norm_cycle,
        norm_off_hours,
    ])
    y_norm = np.zeros(n_norm, dtype=int)

    # Anomalous behavior across 4 fraud archetypes (with realistic overlap)
    archetype = rng.integers(0, 4, size=n_anom)
    anom_log_amt = rng.normal(loc=6.8, scale=1.3, size=n_anom).clip(2.0, 11.5)
    anom_depletion = rng.beta(a=5.0, b=1.8, size=n_anom).clip(0.15, 1.0)
    anom_velocity = rng.poisson(lam=6.5, size=n_anom).astype(float).clip(0, 25)
    anom_zscore = rng.normal(loc=3.4, scale=1.4, size=n_anom).clip(-0.5, 10.0)
    anom_out_deg = rng.poisson(lam=6.5, size=n_anom).astype(float).clip(0, 30)
    anom_in_deg = rng.poisson(lam=2.0, size=n_anom).astype(float).clip(0, 20)
    anom_new_peer = rng.binomial(n=1, p=0.72, size=n_anom).astype(float)
    anom_cycle = np.where(archetype == 2, 1.0, rng.binomial(n=1, p=0.15, size=n_anom).astype(float))
    anom_off_hours = np.where(archetype == 3, 1.0, rng.binomial(n=1, p=0.45, size=n_anom).astype(float))

    # Archetype 1: velocity burst with smaller amounts
    burst_mask = archetype == 1
    anom_log_amt[burst_mask] = rng.normal(loc=4.8, scale=1.1, size=burst_mask.sum()).clip(1.5, 8.5)
    anom_velocity[burst_mask] = rng.poisson(lam=11.0, size=burst_mask.sum()).astype(float).clip(4, 30)

    X_anom = np.column_stack([
        anom_log_amt,
        anom_depletion,
        anom_velocity,
        anom_zscore,
        anom_out_deg,
        anom_in_deg,
        anom_new_peer,
        anom_cycle,
        anom_off_hours,
    ])
    y_anom = np.ones(n_anom, dtype=int)

    X = np.vstack([X_norm, X_anom])
    y = np.concatenate([y_norm, y_anom])

    # Add 3.5% label noise so evaluation reflects realistic non-trivial boundary
    flip_idx = rng.choice(n_samples, size=int(0.035 * n_samples), replace=False)
    y[flip_idx] = 1 - y[flip_idx]

    perm = rng.permutation(n_samples)
    return X[perm], y[perm]


def train_and_save_model(
    model_path: str | Path | None = None,
    metrics_path: str | Path | None = None,
) -> dict:
    model_out = Path(model_path or settings.model_path)
    metrics_out = Path(metrics_path or settings.metrics_path)
    model_out.parent.mkdir(parents=True, exist_ok=True)
    metrics_out.parent.mkdir(parents=True, exist_ok=True)

    X, y = generate_synthetic_dataset(n_samples=6000, seed=42)
    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=0.25, random_state=42, stratify=y
    )

    classifier = Pipeline([
        ("scaler", StandardScaler()),
        ("rf", RandomForestClassifier(
            n_estimators=180,
            max_depth=10,
            min_samples_leaf=4,
            class_weight="balanced",
            random_state=42,
            n_jobs=1,
        )),
    ])
    classifier.fit(X_train, y_train)

    # Unsupervised IsolationForest trained on normal baseline for novelty detection
    iso_pipeline = Pipeline([
        ("scaler", StandardScaler()),
        ("iso", IsolationForest(
            n_estimators=150,
            contamination=0.18,
            random_state=42,
            n_jobs=1,
        )),
    ])
    iso_pipeline.fit(X_train[y_train == 0])

    y_prob = classifier.predict_proba(X_test)[:, 1]
    y_pred = (y_prob >= 0.50).astype(int)

    tn, fp, fn, tp = confusion_matrix(y_test, y_pred).ravel()
    rf_model = classifier.named_steps["rf"]
    importances = {
        name: round(float(imp), 4)
        for name, imp in zip(FEATURE_NAMES, rf_model.feature_importances_)
    }

    metrics = {
        "model_type": "RandomForestClassifier + IsolationForest (scikit-learn)",
        "train_samples": int(len(X_train)),
        "test_samples": int(len(X_test)),
        "accuracy": round(float(accuracy_score(y_test, y_pred)), 4),
        "precision": round(float(precision_score(y_test, y_pred)), 4),
        "recall": round(float(recall_score(y_test, y_pred)), 4),
        "f1_score": round(float(f1_score(y_test, y_pred)), 4),
        "roc_auc": round(float(roc_auc_score(y_test, y_prob)), 4),
        "confusion_matrix": {"tn": int(tn), "fp": int(fp), "fn": int(fn), "tp": int(tp)},
        "feature_importances": importances,
    }

    bundle = {
        "classifier": classifier,
        "isolation_forest": iso_pipeline,
        "feature_names": FEATURE_NAMES,
        "metrics": metrics,
    }
    joblib.dump(bundle, model_out)
    metrics_out.write_text(json.dumps(metrics, indent=2), encoding="utf-8")
    return metrics


if __name__ == "__main__":
    report = train_and_save_model()
    print(json.dumps(report, indent=2))
