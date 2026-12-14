"""
Comprehensive Regression & Hardening Tests for NutriNexa Agent, MCP Server & RAG Guard.
"""

from __future__ import annotations

import asyncio
import json
import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastmcp import Client

from scripts.run_agent_eval import evaluate_run, run_evaluation
from src.agent_core import (
    AgentRunResult,
    NutriNexaReActAgent,
    ThoughtStep,
    resolve_working_model,
)
from src.mcp_server import (
    _find_substitution_core,
    _optimize_menu_core,
    calculate_operational_discount,
    check_transaction_status,
    find_ingredient_substitution,
    mcp,
)
from src.operations_db import (
    DEFAULT_OPERATIONS_JSON_PATH,
    compute_discount_breakdown,
    fetch_policies,
    fetch_transaction_by_id,
    fetch_transaction_ids,
    get_readonly_connection,
    seed_operations_database,
)
from src.rag_knowledge_tool import (
    HallucinationGuard,
    create_grounded_nutrinexa_agent,
)


def _make_part(
    *,
    text: str | None = None,
    thought: bool = False,
    function_call: Any | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(text=text, thought=thought, function_call=function_call)


def _make_response(
    parts: list[Any],
    *,
    prompt_tokens: int = 50,
    candidate_tokens: int = 20,
    thought_tokens: int = 10,
) -> SimpleNamespace:
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=parts))],
        usage_metadata=SimpleNamespace(
            prompt_token_count=prompt_tokens,
            candidates_token_count=candidate_tokens,
            thoughts_token_count=thought_tokens,
            total_token_count=prompt_tokens + candidate_tokens + thought_tokens,
        ),
        text=None,
    )


class _ScriptedClient:
    def __init__(self, responses: list[Any]) -> None:
        self._items = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.models = SimpleNamespace(generate_content=self._generate_content)
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._agenerate_content))

    def _generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(dict(kwargs))
        nxt = self._items.pop(0)
        if isinstance(nxt, Exception):
            raise nxt
        return nxt

    async def _agenerate_content(self, **kwargs: Any) -> Any:
        return self._generate_content(**kwargs)


# ---------------------------------------------------------------------------
# FastMCP Annotated Schemas, Safe Signatures, Read-Only & Protocol Validation
# ---------------------------------------------------------------------------


def test_mcp_list_tools_exposes_constraints_and_readonly_annotations():
    async def _inspect():
        async with Client(mcp) as client:
            tools = await client.list_tools()
            by_name = {t.name: t for t in tools}

            for name, tool in by_name.items():
                assert tool.annotations is not None
                assert tool.annotations.read_only_hint is True, f"{name} wajib readOnlyHint=True"

            inv_props = by_name["check_inventory_stock"].input_schema["properties"]
            assert "description" in inv_props["expiry_threshold_days"]
            # AnyOf for int | None contains integer subschema with minimum/maximum
            exp_schema = json.dumps(inv_props["expiry_threshold_days"])
            assert '"minimum": 0' in exp_schema
            assert '"maximum": 365' in exp_schema

            trx_props = by_name["check_transaction_status"].input_schema["properties"]
            trx_schema = json.dumps(trx_props["transaction_id"])
            assert "pattern" in trx_schema
            assert "maxLength" in trx_schema

            disc_props = by_name["calculate_operational_discount"].input_schema["properties"]
            assert "exclusiveMinimum" in disc_props["subtotal_idr"]
            assert "description" in disc_props["volume_kg"]

            # A2: custom_inventory & custom_edges must NOT be exposed in MCP tool schemas
            assert "custom_edges" not in by_name["find_ingredient_substitution"].input_schema["properties"]
            assert "custom_inventory" not in by_name["optimize_daily_menu"].input_schema["properties"]

    asyncio.run(_inspect())


