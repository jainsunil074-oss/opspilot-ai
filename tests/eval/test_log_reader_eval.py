"""Quality gate: deterministic Log Reader must meet accuracy targets on the labelled datasets."""

from pathlib import Path

from backend.services.evaluation import evaluate

ROOT = Path(__file__).resolve().parents[2] / "test-data"


def test_log_reader_meets_quality_targets() -> None:
    report = evaluate(ROOT)
    failures = [
        r
        for r in report["results"]
        if not (r["category_ok"] and r["severity_ok"] and r["service_ok"])
    ]
    assert report["cases"] == 6
    assert report["classification_accuracy"] == 1.0, failures
    assert report["severity_accuracy"] >= 0.83, failures
    assert report["service_accuracy"] >= 0.83, failures
    assert report["evidence_recall"] >= 0.9
    assert report["redaction_accuracy"] == 1.0
    assert report["avg_duration_ms"] < 500
