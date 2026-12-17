"""
Presenter percakapan: menyusun daftar pesan format `messages` Gradio dari keadaan sesi.

Pemilik: Josua. Pesan berupa dict {"role", "content", "metadata"?} agar dapat diuji tanpa Gradio;
`metadata` mengikuti format pesan alat Gradio (title/status/duration). Tanda tangan fungsi adalah kontrak.
"""

from __future__ import annotations

from typing import Any

from src.ui.contracts import ToolCallView, UiSessionState
from src.ui.formatting import format_duration_ms
from src.ui.presenters.sources import linkify_citations, render_audit_badge
from src.ui.texts import (
    TERMINATION_MESSAGES,
    TOOL_STATUS_LABELS,
    error_message_for_code,
    tool_label,
)

__all__ = ["build_chat_messages", "build_chat_messages_with_runs"]


def _format_tool_bubble_content(call: ToolCallView) -> str:
    status_txt = TOOL_STATUS_LABELS.get(call.status, call.status)
    if call.status in {"pending", "awaiting_approval"}:
        return status_txt
    if call.status in {"rejected", "recoverable", "terminal", "error"}:
        code = call.error_code or ("TOOL_CALL_REJECTED_BY_USER" if call.status == "rejected" else None)
        err_msg = error_message_for_code(code)
        if call.latency_ms is not None and call.status != "rejected":
            return f"{status_txt} · {format_duration_ms(call.latency_ms)} · {err_msg}"
        return f"{status_txt} · {err_msg}"
    if call.latency_ms is not None:
        return f"{status_txt} · {format_duration_ms(call.latency_ms)}"
    return status_txt


def build_chat_messages_with_runs(session: UiSessionState) -> list[tuple[dict[str, Any], int]]:
    """Menyusun daftar pasangan `(pesan_gradio, indeks_run)` untuk pemetaan umpan balik."""
    items: list[tuple[dict[str, Any], int]] = []
    for run_idx, run in enumerate(session.runs):
        items.append(({"role": "user", "content": run.query}, run_idx))
        if session.settings.show_trace_in_chat:
            for call in run.tool_calls:
                done = call.status not in {"pending", "awaiting_approval"}
                metadata: dict[str, Any] = {
                    "title": tool_label(call.tool_name),
                    "status": "done" if done else "pending",
                }
                if call.latency_ms is not None:
                    metadata["duration"] = round(call.latency_ms / 1000, 2)
                items.append(
                    (
                        {
                            "role": "assistant",
                            "content": _format_tool_bubble_content(call),
                            "metadata": metadata,
                        },
                        run_idx,
                    )
                )

        if run.status == "awaiting_approval" and run.pending_approvals:
            pending_tool = tool_label(run.pending_approvals[0].tool_name)
            body = f"Menunggu persetujuan Anda untuk {pending_tool}."
        elif run.display_answer:
            body = linkify_citations(run.display_answer, run.cited)
            if not run.is_finished and run.final_answer is None and run.answer_draft:
                body = f"{body} ▍"
        elif not run.is_finished:
            body = "Sedang memeriksa…"
        else:
            body = ""

        note = TERMINATION_MESSAGES.get(run.terminated_reason or "", "")
        badge = render_audit_badge(run)
        content = "\n\n".join(part for part in (body, note, badge) if part)
        items.append(({"role": "assistant", "content": content or "Sedang memeriksa…"}, run_idx))
    return items


def build_chat_messages(session: UiSessionState) -> list[dict[str, Any]]:
    """Seluruh giliran sesi menjadi daftar pesan untuk `gr.Chatbot` (format messages)."""
    return [msg for msg, _ in build_chat_messages_with_runs(session)]
