"""Pengujian kontrak UI: reducer event, RunController, dan layanan tiruan (tanpa Gradio, tanpa API)."""

from __future__ import annotations

import asyncio
import contextlib

from src.agent_core import AgentRunResult
from src.agent_service import AgentEvent
from src.ui import contracts as c
from src.ui.fakes import FakeAgentService
from src.ui.presenters.chat import build_chat_messages
from src.ui.presenters.sources import linkify_citations
from src.ui.reducer import apply_event, finalize_run
from src.ui.runner import RunController


async def _collect(controller: RunController, query: str, session: c.UiSessionState) -> list[c.RunViewState]:
    snapshots: list[c.RunViewState] = []
    async for state in controller.stream(query, session):
        snapshots.append(state)
    return snapshots


def test_reducer_builds_steps_tool_calls_and_streamed_answer():
    state = c.RunViewState(query="q")
    events = [
        AgentEvent(c.STEP_STARTED, {"step_number": 1}),
        AgentEvent(c.THOUGHT_DELTA, {"step_number": 1, "text": "Cek "}),
        AgentEvent(c.THOUGHT_DELTA, {"step_number": 1, "text": "stok."}),
        AgentEvent(c.TOOL_CALL_STARTED, {"call_id": "a", "tool_name": "check_inventory_stock", "source": "mcp", "args": {}}),
        AgentEvent(c.TOOL_CALL_FINISHED, {"call_id": "a", "tool_name": "check_inventory_stock", "status": "error",
                                          "error_code": "INVENTORY_ITEM_NOT_FOUND", "error_category": "recoverable"}),
        AgentEvent(c.ANSWER_DELTA, {"text": "Halo "}),
        AgentEvent(c.ANSWER_DELTA, {"text": "dunia"}),
    ]
    for event in events:
        apply_event(state, event)

    assert state.steps[0].thought == "Cek stok."
    assert state.tool_calls[0].status == "recoverable"
    assert state.display_answer == "Halo dunia"
    assert state.time_to_first_token_ms is not None


def test_reducer_matches_tool_finish_without_call_id_and_replaces_answer():
    state = c.RunViewState(query="q")
    apply_event(state, AgentEvent(c.TOOL_CALL_STARTED, {"tool_name": "list_food_catalog", "source": "mcp", "args": {}}))
    apply_event(state, AgentEvent(c.TOOL_CALL_FINISHED, {"tool_name": "list_food_catalog", "status": "ok", "latency_ms": 5.0}))
    apply_event(state, AgentEvent(c.ANSWER_DELTA, {"text": "draf"}))
    apply_event(state, AgentEvent(c.ANSWER_REPLACED, {"final_answer": "final", "reason": "citation_repair"}))

    assert state.tool_calls[0].status == "ok"
    assert state.display_answer == "final"
    assert state.answer_replaced_reason == "citation_repair"


def test_finalize_run_marks_failed_on_model_error_and_closes_pending_calls():
    state = c.RunViewState(query="q")
    apply_event(state, AgentEvent(c.TOOL_CALL_STARTED, {"call_id": "x", "tool_name": "t", "source": "mcp"}))
    finalize_run(state, AgentRunResult(query="q", answer="gagal", terminated_reason="model_error", model_name=None))

    assert state.status == "failed"
    assert state.tool_calls[0].status == "error"
    assert state.error_message == "gagal"


def test_runner_streams_rag_run_with_sources_and_verified_audit():
    controller = RunController(FakeAgentService(delay_s=0.001), update_interval_ms=10)
    session = c.UiSessionState()
    snapshots = asyncio.run(_collect(controller, "Apa aturan FEFO?", session))

    final = snapshots[-1]
    assert final.status == "completed"
    assert final.cited and final.cited[0].index == 1
    assert final.audit is not None and final.audit.grounding_verified is True
    assert "[1]" in linkify_citations(final.display_answer, final.cited)
    assert len(snapshots) >= 3
    assert len(session.conversation.history) == 2


