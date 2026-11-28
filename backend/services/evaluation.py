"""Log Reader evaluation harness: scores classification against labelled datasets.

Run inside the backend container:  python -m backend.services.evaluation test-data
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

from backend.agents.log_reader import LogReaderAgent
from backend.core.redaction import redact_text
from backend.schemas.agents import LogFileInput, LogReaderInput
from backend.tools.log_classifier import SeverityClassifier
from backend.tools.log_parser import LogParser

DEFAULT_CRITICAL_SERVICES = ["payment", "checkout", "billing", "auth"]


def evaluate(data_root: Path, agent: LogReaderAgent | None = None) -> dict[str, Any]:
    agent = agent or LogReaderAgent(
        parser=LogParser(), classifier=SeverityClassifier(DEFAULT_CRITICAL_SERVICES)
    )
    spec = json.loads((data_root / "eval" / "expected.json").read_text())
    results: list[dict[str, Any]] = []
    for case in spec["cases"]:
        raw = (data_root / "samples" / case["file"]).read_text()
        redacted = redact_text(raw)
        started = time.perf_counter()
        out = agent.run(
            LogReaderInput(
                files=[
                    LogFileInput(
                        file_id=case["file"],
                        filename=case["file"],
                        file_format=case["format"],
                        content=redacted.text,
                    )
                ]
            )
        )
        elapsed_ms = (time.perf_counter() - started) * 1000
        top = out.issues[0] if out.issues else None
        evidence_text = " ".join(s for i in out.issues[:3] for s in i.sample_messages)
        evidence_hits = [e for e in case["root_cause_evidence"] if e in evidence_text]
        results.append(
            {
                "file": case["file"],
                "category": out.primary_category.value,
                "category_ok": out.primary_category.value == case["expected_category"],
                "severity": out.severity.value,
                "severity_ok": out.severity.value == case["expected_severity"],
                "service": top.service if top else None,
                "service_ok": bool(top and top.service == case["expected_service"]),
                "evidence_recall": len(evidence_hits) / len(case["root_cause_evidence"]),
                "redactions": redacted.count,
                "redaction_ok": redacted.count >= case["expected_redactions_min"],
                "duration_ms": round(elapsed_ms, 2),
                "tokens": out.usage.prompt_tokens + out.usage.completion_tokens,
            }
        )
    n = len(results)

    def rate(key: str) -> float:
        return round(sum(1 for r in results if r[key]) / n, 3)

    return {
        "cases": n,
        "classification_accuracy": rate("category_ok"),
        "severity_accuracy": rate("severity_ok"),
        "service_accuracy": rate("service_ok"),
        "evidence_recall": round(sum(r["evidence_recall"] for r in results) / n, 3),
        "redaction_accuracy": rate("redaction_ok"),
        "avg_duration_ms": round(sum(r["duration_ms"] for r in results) / n, 2),
        "total_tokens": sum(r["tokens"] for r in results),
        "results": results,
    }


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else "test-data")
    print(json.dumps(evaluate(root), indent=2))