def test_mcp_protocol_rejects_unsafe_extra_keys_and_maps_invalid_arguments():
    # A2 & A10: Mengirim custom_inventory, tipe salah, dan nilai di luar batas via protokol MCP
    fake_client = _ScriptedClient(
        [
            _make_response(
                [
                    _make_part(thought=True, text="Coba kirim parameter terlarang custom_inventory."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="bad-1",
                            name="optimize_daily_menu",
                            args={"custom_inventory": {"Daging Sapi": 999.0}},
                        )
                    ),
                ]
            ),
            _make_response(
                [
                    _make_part(thought=True, text="Coba nilai di luar batas untuk expiry_threshold_days."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="bad-2",
                            name="check_inventory_stock",
                            args={"expiry_threshold_days": -5},
                        )
                    ),
                ]
            ),
            _make_response(
                [
                    _make_part(thought=True, text="Perbaiki panggilan check_inventory_stock yang valid."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="ok-1",
                            name="check_inventory_stock",
                            args={"include_expiring_only": True},
                        )
                    ),
                ]
            ),
            _make_response([_make_part(text="Stok bahan mendekati kedaluwarsa berhasil diperiksa.")]),
        ]
    )

    agent = NutriNexaReActAgent(genai_client=fake_client)
    result = agent.run("Optimalkan menu dan cek stok bahan.")

    assert result.terminated_reason == "final_answer"
    assert result.steps[0].is_error is True
    assert result.steps[0].observation["error_code"] == "INVALID_ARGUMENTS"
    assert result.steps[0].observation["error_category"] == "recoverable"
    assert "hint" in result.steps[0].observation

    assert result.steps[1].is_error is True
    assert result.steps[1].observation["error_code"] == "INVALID_ARGUMENTS"
    assert result.steps[1].observation["error_category"] == "recoverable"

    assert result.steps[2].is_error is False
    assert result.steps[2].is_self_correction is True


def test_internal_solver_cores_support_unit_testing(tmp_path: Path):
    db_file = tmp_path / "ops_test.db"
    seed_operations_database(DEFAULT_OPERATIONS_JSON_PATH, db_file)

    sub_res = _find_substitution_core(
        source_ingredient="Daging Sapi",
        edges=[("Daging Sapi", "Tempe"), ("Tempe", "Target Gizi Seimbang")],
        db_path=db_file,
    )
    assert sub_res["status"] == "ok"
    assert sub_res["data"]["recommended_substitute"] == "Tempe"

    menu_res = _optimize_menu_core(
        meal_slots=["Makan_Pagi", "Makan_Siang"],
        cal_min=700.0,
        cal_max=1000.0,
        user_allergens=["Ikan"],
        prioritize_expiring=False,
        expiring_items=None,
        custom_inventory={"Daging Ayam": 10.0, "Wortel": 10.0, "Jamur Tiram": 10.0, "Beras Merah": 10.0},
        db_path=db_file,
    )
    assert menu_res["status"] == "ok"


# ---------------------------------------------------------------------------
# SQLite Read-Only, Parameterized Queries & Policy Consistency
# ---------------------------------------------------------------------------


def test_sqlite_readonly_parameterized_and_unavailable_error(tmp_path: Path):
    missing_db = tmp_path / "missing.db"
    with pytest.raises(FileNotFoundError):
        get_readonly_connection(missing_db)

    db_file = tmp_path / "ops.db"
    seed_operations_database(DEFAULT_OPERATIONS_JSON_PATH, db_file)

    conn = get_readonly_connection(db_file)
    try:
        # Read-only enforcement: INSERT/UPDATE must fail
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("UPDATE inventory SET stock_kg = 999.0")

        # Parameterized SQL injection payload safely returns None without modifying DB
        inj = fetch_transaction_by_id(conn, "' OR '1'='1")
        assert inj is None
    finally:
        conn.close()


def test_seed_transactions_and_policies_consistency(tmp_path: Path):
    db_file = tmp_path / "ops_policy.db"
    seed_operations_database(DEFAULT_OPERATIONS_JSON_PATH, db_file)

    conn = get_readonly_connection(db_file)
    try:
        policies = fetch_policies(conn)
        assert policies["expiry_warning_days"]["value"] == 3.0
        assert policies["expiry_critical_days"]["value"] == 1.0
        assert "SOP-INVENTORY-FEFO-2026" in policies["expiry_warning_days"]["source_ref"]

        for trx_id in fetch_transaction_ids(conn):
            trx = fetch_transaction_by_id(conn, trx_id)
            assert trx is not None
            vol_kg = sum(it["qty_kg"] for it in trx["items"])
            expected = compute_discount_breakdown(
                subtotal_idr=trx["subtotal_idr"],
                volume_kg=vol_kg,
                is_expiring_priority=trx["is_expiring_priority"],
                client_tier=trx["client_tier"],
                policies=policies,
            )
            assert trx["discount_pct"] == expected["total_discount_pct"]
            assert trx["total_idr"] == expected["final_total_idr"]
    finally:
        conn.close()

    disc_res = calculate_operational_discount(subtotal_idr=500_000, volume_kg=20.0, client_tier="institutional")
    assert disc_res["status"] == "ok"
    assert "policy_applied" in disc_res["data"]
    assert len(disc_res["data"]["policy_applied"]) >= 3