def test_runner_self_correction_scenario_reports_recoverable_then_ok():
    controller = RunController(FakeAgentService(delay_s=0.001), update_interval_ms=10)
    final = asyncio.run(_collect(controller, "stok daging sapii", c.UiSessionState()))[-1]

    assert [call.status for call in final.tool_calls] == ["recoverable", "ok"]
    assert final.self_corrections >= 1
    assert final.audit is not None and final.audit.grounding_verified is None


def test_runner_cancellation_marks_run_and_keeps_history_unchanged():
    controller = RunController(FakeAgentService(delay_s=0.05), update_interval_ms=10)
    session = c.UiSessionState()

    async def _run_and_cancel() -> None:
        async def consume() -> None:
            async for _ in controller.stream("Bahan apa yang mendekati kedaluwarsa?", session):
                pass

        task = asyncio.create_task(consume())
        await asyncio.sleep(0.08)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task

    asyncio.run(_run_and_cancel())
    assert session.last_run is not None and session.last_run.status == "cancelled"
    assert session.conversation.history == []


def test_runner_tool_approval_approve_and_reject():
    async def _scenario(approve: bool) -> c.RunViewState:
        controller = RunController(FakeAgentService(delay_s=0.001), update_interval_ms=10)
        session = c.UiSessionState()
        session.settings.require_tool_approval = True
        final: c.RunViewState | None = None
        async for state in controller.stream("Bahan apa yang mendekati kedaluwarsa?", session):
            if state.pending_approvals:
                call = state.pending_approvals[0]
                assert controller.resolve_approval(session.session_id, call.call_id, approve)
            final = state
        assert final is not None
        return final

    approved = asyncio.run(_scenario(True))
    rejected = asyncio.run(_scenario(False))
    assert approved.tool_calls[0].status == "ok"
    assert rejected.tool_calls[0].status == "rejected"
    assert "menolak" in rejected.display_answer


def test_sessions_are_isolated_and_reset_keeps_settings():
    controller = RunController(FakeAgentService(delay_s=0.001), update_interval_ms=10)
    first, second = c.UiSessionState(), c.UiSessionState()
    first.settings.max_steps = 5

    asyncio.run(_collect(controller, "Apa aturan FEFO?", first))
    assert len(first.runs) == 1 and second.runs == []

    first.reset()
    assert first.runs == [] and first.conversation.history == []
    assert first.settings.max_steps == 5


def test_model_error_scenario_and_chat_messages_shape():
    controller = RunController(FakeAgentService(delay_s=0.001), update_interval_ms=10)
    session = c.UiSessionState()
    final = asyncio.run(_collect(controller, "simulasikan gagal", session))[-1]
    assert final.status == "failed"

    messages = build_chat_messages(session)
    assert messages[0] == {"role": "user", "content": "simulasikan gagal"}
    assert messages[-1]["role"] == "assistant" and messages[-1]["content"]


def test_rollback_last_run_restores_history_checkpoint():
    controller = RunController(FakeAgentService(delay_s=0.001), update_interval_ms=10)
    session = c.UiSessionState()
    asyncio.run(_collect(controller, "Apa aturan FEFO?", session))
    asyncio.run(_collect(controller, "Bahan apa yang mendekati kedaluwarsa?", session))
    assert len(session.conversation.history) == 4

    removed = session.rollback_last_run()
    assert removed is not None and removed.history_checkpoint == 2
    assert len(session.runs) == 1 and len(session.conversation.history) == 2


def test_validation_and_elem_ids_contract():
    from src.ui.validation import validate_query

    health = c.HealthView(
        ready=True, model_selected="m", models_rejected=[], chroma_chunk_count=51, ops_db_ready=True,
        mcp_tool_count=6, mcp_tool_names=[], api_key_present=True, issues=[],
    )
    assert validate_query("  ", max_chars=10, health=health) is not None
    assert validate_query("x" * 11, max_chars=10, health=health) is not None
    assert validate_query("halo", max_chars=10, health=health) is None
    assert len(set(c.ELEM_IDS.values())) == len(c.ELEM_IDS)
