"""Unit tests untuk pencatat umpan balik like/dislike (`src/ui/feedback.py`)."""

from __future__ import annotations

import json
from pathlib import Path

from src.ui.contracts import AuditView, RunViewState
from src.ui.feedback import FeedbackLogger


def test_feedback_logger_writes_jsonl_and_truncates_preview(tmp_path: Path) -> None:
    target = tmp_path / "nested" / "ui_feedback.jsonl"
    logger = FeedbackLogger(path=target)

    run_ok = RunViewState(
        query="Q" * 200,
        run_id="run-1",
        terminated_reason="final_answer",
        audit=AuditView(grounding_verified=True, verified_citations_count=2),
    )
    run_no_audit = RunViewState(
        query="Cek stok",
        run_id="run-2",
        terminated_reason="max_steps_reached",
        audit=None,
    )

    assert logger.record("sess-1", run_ok, True) is True
    assert logger.record("sess-1", run_no_audit, False) is True

    lines = target.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2

    first = json.loads(lines[0])
    assert first["session_id"] == "sess-1"
    assert first["run_id"] == "run-1"
    assert first["liked"] is True
    assert len(first["query_preview"]) == 120
    assert first["terminated_reason"] == "final_answer"
    assert first["grounding_verified"] is True
    assert "timestamp" in first

    second = json.loads(lines[1])
    assert second["liked"] is False
    assert second["query_preview"] == "Cek stok"
    assert second["grounding_verified"] is None


def test_feedback_logger_handles_io_error_gracefully(tmp_path: Path) -> None:
    # Arahkan path ke direktori yang sudah ada agar open('a') memicu IsADirectoryError/PermissionError
    dir_path = tmp_path / "as_dir"
    dir_path.mkdir()
    logger = FeedbackLogger(path=dir_path)
    run = RunViewState(query="uji", run_id="run-err")

    assert logger.record("sess-err", run, True) is False
