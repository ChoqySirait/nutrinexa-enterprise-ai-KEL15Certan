"""Unit tests untuk streaming token `NutriNexaReActAgent` dan `NutriNexaAgentService`."""

from __future__ import annotations

import asyncio
import contextlib
from types import SimpleNamespace
from typing import Any

import pytest

from src.agent_core import AgentConfigurationError, NutriNexaReActAgent
from src.agent_service import AgentEvent, ConversationSession, NutriNexaAgentService
from src.knowledge_base.schemas import RetrievalResult
from src.ui import contracts as c
from src.ui.runner import RunController


class _StubVS:
    def count(self) -> int:
        return 10


class _StubRetriever:
    def __init__(self, results: list[RetrievalResult] | None = None) -> None:
        self.vector_store = _StubVS()
        self.embedding_engine = SimpleNamespace(load_model=lambda: None)
        self._results = results or []

    def retrieve(self, **_kwargs: Any) -> list[RetrievalResult]:
        return list(self._results)


def _chunk(parts: list[Any], usage: Any | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=parts))],
        usage_metadata=usage,
        text=None,
    )


def _part(
    *,
    text: str | None = None,
    thought: bool = False,
    function_call: Any | None = None,
    thought_signature: bytes | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(
        text=text,
        thought=thought,
        function_call=function_call,
        thought_signature=thought_signature,
    )


class _StreamClient:
    """Klien tiruan untuk `generate_content_stream` dan `generate_content`."""

    def __init__(
        self,
        streams: list[Any],
        *,
        non_stream_responses: list[Any] | None = None,
        chunk_delay_s: float = 0.0,
    ) -> None:
        self._streams = list(streams)
        self._non_stream = list(non_stream_responses or [])
        self._chunk_delay_s = chunk_delay_s
        self.stream_calls: list[dict[str, Any]] = []
        self.closed_count = 0
        self.aio = SimpleNamespace(
            models=SimpleNamespace(
                generate_content_stream=self._generate_content_stream,
                generate_content=self._generate_content,
            )
        )

    async def _generate_content_stream(self, *, model: str, contents: Any, config: Any) -> Any:
        self.stream_calls.append({"model": model, "contents": list(contents), "config": config})
        item = self._streams.pop(0)
        if isinstance(item, Exception):
            raise item

        outer = self

        class _AsyncIter:
            def __init__(self, chunks: list[Any]) -> None:
                self._chunks = list(chunks)
                self._idx = 0

            def __aiter__(self) -> _AsyncIter:
                return self

            async def __anext__(self) -> Any:
                if self._idx >= len(self._chunks):
                    raise StopAsyncIteration
                nxt = self._chunks[self._idx]
                self._idx += 1
                if outer._chunk_delay_s:
                    await asyncio.sleep(outer._chunk_delay_s)
                if callable(nxt):
                    nxt = await nxt()
                if isinstance(nxt, Exception):
                    raise nxt
                return nxt

            async def aclose(self) -> None:
                outer.closed_count += 1

        return _AsyncIter(item)

    async def _generate_content(self, **_kwargs: Any) -> Any:
        if self._non_stream:
            nxt = self._non_stream.pop(0)
            if isinstance(nxt, Exception):
                raise nxt
            return nxt
        return SimpleNamespace(
            candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=[_part(text="OK")]))],
            usage_metadata=None,
            text="OK",
        )