# ---------------------------------------------------------------------------
# Normalization, Error Taxonomy & Stock-Aware Substitution
# ---------------------------------------------------------------------------


def test_case_normalization_and_stock_aware_substitution(tmp_path: Path):
    # A5: Case-insensitive & whitespace normalization
    res_sub = find_ingredient_substitution(source_ingredient="  daging   sapi ")
    assert res_sub["status"] == "ok"
    assert res_sub["data"]["source_ingredient"] == "Daging Sapi"
    assert "path_stock_status" in res_sub["data"]
    assert res_sub["data"]["recommended_substitute_available"] is True

    # A8: Jika recommended_substitute stoknya 0 -> tandai warning & sediakan available_alternative
    db_file = tmp_path / "ops_sub.db"
    seed_operations_database(DEFAULT_OPERATIONS_JSON_PATH, db_file)
    custom_inv = [
        {"item_name": "Daging Sapi", "stock_kg": 0.0, "expiry_days_remaining": 0, "status": "habis"},
        {"item_name": "Ikan Kembung", "stock_kg": 0.0, "expiry_days_remaining": 0, "status": "habis"},
        {"item_name": "Daging Ayam", "stock_kg": 4.5, "expiry_days_remaining": 1, "status": "mendekati_kadaluarsa"},
        {"item_name": "Tempe", "stock_kg": 6.0, "expiry_days_remaining": 3, "status": "mendekati_kadaluarsa"},
    ]
    res_empty_rec = _find_substitution_core(
        source_ingredient="Daging Sapi",
        inventory_rows=custom_inv,
        db_path=db_file,
    )
    assert res_empty_rec["status"] == "ok"
    assert res_empty_rec["data"]["recommended_substitute"] == "Ikan Kembung"
    assert res_empty_rec["data"]["recommended_substitute_available"] is False
    assert "stock_warning" in res_empty_rec["data"]
    assert res_empty_rec["data"]["available_alternative"] in {"Tempe", "Daging Ayam"}

    # A6 & A7: Terminal vs recoverable error categories
    trx_not_found = check_transaction_status("TRX-NX-20991231-999")
    assert trx_not_found["error_category"] == "terminal"
    assert len(trx_not_found["details"]["did_you_mean"]) <= 3


# ---------------------------------------------------------------------------
# Backoff, Self-Correction Metrics, Redundant Guard, Parallel Trace, JSONL
# ---------------------------------------------------------------------------


def test_backoff_with_429_retry_delay_and_timeout():
    err_429 = RuntimeError("429 Resource Exhausted; retry in 0.01s")
    err_429.code = 429  # type: ignore[attr-defined]
    client = _ScriptedClient(
        [
            err_429,
            _make_response([_make_part(text="Berhasil setelah retry 429.")]),
        ]
    )
    agent = NutriNexaReActAgent(
        genai_client=client,
        model_retry_attempts=3,
        retry_base_delay_seconds=0.01,
    )
    result = agent.run("Halo")
    assert result.terminated_reason == "final_answer"
    assert "Berhasil" in result.answer


