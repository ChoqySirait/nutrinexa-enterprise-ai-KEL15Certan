"""
Unit & Integration Tests untuk Lapisan Layanan Backend (`src/agent_service.py`).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from src.agent_core import AgentRunResult
from src.agent_service import (
    AgentEvent,
    ConversationSession,
    NutriNexaAgentService,
    build_grounded_agent,
)
from src.operations_db import DEFAULT_OPERATIONS_JSON_PATH, seed_operations_database


class _StubVS:
    def __init__(self, count_val: int = 10) -> None:
        self._count = count_val

    def count(self) -> int:
        return self._count


class _StubRet:
    def __init__(self, count_val: int = 10) -> None:
        self.vector_store = _StubVS(count_val)
        self.embedding_engine = SimpleNamespace(load_model=lambda: None)

    def retrieve(self, **_kwargs: Any) -> list[Any]:
        return []


def _make_part(
    *,
    text: str | None = None,
    thought: bool = False,
    function_call: Any | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(text=text, thought=thought, function_call=function_call)


def _make_resp(parts: list[Any]) -> SimpleNamespace:
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=parts))],
        usage_metadata=SimpleNamespace(
            prompt_token_count=30,
            candidates_token_count=15,
            thoughts_token_count=5,
            total_token_count=50,
        ),
        text=None,
    )


class _ScriptedAioClient:
    def __init__(self, items: list[Any]) -> None:
        self._items = list(items)
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._agenerate))

    async def _agenerate(self, **_kwargs: Any) -> Any:
        nxt = self._items.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt


def test_scripts_use_agent_service_facade():
    run_agent_src = Path("scripts/run_agent.py").read_text(encoding="utf-8")
    eval_src = Path("scripts/run_agent_eval.py").read_text(encoding="utf-8")

    assert "NutriNexaAgentService" in run_agent_src
    assert "NutriNexaAgentService" in eval_src
    assert "create_grounded_nutrinexa_agent" not in run_agent_src
    assert "create_grounded_nutrinexa_agent" not in eval_src


def test_health_check_ready_and_not_ready_states(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    # 1. Tidak siap: API key kosong & DB SQLite hilang
    missing_db = tmp_path / "missing_ops.db"
    svc_bad = NutriNexaAgentService(
        ops_db_path=missing_db,
        retriever=_StubRet(count_val=5),  # type: ignore[arg-type]
        api_key="",
    )
    status_bad = svc_bad.health_check(run_preflight=False)
    assert status_bad.ready is False
    assert status_bad.api_key_present is False
    assert status_bad.ops_db_ready is False
    assert len(status_bad.issues) >= 2

    # 2. Siap: DB tersedia, ChromaDB terisi, MCP hidup, preflight sukses
    valid_db = tmp_path / "valid_ops.db"
    seed_operations_database(DEFAULT_OPERATIONS_JSON_PATH, valid_db)
    pf_client = _ScriptedAioClient([_make_resp([_make_part(text="pong")])])
    svc_ok = build_grounded_agent(
        ops_db_path=valid_db,
        retriever=_StubRet(count_val=51),  # type: ignore[arg-type]
        genai_client=pf_client,
        model_name="gemini-3.5-flash",
    )
    assert svc_ok.warm_up() is True
    status_ok = svc_ok.health_check(run_preflight=True)
    assert status_ok.ready is True
    assert status_ok.ops_db_ready is True
    assert status_ok.chroma_chunk_count == 51
    assert status_ok.mcp_tool_count == 6
    assert status_ok.model_selected == "gemini-3.5-flash"
    assert status_ok.issues == []


def test_on_event_sequence_with_self_correction():
    events: list[AgentEvent] = []
    client = _ScriptedAioClient(
        [
            # Step 1: Typo -> recoverable error
            _make_resp(
                [
                    _make_part(thought=True, text="Cek stok daging sapii."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="e1", name="check_inventory_stock", args={"item_name": "daging sapii"}
                        )
                    ),
                ]
            ),
            # Step 2: Self-correction -> sukses
            _make_resp(
                [
                    _make_part(thought=True, text="Perbaiki menjadi Daging Sapi."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="e2", name="check_inventory_stock", args={"item_name": "Daging Sapi"}
                        )
                    ),
                ]
            ),
            _make_resp([_make_part(text="Stok Daging Sapi adalah 0.0 kg.")]),
        ]
    )

    svc = NutriNexaAgentService(
        retriever=_StubRet(),  # type: ignore[arg-type]
        genai_client=client,
    )
    result = svc.run(
        "Cek stok daging sapii",
        on_event=events.append,
        use_preflight=False,
    )

    assert result.terminated_reason == "final_answer"
    event_types = [ev.type for ev in events]
    assert event_types[0] == "run_started"
    assert "step_started" in event_types
    assert "tool_call_started" in event_types
    assert "tool_call_finished" in event_types
    assert "self_correction" in event_types
    assert "answer_ready" in event_types
    assert "audit_finished" in event_types
    assert event_types[-1] == "run_finished"

    # Pastikan urutan answer_ready -> audit_finished -> run_finished
    assert event_types.index("answer_ready") < event_types.index("audit_finished")
    assert event_types.index("audit_finished") < event_types.index("run_finished")


def test_on_event_exception_does_not_fail_run():
    def _broken_callback(_ev: AgentEvent) -> None:
        raise RuntimeError("UI callback crashed")

    client = _ScriptedAioClient([_make_resp([_make_part(text="Jawaban tetap sukses.")])])
    svc = NutriNexaAgentService(
        retriever=_StubRet(),  # type: ignore[arg-type]
        genai_client=client,
    )
    result = svc.run("Halo", on_event=_broken_callback, use_preflight=False)
    assert result.terminated_reason == "final_answer"
    assert result.answer == "Jawaban tetap sukses."


def test_sessions_are_isolated_and_reset_clears_history():
    client = _ScriptedAioClient(
        [
            _make_resp([_make_part(text="Halo Sesi A.")]),
            _make_resp([_make_part(text="Halo Sesi B.")]),
        ]
    )
    svc = NutriNexaAgentService(
        retriever=_StubRet(),  # type: ignore[arg-type]
        genai_client=client,
    )

    session_a = ConversationSession()
    session_b = ConversationSession()
    assert session_a.session_id != session_b.session_id

    svc.run("Pertanyaan A", session=session_a, use_preflight=False)
    svc.run("Pertanyaan B", session=session_b, use_preflight=False)

    assert len(session_a.history) == 2
    assert len(session_b.history) == 2
    assert session_a.history[0].parts[0].text == "Pertanyaan A"
    assert session_b.history[0].parts[0].text == "Pertanyaan B"

    session_a.reset()
    assert session_a.history == []
    assert len(session_b.history) == 2


def test_model_failure_returns_structured_result_without_raising():
    err_403 = RuntimeError("403 PERMISSION_DENIED: invalid key")
    err_403.code = 403  # type: ignore[attr-defined]

    client = _ScriptedAioClient([err_403])
    svc = NutriNexaAgentService(
        retriever=_StubRet(),  # type: ignore[arg-type]
        genai_client=client,
        model_name="gemini-3.5-flash",
    )
    res = svc.run("Tes gagal model", use_preflight=False)
    assert isinstance(res, AgentRunResult)
    assert res.terminated_reason == "model_error"
    assert res.model_name is None
    assert not hasattr(svc, "last_audit")
    assert res.metadata["grounding_audit"]["grounding_verified"] is False


def test_per_run_audit_none_without_rag_and_step_finished_event():
    events: list[AgentEvent] = []
    client = _ScriptedAioClient(
        [
            _make_resp(
                [
                    _make_part(thought=True, text="Cek stok mendekati kedaluwarsa."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="mcp-1", name="check_inventory_stock", args={"include_expiring_only": True}
                        )
                    ),
                ]
            ),
            _make_resp([_make_part(text="Daging Ayam mendekati kedaluwarsa (SOP-INVENTORY-FEFO-2026 §1).")]),
        ]
    )
    svc = NutriNexaAgentService(
        retriever=_StubRet(),  # type: ignore[arg-type]
        genai_client=client,
    )
    res = svc.run("Bahan mendekati kedaluwarsa?", on_event=events.append, use_preflight=False)

    assert not hasattr(svc, "last_audit")
    audit = res.metadata["grounding_audit"]
    assert audit["grounding_verified"] is None
    assert audit["verified_citations_count"] == 0
    assert "SOP-INVENTORY-FEFO-2026" in audit["tool_references"]

    # tool_references juga terisi dari policy_applied MCP
    sources = res.metadata["sources"]
    assert sources["cited"] == []
    assert sources["retrieved_only"] == []
    assert len(sources["tool_references"]) >= 1
    assert sources["tool_references"][0]["policy_key"] == "expiry_warning_days"

    step_finished_events = [ev for ev in events if ev.type == "step_finished"]
    assert len(step_finished_events) >= 2
    first_sf = step_finished_events[0].payload
    assert first_sf["step_number"] == 1
    assert first_sf["action_name"] == "check_inventory_stock"
    assert first_sf["action_source"] == "mcp"
    assert isinstance(first_sf["observation_summary"], str)
    assert first_sf["is_error"] is False


def test_structured_sources_split_cited_and_retrieved_only():
    from src.knowledge_base.schemas import RetrievalResult

    class _RagRet:
        vector_store = _StubVS(10)
        embedding_engine = SimpleNamespace(load_model=lambda: None)

        def retrieve(self, **_kwargs: Any) -> list[RetrievalResult]:
            return [
                RetrievalResult(
                    chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                    text="Bahan sisa umur simpan <= 3 hari wajib didahulukan (FEFO).",
                    metadata={
                        "source_id": "SOP-INVENTORY-FEFO-2026",
                        "chunk_index": 0,
                        "source_title": "SOP FEFO",
                        "category": "inventory_management",
                    },
                    rank=1,
                    distance=0.08,
                    similarity=0.92,
                ),
                RetrievalResult(
                    chunk_id="SOP-STORAGE-COLD-2026_p001_c0001",
                    text="Suhu chiller dijaga antara 0 sampai 4 derajat Celsius.",
                    metadata={
                        "source_id": "SOP-STORAGE-COLD-2026",
                        "chunk_index": 1,
                        "source_title": "SOP Penyimpanan Dingin",
                        "category": "food_storage",
                    },
                    rank=2,
                    distance=0.12,
                    similarity=0.88,
                ),
            ]

    events: list[AgentEvent] = []
    client = _ScriptedAioClient(
        [
            _make_resp(
                [
                    _make_part(thought=True, text="Cari aturan FEFO."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="rag-1", name="retrieve_knowledge_base", args={"query": "aturan FEFO"}
                        )
                    ),
                ]
            ),
            _make_resp(
                [
                    _make_part(
                        text="Bahan sisa umur simpan <= 3 hari wajib didahulukan [SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]."
                    )
                ]
            ),
        ]
    )

    svc = NutriNexaAgentService(retriever=_RagRet(), genai_client=client)  # type: ignore[arg-type]
    res = svc.run("Aturan FEFO?", on_event=events.append, use_preflight=False)

    assert res.metadata["grounding_audit"]["grounding_verified"] is True
    assert res.metadata["grounding_audit"]["verified_citations_count"] == 1

    sources = res.metadata["sources"]
    assert len(sources["cited"]) == 1
    assert sources["cited"][0]["chunk_id"] == "SOP-INVENTORY-FEFO-2026_p001_c0000"
    assert sources["cited"][0]["decision"] == "accept"
    assert len(sources["retrieved_only"]) == 1
    assert sources["retrieved_only"][0]["chunk_id"] == "SOP-STORAGE-COLD-2026_p001_c0001"

    answer_ready_ev = next(ev for ev in events if ev.type == "answer_ready")
    assert answer_ready_ev.payload["sources"] == sources


def test_internal_error_in_service_uses_internal_error_reason(monkeypatch: pytest.MonkeyPatch):
    svc = NutriNexaAgentService(retriever=_StubRet(), genai_client=_ScriptedAioClient([]))  # type: ignore[arg-type]

    def _boom(*_args: Any, **_kwargs: Any) -> Any:
        raise RuntimeError("Unexpected wiring crash")

    monkeypatch.setattr(svc, "build_agent", _boom)
    res = svc.run("Tes galat internal", use_preflight=False)
    assert res.terminated_reason == "internal_error"
    assert res.model_name is None
    assert res.metadata["grounding_audit"]["grounding_verified"] is False
