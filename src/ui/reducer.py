"""
Reducer event agen → `RunViewState`.

`apply_event` memperbarui satu `RunViewState` berdasarkan satu `AgentEvent`.
`finalize_run` melengkapi keadaan dari `AgentRunResult` setelah run selesai, sehingga
tampilan tetap benar walaupun ada event yang terlewat.
Fungsi di modul ini tidak melakukan I/O dan aman diuji tanpa Gradio maupun API.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from src.agent_core import AgentRunResult
from src.agent_service import AgentEvent
from src.ui import contracts as c

__all__ = ["apply_event", "finalize_run", "source_cards_from_metadata"]

_FAILED_REASONS = {"model_error", "internal_error"}


def _ms_since_start(state: c.RunViewState, timestamp: str) -> float | None:
    try:
        start = datetime.fromisoformat(state.started_at)
        now = datetime.fromisoformat(timestamp)
    except ValueError:
        return None
    return round((now - start).total_seconds() * 1000, 2)


def _step(state: c.RunViewState, step_number: int) -> c.StepView:
    for step in state.steps:
        if step.step_number == step_number:
            return step
    step = c.StepView(step_number=step_number)
    state.steps.append(step)
    state.steps.sort(key=lambda s: s.step_number)
    return step


def _find_call(state: c.RunViewState, payload: dict[str, Any]) -> c.ToolCallView | None:
    call_id = payload.get("call_id")
    if call_id:
        for call in state.tool_calls:
            if call.call_id == call_id:
                return call
    tool_name = payload.get("tool_name")
    for call in reversed(state.tool_calls):
        if call.tool_name == tool_name and call.status in {"pending", "awaiting_approval"}:
            return call
    return None


def _status_from_finish(payload: dict[str, Any]) -> c.ToolCallStatus:
    category = payload.get("error_category")
    if category == "recoverable":
        return "recoverable"
    if category == "terminal":
        return "terminal"
    if payload.get("status") == "error" or payload.get("error_code"):
        return "error"
    return "ok"


def _card(item: dict[str, Any]) -> c.SourceCard:
    similarity = item.get("similarity")
    raw_page = item.get("page_start")
    page_start = int(raw_page) if isinstance(raw_page, (int, float)) else None
    return c.SourceCard(
        index=int(item.get("index") or 0),
        source_id=str(item.get("source_id") or ""),
        chunk_id=str(item.get("chunk_id") or ""),
        title=str(item.get("title") or item.get("source_id") or ""),
        document_type=str(item.get("document_type") or ""),
        page_start=page_start,
        category=str(item.get("category") or ""),
        similarity=float(similarity) if isinstance(similarity, int | float) else None,
        decision=str(item.get("decision") or ""),
        text_snippet=str(item.get("text_snippet") or ""),
    )


def source_cards_from_metadata(sources: dict[str, Any] | None) -> tuple[list[c.SourceCard], list[c.SourceCard], list[dict[str, Any]]]:
    """Mengubah `metadata["sources"]` backend menjadi kartu sumber yang siap ditampilkan."""
    if not isinstance(sources, dict):
        return [], [], []
    cited = [_card(item) for item in sources.get("cited") or [] if isinstance(item, dict)]
    retrieved = [_card(item) for item in sources.get("retrieved_only") or [] if isinstance(item, dict)]
    refs = [dict(item) for item in sources.get("tool_references") or [] if isinstance(item, dict)]
    return cited, retrieved, refs


def _audit(payload: dict[str, Any]) -> c.AuditView:
    raw_weak = payload.get("weak_claims") or []
    weak_claims = [dict(item) for item in raw_weak if isinstance(item, dict)]
    return c.AuditView(
        grounding_verified=payload.get("grounding_verified"),
        verified_citations_count=int(payload.get("verified_citations_count") or 0),
        unverified_refs=list(payload.get("unverified_refs") or []),
        unsupported_numbers=[str(n) for n in payload.get("unsupported_numbers") or []],
        claim_support_checked=int(payload.get("claim_support_checked") or 0),
        weak_claims=weak_claims,
        claims_fully_supported=payload.get("claims_fully_supported"),
        tool_references=list(payload.get("tool_references") or []),
        citation_repair=bool(payload.get("citation_repair")),
    )


def apply_event(state: c.RunViewState, event: AgentEvent) -> c.RunViewState:
    """Memperbarui `state` secara in-place berdasarkan satu event, lalu mengembalikannya."""
    payload = dict(event.payload or {})
    kind = event.type

    if kind == c.STEP_STARTED:
        _step(state, int(payload.get("step_number") or len(state.steps) + 1))

    elif kind == c.THOUGHT_DELTA:
        step = _step(state, int(payload.get("step_number") or max(len(state.steps), 1)))
        step.thought += str(payload.get("text") or "")

    elif kind == c.STEP_FINISHED:
        step = _step(state, int(payload.get("step_number") or len(state.steps) + 1))
        thought = payload.get("thought")
        if thought:
            step.thought = str(thought)
        step.action_name = payload.get("action_name")
        step.action_source = payload.get("action_source")
        step.observation_summary = str(payload.get("observation_summary") or "")
        step.is_error = bool(payload.get("is_error"))
        step.error_category = payload.get("error_category")
        step.is_self_correction = bool(payload.get("is_self_correction"))
        step.latency_ms = payload.get("latency_ms")
        step.model_used = payload.get("model_used")
        step.finished = True
        if step.is_self_correction:
            state.self_corrections = sum(1 for s in state.steps if s.is_self_correction)

    elif kind == c.TOOL_CALL_STARTED:
        call_id = str(payload.get("call_id") or f"call-{len(state.tool_calls) + 1}")
        if _find_call(state, {"call_id": call_id}) is None:
            state.tool_calls.append(
                c.ToolCallView(
                    call_id=call_id,
                    tool_name=str(payload.get("tool_name") or ""),
                    source=str(payload.get("source") or ""),
                    args=dict(payload.get("args") or {}),
                    step_number=payload.get("step_number"),
                )
            )

    elif kind == c.APPROVAL_REQUESTED:
        call = _find_call(state, payload)
        if call is None:
            call = c.ToolCallView(
                call_id=str(payload.get("call_id") or f"call-{len(state.tool_calls) + 1}"),
                tool_name=str(payload.get("tool_name") or ""),
                source=str(payload.get("source") or ""),
                args=dict(payload.get("args") or {}),
            )
            state.tool_calls.append(call)
        call.status = "awaiting_approval"
        state.status = "awaiting_approval"

    elif kind == c.APPROVAL_RESOLVED:
        call = _find_call(state, payload)
        if call is not None:
            call.status = "pending" if payload.get("approved") else "rejected"
        if not state.pending_approvals:
            state.status = "running"

    elif kind == c.TOOL_CALL_FINISHED:
        call = _find_call(state, payload)
        if call is None:
            call = c.ToolCallView(
                call_id=str(payload.get("call_id") or f"call-{len(state.tool_calls) + 1}"),
                tool_name=str(payload.get("tool_name") or ""),
                source=str(payload.get("source") or ""),
            )
            state.tool_calls.append(call)
        if call.status != "rejected":
            call.status = _status_from_finish(payload)
        call.error_code = payload.get("error_code")
        call.error_category = payload.get("error_category")
        call.latency_ms = payload.get("latency_ms")

    elif kind == c.SELF_CORRECTION:
        state.self_corrections = max(state.self_corrections, sum(1 for s in state.steps if s.is_self_correction) or 1)

    elif kind == c.ANSWER_DELTA:
        if not state.answer_draft and state.time_to_first_token_ms is None:
            state.time_to_first_token_ms = _ms_since_start(state, event.timestamp)
        state.answer_draft += str(payload.get("text") or "")

    elif kind == c.ANSWER_REPLACED:
        state.final_answer = str(payload.get("final_answer") or "")
        state.answer_replaced_reason = payload.get("reason")

    elif kind == c.ANSWER_READY:
        answer = payload.get("answer")
        if answer is not None and state.final_answer is None:
            state.final_answer = str(answer)
        cited, retrieved, refs = source_cards_from_metadata(payload.get("sources"))
        if cited or retrieved or refs:
            state.cited, state.retrieved_only, state.tool_references = cited, retrieved, refs

    elif kind == c.AUDIT_FINISHED:
        state.audit = _audit(payload)

    elif kind == c.RUN_FINISHED:
        state.terminated_reason = payload.get("terminated_reason")
        state.model_name = payload.get("model_name")
        state.total_latency_ms = payload.get("total_latency_ms")

    return state


def finalize_run(state: c.RunViewState, result: AgentRunResult) -> c.RunViewState:
    """Melengkapi keadaan dari hasil akhir run (sumber kebenaran terakhir)."""
    metadata = result.metadata or {}
    state.final_answer = result.answer
    state.terminated_reason = result.terminated_reason
    state.model_name = result.model_name
    state.total_latency_ms = round(result.total_latency_ms, 2)
    if metadata.get("time_to_first_token_ms") is not None:
        state.time_to_first_token_ms = metadata["time_to_first_token_ms"]

    cited, retrieved, refs = source_cards_from_metadata(metadata.get("sources"))
    if cited or retrieved or refs or not state.cited:
        state.cited, state.retrieved_only, state.tool_references = cited, retrieved, refs
    if isinstance(metadata.get("grounding_audit"), dict):
        state.audit = _audit(metadata["grounding_audit"])

    for call in state.tool_calls:
        if call.status in {"pending", "awaiting_approval"}:
            call.status = "error"

    state.self_corrections = max(state.self_corrections, int(result.self_corrections_count or 0))
    if result.terminated_reason in _FAILED_REASONS:
        state.status = "failed"
        state.error_message = result.answer
    else:
        state.status = "completed"
    return state
