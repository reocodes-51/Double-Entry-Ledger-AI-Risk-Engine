from app.ledger.graph_dsa import TransactionGraphTracker
from app.risk.detector import risk_engine
from app.risk.features import build_feature_dict


def test_sklearn_model_metrics_high_accuracy():
    metrics = risk_engine.get_metrics()
    assert metrics["accuracy"] >= 0.90
    assert metrics["roc_auc"] >= 0.92
    assert "feature_importances" in metrics


def test_dsa_graph_cycle_and_velocity_detection():
    tracker = TransactionGraphTracker(window_seconds=300.0, max_cycle_depth=4)
    # Build A -> B -> C
    tracker.record_transfer("A", "B", 10_000, now=1000.0)
    tracker.record_transfer("B", "C", 10_000, now=1005.0)

    # Peek C -> A should detect a 3-node cycle
    feats = tracker.peek_features("C", "A", 10_000, now=1010.0)
    assert feats["cycle_detected"] == 1.0


def test_risk_scoring_distinguishes_normal_vs_anomalous():
    normal_feats = build_feature_dict(
        amount_cents=4_500,
        source_balance_cents=500_000,
        graph_features={
            "velocity_5m": 1.0,
            "amount_zscore": 0.1,
            "out_degree": 2.0,
            "in_degree": 2.0,
            "is_new_counterparty": 0.0,
            "cycle_detected": 0.0,
        },
        hour_of_day=14,
    )
    normal_res = risk_engine.score(normal_feats)
    assert normal_res["decision"] == "ALLOW"

    anomalous_feats = build_feature_dict(
        amount_cents=950_000,
        source_balance_cents=960_000,
        graph_features={
            "velocity_5m": 14.0,
            "amount_zscore": 5.5,
            "out_degree": 12.0,
            "in_degree": 1.0,
            "is_new_counterparty": 1.0,
            "cycle_detected": 1.0,
        },
        hour_of_day=3,
    )
    anom_res = risk_engine.score(anomalous_feats)
    assert anom_res["risk_score"] > normal_res["risk_score"]
    assert anom_res["is_anomaly"] is True
    assert anom_res["decision"] in {"REVIEW", "BLOCK"}