def test_stream_delta_order_and_thought_signature_preserved() -> None:
    sig_thought = b"sig-thought-1"
    sig_fc = b"sig-fc-1"
    usage = SimpleNamespace(
        prompt_token_count=15,
        candidates_token_count=12,
        thoughts_token_count=8,
        total_token_count=35,
    )

    client = _StreamClient(
        [
            [
                _chunk([_part(text="Cek ", thought=True)]),
                _chunk([_part(text="stok.", thought=True, thought_signature=sig_thought)]),
                _chunk(
                    [
                        _part(
                            function_call=SimpleNamespace(id="fc1", name="check_inventory_stock", args={}),
                            thought_signature=sig_fc,
                        )
                    ],
                    usage=usage,
                ),
            ],
            [
                _chunk([_part(text="Menyusun ", thought=True)]),
                _chunk([_part(text="ringkasan.", thought=True)]),
                _chunk([_part(text="Stok ")]),
                _chunk([_part(text="tersedia.")], usage=usage),
            ],
        ]
    )

    seen_events: list[tuple[str, Any]] = []
    agent = NutriNexaReActAgent(
        genai_client=client,
        on_thought_delta=lambda step, text: seen_events.append(("thought", (step, text))),
        on_answer_delta=lambda text: seen_events.append(("answer", text)),
    )
    res = asyncio.run(agent.arun("Cek stok", stream=True))

    assert res.terminated_reason == "final_answer"
    assert res.answer == "Stok tersedia."
    assert res.metadata.get("time_to_first_token_ms") is not None
    assert seen_events == [
        ("thought", (1, "Cek ")),
        ("thought", (1, "stok.")),
        ("thought", (2, "Menyusun ")),
        ("thought", (2, "ringkasan.")),
        ("answer", "Stok "),
        ("answer", "tersedia."),
    ]

    # Pastikan thought_signature tersimpan di conversation_history untuk giliran berikutnya
    turn1_model_msg = client.stream_calls[1]["contents"][1]
    assert turn1_model_msg.parts[0].thought_signature == sig_thought
    assert turn1_model_msg.parts[1].thought_signature == sig_fc


def test_plain_text_followed_by_function_call_treated_as_thought() -> None:
    client = _StreamClient(
        [
            [
                _chunk([_part(text="Saya cek dulu ", thought=False)]),
                _chunk([_part(text="di gudang.", thought=False)]),
                _chunk(
                    [
                        _part(
                            function_call=SimpleNamespace(id="fc1", name="check_inventory_stock", args={}),
                        )
                    ]
                ),
            ],
            [
                _chunk([_part(text="Semua bahan aman.")]),
            ],
        ]
    )

    thoughts: list[tuple[int, str]] = []
    answers: list[str] = []
    agent = NutriNexaReActAgent(
        genai_client=client,
        on_thought_delta=lambda step, text: thoughts.append((step, text)),
        on_answer_delta=answers.append,
    )
    res = asyncio.run(agent.arun("Cek gudang", stream=True))

    assert res.answer == "Semua bahan aman."
    assert answers == ["Semua bahan aman."]
    assert (1, "Saya cek dulu ") in thoughts
    assert (1, "di gudang.") in thoughts