def test_agent_metrics_redundant_guard_parallel_trace_and_jsonl(tmp_path: Path):
    client = _ScriptedClient(
        [
            # Step 1: Parallel calls (2nd call has thought=None, parallel_group=1)
            _make_response(
                [
                    _make_part(thought=True, text="Cek stok dan katalog secara paralel."),
                    _make_part(
                        function_call=SimpleNamespace(id="p1", name="check_inventory_stock", args={"item_name": "Daging Ayam"})
                    ),
                    _make_part(
                        function_call=SimpleNamespace(id="p2", name="list_food_catalog", args={})
                    ),
                ]
            ),
            # Step 2: Semantically redundant MCP call (different case/whitespace) -> REDUNDANT_CALL_BLOCKED
            _make_response(
                [
                    _make_part(thought=True, text="Cek ulang daging ayam."),
                    _make_part(
                        function_call=SimpleNamespace(id="r1", name="check_inventory_stock", args={"item_name": "  daging ayam "})
                    ),
                ]
            ),
            # Step 3: Terminal error (TRANSACTION_NOT_FOUND) -> counted as terminal_error_reported, NOT self_correction
            _make_response(
                [
                    _make_part(thought=True, text="Cek transaksi TRX-NX-20991231-999."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="t1", name="check_transaction_status", args={"transaction_id": "TRX-NX-20991231-999"}
                        )
                    ),
                ]
            ),
            _make_response([_make_part(text="Transaksi tidak terdaftar di database.")]),
        ]
    )

    agent = NutriNexaReActAgent(genai_client=client)
    result = agent.run("Tes paralel, redudansi, dan terminal error")

    # B5: Parallel group honesty
    assert result.steps[0].thought == "Cek stok dan katalog secara paralel."
    assert result.steps[1].thought is None
    assert result.steps[1].parallel_group == 1
    trace = result.format_thought_trace(max_observation_chars=80)
    assert "(bagian dari rencana Step 1)" in trace
    assert "... [truncated]" in trace

    # B4: Redundant call blocked
    assert result.steps[2].observation["error_code"] == "REDUNDANT_CALL_BLOCKED"
    assert result.metadata["redundant_calls_blocked"] == 1

    # B3: Terminal error NOT counted as self-correction succeeded
    assert result.steps[3].observation["error_code"] == "TRANSACTION_NOT_FOUND"
    assert result.metadata["terminal_error_reported"] == 1
    assert result.metadata["self_correction_succeeded"] == 0

    # B6: usage_metadata & save_jsonl
    assert result.metadata["usage_metadata"]["total_token_count"] > 0
    jsonl_out = result.save_jsonl(tmp_path / "trace.jsonl")
    lines = jsonl_out.read_text(encoding="utf-8").strip().splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["model_name"] == "gemini-2.5-flash"


# ---------------------------------------------------------------------------
# TKPI Citation Regression, Citation Repair & Numeric Grounding
# ---------------------------------------------------------------------------


def test_tkpi_citation_regression_and_numeric_grounding():
    guard = HallucinationGuard()
    tkpi_steps = [
        ThoughtStep(
            step_number=1,
            thought="Cari TKPI.",
            action_name="retrieve_knowledge_base",
            action_input={"query": "protein daging sapi"},
            action_source="rag",
            observation={
                "status": "ok",
                "decision": "accept",
                "results": [
                    {
                        "source_id": "REF-PANGAN-TKPI-2019",
                        "chunk_id": "REF-PANGAN-TKPI-2019_p001_c0003",
                        "source_title": "Tabel Komposisi Pangan Indonesia",
                        "similarity": 0.92,
                        "text": "Daging sapi segar mengandung 18.8 gram protein per 100 gram.",
                    }
                ],
            },
        )
    ]

    # Format REF-PANGAN-TKPI-2019 diterima, nomor urut "3." diabaikan, dan angka 18,8 / 100 cocok
    valid_answer = (
        "3. Daging sapi segar mengandung 18,8 gram protein per 100 gram "
        "[REF-PANGAN-TKPI-2019 | REF-PANGAN-TKPI-2019_p001_c0003]."
    )
    out_valid = guard.post_answer_hook(valid_answer, tkpi_steps)
    assert "Peringatan Verifikasi" not in out_valid
    assert guard.last_audit is not None
    assert guard.last_audit.grounding_verified is True
    assert guard.last_audit.unverified_refs == []
    assert guard.last_audit.unsupported_numbers == []

    # C3 invalid: angka karangan 45.2 gram tidak ada di chunk yang disitasi
    fabricated_num_answer = (
        "Daging sapi segar mengandung 45.2 gram protein per 100 gram "
        "[REF-PANGAN-TKPI-2019 | REF-PANGAN-TKPI-2019_p001_c0003]."
    )
    out_bad_num = guard.post_answer_hook(fabricated_num_answer, tkpi_steps)
    assert "Peringatan Verifikasi" in out_bad_num
    assert "45.2" in guard.last_audit.unsupported_numbers
    assert guard.last_audit.grounding_verified is False


