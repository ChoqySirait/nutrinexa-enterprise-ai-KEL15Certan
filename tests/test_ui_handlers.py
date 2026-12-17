"""Unit tests handler UI dan tata letak Gradio berbasis `RunController` dan `FakeAgentService`."""

from __future__ import annotations

import asyncio
import contextlib
from typing import Any

import gradio as gr

from src.agent_service import ConversationSession, ServiceHealthStatus
from src.ui.config import UiConfig
from src.ui.contracts import (
    ELEM_IDS,
    AgentServiceProtocol,
    HealthView,
    RunViewState,
    ToolCallView,
    UiSessionState,
)
from src.ui.fakes import FakeAgentService
from src.ui.handlers import UiHandlers, render_approval_html
from src.ui.layout import build_demo
from src.ui.presenters.sources import render_sources_panel
from src.ui.runner import RunController
from src.ui.texts import TERMINATION_MESSAGES


def _make_health(*, ready: bool = True, fake_backend: bool = True) -> HealthView:
    return HealthView(
        ready=ready,
        model_selected="fake-model",
        models_rejected=[],
        chroma_chunk_count=51,
        ops_db_ready=ready,
        mcp_tool_count=6,
        mcp_tool_names=[
            "check_inventory_stock",
            "calculate_operational_discount",
            "check_transaction_status",
            "list_food_catalog",
            "find_ingredient_substitution",
            "optimize_daily_menu",
        ],
        api_key_present=True,
        issues=[] if ready else ["API key Gemini belum dikonfigurasi."],
        fake_backend=fake_backend,
    )


def _make_handlers(
    *,
    service: AgentServiceProtocol | None = None,
    delay_s: float = 0.0,
    max_input_chars: int = 2000,
) -> tuple[UiHandlers, FakeAgentService | AgentServiceProtocol, HealthView]:
    svc = service or FakeAgentService(delay_s=delay_s)
    cfg = UiConfig(fake_backend=True, max_input_chars=max_input_chars, update_interval_ms=10)
    ctrl = RunController(svc, update_interval_ms=10, approval_timeout_s=5.0)
    return UiHandlers(svc, ctrl, cfg), svc, _make_health()


async def _drain(gen: Any) -> list[tuple[Any, ...]]:
    return [item async for item in gen]


def test_build_demo_creates_gradio_blocks_and_uses_all_elem_ids() -> None:
    svc = FakeAgentService(delay_s=0.0)
    cfg = UiConfig(fake_backend=True)
    demo = build_demo(svc, cfg, _make_health())

    assert isinstance(demo, gr.Blocks)
    present_ids = {
        getattr(comp, "elem_id", None)
        for comp in demo.blocks.values()
        if getattr(comp, "elem_id", None)
    }
    missing = set(ELEM_IDS.values()) - present_ids
    assert missing == set(), f"ELEM_IDS belum terpasang di layout: {missing}"


def test_empty_and_overlong_input_do_not_call_agent() -> None:
    calls: list[str] = []

    class _SpyService(FakeAgentService):
        async def arun(self, query: str, **kwargs: Any) -> Any:
            calls.append(query)
            return await super().arun(query, **kwargs)

    handlers, _, health = _make_handlers(service=_SpyService(delay_s=0.0), max_input_chars=15)
    session = UiSessionState()

    empty_out = asyncio.run(_drain(handlers.submit("   ", session, health)))
    assert len(empty_out) == 1
    assert session.runs == []
    assert calls == []

    long_out = asyncio.run(_drain(handlers.submit("x" * 16, session, health)))
    assert len(long_out) == 1
    assert session.runs == []
    assert calls == []


def test_submit_streams_snapshots_with_sources_and_trace() -> None:
    handlers, _, health = _make_handlers(delay_s=0.001)
    session = UiSessionState()

    outputs = asyncio.run(_drain(handlers.submit("Apa aturan SOP FEFO?", session, health)))
    assert len(outputs) >= 3

    final = outputs[-1]
    next_session, pending_ref, chat_msgs, _, sources_html, trace_html, summary_html, tools_html, *_ = final
    assert next_session.last_run is not None
    assert next_session.last_run.status == "completed"
    assert pending_ref is None
    assert len(chat_msgs) >= 2
    assert "SOP-INVENTORY-FEFO-2026" in sources_html
    assert "Langkah 1" in trace_html
    assert "langkah" in summary_html
    assert "check_inventory_stock" in tools_html