def test_stream_answer_replaced_for_repair_warning_refusal_and_step_limit() -> None:
    ret = _StubRetriever(
        [
            RetrievalResult(
                chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                text="Bahan dengan sisa umur simpan <= 3 hari wajib didahulukan menurut aturan FEFO.",
                metadata={
                    "source_id": "SOP-INVENTORY-FEFO-2026",
                    "chunk_index": 0,
                    "source_title": "SOP FEFO",
                },
                rank=1,
                distance=0.09,
                similarity=0.91,
            )
        ]
    )

    # 1. citation_repair
    repair_client = _StreamClient(
        [
            [_chunk([_part(function_call=SimpleNamespace(id="r1", name="retrieve_knowledge_base", args={"query": "FEFO"}))])],
            [_chunk([_part(text="Bahan sisa umur simpan <= 3 hari didahulukan.")])],
        ],
        non_stream_responses=[
            SimpleNamespace(
                candidates=[
                    SimpleNamespace(
                        content=SimpleNamespace(
                            role="model",
                            parts=[
                                _part(
                                    text="Bahan sisa umur simpan <= 3 hari didahulukan "
                                    "[SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]."
                                )
                            ],
                        )
                    )
                ],
                usage_metadata=None,
                text=None,
            )
        ],
    )
    events_repair: list[AgentEvent] = []
    svc_repair = NutriNexaAgentService(retriever=ret, genai_client=repair_client)  # type: ignore[arg-type]
    asyncio.run(svc_repair.arun("Aturan FEFO?", on_event=events_repair.append, stream=True, use_preflight=False))
    replaced_repair = [e.payload for e in events_repair if e.type == c.ANSWER_REPLACED]
    assert len(replaced_repair) == 1
    assert replaced_repair[0]["reason"] == "citation_repair"

    # 2. verification_warning (angka salah meski sitasi valid)
    warn_client = _StreamClient(
        [
            [_chunk([_part(function_call=SimpleNamespace(id="r1", name="retrieve_knowledge_base", args={"query": "FEFO"}))])],
            [
                _chunk(
                    [
                        _part(
                            text="Bahan sisa umur simpan <= 99 hari wajib didahulukan "
                            "[SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]."
                        )
                    ]
                )
            ],
        ]
    )
    events_warn: list[AgentEvent] = []
    svc_warn = NutriNexaAgentService(retriever=ret, genai_client=warn_client)  # type: ignore[arg-type]
    asyncio.run(svc_warn.arun("Aturan FEFO?", on_event=events_warn.append, stream=True, use_preflight=False))
    replaced_warn = [e.payload for e in events_warn if e.type == c.ANSWER_REPLACED]
    assert len(replaced_warn) == 1
    assert replaced_warn[0]["reason"] == "verification_warning"

    # 3. enforced_refusal
    ood_ret = _StubRetriever(
        [
            RetrievalResult(
                chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                text="FEFO.",
                metadata={"source_id": "SOP-INVENTORY-FEFO-2026", "chunk_index": 0},
                rank=1,
                distance=0.40,
                similarity=0.60,
            )
        ]
    )
    ood_client = _StreamClient(
        [
            [_chunk([_part(function_call=SimpleNamespace(id="r1", name="retrieve_knowledge_base", args={"query": "saham"}))])],
            [_chunk([_part(text="Harga saham naik besok.")])],
        ]
    )
    events_ood: list[AgentEvent] = []
    svc_ood = NutriNexaAgentService(retriever=ood_ret, genai_client=ood_client)  # type: ignore[arg-type]
    asyncio.run(svc_ood.arun("Harga saham?", on_event=events_ood.append, stream=True, use_preflight=False))
    replaced_ood = [e.payload for e in events_ood if e.type == c.ANSWER_REPLACED]
    assert len(replaced_ood) == 1
    assert replaced_ood[0]["reason"] == "enforced_refusal"

    # 4. step_limit
    limit_client = _StreamClient(
        [
            [_chunk([_part(function_call=SimpleNamespace(id="1", name="check_inventory_stock", args={}))])],
            [_chunk([_part(text="Ringkasan batas langkah.")])],
        ]
    )
    events_limit: list[AgentEvent] = []
    svc_limit = NutriNexaAgentService(retriever=ret, genai_client=limit_client, max_steps=1)  # type: ignore[arg-type]
    res_limit = asyncio.run(
        svc_limit.arun("Cek stok", on_event=events_limit.append, stream=True, max_steps=1, use_preflight=False)
    )
    assert res_limit.terminated_reason == "max_steps_reached"
    replaced_limit = [e.payload for e in events_limit if e.type == c.ANSWER_REPLACED]
    assert len(replaced_limit) == 1
    assert replaced_limit[0]["reason"] == "step_limit"


def test_stream_cancellation_closes_iterator_and_preserves_session_history() -> None:
    first_chunk_sent = asyncio.Event()
    never_release = asyncio.Event()

    async def _hang_on_second() -> Any:
        first_chunk_sent.set()
        await never_release.wait()
        return _chunk([_part(text="Bagian 2")])

    client = _StreamClient([[_chunk([_part(text="Bagian 1 ")]), _hang_on_second]])
    svc = NutriNexaAgentService(retriever=_StubRetriever(), genai_client=client)  # type: ignore[arg-type]
    session = ConversationSession()

    async def _run_and_cancel() -> None:
        task = asyncio.create_task(svc.arun("Cek stok", session=session, stream=True, use_preflight=False))
        await asyncio.wait_for(first_chunk_sent.wait(), timeout=5.0)
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
            raise AssertionError("CancelledError wajib diteruskan")

    asyncio.run(_run_and_cancel())
    assert client.closed_count >= 1
    assert session.history == []