def test_citation_repair_succeeds_in_agent_loop():
    class _StubVS:
        def count(self) -> int:
            return 5

    class _StubRet:
        vector_store = _StubVS()

        def retrieve(self, **_kwargs: Any) -> list[Any]:
            from src.knowledge_base.schemas import RetrievalResult

            return [
                RetrievalResult(
                    chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                    text="Bahan sisa umur simpan <= 3 hari wajib didahulukan (FEFO).",
                    metadata={"source_id": "SOP-INVENTORY-FEFO-2026", "chunk_index": 0},
                    rank=1,
                    distance=0.07,
                    similarity=0.93,
                )
            ]

    client = _ScriptedClient(
        [
            _make_response(
                [
                    _make_part(thought=True, text="Cari aturan FEFO."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="rag-1", name="retrieve_knowledge_base", args={"query": "aturan FEFO"}
                        )
                    ),
                ]
            ),
            # Jawaban awal lupa menyertakan tag sitasi
            _make_response([_make_part(text="Bahan dengan sisa umur simpan <= 3 hari wajib didahulukan.")]),
            # Citation repair 1x oleh model -> menyertakan tag sitasi sah
            _make_response(
                [
                    _make_part(
                        text="Bahan dengan sisa umur simpan <= 3 hari wajib didahulukan [SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]."
                    )
                ]
            ),
        ]
    )

    guard = HallucinationGuard()
    agent = create_grounded_nutrinexa_agent(
        retriever=_StubRet(),  # type: ignore[arg-type]
        guard=guard,
        genai_client=client,
    )
    res = agent.run("Apa aturan FEFO?")
    assert res.metadata["citation_repairs_count"] == 1
    assert any(s.action_name == "citation_repair" and s.is_self_correction for s in res.steps)
    assert guard.last_audit is not None
    assert guard.last_audit.grounding_verified is True
    assert "Peringatan Verifikasi" not in res.answer


# ---------------------------------------------------------------------------
# Evaluation Runner Dry-Run Integration Test
# ---------------------------------------------------------------------------


def test_run_agent_eval_dry_run_pipeline(tmp_path: Path):
    args = SimpleNamespace(
        scenarios=Path("data/evaluation/agent_scenarios.json"),
        runs=1,
        output_dir=tmp_path,
        dry_run=True,
    )
    summary = run_evaluation(args)  # type: ignore[arg-type]
    assert summary["mode"] == "dry_run"
    assert summary["total_scenarios"] == 10
    assert summary["total_runs"] == 10
    assert summary["total_passed"] == 10
    assert summary["overall_pass_rate"] == 1.0
    assert "generation_config" in summary
    assert summary["generation_config"]["model"] == "gemini-2.5-flash"
    assert (tmp_path / "m4_agent_eval_raw.csv").exists()
    assert (tmp_path / "m4_agent_eval_summary.json").exists()
    assert (tmp_path / "m4_agent_transcripts.jsonl").exists()
    assert (tmp_path / "transcripts" / "S01_run1.md").exists()
    assert (tmp_path / "transcripts" / "S10_run1.md").exists()


# ---------------------------------------------------------------------------
# Regressions: Validation Serialization, Sticky Fallback, Async Timeout & Preflight
# ---------------------------------------------------------------------------


def test_validation_error_payload_is_json_serializable_and_ecma_regex():
    async def _run():
        async with Client(mcp) as client:
            # 1. optimize_daily_menu(cal_min=3000, cal_max=1000) -> bukan protocol error, payload lolos json.dumps
            res = await client.call_tool(
                "optimize_daily_menu",
                {"cal_min": 3000.0, "cal_max": 1000.0},
                raise_on_error=False,
            )
            assert res.is_error is False
            payload = json.loads(res.content[0].text)
            assert payload["status"] == "error"
            assert payload["error_code"] == "INVALID_ARGUMENTS"
            assert payload["error_category"] == "recoverable"
            assert json.dumps(payload)

            # 2. Skema check_transaction_status tidak mengandung (?i), tetapi huruf kecil tetap diterima
            tools = {t.name: t for t in await client.list_tools()}
            trx_schema_str = json.dumps(tools["check_transaction_status"].input_schema)
            assert "(?i)" not in trx_schema_str

            ok_res = await client.call_tool(
                "check_transaction_status",
                {"transaction_id": "trx-nx-20261111-003"},
                raise_on_error=False,
            )
            assert ok_res.is_error is False
            ok_payload = json.loads(ok_res.content[0].text)
            assert ok_payload["status"] == "ok"
            assert ok_payload["data"]["transaction"]["transaction_id"] == "TRX-NX-20261111-003"

    asyncio.run(_run())


