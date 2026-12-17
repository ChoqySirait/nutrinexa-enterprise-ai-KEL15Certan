"""
Jembatan eksekusi agen untuk UI: menjalankan `service.arun` sebagai task, menampung event
ke antrean, memperbarui `RunViewState`, dan menghasilkan snapshot ter-throttle.

Satu `RunController` dipakai bersama oleh semua sesi. Seluruh keadaan per run disimpan
di variabel lokal `stream()`; persetujuan alat yang tertunda disimpan per (session_id, call_id).
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator

from src.agent_service import AgentEvent
from src.ui import contracts as c
from src.ui.reducer import apply_event, finalize_run

__all__ = ["RunController"]

logger = logging.getLogger(__name__)


def _refresh_session_tool_counts(session: c.UiSessionState, state: c.RunViewState) -> None:
    counts: dict[str, int] = {}
    for run in session.runs:
        for call in run.tool_calls:
            if call.tool_name:
                counts[call.tool_name] = counts.get(call.tool_name, 0) + 1
    state.session_tool_counts = counts


class RunController:
    """Mengelola satu run agen per pemanggilan `stream()` dan persetujuan alat lintas sesi."""

    def __init__(
        self,
        service: c.AgentServiceProtocol,
        *,
        update_interval_ms: int = 80,
        approval_timeout_s: float = 120.0,
    ) -> None:
        self.service = service
        self.update_interval_s = max(update_interval_ms, 10) / 1000
        self.approval_timeout_s = approval_timeout_s
        self._approvals: dict[tuple[str, str], asyncio.Future[bool]] = {}

    def resolve_approval(self, session_id: str, call_id: str, approved: bool) -> bool:
        """Dipanggil tombol Setujui/Tolak. Mengembalikan False bila permintaan sudah tidak berlaku."""
        future = self._approvals.get((session_id, call_id))
        if future is None or future.done():
            return False
        future.get_loop().call_soon_threadsafe(future.set_result, approved)
        return True

    async def stream(self, query: str, session: c.UiSessionState) -> AsyncIterator[c.RunViewState]:
        """Menjalankan satu pertanyaan dan menghasilkan snapshot `RunViewState` hingga selesai."""
        state = c.RunViewState(query=query, history_checkpoint=len(session.conversation.history))
        session.runs.append(state)
        queue: asyncio.Queue[AgentEvent] = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def on_event(event: AgentEvent) -> None:
            queue.put_nowait(event)

        async def approval_handler(request: c.ToolApprovalRequest) -> bool:
            key = (session.session_id, request.call_id)
            future: asyncio.Future[bool] = loop.create_future()
            self._approvals[key] = future
            on_event(AgentEvent(type=c.APPROVAL_REQUESTED, payload={
                "call_id": request.call_id,
                "tool_name": request.tool_name,
                "source": request.source,
                "args": dict(request.args),
            }))
            try:
                approved = await asyncio.wait_for(future, timeout=self.approval_timeout_s)
            except TimeoutError:
                approved = False
            finally:
                self._approvals.pop(key, None)
            on_event(AgentEvent(type=c.APPROVAL_RESOLVED, payload={"call_id": request.call_id, "approved": approved}))
            return approved

        task = asyncio.create_task(
            self.service.arun(
                query,
                session=session.conversation,
                on_event=on_event,
                stream=True,
                approval_handler=approval_handler if session.settings.require_tool_approval else None,
                max_steps=session.settings.max_steps,
            )
        )

        last_emit = 0.0
        dirty = False
        try:
            yield state
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=self.update_interval_s)
                    apply_event(state, event)
                    _refresh_session_tool_counts(session, state)
                    dirty = True
                except TimeoutError:
                    pass

                now = time.monotonic()
                if dirty and (now - last_emit >= self.update_interval_s or state.status == "awaiting_approval"):
                    last_emit, dirty = now, False
                    yield state

                if task.done() and queue.empty():
                    break

            try:
                result = task.result()
            except Exception as exc:
                logger.exception("Run agen gagal di luar kontrak layanan")
                state.status = "failed"
                state.error_message = str(exc) or exc.__class__.__name__
            else:
                finalize_run(state, result)
            _refresh_session_tool_counts(session, state)
            yield state
        except (asyncio.CancelledError, GeneratorExit):
            state.status = "cancelled"
            state.terminated_reason = "cancelled"
            raise
        finally:
            for key in [k for k in self._approvals if k[0] == session.session_id]:
                future = self._approvals.pop(key)
                if not future.done():
                    future.cancel()
            if not task.done():
                task.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await task