def test_stream_idle_timeout_and_no_retry_after_first_chunk(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("NUTRINEXA_STREAM_IDLE_TIMEOUT_S", "0.05")

    async def _slow_chunk() -> Any:
        await asyncio.sleep(0.2)
        return _chunk([_part(text="terlambat")])

    # 1. Timeout jeda antar-chunk setelah chunk pertama: tidak boleh retry / fallback
    mid_fail_client = _StreamClient(
        [
            [_chunk([_part(text="Awal ")]), _slow_chunk],
            [_chunk([_part(text="Fallback tidak boleh terpanggil")])],
        ]
    )
    agent = NutriNexaReActAgent(
        genai_client=mid_fail_client,
        model_name="gemini-2.5-flash",
        fallback_models=("gemini-3.5-flash-lite",),
        model_retry_attempts=3,
        retry_base_delay_seconds=0.01,
    )
    res_mid = asyncio.run(agent.arun("Halo", stream=True))
    assert res_mid.terminated_reason == "model_error"
    assert len(mid_fail_client.stream_calls) == 1

    # 2. Kegagalan transien sebelum chunk pertama: boleh retry
    err_429 = RuntimeError("429 RESOURCE_EXHAUSTED")
    err_429.code = 429  # type: ignore[attr-defined]
    retry_client = _StreamClient([err_429, [_chunk([_part(text="Berhasil setelah retry.")])]])
    agent_retry = NutriNexaReActAgent(
        genai_client=retry_client,
        model_retry_attempts=2,
        retry_base_delay_seconds=0.01,
    )
    res_ok = asyncio.run(agent_retry.arun("Halo", stream=True))
    assert res_ok.terminated_reason == "final_answer"
    assert res_ok.answer == "Berhasil setelah retry."
    assert len(retry_client.stream_calls) == 2

    # Validasi env timeout tidak valid
    monkeypatch.setenv("NUTRINEXA_STREAM_IDLE_TIMEOUT_S", "bukan-angka")
    with pytest.raises(AgentConfigurationError):
        NutriNexaReActAgent(genai_client=retry_client)


def test_real_stream_conformance_through_run_controller_populates_ttft() -> None:
    ret = _StubRetriever(
        [
            RetrievalResult(
                chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                text="Prinsip FEFO mewajibkan bahan dengan kedaluwarsa terdekat dikeluarkan lebih dahulu.",
                metadata={
                    "source_id": "SOP-INVENTORY-FEFO-2026",
                    "chunk_index": 0,
                    "source_title": "SOP Rotasi Inventaris FEFO",
                    "document_type": "team_authored_sop",
                    "category": "inventory_management",
                },
                rank=1,
                distance=0.08,
                similarity=0.92,
            )
        ]
    )
    client = _StreamClient(
        [
            [
                _chunk([_part(text="Cari aturan FEFO.", thought=True)]),
                _chunk(
                    [
                        _part(
                            function_call=SimpleNamespace(
                                id="rag-1", name="retrieve_knowledge_base", args={"query": "aturan FEFO"}
                            )
                        )
                    ]
                ),
            ],
            [
                _chunk([_part(text="Susun jawaban.", thought=True)]),
                _chunk([_part(text="Bahan dengan kedaluwarsa terdekat ")]),
                _chunk(
                    [
                        _part(
                            text="dikeluarkan lebih dahulu [SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]."
                        )
                    ]
                ),
            ],
        ],
        chunk_delay_s=0.01,
    )

    class _NoPreflightService(NutriNexaAgentService):
        async def arun(self, query: str, **kwargs: Any) -> Any:
            kwargs["use_preflight"] = False
            return await super().arun(query, **kwargs)

    svc = _NoPreflightService(retriever=ret, genai_client=client, model_name="gemini-2.5-flash")  # type: ignore[arg-type]
    controller = RunController(svc, update_interval_ms=10)
    session = c.UiSessionState()

    async def _collect() -> list[c.RunViewState]:
        return [snap async for snap in controller.stream("Apa aturan FEFO?", session)]

    snapshots = asyncio.run(_collect())
    final = snapshots[-1]

    assert final.status == "completed"
    assert final.time_to_first_token_ms is not None
    assert final.time_to_first_token_ms > 0
    assert final.cited and final.cited[0].document_type == "team_authored_sop"
    assert final.audit is not None
    assert final.audit.grounding_verified is True
    assert final.audit.claims_fully_supported is True