def test_stop_cancels_running_task_and_preserves_history() -> None:
    handlers, _, health = _make_handlers(delay_s=0.05)
    session = UiSessionState()

    async def _run_and_stop() -> tuple[Any, ...]:
        async def _consume() -> None:
            async for _ in handlers.submit("Bahan apa yang mendekati kedaluwarsa?", session, health):
                pass

        task = asyncio.create_task(_consume())
        while not session.runs:
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.03)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
        return handlers.stop(session, health)

    stopped_out = asyncio.run(_run_and_stop())
    assert session.last_run is not None
    assert session.last_run.status == "cancelled"
    assert session.conversation.history == []
    chat_msgs = stopped_out[2]
    assert TERMINATION_MESSAGES["cancelled"] in chat_msgs[-1]["content"]


def test_regenerate_rolls_back_history_without_duplication() -> None:
    handlers, _, health = _make_handlers(delay_s=0.0)
    session = UiSessionState()

    empty_regen = asyncio.run(_drain(handlers.regenerate(session, health)))
    assert len(empty_regen) == 1
    assert session.runs == []

    asyncio.run(_drain(handlers.submit("Bahan apa yang mendekati kedaluwarsa?", session, health)))
    assert len(session.runs) == 1
    assert len(session.conversation.history) == 2

    asyncio.run(_drain(handlers.regenerate(session, health)))
    assert len(session.runs) == 1
    assert len(session.conversation.history) == 2


def test_new_session_clears_runs_and_keeps_settings() -> None:
    handlers, _, health = _make_handlers(delay_s=0.0)
    session = UiSessionState()
    session.settings.max_steps = 6
    session.settings.require_tool_approval = True

    asyncio.run(_drain(handlers.submit("Apa aturan FEFO?", session, health)))
    assert len(session.runs) == 1

    reset_out = handlers.new_session(session, health)
    assert session.runs == []
    assert session.conversation.history == []
    assert session.settings.max_steps == 6
    assert session.settings.require_tool_approval is True
    assert reset_out[2] == []


def test_tool_approval_approve_and_reject_concurrently() -> None:
    async def _run_case(approve: bool) -> list[tuple[Any, ...]]:
        handlers, _, health = _make_handlers(delay_s=0.005)
        session = UiSessionState()
        session.settings.require_tool_approval = True
        collected: list[tuple[Any, ...]] = []

        async for outputs in handlers.submit("Bahan apa yang mendekati kedaluwarsa?", session, health):
            collected.append(outputs)
            pending_ref = outputs[1]
            if pending_ref is not None:
                cleared_ref, panel_upd = handlers.approve(pending_ref) if approve else handlers.reject(pending_ref)
                assert cleared_ref is None
                assert panel_upd["visible"] is False
        return collected

    approved_out = asyncio.run(_run_case(True))
    approved_session: UiSessionState = approved_out[-1][0]
    assert approved_session.last_run is not None
    assert approved_session.last_run.tool_calls[0].status == "ok"
    assert "kedaluwarsa" in approved_session.last_run.display_answer.lower()

    rejected_out = asyncio.run(_run_case(False))
    rejected_session: UiSessionState = rejected_out[-1][0]
    assert rejected_session.last_run is not None
    assert rejected_session.last_run.tool_calls[0].status == "rejected"
    assert "menolak" in rejected_session.last_run.display_answer.lower()


def test_service_failure_renders_friendly_error_without_raising() -> None:
    handlers, _, health = _make_handlers(delay_s=0.0)
    session = UiSessionState()
    out = asyncio.run(_drain(handlers.submit("simulasikan gagal", session, health)))
    assert session.last_run is not None
    assert session.last_run.status == "failed"
    assert out[-1][2][-1]["content"]

    class _CrashingService:
        is_fake = True

        def warm_up(self) -> bool:
            return True

        async def ahealth_check(self, *, run_preflight: bool = True) -> ServiceHealthStatus:
            return await FakeAgentService().ahealth_check(run_preflight=run_preflight)

        async def arun(self, query: str, **kwargs: Any) -> Any:
            raise RuntimeError("INTERNAL_SECRET_TRACEBACK_TOKEN")

    crash_handlers, _, crash_health = _make_handlers(service=_CrashingService())
    crash_session = UiSessionState()
    crash_out = asyncio.run(_drain(crash_handlers.submit("Cek stok", crash_session, crash_health)))
    assert crash_session.last_run is not None
    assert crash_session.last_run.status == "failed"
    rendered_chat = crash_out[-1][2][-1]["content"]
    assert "Traceback" not in rendered_chat