def test_404_sticky_fallback_and_served_model_tracking():
    err_404 = RuntimeError("404 NOT_FOUND: models/gemini-2.5-flash is unavailable")
    err_404.code = 404  # type: ignore[attr-defined]

    client = _ScriptedClient(
        [
            err_404,
            _make_response([_make_part(text="Jawaban pertama dari model fallback.")]),
            _make_response([_make_part(text="Jawaban kedua langsung memakai model fallback.")]),
        ]
    )
    agent = NutriNexaReActAgent(
        genai_client=client,
        model_name="gemini-2.5-flash",
        fallback_models=("gemini-3.5-flash-lite",),
        model_retry_attempts=3,
        retry_base_delay_seconds=0.01,
    )

    res1 = agent.run("Pertanyaan 1")
    assert res1.terminated_reason == "final_answer"
    assert res1.model_requested == "gemini-2.5-flash"
    assert res1.model_name == "gemini-3.5-flash-lite"
    assert res1.metadata["models_used"] == ["gemini-3.5-flash-lite"]
    assert res1.steps[0].model_used == "gemini-3.5-flash-lite"

    # Panggilan kedua pada instance yang sama tidak mencoba gemini-2.5-flash lagi (sticky 404)
    res2 = agent.run("Pertanyaan 2")
    assert res2.terminated_reason == "final_answer"
    called_models = [c["model"] for c in client.calls]
    assert called_models == ["gemini-2.5-flash", "gemini-3.5-flash-lite", "gemini-3.5-flash-lite"]


def test_fatal_400_403_no_retry_and_served_model_none():
    err_403 = RuntimeError("403 PERMISSION_DENIED: API key invalid")
    err_403.code = 403  # type: ignore[attr-defined]

    client = _ScriptedClient([err_403, _make_response([_make_part(text="Tidak boleh terpanggil")])])
    agent = NutriNexaReActAgent(
        genai_client=client,
        model_name="gemini-2.5-flash",
        fallback_models=("gemini-3.5-flash-lite",),
        model_retry_attempts=4,
        retry_base_delay_seconds=0.01,
    )
    res = agent.run("Tes error fatal")
    assert res.terminated_reason == "model_error"
    assert len(client.calls) == 1  # Tidak ada retry pada galat fatal
    assert res.model_name is None
    assert res.model_requested == "gemini-2.5-flash"
    assert res.metadata["models_used"] == []
    assert res.steps[0].model_used is None


def test_timeout_cancels_aio_call():
    class _SlowAioClient:
        def __init__(self) -> None:
            self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._slow))

        async def _slow(self, **_kwargs: Any) -> Any:
            await asyncio.sleep(2.0)
            return _make_response([_make_part(text="Terlambat")])

    agent = NutriNexaReActAgent(
        genai_client=_SlowAioClient(),
        model_retry_attempts=1,
        request_timeout_seconds=0.05,
    )
    res = agent.run("Tes timeout aio")
    assert res.terminated_reason == "model_error"
    assert res.model_name is None


