"""
Unit & Integration Tests for NutriNexa ReAct Agent Core (`src/agent_core.py`).

Menguji siklus Thought -> Action -> Observation, koneksi protokol FastMCP Client
ke server `src/mcp_server.py`, mekanisme koreksi diri (self-correction),
loop guard, batas iterasi, serta titik ekstensi untuk Bagian 3 & Bagian 4.
"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from src.agent_core import (
    AgentConfigurationError,
    LocalToolSpec,
    NutriNexaReActAgent,
    ThoughtStep,
)

# ---------------------------------------------------------------------------
# Helpers: Fake Gemini Responses & Scripted GenAI Client
# ---------------------------------------------------------------------------


def _make_part(
    *,
    text: str | None = None,
    thought: bool = False,
    function_call: SimpleNamespace | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        thought=thought,
        function_call=function_call,
    )


def _make_response(parts: list[SimpleNamespace]) -> SimpleNamespace:
    content = SimpleNamespace(role="model", parts=parts)
    candidate = SimpleNamespace(content=content)
    text_fallback = "\n".join(p.text for p in parts if p.text and not p.thought)
    return SimpleNamespace(candidates=[candidate], text=text_fallback)


class ScriptedGenAIClient:
    """Fake google.genai.Client untuk pengujian deterministik siklus ReAct."""

    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.models = self
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._agenerate_content))

    def generate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
        self.calls.append({"model": model, "contents": list(contents), "config": config})
        if not self._responses:
            raise AssertionError("ScriptedGenAIClient kehabisan respons yang disiapkan.")
        next_item = self._responses.pop(0)
        if isinstance(next_item, Exception):
            raise next_item
        return next_item

    async def _agenerate_content(self, *, model: str, contents: list[Any], config: Any) -> Any:
        return self.generate_content(model=model, contents=contents, config=config)


# ---------------------------------------------------------------------------
# 1. Configuration & Validation Tests
# ---------------------------------------------------------------------------


def test_agent_configuration_validation(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)

    agent = NutriNexaReActAgent()
    with pytest.raises(AgentConfigurationError):
        _ = agent.genai_client

    with pytest.raises(AgentConfigurationError):
        NutriNexaReActAgent(max_steps=0, genai_client=ScriptedGenAIClient([]))

    with pytest.raises(AgentConfigurationError):
        NutriNexaReActAgent(max_duplicate_calls=0, genai_client=ScriptedGenAIClient([]))

    dummy_tool = LocalToolSpec(
        name="rag_search",
        description="Cari dokumen",
        parameters_json_schema={"type": "object", "properties": {"query": {"type": "string"}}},
        handler=lambda query: {"status": "ok", "query": query},
    )
    with pytest.raises(AgentConfigurationError):
        NutriNexaReActAgent(extra_tools=[dummy_tool, dummy_tool], genai_client=ScriptedGenAIClient([]))

    with pytest.raises(ValueError):
        NutriNexaReActAgent(genai_client=ScriptedGenAIClient([])).run("   ")


def test_tool_name_conflict_between_mcp_and_local_raises():
    conflicting = LocalToolSpec(
        name="check_inventory_stock",
        description="Konflik nama tool MCP",
        parameters_json_schema={"type": "object", "properties": {}},
        handler=lambda: {"status": "ok"},
    )
    agent = NutriNexaReActAgent(
        extra_tools=[conflicting],
        genai_client=ScriptedGenAIClient([]),
    )
    with pytest.raises(AgentConfigurationError):
        agent.run("Cek stok ayam")


# ---------------------------------------------------------------------------
# 2. Multi-Step ReAct Loop with Real FastMCP Server & Solvers
# ---------------------------------------------------------------------------


def test_react_multistep_orchestration_with_real_mcp_server():
    fake_client = ScriptedGenAIClient(
        [
            _make_response(
                [
                    _make_part(thought=True, text="Cek dulu stok Daging Sapi di gudang operasional."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="call-1",
                            name="check_inventory_stock",
                            args={"item_name": "Daging Sapi"},
                        )
                    ),
                ]
            ),
            _make_response(
                [
                    _make_part(thought=True, text="Stok Daging Sapi 0 kg. Cari substitusi optimal via A* Search."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="call-2",
                            name="find_ingredient_substitution",
                            args={"source_ingredient": "Daging Sapi"},
                        )
                    ),
                ]
            ),
            _make_response(
                [
                    _make_part(
                        thought=True,
                        text="Susun menu harian bebas alergen Ikan dengan prioritas bahan hampir kadaluarsa.",
                    ),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="call-3",
                            name="optimize_daily_menu",
                            args={"cal_min": 1000.0, "cal_max": 1600.0, "user_allergens": ["Ikan"]},
                        )
                    ),
                ]
            ),
            _make_response(
                [
                    _make_part(thought=True, text="Semua data observasi lengkap, sintesis jawaban akhir."),
                    _make_part(
                        text=(
                            "Stok Daging Sapi saat ini habis (0.0 kg). Substitusi optimal yang disarankan "
                            "adalah Daging Ayam atau Tempe, dan menu harian bebas Ikan berhasil disusun."
                        )
                    ),
                ]
            ),
        ]
    )

    recorded_live_steps: list[ThoughtStep] = []
    agent = NutriNexaReActAgent(
        genai_client=fake_client,
        on_step=recorded_live_steps.append,
    )

    result = agent.run("Apakah Daging Sapi masih ada? Jika habis, carikan substitusi dan susun menu bebas Ikan.")

    assert result.terminated_reason == "final_answer"
    assert result.tool_calls_count == 3
    assert result.self_corrections_count == 0
    assert len(result.steps) == 4
    assert len(recorded_live_steps) == 4

    assert {
        "check_inventory_stock",
        "find_ingredient_substitution",
        "optimize_daily_menu",
        "calculate_operational_discount",
        "check_transaction_status",
        "list_food_catalog",
    }.issubset(set(result.available_tools))

    # Pastikan hasil observasi benar-benar berasal dari database & solver riil
    assert result.steps[0].observation["data"]["items"][0]["stock_kg"] == 0.0
    assert result.steps[1].observation["status"] == "ok"
    assert result.steps[1].observation["data"]["optimal_path"][0] == "Daging Sapi"
    assert result.steps[2].observation["status"] == "ok"
    assert len(result.steps[2].observation["data"]["menu_plan"]) == 3
    assert result.steps[3].action_name is None

    trace_text = result.format_thought_trace()
    assert "Thought:" in trace_text
    assert "Observation [OK]:" in trace_text
    assert result.to_dict()["tool_calls_count"] == 3


# ---------------------------------------------------------------------------
# 3. Self-Correction on Domain & Protocol Validation Errors
# ---------------------------------------------------------------------------


def test_react_self_correction_on_mcp_domain_and_type_errors():
    fake_client = ScriptedGenAIClient(
        [
            # Step 1: Salah nama bahan -> INVENTORY_ITEM_NOT_FOUND
            _make_response(
                [
                    _make_part(thought=True, text="Coba cek stok Ayam Kampung."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="call-err-1",
                            name="check_inventory_stock",
                            args={"item_name": "Ayam Kampung"},
                        )
                    ),
                ]
            ),
            # Step 2: Self-correction memakai nama valid dari available_items ("Daging Ayam")
            _make_response(
                [
                    _make_part(thought=True, text="Ayam Kampung tidak ada; gunakan 'Daging Ayam' dari available_items."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="call-fix-1",
                            name="check_inventory_stock",
                            args={"item_name": "Daging Ayam"},
                        )
                    ),
                ]
            ),
            # Step 3: Salah tipe argumen pada MCP protocol layer -> is_error=True
            _make_response(
                [
                    _make_part(thought=True, text="Hitung diskon untuk pesanan 500 ribu 20 kg."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="call-err-2",
                            name="calculate_operational_discount",
                            args={"subtotal_idr": "lima ratus ribu", "volume_kg": 20.0},
                        )
                    ),
                ]
            ),
            # Step 4: Self-correction tipe numerik -> sukses
            _make_response(
                [
                    _make_part(thought=True, text="Perbaiki `subtotal_idr` menjadi angka float 500000.0."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="call-fix-2",
                            name="calculate_operational_discount",
                            args={"subtotal_idr": 500000.0, "volume_kg": 20.0, "client_tier": "institutional"},
                        )
                    ),
                ]
            ),
            # Step 5: Jawaban akhir
            _make_response(
                [
                    _make_part(text="Stok Daging Ayam tersedia 4.5 kg dan total akhir setelah diskon 10% adalah Rp450.000.")
                ]
            ),
        ]
    )

    agent = NutriNexaReActAgent(genai_client=fake_client)
    result = agent.run("Cek stok ayam lalu hitung diskon institusional 20 kg senilai 500 ribu.")

    assert result.terminated_reason == "final_answer"
    assert result.tool_calls_count == 4
    assert result.self_corrections_count == 2

    assert result.steps[0].is_error is True
    assert result.steps[0].observation["error_code"] == "INVENTORY_ITEM_NOT_FOUND"
    assert "self_correction_hint" in result.steps[0].observation

    assert result.steps[1].is_error is False
    assert result.steps[1].is_self_correction is True
    assert result.steps[1].observation["data"]["items"][0]["item_name"] == "Daging Ayam"

    assert result.steps[2].is_error is True
    assert result.steps[2].observation["error_code"] == "INVALID_ARGUMENTS"
    assert result.steps[2].observation["error_category"] == "recoverable"

    assert result.steps[3].is_error is False
    assert result.steps[3].is_self_correction is True
    assert result.steps[3].observation["data"]["final_total_idr"] == 450000.0


# ---------------------------------------------------------------------------
# 4. Loop Guard & Max-Steps Guard
# ---------------------------------------------------------------------------


def test_react_loop_guard_blocks_infinite_repeated_tool_calls():
    repeated_call = _make_response(
        [
            _make_part(thought=True, text="Coba lagi bahan Kaviar."),
            _make_part(
                function_call=SimpleNamespace(
                    id="call-loop",
                    name="find_ingredient_substitution",
                    args={"source_ingredient": "Kaviar"},
                )
            ),
        ]
    )
    fake_client = ScriptedGenAIClient(
        [
            repeated_call,
            repeated_call,
            repeated_call,  # ke-3 melebihi max_duplicate_calls=2 -> loop_detected
            _make_response([_make_part(text="Kaviar tidak tersedia di katalog NutriNexa sehingga pencarian dihentikan.")]),
        ]
    )

    agent = NutriNexaReActAgent(genai_client=fake_client, max_steps=10, max_duplicate_calls=2)
    result = agent.run("Carikan substitusi untuk Kaviar.")

    assert result.terminated_reason == "loop_detected"
    assert result.tool_calls_count == 2
    assert result.steps[-1].observation["error_code"] == "DUPLICATE_TOOL_CALL_BLOCKED"
    assert "tools" not in fake_client.calls[-1]["config"].model_dump(exclude_none=True)


def test_react_max_steps_reached_triggers_graceful_synthesis():
    step_call_1 = _make_response(
        [_make_part(function_call=SimpleNamespace(name="list_food_catalog", args={}))]
    )
    step_call_2 = _make_response(
        [_make_part(function_call=SimpleNamespace(name="check_inventory_stock", args={"item_name": "Tempe"}))]
    )
    synthesis_reply = _make_response([_make_part(text="Ringkasan sementara: stok Tempe tersedia 6.0 kg.")])

    fake_client = ScriptedGenAIClient([step_call_1, step_call_2, synthesis_reply])
    agent = NutriNexaReActAgent(genai_client=fake_client, max_steps=2)
    result = agent.run("Periksa katalog dan stok.")

    assert result.terminated_reason == "max_steps_reached"
    assert result.tool_calls_count == 2
    assert "6.0 kg" in result.answer


def test_react_model_error_returns_structured_failure():
    fake_client = ScriptedGenAIClient([RuntimeError("Simulated Gemini outage")])
    agent = NutriNexaReActAgent(genai_client=fake_client)
    result = agent.run("Cek stok tempe")

    assert result.terminated_reason == "model_error"
    assert len(result.steps) == 1
    assert result.steps[0].is_error is True
    assert "Simulated Gemini outage" in result.answer


def test_react_model_fallback_on_404_and_transient_retry():
    class NotFound404Error(RuntimeError):
        code = 404
        status = "NOT_FOUND"

    fake_client = ScriptedGenAIClient(
        [
            NotFound404Error("404 NOT_FOUND: models/gemini-2.5-flash unavailable"),
            RuntimeError("Server disconnected without sending a response"),
            _make_response([_make_part(text="Jawaban sukses setelah fallback dan retry.")]),
        ]
    )
    agent = NutriNexaReActAgent(
        model_name="gemini-2.5-flash",
        fallback_models=("gemini-3.5-flash-lite",),
        model_retry_attempts=2,
        genai_client=fake_client,
    )
    result = agent.run("Halo")

    assert result.terminated_reason == "final_answer"
    assert result.model_name == "gemini-3.5-flash-lite"
    assert "fallback dan retry" in result.answer
    assert [c["model"] for c in fake_client.calls] == [
        "gemini-2.5-flash",
        "gemini-3.5-flash-lite",
        "gemini-3.5-flash-lite",
    ]


# ---------------------------------------------------------------------------
# 5. Extension Points (Bagian 3 RAG Hook & Async Event Loop Safety)
# ---------------------------------------------------------------------------


def test_react_supports_local_rag_tool_and_hooks():
    def fake_rag_tool(query: str) -> dict[str, Any]:
        return {
            "status": "ok",
            "results": [
                {
                    "source_id": "SOP-INVENTORY-FEFO-2026",
                    "chunk_id": "SOP-INVENTORY-FEFO-2026_p001_c0000",
                    "text": "Bahan dengan sisa masa simpan <= 2 hari wajib diprioritaskan (FEFO).",
                }
            ],
        }

    rag_spec = LocalToolSpec(
        name="retrieve_knowledge_base",
        description="Mengambil dokumen SOP internal dan regulasi gizi NutriNexa.",
        parameters_json_schema={
            "type": "object",
            "properties": {"query": {"type": "string"}},
            "required": ["query"],
        },
        handler=fake_rag_tool,
        source="rag",
    )

    fake_client = ScriptedGenAIClient(
        [
            _make_response(
                [
                    _make_part(thought=True, text="Cari aturan FEFO di knowledge base terlebih dahulu."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="rag-1",
                            name="retrieve_knowledge_base",
                            args={"query": "aturan prioritas bahan kadaluarsa FEFO"},
                        )
                    ),
                ]
            ),
            _make_response(
                [
                    _make_part(thought=True, text="Cek bahan yang mendekati kadaluarsa via MCP."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="mcp-1",
                            name="check_inventory_stock",
                            args={"include_expiring_only": True, "expiry_threshold_days": 2},
                        )
                    ),
                ]
            ),
            _make_response(
                [
                    _make_part(
                        text="Berdasarkan SOP-INVENTORY-FEFO-2026, bahan dengan sisa masa simpan <= 2 hari harus diprioritaskan."
                    )
                ]
            ),
        ]
    )

    agent = NutriNexaReActAgent(
        genai_client=fake_client,
        extra_tools=[rag_spec],
        extra_instructions="Sertakan source_id saat merujuk dokumen.",
        post_answer_hook=lambda ans, _steps: f"{ans} [VERIFIED]",
    )

    result = agent.run("Bagaimana aturan FEFO dan bahan apa yang harus diprioritaskan?")

    assert result.terminated_reason == "final_answer"
    assert result.steps[0].action_source == "rag"
    assert result.steps[1].action_source == "mcp"
    assert result.steps[1].observation["data"]["total_matched"] >= 1
    assert result.answer.endswith("[VERIFIED]")
    assert "Sertakan source_id" in agent.system_instruction


def test_sync_run_works_inside_active_asyncio_loop():
    fake_client = ScriptedGenAIClient(
        [_make_response([_make_part(text="Respons sinkron aman di dalam event loop.")])]
    )
    agent = NutriNexaReActAgent(genai_client=fake_client)

    async def invoke_sync_inside_async() -> str:
        return agent.run("Halo").answer

    answer = asyncio.run(invoke_sync_inside_async())
    assert "event loop" in answer


def test_multiturn_conversation_history_preserved():
    fake_client = ScriptedGenAIClient(
        [
            _make_response([_make_part(text="Stok Daging Ayam 4.5 kg.")]),
            _make_response([_make_part(text="Tersisa 1 hari sebelum kadaluarsa.")]),
        ]
    )
    agent = NutriNexaReActAgent(genai_client=fake_client)
    res1 = agent.run("Berapa stok Daging Ayam?")
    assert len(res1.conversation_history) == 2

    res2 = agent.run("Berapa sisa masa simpannya?", conversation_history=res1.conversation_history)
    assert res2.terminated_reason == "final_answer"
    # Panggilan kedua harus memuat histori turn 1 + prompt turn 2
    assert len(fake_client.calls[1]["contents"]) == 3


def test_react_self_correction_on_hardened_mcp_solver_validation():
    """Menguji koreksi diri agen terhadap validasi batas kalori `optimize_daily_menu` pada server FastMCP."""
    fake_client = ScriptedGenAIClient(
        [
            _make_response(
                [
                    _make_part(thought=True, text="Coba optimasi menu dengan batas kalori negatif."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="call-neg-cal",
                            name="optimize_daily_menu",
                            args={"meal_slots": ["Makan_Pagi", "Makan_Siang"], "cal_min": -100.0, "cal_max": 1200.0},
                        )
                    ),
                ]
            ),
            _make_response(
                [
                    _make_part(thought=True, text="Perbaiki `cal_min` menjadi nilai non-negatif sesuai validasi skema."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="call-fixed-cal",
                            name="optimize_daily_menu",
                            args={"meal_slots": ["Makan_Pagi", "Makan_Siang"], "cal_min": 600.0, "cal_max": 1300.0},
                        )
                    ),
                ]
            ),
            _make_response([_make_part(text="Menu Makan_Pagi dan Makan_Siang berhasil dioptimasi.")]),
        ]
    )

    agent = NutriNexaReActAgent(genai_client=fake_client)
    result = agent.run("Susun menu Makan_Pagi dan Makan_Siang.")

    assert result.terminated_reason == "final_answer"
    assert result.self_corrections_count == 1
    assert result.steps[0].is_error is True
    assert result.steps[0].observation["error_code"] == "INVALID_ARGUMENTS"
    assert "self_correction_hint" in result.steps[0].observation
    assert result.steps[1].is_error is False
    assert result.steps[1].is_self_correction is True
    assert len(result.steps[1].observation["data"]["menu_plan"]) == 2


def test_react_preserves_conversation_history_on_max_steps_reached():
    step_call = _make_response(
        [_make_part(function_call=SimpleNamespace(name="list_food_catalog", args={}))]
    )
    synthesis_reply = _make_response([_make_part(text="Ringkasan katalog sementara.")])

    fake_client = ScriptedGenAIClient([step_call, synthesis_reply])
    agent = NutriNexaReActAgent(genai_client=fake_client, max_steps=1)
    result = agent.run("Tampilkan katalog pangan.")

    assert result.terminated_reason == "max_steps_reached"
    assert len(result.conversation_history) >= 4
    assert result.conversation_history[-1].role == "model"
