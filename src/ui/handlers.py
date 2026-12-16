"""
Handler interaksi Gradio berbasis `RunController` dan model tampilan kontrak UI.

Seluruh pengecualian non-pembatalan ditangkap di batas handler agar antarmuka tidak
pernah crash atau menampilkan stack trace ke pengguna.
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
from collections.abc import AsyncIterator
from typing import Any

import gradio as gr

from src.ui.config import UiConfig
from src.ui.contracts import (
    AgentServiceProtocol,
    HealthView,
    RunViewState,
    ToolCallView,
    UiSessionState,
)
from src.ui.presenters.chat import build_chat_messages
from src.ui.presenters.sources import render_sources_panel
from src.ui.presenters.status import (
    render_health_banner,
    render_health_chips,
    render_tool_table,
)
from src.ui.presenters.trace import render_run_summary, render_trace_panel
from src.ui.runner import RunController
from src.ui.texts import INPUT_ERRORS
from src.ui.validation import normalize_query, validate_query

__all__ = ["UiHandlers", "format_model_readonly", "render_approval_html"]

logger = logging.getLogger(__name__)
_KEEP_TEXTBOX = object()


def render_approval_html(pending: ToolCallView | None) -> str:
    """Merender isi panel persetujuan alat (Human-in-the-Loop) dengan HTML yang aman."""
    if pending is None:
        return ""
    tool_name = html.escape(pending.tool_name or "-")
    source = html.escape(pending.source or "mcp")
    args_pretty = html.escape(json.dumps(pending.args or {}, indent=2, ensure_ascii=False))
    return (
        "<div class='nx-approval-title'>"
        f"⏳ Menunggu Persetujuan Alat: <span class='nx-code-inline'>{tool_name}</span>"
        "</div>"
        "<div class='nx-approval-body'>"
        f"<div>Sumber: <span class='nx-code-inline'>{source}</span></div>"
        f"<pre>{args_pretty}</pre>"
        "</div>"
    )


def format_model_readonly(health: HealthView | None) -> str:
    """Merender informasi model aktif secara read-only untuk panel pengaturan sidebar."""
    model = html.escape((health.model_selected if health else None) or "-")
    mode = "Mode Tiruan" if (health and health.fake_backend) else "Backend Asli"
    return (
        "<div class='nx-sidebar-readonly'>"
        f"<div><b>Model aktif:</b> <span class='nx-code-inline'>{model}</span></div>"
        f"<div class='nx-card-meta' style='margin-top:3px;'>Mode: {html.escape(mode)}</div>"
        "</div>"
    )


def _ensure_session(session: UiSessionState | None) -> UiSessionState:
    return session if isinstance(session, UiSessionState) else UiSessionState()


def _pending_ref_from_run(session: UiSessionState, run: RunViewState | None) -> dict[str, str] | None:
    if run is None or not run.pending_approvals:
        return None
    call = run.pending_approvals[0]
    return {"session_id": session.session_id, "call_id": call.call_id}


class UiHandlers:
    """Kumpulan handler acara Gradio yang terikat pada layanan agen dan `RunController`."""

    def __init__(
        self,
        service: AgentServiceProtocol,
        controller: RunController,
        config: UiConfig,
    ) -> None:
        self.service = service
        self.controller = controller
        self.config = config

    def build_outputs(
        self,
        session: UiSessionState,
        health: HealthView | None,
        *,
        textbox_value: Any = _KEEP_TEXTBOX,
        is_busy: bool = False,
    ) -> tuple[Any, ...]:
        """Menyusun tuple output UI yang konsisten dari snapshot sesi saat ini."""
        last_run = session.last_run
        busy_now = is_busy or bool(last_run is not None and not last_run.is_finished)
        input_allowed = True if health is None else (health.ready or health.fake_backend)
        can_send = input_allowed and not busy_now
        can_regen = input_allowed and not busy_now and (last_run is not None)

        pending_calls = last_run.pending_approvals if last_run is not None else []
        pending_call = pending_calls[0] if pending_calls else None
        pending_ref = (
            {"session_id": session.session_id, "call_id": pending_call.call_id}
            if pending_call is not None
            else None
        )

        if textbox_value is _KEEP_TEXTBOX:
            textbox_update = gr.update(interactive=can_send)
        else:
            textbox_update = gr.update(value=textbox_value, interactive=can_send)

        return (
            session,
            pending_ref,
            build_chat_messages(session),
            textbox_update,
            render_sources_panel(last_run),
            render_trace_panel(last_run),
            render_run_summary(last_run),
            render_tool_table(last_run, health),
            render_health_chips(health),
            render_health_banner(health),
            gr.update(visible=pending_call is not None),
            render_approval_html(pending_call),
            gr.update(interactive=can_send),
            gr.update(interactive=busy_now),
            gr.update(interactive=can_regen),
        )

    async def submit(
        self,
        user_message: str | None,
        session: UiSessionState | None,
        health: HealthView | None,
    ) -> AsyncIterator[tuple[Any, ...]]:
        """Memvalidasi masukan, menjalankan `RunController.stream`, dan memancarkan snapshot UI."""
        state = _ensure_session(session)
        try:
            busy = bool(state.last_run is not None and not state.last_run.is_finished)
            err = validate_query(
                user_message,
                max_chars=self.config.max_input_chars,
                health=health,
                busy=busy,
            )
            if err is not None:
                gr.Warning(err)
                textbox_val = "" if err == INPUT_ERRORS["empty"] else _KEEP_TEXTBOX
                yield self.build_outputs(state, health, textbox_value=textbox_val)
                return

            cleaned = normalize_query(user_message)
            first_snapshot = True
            async for snapshot in self.controller.stream(cleaned, state):
                textbox_val = "" if first_snapshot else _KEEP_TEXTBOX
                first_snapshot = False
                yield self.build_outputs(
                    state,
                    health,
                    textbox_value=textbox_val,
                    is_busy=not snapshot.is_finished,
                )
        except asyncio.CancelledError:
            if state.last_run is not None and not state.last_run.is_finished:
                state.last_run.status = "cancelled"
                state.last_run.terminated_reason = "cancelled"
            raise
        except Exception:
            logger.exception("Kesalahan tak terduga saat memproses pertanyaan pengguna")
            gr.Warning("Terjadi kendala internal saat memproses pertanyaan. Detail dicatat di log.")
            if state.last_run is not None and not state.last_run.is_finished:
                state.last_run.status = "failed"
                state.last_run.terminated_reason = "internal_error"
                state.last_run.error_message = "Terjadi kendala internal."
            yield self.build_outputs(state, health, is_busy=False)

    def stop(
        self,
        session: UiSessionState | None,
        health: HealthView | None,
    ) -> tuple[Any, ...]:
        """Menandai run aktif sebagai dibatalkan dan memulihkan kontrol antarmuka."""
        state = _ensure_session(session)
        try:
            last_run = state.last_run
            if last_run is not None and not last_run.is_finished:
                last_run.status = "cancelled"
                last_run.terminated_reason = "cancelled"
                for call in last_run.tool_calls:
                    if call.status in {"pending", "awaiting_approval"}:
                        call.status = "error"
            else:
                gr.Info("Tidak ada proses yang sedang berjalan.")
            return self.build_outputs(state, health, is_busy=False)
        except Exception:
            logger.exception("Kesalahan saat menghentikan run agen")
            gr.Warning("Gagal menghentikan proses secara bersih.")
            return self.build_outputs(state, health, is_busy=False)

    async def regenerate(
        self,
        session: UiSessionState | None,
        health: HealthView | None,
    ) -> AsyncIterator[tuple[Any, ...]]:
        """Mengembalikan riwayat ke checkpoint sebelum run terakhir lalu menjalankan ulang."""
        state = _ensure_session(session)
        try:
            if state.last_run is None:
                gr.Info("Belum ada pertanyaan sebelumnya untuk diulangi.")
                yield self.build_outputs(state, health)
                return
            if not state.last_run.is_finished:
                gr.Warning(INPUT_ERRORS["busy"])
                yield self.build_outputs(state, health, is_busy=True)
                return

            last_query = state.last_run.query
            state.rollback_last_run()
            async for item in self.submit(last_query, state, health):
                yield item
        except asyncio.CancelledError:
            if state.last_run is not None and not state.last_run.is_finished:
                state.last_run.status = "cancelled"
                state.last_run.terminated_reason = "cancelled"
            raise
        except Exception:
            logger.exception("Kesalahan saat mengulangi jawaban terakhir")
            gr.Warning("Gagal mengulangi jawaban terakhir.")
            yield self.build_outputs(state, health, is_busy=False)

    def new_session(
        self,
        session: UiSessionState | None,
        health: HealthView | None,
    ) -> tuple[Any, ...]:
        """Mengosongkan percakapan dan run sambil mempertahankan pengaturan pengguna."""
        state = _ensure_session(session)
        try:
            state.reset()
            return self.build_outputs(state, health, textbox_value="", is_busy=False)
        except Exception:
            logger.exception("Kesalahan saat membuat sesi baru")
            gr.Warning("Gagal mereset sesi percakapan.")
            return self.build_outputs(state, health, is_busy=False)

    def resolve_approval(
        self,
        approved: bool,
        pending_ref: dict[str, str] | None,
    ) -> tuple[Any, Any]:
        """Menyelesaikan permintaan persetujuan alat yang tertunda lewat `RunController`."""
        try:
            if not isinstance(pending_ref, dict):
                gr.Info("Tidak ada permintaan persetujuan alat yang tertunda.")
                return None, gr.update(visible=False)
            session_id = str(pending_ref.get("session_id") or "")
            call_id = str(pending_ref.get("call_id") or "")
            if not session_id or not call_id:
                gr.Info("Tidak ada permintaan persetujuan alat yang tertunda.")
                return None, gr.update(visible=False)

            resolved = self.controller.resolve_approval(session_id, call_id, bool(approved))
            if not resolved:
                gr.Info("Permintaan persetujuan alat sudah tidak berlaku.")
            return None, gr.update(visible=False)
        except Exception:
            logger.exception("Kesalahan saat memproses persetujuan alat")
            gr.Warning("Gagal memproses keputusan persetujuan alat.")
            return None, gr.update(visible=False)

    def approve(self, pending_ref: dict[str, str] | None) -> tuple[Any, Any]:
        """Handler tombol Setujui pada panel persetujuan alat."""
        return self.resolve_approval(True, pending_ref)

    def reject(self, pending_ref: dict[str, str] | None) -> tuple[Any, Any]:
        """Handler tombol Tolak pada panel persetujuan alat."""
        return self.resolve_approval(False, pending_ref)

    def update_settings(
        self,
        max_steps: float,
        require_approval: bool,
        show_trace: bool,
        session: UiSessionState | None,
    ) -> tuple[UiSessionState, list[dict[str, Any]]]:
        """Memperbarui `UiSettings` sesi tanpa memodifikasi backend secara global."""
        state = _ensure_session(session)
        try:
            clamped_steps = max(4, min(10, int(max_steps)))
            state.settings.max_steps = clamped_steps
            state.settings.require_tool_approval = bool(require_approval)
            state.settings.show_trace_in_chat = bool(show_trace)
        except Exception:
            logger.exception("Kesalahan saat memperbarui pengaturan UI")
            gr.Warning("Gagal memperbarui pengaturan.")
        return state, build_chat_messages(state)

    async def recheck_health(
        self,
        session: UiSessionState | None,
        health: HealthView | None,
    ) -> tuple[Any, ...]:
        """Memeriksa ulang kesiapan backend dan memperbarui chip status serta ketersediaan input."""
        state = _ensure_session(session)
        try:
            status = await self.service.ahealth_check(run_preflight=True)
            is_fake = bool(getattr(self.service, "is_fake", False) or (health.fake_backend if health else False))
            next_health = HealthView.from_status(status, fake_backend=is_fake)
        except Exception:
            logger.exception("Kesalahan saat memeriksa ulang kesiapan backend")
            gr.Warning("Pemeriksaan ulang status sistem gagal.")
            next_health = health

        last_run = state.last_run
        busy_now = bool(last_run is not None and not last_run.is_finished)
        input_allowed = True if next_health is None else (next_health.ready or next_health.fake_backend)
        can_send = input_allowed and not busy_now
        can_regen = input_allowed and not busy_now and (last_run is not None)
        return (
            next_health,
            render_health_chips(next_health),
            render_health_banner(next_health),
            render_tool_table(last_run, next_health),
            format_model_readonly(next_health),
            gr.update(interactive=can_send),
            gr.update(interactive=can_send),
            gr.update(interactive=can_regen),
        )

    @staticmethod
    def sync_theme(next_theme: str) -> tuple[str, str]:
        """Menyinkronkan state tema terang/gelap dan label tombol pengalih."""
        try:
            normalized = "dark" if next_theme == "dark" else "light"
            label = "☀️ Mode Terang" if normalized == "dark" else "🌙 Mode Gelap"
            return normalized, label
        except Exception:
            logger.exception("Kesalahan saat menyinkronkan tema")
            return "light", "🌙 Mode Gelap"