def test_adaptive_thinking_config_and_explicit_temperature(monkeypatch: pytest.MonkeyPatch):
    # 1. Default per keluarga model saat GEMINI_TEMPERATURE kosong
    monkeypatch.delenv("GEMINI_TEMPERATURE", raising=False)
    agent = NutriNexaReActAgent(genai_client=_ScriptedClient([]), thinking_budget=1024)
    cfg_25 = agent._build_generate_config([], model_name="gemini-2.5-flash")
    assert cfg_25.thinking_config is not None
    assert cfg_25.thinking_config.thinking_budget == 1024
    assert cfg_25.thinking_config.thinking_level is None
    assert cfg_25.temperature == 0.2

    cfg_3 = agent._build_generate_config([], model_name="gemini-3.5-flash-lite")
    assert cfg_3.thinking_config is not None
    assert cfg_3.thinking_config.thinking_budget is None
    assert cfg_3.thinking_config.thinking_level is not None
    assert cfg_3.temperature == 1.0

    # 2. Nilai eksplisit GEMINI_TEMPERATURE=0.2 atau argumen temperature tidak pernah ditimpa
    monkeypatch.setenv("GEMINI_TEMPERATURE", "0.2")
    agent_env_temp = NutriNexaReActAgent(genai_client=_ScriptedClient([]), thinking_budget=1024)
    cfg_3_env = agent_env_temp._build_generate_config([], model_name="gemini-3.5-flash-lite")
    assert cfg_3_env.temperature == 0.2

    agent_arg_temp = NutriNexaReActAgent(genai_client=_ScriptedClient([]), temperature=0.35)
    cfg_3_arg = agent_arg_temp._build_generate_config([], model_name="gemini-3.5-flash-lite")
    assert cfg_3_arg.temperature == 0.35

    # 3. generation_config tercatat di AgentRunResult.metadata
    client = _ScriptedClient([_make_response([_make_part(text="OK")])])
    run_agent = NutriNexaReActAgent(
        genai_client=client,
        model_name="gemini-3.5-flash-lite",
        temperature=0.4,
        thinking_budget=1024,
    )
    res = run_agent.run("Halo")
    gen_cfg = res.metadata["generation_config"]
    assert gen_cfg["model"] == "gemini-3.5-flash-lite"
    assert gen_cfg["temperature"] == 0.4
    assert gen_cfg["thinking_level"] == "LOW"
    assert gen_cfg["thinking_budget"] is None
    assert gen_cfg["include_thoughts"] is True


def test_preflight_fallback_exit_code_2_and_grounding_false_on_model_error(tmp_path: Path):
    err_404 = RuntimeError("404 NOT_FOUND")
    err_404.code = 404  # type: ignore[attr-defined]

    # 1. Preflight memilih model kedua jika pertama 404
    pf_client = _ScriptedClient([err_404, _make_response([_make_part(text="pong")])])
    pf = resolve_working_model(
        model_name="gemini-2.5-flash",
        fallback_models=("gemini-3.5-flash-lite",),
        genai_client=pf_client,
    )
    assert pf.selected_model == "gemini-3.5-flash-lite"
    assert len(pf.rejected_models) == 1
    assert pf.rejected_models[0]["category"] == "model_unavailable"

    # 2. Preflight gagal semua -> run_evaluation keluar dengan SystemExit(2)
    fail_client = _ScriptedClient([err_404])
    args = SimpleNamespace(
        scenarios=Path("data/evaluation/agent_scenarios.json"),
        runs=1,
        output_dir=tmp_path,
        dry_run=False,
    )
    with pytest.raises(SystemExit) as exc_info:
        run_evaluation(args, preflight_client=fail_client)  # type: ignore[arg-type]
    assert exc_info.value.code == 2

    # 3. grounding_verified == False ketika terminated_reason == "model_error"
    err_run = AgentRunResult(
        query="test",
        answer="Terjadi kegagalan model",
        terminated_reason="model_error",
        model_name=None,
        model_requested="gemini-2.5-flash",
    )
    scenario = {
        "scenario_id": "S01",
        "required_tools": [],
        "forbidden_tools": [],
        "max_steps": 5,
    }
    passed, _failures, row = evaluate_run(scenario, err_run, audit=None)
    assert passed is False
    assert row["grounding_verified"] is False
    assert row["model_name"] is None