def test_two_sessions_remain_isolated() -> None:
    handlers, _, health = _make_handlers(delay_s=0.0)
    session_a = UiSessionState()
    session_b = UiSessionState()

    asyncio.run(_drain(handlers.submit("Apa aturan FEFO?", session_a, health)))
    assert len(session_a.runs) == 1
    assert session_b.runs == []
    assert session_b.conversation.history == []


def test_settings_recheck_and_html_escaping() -> None:
    handlers, _, health = _make_handlers(delay_s=0.0)
    session = UiSessionState()

    updated_session, _ = handlers.update_settings(12, True, False, session)
    assert updated_session.settings.max_steps == 10
    assert updated_session.settings.require_tool_approval is True
    assert updated_session.settings.show_trace_in_chat is False

    recheck_out = asyncio.run(handlers.recheck_health(session, health))
    assert recheck_out[0].ready is True

    fake_run = RunViewState(query="<script>alert(1)</script>")
    fake_run.tool_calls.append(
        ToolCallView(call_id="c1", tool_name="<img src=x onerror=alert(1)>", source="mcp", args={"q": "<b>x</b>"})
    )
    approval_markup = render_approval_html(fake_run.tool_calls[0])
    assert "<img" not in approval_markup
    assert "&lt;img" in approval_markup

    from src.ui.contracts import SourceCard

    fake_run.cited.append(
        SourceCard(index=1, source_id="SOP-1", chunk_id="c1", title="<script>bad</script>", text_snippet="<b>txt</b>")
    )
    src_markup = render_sources_panel(fake_run)
    assert "<script>" not in src_markup
    assert "&lt;script&gt;bad&lt;/script&gt;" in src_markup
    _ = ConversationSession  # pastikan impor tidak dianggap tak terpakai jika dibutuhkan


def test_feedback_like_maps_message_index_to_correct_run(tmp_path: Any) -> None:
    import json
    from pathlib import Path
    from types import SimpleNamespace

    from src.ui.feedback import FeedbackLogger
    from src.ui.presenters.chat import build_chat_messages

    fb_path = Path(tmp_path) / "feedback.jsonl"
    svc = FakeAgentService(delay_s=0.0)
    cfg = UiConfig(fake_backend=True, update_interval_ms=10)
    ctrl = RunController(svc, update_interval_ms=10, approval_timeout_s=5.0)
    handlers = UiHandlers(svc, ctrl, cfg, feedback_logger=FeedbackLogger(path=fb_path))
    health = _make_health()
    session = UiSessionState()

    asyncio.run(_drain(handlers.submit("Apa aturan FEFO?", session, health)))
    asyncio.run(_drain(handlers.submit("Bahan apa yang mendekati kedaluwarsa?", session, health)))
    msgs = build_chat_messages(session)
    # Run 0 memiliki user (0), tool (1), assistant (2) -> indeks pesan 2 adalah jawaban run 0
    assert msgs[2]["role"] == "assistant"
    assert "metadata" not in msgs[2]

    handlers.record_feedback(session, SimpleNamespace(index=2, value="ans", liked=True))  # type: ignore[arg-type]
    handlers.record_feedback(session, SimpleNamespace(index=len(msgs) - 1, value="ans", liked=False))  # type: ignore[arg-type]

    entries = [json.loads(line) for line in fb_path.read_text(encoding="utf-8").splitlines()]
    assert len(entries) == 2
    assert entries[0]["run_id"] == session.runs[0].run_id
    assert entries[0]["liked"] is True
    assert entries[1]["run_id"] == session.runs[1].run_id
    assert entries[1]["liked"] is False
