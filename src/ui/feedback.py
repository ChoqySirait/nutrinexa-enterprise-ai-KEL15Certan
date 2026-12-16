"""
Pencatat umpan balik pengguna (suka/tidak suka) ke berkas JSONL lokal.

Pemilik: Jaya. Tanda tangan publik adalah kontrak; isi catatan tidak boleh memuat data sensitif.
"""

from __future__ import annotations

import json
import logging
from datetime import UTC, datetime
from pathlib import Path

from src.ui.contracts import RunViewState

__all__ = ["DEFAULT_FEEDBACK_PATH", "FeedbackLogger"]

logger = logging.getLogger(__name__)
DEFAULT_FEEDBACK_PATH = Path(__file__).resolve().parents[2] / "reports" / "ui_feedback.jsonl"


class FeedbackLogger:
    """Menyimpan satu baris JSON per umpan balik; kegagalan I/O hanya dicatat di log."""

    def __init__(self, path: Path = DEFAULT_FEEDBACK_PATH) -> None:
        self.path = path

    def record(self, session_id: str, run: RunViewState, liked: bool) -> bool:
        entry = {
            "timestamp": datetime.now(UTC).isoformat(),
            "session_id": session_id,
            "run_id": run.run_id,
            "liked": liked,
            "query_preview": run.query[:120],
            "terminated_reason": run.terminated_reason,
            "grounding_verified": run.audit.grounding_verified if run.audit else None,
        }
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            logger.exception("Gagal menyimpan umpan balik pengguna")
            return False
        return True
