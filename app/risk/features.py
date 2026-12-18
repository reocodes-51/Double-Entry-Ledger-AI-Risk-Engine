from datetime import datetime, timezone
import math

FEATURE_NAMES: list[str] = [
    "log_amount",
    "balance_depletion_ratio",
    "velocity_5m",
    "amount_zscore",
    "out_degree",
    "in_degree",
    "is_new_counterparty",
    "cycle_detected",
    "off_hours_flag",
]


def build_feature_dict(
    amount_cents: int,
    source_balance_cents: int,
    graph_features: dict[str, float],
    hour_of_day: int | None = None,
) -> dict[str, float]:
    hour = hour_of_day if hour_of_day is not None else datetime.now(timezone.utc).hour
    amount_dollars = max(amount_cents, 0) / 100.0
    denom = max(source_balance_cents, 100)
    depletion = min(amount_cents / denom, 2.0)

    return {
        "log_amount": round(math.log1p(amount_dollars), 4),
        "balance_depletion_ratio": round(depletion, 4),
        "velocity_5m": float(graph_features.get("velocity_5m", 0.0)),
        "amount_zscore": float(graph_features.get("amount_zscore", 0.0)),
        "out_degree": float(graph_features.get("out_degree", 0.0)),
        "in_degree": float(graph_features.get("in_degree", 0.0)),
        "is_new_counterparty": float(graph_features.get("is_new_counterparty", 0.0)),
        "cycle_detected": float(graph_features.get("cycle_detected", 0.0)),
        "off_hours_flag": 1.0 if 0 <= hour <= 5 else 0.0,
    }


def vectorize_features(feature_dict: dict[str, float]) -> list[float]:
    return [float(feature_dict[name]) for name in FEATURE_NAMES]