def test_mcp_policy_source_ref_recorded_as_tool_reference_without_false_warning():
    guard = HallucinationGuard()
    mcp_only_steps = [
        ThoughtStep(
            step_number=1,
            thought="Cek stok bahan mendekati kedaluwarsa.",
            action_name="check_inventory_stock",
            action_input={"include_expiring_only": True},
            action_source="mcp",
            observation={
                "status": "ok",
                "tool": "check_inventory_stock",
                "data": {
                    "total_matched": 1,
                    "policy_applied": [
                        {
                            "policy_key": "expiry_warning_days",
                            "value": 3.0,
                            "unit": "days",
                            "source_ref": "SOP-INVENTORY-FEFO-2026 §1",
                        }
                    ],
                    "items": [{"item_name": "Bayam", "stock_kg": 2.0, "expiry_days_remaining": 1}],
                },
            },
        )
    ]

    answer = "Berdasarkan kebijakan SOP-INVENTORY-FEFO-2026 §1, Bayam (2.0 kg) mendekati kedaluwarsa."
    out = guard.post_answer_hook(answer, mcp_only_steps)
    assert "Peringatan Verifikasi" not in out
    assert guard.last_audit is not None
    assert "SOP-INVENTORY-FEFO-2026" in guard.last_audit.observed_tool_references
    assert "SOP-INVENTORY-FEFO-2026" in guard.last_audit.cited_tool_references
    # Rujukan MCP tidak boleh tercampur ke sitasi RAG
    assert "SOP-INVENTORY-FEFO-2026" not in guard.last_audit.cited_source_ids
    assert guard.last_audit.observed_chunk_ids == set()


def test_verified_citations_count_only_counts_rag_chunk_citations():
    guard = HallucinationGuard()
    mixed_steps = [
        ThoughtStep(
            step_number=1,
            thought="Cek stok dan cari dokumen.",
            action_name="check_inventory_stock",
            action_input={"include_expiring_only": True},
            action_source="mcp",
            observation={
                "status": "ok",
                "data": {
                    "policy_applied": [{"policy_key": "expiry_warning_days", "source_ref": "SOP-INVENTORY-FEFO-2026 §1"}],
                    "items": [],
                },
            },
        )
    ]
    # Skenario meminta minimal 1 sitasi RAG, tetapi agen hanya mengutip rujukan MCP
    guard.post_answer_hook("Mengacu pada SOP-INVENTORY-FEFO-2026 §1.", mixed_steps)
    run_res = AgentRunResult(
        query="tes",
        answer="Mengacu pada SOP-INVENTORY-FEFO-2026 §1.",
        steps=mixed_steps,
        terminated_reason="final_answer",
        model_name="gemini-3.5-flash",
    )
    scenario = {
        "scenario_id": "S01",
        "required_tools": ["check_inventory_stock"],
        "forbidden_tools": [],
        "min_verified_citations": 1,
        "max_steps": 5,
    }
    passed, failures, row = evaluate_run(scenario, run_res, guard.last_audit)
    assert passed is False
    assert row["verified_citations_count"] == 0
    assert any("Sitasi terverifikasi (0)" in f for f in failures)


def test_run_agent_eval_scenarios_filter_and_resume_recomputes_summary(tmp_path: Path):
    import csv

    # 1. Jalankan filter --scenarios S01,S03 sebanyak 1 run
    args_filter = SimpleNamespace(
        scenarios="S01,S03",
        scenarios_file=Path("data/evaluation/agent_scenarios.json"),
        runs=1,
        output_dir=tmp_path,
        dry_run=True,
        resume=False,
    )
    summary_1 = run_evaluation(args_filter)  # type: ignore[arg-type]
    assert summary_1["total_scenarios"] == 2
    assert summary_1["total_runs"] == 2
    assert set(summary_1["per_scenario"].keys()) == {"S01", "S03"}

    # 2. Simulasikan S03 run 1 gagal dengan model_error di CSV agar --resume mengulang S03 saja
    csv_path = tmp_path / "m4_agent_eval_raw.csv"
    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))
    for r in rows:
        if r["scenario_id"] == "S03":
            r["passed"] = "False"
            r["terminated_reason"] = "model_error"
            r["grounding_verified"] = "False"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)

    # 3. Jalankan --resume untuk S01,S03 (runs=2): S01 run 1 dilewati, S03 run 1 diulang, + run 2 keduanya
    args_resume = SimpleNamespace(
        scenarios="S01,S03",
        scenarios_file=Path("data/evaluation/agent_scenarios.json"),
        runs=2,
        output_dir=tmp_path,
        dry_run=True,
        resume=True,
    )
    summary_2 = run_evaluation(args_resume)  # type: ignore[arg-type]
    assert summary_2["resumed"] is True
    assert summary_2["total_scenarios"] == 2
    assert summary_2["total_runs"] == 4
    assert summary_2["total_passed"] == 4
    assert summary_2["overall_pass_rate"] == 1.0
