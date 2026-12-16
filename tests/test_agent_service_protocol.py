"""Uji protokol `AgentServiceProtocol` dan kesesuaian integrasi backend asli → `RunController`."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
from types import SimpleNamespace
from typing import Any

from src.agent_service import AgentEvent, ConversationSession, NutriNexaAgentService
from src.knowledge_base.schemas import RetrievalResult
from src.ui import contracts as c
from src.ui.runner import RunController


class _StubVS:
    def count(self) -> int:
        return 10


class _StubRet:
    def __init__(self, results: list[RetrievalResult] | None = None) -> None:
        self.vector_store = _StubVS()
        self.embedding_engine = SimpleNamespace(load_model=lambda: None)
        self._results = results or []
        self.calls: list[dict[str, Any]] = []

    def retrieve(self, **kwargs: Any) -> list[RetrievalResult]:
        self.calls.append(dict(kwargs))
        return list(self._results)


def _part(
    *,
    text: str | None = None,
    thought: bool = False,
    function_call: Any | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(text=text, thought=thought, function_call=function_call)


def _resp(parts: list[Any]) -> SimpleNamespace:
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=parts))],
        usage_metadata=SimpleNamespace(
            prompt_token_count=20,
            candidates_token_count=10,
            thoughts_token_count=4,
            total_token_count=34,
        ),
        text=None,
    )


class _ScriptedClient:
    def __init__(self, items: list[Any], *, delay_s: float = 0.0) -> None:
        self._items = list(items)
        self._delay_s = delay_s
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._agenerate))

    async def _agenerate(self, **_kwargs: Any) -> Any:
        if self._delay_s:
            await asyncio.sleep(self._delay_s)
        nxt = self._items.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def test_agent_service_matches_protocol_signature() -> None:
    proto_sig = inspect.signature(c.AgentServiceProtocol.arun)
    impl_sig = inspect.signature(NutriNexaAgentService.arun)

    for name, param in proto_sig.parameters.items():
        assert name in impl_sig.parameters, f"Parameter '{name}' tidak ada pada NutriNexaAgentService.arun"
        impl_param = impl_sig.parameters[name]
        assert impl_param.kind == param.kind
        assert impl_param.default == param.default

    for extra_name, extra_param in impl_sig.parameters.items():
        if extra_name not in proto_sig.parameters:
            assert extra_param.default is not inspect.Parameter.empty

    assert inspect.iscoroutinefunction(NutriNexaAgentService.ahealth_check)
    assert hasattr(NutriNexaAgentService, "warm_up")


def test_tool_events_include_unique_call_id_and_step_number() -> None:
    events: list[AgentEvent] = []
    client = _ScriptedClient(
        [
            _resp(
                [
                    _part(thought=True, text="Cek stok dan daftar katalog."),
                    _part(function_call=SimpleNamespace(id="a1", name="check_inventory_stock", args={})),
                    _part(function_call=SimpleNamespace(id="a2", name="list_food_catalog", args={})),
                ]
            ),
            _resp([_part(text="Data stok dan katalog berhasil diperiksa.")]),
        ]
    )
    svc = NutriNexaAgentService(retriever=_StubRet(), genai_client=client)  # type: ignore[arg-type]
    svc.run("Cek stok dan katalog", on_event=events.append, use_preflight=False)

    started = [ev.payload for ev in events if ev.type == c.TOOL_CALL_STARTED]
    finished = [ev.payload for ev in events if ev.type == c.TOOL_CALL_FINISHED]

    assert len(started) == 2
    assert len(finished) == 2
    assert len({item["call_id"] for item in started}) == 2
    assert [item["call_id"] for item in started] == [item["call_id"] for item in finished]
    assert all(item["step_number"] == 1 for item in started + finished)


def test_per_run_max_steps_overrides_without_mutating_instance() -> None:
    client = _ScriptedClient(
        [
            _resp(
                [
                    _part(thought=True, text="Langkah 1."),
                    _part(function_call=SimpleNamespace(id="1", name="check_inventory_stock", args={})),
                ]
            ),
            _resp(
                [
                    _part(thought=True, text="Langkah 2."),
                    _part(function_call=SimpleNamespace(id="2", name="list_food_catalog", args={})),
                ]
            ),
            _resp([_part(text="Ringkasan setelah batas langkah.")]),
        ]
    )
    svc = NutriNexaAgentService(retriever=_StubRet(), genai_client=client, max_steps=8)  # type: ignore[arg-type]
    res = asyncio.run(svc.arun("Cek stok", max_steps=1, use_preflight=False))

    assert res.terminated_reason == "max_steps_reached"
    assert res.tool_calls_count == 1
    assert svc.max_steps == 8


def test_rejected_tool_is_not_executed_and_emits_rejected_observation() -> None:
    ret = _StubRet(
        results=[
            RetrievalResult(
                chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                text="Prinsip FEFO.",
                metadata={"source_id": "SOP-INVENTORY-FEFO-2026", "chunk_index": 0, "source_title": "SOP FEFO"},
                rank=1,
                distance=0.1,
                similarity=0.9,
            )
        ]
    )
    seen_requests: list[c.ToolApprovalRequest] = []
    events: list[AgentEvent] = []

    async def _reject(req: c.ToolApprovalRequest) -> bool:
        seen_requests.append(req)
        return False

    client = _ScriptedClient(
        [
            _resp(
                [
                    _part(thought=True, text="Cari aturan FEFO di basis pengetahuan."),
                    _part(
                        function_call=SimpleNamespace(
                            id="r1", name="retrieve_knowledge_base", args={"query": "aturan FEFO"}
                        )
                    ),
                ]
            ),
            _resp([_part(text="Pengguna menolak pengambilan dokumen SOP, sehingga data tidak diambil.")]),
        ]
    )

    svc = NutriNexaAgentService(retriever=ret, genai_client=client)  # type: ignore[arg-type]
    res = asyncio.run(
        svc.arun("Aturan FEFO?", on_event=events.append, approval_handler=_reject, use_preflight=False)
    )

    assert len(seen_requests) == 1
    assert isinstance(seen_requests[0], c.ToolApprovalRequest)
    assert seen_requests[0].tool_name == "retrieve_knowledge_base"
    assert ret.calls == []  # alat tidak dijalankan

    finished = [ev.payload for ev in events if ev.type == c.TOOL_CALL_FINISHED]
    assert len(finished) == 1
    assert finished[0]["status"] == "error"
    assert finished[0]["error_code"] == "TOOL_CALL_REJECTED_BY_USER"
    assert finished[0]["error_category"] == "terminal"
    assert res.steps[0].observation is not None
    assert res.steps[0].observation["error_code"] == "TOOL_CALL_REJECTED_BY_USER"
    assert res.metadata["grounding_audit"]["grounding_verified"] is None


def test_real_service_cancellation_propagates_and_preserves_session_history() -> None:
    client = _ScriptedClient([_resp([_part(text="Tidak akan sampai.")])], delay_s=0.2)
    svc = NutriNexaAgentService(retriever=_StubRet(), genai_client=client)  # type: ignore[arg-type]
    session = ConversationSession()

    async def _run() -> None:
        task = asyncio.create_task(svc.arun("Cek stok", session=session, use_preflight=False))
        await asyncio.sleep(0.03)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
            raise AssertionError("CancelledError seharusnya diteruskan")

    asyncio.run(_run())
    assert session.history == []


def test_conformance_real_service_events_through_run_controller() -> None:
    ret = _StubRet(
        results=[
            RetrievalResult(
                chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                text="Bahan dengan sisa umur simpan <= 3 hari wajib didahulukan (FEFO).",
                metadata={
                    "source_id": "SOP-INVENTORY-FEFO-2026",
                    "chunk_index": 0,
                    "source_title": "SOP Rotasi Inventaris FEFO",
                    "category": "inventory_management",
                },
                rank=1,
                distance=0.09,
                similarity=0.91,
            ),
            RetrievalResult(
                chunk_id="SOP-STORAGE-COLD-2026_p001_c0001",
                text="Suhu chiller 0 sampai 4 derajat Celsius.",
                metadata={
                    "source_id": "SOP-STORAGE-COLD-2026",
                    "chunk_index": 1,
                    "source_title": "SOP Penyimpanan Dingin",
                    "category": "food_storage",
                },
                rank=2,
                distance=0.14,
                similarity=0.86,
            ),
        ]
    )
    client = _ScriptedClient(
        [
            _resp(
                [
                    _part(thought=True, text="Cari aturan FEFO di ChromaDB."),
                    _part(
                        function_call=SimpleNamespace(
                            id="rag-1", name="retrieve_knowledge_base", args={"query": "aturan FEFO"}
                        )
                    ),
                ]
            ),
            _resp(
                [
                    _part(thought=True, text="Susun jawaban berdasar SOP FEFO."),
                    _part(
                        text=(
                            "Bahan sisa umur simpan <= 3 hari wajib didahulukan "
                            "[SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]."
                        )
                    ),
                ]
            ),
        ]
    )

    class _NoPreflightService(NutriNexaAgentService):
        async def arun(self, query: str, **kwargs: Any) -> Any:
            kwargs["use_preflight"] = False
            return await super().arun(query, **kwargs)

    svc = _NoPreflightService(retriever=ret, genai_client=client, model_name="gemini-3.5-flash")  # type: ignore[arg-type]
    controller = RunController(svc, update_interval_ms=10)
    session = c.UiSessionState()

    async def _collect() -> list[c.RunViewState]:
        return [snap async for snap in controller.stream("Apa aturan FEFO?", session)]

    snapshots = asyncio.run(_collect())
    final = snapshots[-1]

    assert final.status == "completed"
    assert len(final.steps) >= 2
    assert len(final.tool_calls) == 1
    assert final.tool_calls[0].status == "ok"
    assert final.tool_calls[0].tool_name == "retrieve_knowledge_base"
    assert "SOP-INVENTORY-FEFO-2026" in final.display_answer
    assert len(final.cited) == 1
    assert final.cited[0].chunk_id == "SOP-INVENTORY-FEFO-2026_p001_c0000"
    assert len(final.retrieved_only) == 1
    assert final.audit is not None
    assert final.audit.grounding_verified is True
    assert final.audit.verified_citations_count == 1
