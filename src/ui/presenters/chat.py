"""
Presenter percakapan: menyusun daftar pesan format `messages` Gradio dari keadaan sesi.

Pemilik: Josua. Pesan berupa dict {"role", "content", "metadata"?} agar dapat diuji tanpa Gradio;
`metadata` mengikuti format pesan alat Gradio (title/status/duration). Tanda tangan fungsi adalah kontrak.
"""

from __future__ import annotations

from typing import Any

from src.ui.contracts import UiSessionState
from src.ui.presenters.sources import linkify_citations, render_audit_badge
from src.ui.texts import TERMINATION_MESSAGES

__all__ = ["build_chat_messages"]


def build_chat_messages(session: UiSessionState) -> list[dict[str, Any]]:
    """Seluruh giliran sesi → daftar pesan untuk `gr.Chatbot` (format messages)."""
    messages: list[dict[str, Any]] = []
    for run in session.runs:
        messages.append({"role": "user", "content": run.query})
        if session.settings.show_trace_in_chat:
            for call in run.tool_calls:
                done = call.status not in {"pending", "awaiting_approval"}
                metadata: dict[str, Any] = {"title": f"🔧 {call.tool_name}", "status": "done" if done else "pending"}
                if call.latency_ms is not None:
                    metadata["duration"] = round(call.latency_ms / 1000, 2)
                messages.append({"role": "assistant", "content": call.status, "metadata": metadata})
        answer = linkify_citations(run.display_answer, run.cited)
        note = TERMINATION_MESSAGES.get(run.terminated_reason or "", "")
        badge = render_audit_badge(run)
        content = "\n\n".join(part for part in (answer, note, badge) if part)
        messages.append({"role": "assistant", "content": content or "…"})
    return messages
