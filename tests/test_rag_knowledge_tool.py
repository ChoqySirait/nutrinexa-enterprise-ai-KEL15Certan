"""
Unit & Integration Tests untuk RAG Knowledge Tool, Grounded Citations & Hallucination Guard (Bagian 3).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

from src.agent_core import ThoughtStep
from src.knowledge_base.retriever import SemanticRetriever
from src.knowledge_base.schemas import DocumentChunk, EmbeddingResult, RetrievalResult
from src.knowledge_base.vector_store import ChromaVectorStore
from src.rag_knowledge_tool import (
    DEFAULT_ABSTAIN_UPPER_THRESHOLD,
    DEFAULT_REJECT_THRESHOLD,
    HallucinationGuard,
    RAGKnowledgeTool,
    create_grounded_nutrinexa_agent,
)


class _FakeVectorStore:
    def __init__(self, total_docs: int = 10) -> None:
        self._total_docs = total_docs

    def count(self) -> int:
        return self._total_docs


class _FakeRetriever:
    def __init__(
        self,
        results: list[RetrievalResult],
        *,
        total_docs: int = 10,
        raise_exc: Exception | None = None,
    ) -> None:
        self._results = results
        self.vector_store = _FakeVectorStore(total_docs=total_docs)
        self._raise_exc = raise_exc
        self.last_call: dict[str, Any] | None = None

    def retrieve(
        self,
        query: str,
        top_k: int | None = None,
        where: dict[str, Any] | None = None,
        min_similarity: float | None = None,
        enable_mmr: bool = False,
        mmr_lambda: float = 0.5,
    ) -> list[RetrievalResult]:
        self.last_call = {
            "query": query,
            "top_k": top_k,
            "where": where,
            "min_similarity": min_similarity,
            "enable_mmr": enable_mmr,
            "mmr_lambda": mmr_lambda,
        }
        if self._raise_exc is not None:
            raise self._raise_exc
        return list(self._results)


def _make_retrieval_result(
    *,
    source_id: str = "REG-BPOM-ALERGEN-2018",
    chunk_id: str = "REG-BPOM-ALERGEN-2018_p001_c0000",
    similarity: float = 0.91,
    section_title: str = "Daftar Alergen Wajib",
    page_start: int = 1,
    page_end: int = 2,
    category: str = "allergen_management",
    text: str = "Kacang tanah, susu, telur, dan ikan wajib dicantumkan sebagai bahan alergen.",
) -> RetrievalResult:
    return RetrievalResult(
        chunk_id=chunk_id,
        text=text,
        metadata={
            "source_id": source_id,
            "chunk_index": 0,
            "source_title": "Ketentuan Pengendalian dan Pelabelan Bahan Alergen Pangan",
            "issuer": "BPOM RI",
            "year": 2018,
            "section_title": section_title,
            "category": category,
            "page_start": page_start,
            "page_end": page_end,
        },
        rank=1,
        distance=round(1.0 - similarity, 4),
        similarity=similarity,
    )


def test_rag_tool_validates_empty_query_and_empty_db():
    empty_db_retriever = _FakeRetriever([], total_docs=0)
    tool = RAGKnowledgeTool(retriever=empty_db_retriever)  # type: ignore[arg-type]

    invalid_res = tool.search("   ")
    assert invalid_res["status"] == "error"
    assert invalid_res["error_code"] == "INVALID_ARGUMENTS"

    empty_res = tool.search("aturan alergen kacang")
    assert empty_res["status"] == "error"
    assert empty_res["error_code"] == "KNOWLEDGE_BASE_EMPTY"


def test_rag_tool_accept_produces_precise_citations_and_filters_noise():
    strong_hit = _make_retrieval_result(similarity=0.912)
    weak_noise = _make_retrieval_result(
        source_id="SOP-LAIN-2026",
        chunk_id="SOP-LAIN-2026_p003_c0002",
        similarity=0.62,
        text="Potongan kurang relevan.",
    )
    retriever = _FakeRetriever([strong_hit, weak_noise])
    tool = RAGKnowledgeTool(retriever=retriever)  # type: ignore[arg-type]

    obs = tool.search("pelabelan alergen kacang", top_k=3, category="allergen_management")

    assert obs["status"] == "ok"
    assert obs["decision"] == "accept"
    assert obs["total_results"] == 1
    assert obs["results"][0]["source_id"] == "REG-BPOM-ALERGEN-2018"
    assert obs["results"][0]["chunk_id"] == "REG-BPOM-ALERGEN-2018_p001_c0000"
    assert "[REG-BPOM-ALERGEN-2018 | REG-BPOM-ALERGEN-2018_p001_c0000 | Bag: Daftar Alergen Wajib | Hal: 1-2]" == obs["results"][0]["citation_tag"]
    assert retriever.last_call is not None
    assert retriever.last_call["where"] == {"category": "allergen_management"}
    assert retriever.last_call["enable_mmr"] is True


def test_rag_tool_three_way_abstain_and_reject_thresholds():
    abstain_sim = (DEFAULT_REJECT_THRESHOLD + DEFAULT_ABSTAIN_UPPER_THRESHOLD) / 2
    abstain_tool = RAGKnowledgeTool(
        retriever=_FakeRetriever([_make_retrieval_result(similarity=abstain_sim)])  # type: ignore[arg-type]
    )
    abstain_obs = abstain_tool.search("standar suhu penyimpanan")
    assert abstain_obs["status"] == "abstain"
    assert abstain_obs["decision"] == "abstain"
    assert "guard_instruction" in abstain_obs

    reject_tool = RAGKnowledgeTool(
        retriever=_FakeRetriever([_make_retrieval_result(similarity=0.71)])  # type: ignore[arg-type]
    )
    reject_obs = reject_tool.search("siapa pemenang piala dunia 2022")
    assert reject_obs["status"] == "out_of_domain"
    assert reject_obs["decision"] == "reject"
    assert reject_obs["results"] == []
    assert "refusal_message" in reject_obs


def test_hallucination_guard_enforces_ood_refusal_and_audits_citations():
    guard = HallucinationGuard()

    # 1. OOD reject tanpa MCP sukses -> jawaban spekulatif LLM wajib diganti penolakan aman
    ood_steps = [
        ThoughtStep(
            step_number=1,
            thought="Cek KB.",
            action_name="retrieve_knowledge_base",
            action_input={"query": "harga saham apple"},
            action_source="rag",
            observation={
                "status": "out_of_domain",
                "decision": "reject",
                "refusal_message": "Maaf, topik tersebut di luar domain NutriNexa.",
                "results": [],
            },
        )
    ]
    guarded_ood = guard.post_answer_hook("Harga saham Apple saat ini naik.", ood_steps)
    assert guarded_ood == "Maaf, topik tersebut di luar domain NutriNexa."
    assert guard.last_audit is not None
    assert guard.last_audit.enforced_ood_refusal is True

    # 2. Jawaban valid tanpa sitasi -> otomatis menyisipkan Sumber Terverifikasi
    accept_steps = [
        ThoughtStep(
            step_number=1,
            thought="Cari aturan alergen.",
            action_name="retrieve_knowledge_base",
            action_input={"query": "aturan alergen"},
            action_source="rag",
            observation={
                "status": "ok",
                "decision": "accept",
                "results": [
                    {
                        "source_id": "REG-BPOM-ALERGEN-2018",
                        "chunk_id": "REG-BPOM-ALERGEN-2018_p001_c0000",
                        "source_title": "Ketentuan Alergen BPOM",
                        "similarity": 0.91,
                        "citation_tag": "[REG-BPOM-ALERGEN-2018 | REG-BPOM-ALERGEN-2018_p001_c0000]",
                    }
                ],
            },
        )
    ]
    # 2. Jawaban valid tanpa sitasi -> default auto_append_citations=False: beri peringatan eksplisit
    flagged_missing = guard.post_answer_hook("Bahan alergen wajib diberi label.", accept_steps)
    assert "Peringatan Verifikasi" in flagged_missing
    assert guard.last_audit is not None
    assert guard.last_audit.missing_citations is True
    assert guard.last_audit.grounding_verified is False
    assert guard.last_audit.appended_citations is False

    # 3. Sitasi palsu (tidak pernah diobservasi) -> diberi peringatan verifikasi
    flagged = guard.post_answer_hook(
        "Menurut SOP-PALSU-2099 dan REG-BPOM-ALERGEN-2018, semua aman.",
        accept_steps,
    )
    assert "Peringatan Verifikasi" in flagged
    assert "SOP-PALSU-2099" in flagged
    assert "SOP-PALSU-2099" in guard.last_audit.unverified_source_ids


def _make_part(
    *,
    text: str | None = None,
    thought: bool = False,
    function_call: Any | None = None,
) -> SimpleNamespace:
    return SimpleNamespace(text=text, thought=thought, function_call=function_call)


def _make_response(parts: list[Any], finish_reason: str = "STOP") -> SimpleNamespace:
    candidate = SimpleNamespace(
        content=SimpleNamespace(role="model", parts=parts),
        finish_reason=finish_reason,
    )
    return SimpleNamespace(candidates=[candidate], text=None)


class _ScriptedGenAIClient:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.models = SimpleNamespace(generate_content=self._generate_content)
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._agenerate_content))

    def _generate_content(self, **_kwargs: Any) -> Any:
        return self._responses.pop(0)

    async def _agenerate_content(self, **kwargs: Any) -> Any:
        return self._generate_content(**kwargs)


def test_grounded_agent_end_to_end_with_rag_and_ood_guard():
    # Skenario OOD end-to-end: agen memanggil retrieve_knowledge_base, ditolak, lalu guard menegakkan penolakan
    ood_retriever = _FakeRetriever([_make_retrieval_result(similarity=0.65)])
    fake_client = _ScriptedGenAIClient(
        [
            _make_response(
                [
                    _make_part(thought=True, text="Cek apakah topik ini ada di knowledge base."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="rag-ood-1",
                            name="retrieve_knowledge_base",
                            args={"query": "siapa pemenang piala dunia"},
                        )
                    ),
                ]
            ),
            _make_response(
                [
                    _make_part(text="Pemenang Piala Dunia 2022 adalah Argentina.")
                ]
            ),
        ]
    )

    guard = HallucinationGuard()
    agent = create_grounded_nutrinexa_agent(
        retriever=ood_retriever,  # type: ignore[arg-type]
        guard=guard,
        genai_client=fake_client,
    )

    result = agent.run("Siapa pemenang Piala Dunia 2022?")

    assert result.terminated_reason == "final_answer"
    assert result.steps[0].action_name == "retrieve_knowledge_base"
    assert result.steps[0].action_source == "rag"
    assert result.steps[0].observation is not None
    assert result.steps[0].observation["decision"] == "reject"
    assert "di luar cakupan domain pengetahuan NutriNexa" in result.answer
    assert "Argentina" not in result.answer
    assert guard.last_audit is not None
    assert guard.last_audit.enforced_ood_refusal is True


def test_hallucination_guard_detects_fabricated_chunk_id():
    guard = HallucinationGuard()
    accept_steps = [
        ThoughtStep(
            step_number=1,
            thought="Cari aturan alergen.",
            action_name="retrieve_knowledge_base",
            action_input={"query": "aturan alergen"},
            action_source="rag",
            observation={
                "status": "ok",
                "decision": "accept",
                "results": [
                    {
                        "source_id": "REG-BPOM-ALERGEN-2018",
                        "chunk_id": "REG-BPOM-ALERGEN-2018_p001_c0000",
                        "source_title": "Ketentuan Alergen BPOM",
                        "similarity": 0.91,
                    }
                ],
            },
        )
    ]

    # source_id valid tetapi chunk_id dipalsukan -> harus terdeteksi sebagai unverified_chunk_ids
    flagged = guard.post_answer_hook(
        "Sesuai [REG-BPOM-ALERGEN-2018_p999_c0099], alergen wajib diberi label.",
        accept_steps,
    )
    assert "Peringatan Verifikasi" in flagged
    assert "REG-BPOM-ALERGEN-2018_p999_c0099" in flagged
    assert guard.last_audit is not None
    assert "REG-BPOM-ALERGEN-2018_p999_c0099" in guard.last_audit.unverified_chunk_ids


class _DeterministicEmbeddingEngine:
    """Stub ringan EmbeddingEngine untuk menguji SemanticRetriever + ChromaVectorStore nyata."""

    def embed_query(self, query: str) -> EmbeddingResult:
        # Vektor searah sumbu ke-0 jika kueri terkait FEFO/kadaluarsa, atau ortogonal jika OOD
        q_lower = query.lower()
        if "fefo" in q_lower or "kadaluarsa" in q_lower:
            vec = [1.0, 0.0, 0.0]
        else:
            vec = [0.0, 0.0, 1.0]
        return EmbeddingResult(text=query, embedding=vec, token_count=4, model_name="stub-e5")


def test_rag_tool_with_real_chromadb_persistence(tmp_path: Path):
    store = ChromaVectorStore(
        persist_directory=tmp_path / "chroma_test",
        collection_name="test_nutrinexa_kb",
        expected_dim=3,
    )
    chunks = [
        DocumentChunk(
            chunk_id="SOP-FEFO-2026_p001_c0000",
            text="Bahan pangan dengan sisa umur simpan <= 2 hari wajib diprioritaskan (FEFO).",
            metadata={
                "source_id": "SOP-FEFO-2026",
                "chunk_index": 0,
                "source_title": "SOP Rotasi Inventaris FEFO/FIFO",
                "category": "inventory_management",
                "section_title": "Prioritas FEFO",
                "page_start": 1,
                "page_end": 1,
            },
        ),
        DocumentChunk(
            chunk_id="REG-BPOM-ALERGEN-2018_p001_c0000",
            text="Alergen kacang wajib dicantumkan pada label kemasan pangan.",
            metadata={
                "source_id": "REG-BPOM-ALERGEN-2018",
                "chunk_index": 0,
                "source_title": "PerBPOM Alergen",
                "category": "allergen_management",
                "section_title": "Pelabelan",
                "page_start": 1,
                "page_end": 1,
            },
        ),
    ]
    store.add_chunks(chunks, [[1.0, 0.0, 0.0], [0.0, 1.0, 0.0]])

    retriever = SemanticRetriever(
        embedding_engine=_DeterministicEmbeddingEngine(),  # type: ignore[arg-type]
        vector_store=store,
        default_top_k=3,
    )
    rag_tool = RAGKnowledgeTool(retriever=retriever, enable_mmr=False)

    # Kueri in-domain terhadap ChromaDB nyata
    in_domain = rag_tool.search("aturan prioritas bahan kadaluarsa FEFO", category="inventory_management")
    assert in_domain["status"] == "ok"
    assert in_domain["decision"] == "accept"
    assert in_domain["results"][0]["source_id"] == "SOP-FEFO-2026"
    assert in_domain["results"][0]["similarity"] >= 0.99

    # Kueri OOD terhadap ChromaDB nyata (vektor ortogonal -> similarity ~ 0.0 -> reject)
    ood = rag_tool.search("resep membuat roket antariksa")
    assert ood["status"] == "out_of_domain"
    assert ood["decision"] == "reject"
    assert ood["results"] == []


def test_grounded_agent_in_domain_rag_plus_real_mcp_citations():
    rag_retriever = _FakeRetriever(
        [
            _make_retrieval_result(
                source_id="SOP-INVENTORY-FEFO-2026",
                chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                similarity=0.93,
                section_title="Aturan Prioritas FEFO",
                category="inventory_management",
                text="Bahan dengan sisa masa simpan <= 2 hari wajib diprioritaskan penggunaannya.",
            )
        ]
    )
    fake_client = _ScriptedGenAIClient(
        [
            _make_response(
                [
                    _make_part(thought=True, text="Cari aturan FEFO di ChromaDB terlebih dahulu."),
                    _make_part(
                        function_call=SimpleNamespace(
                            id="rag-1",
                            name="retrieve_knowledge_base",
                            args={"query": "aturan prioritas FEFO"},
                        )
                    ),
                ]
            ),
            _make_response(
                [
                    _make_part(thought=True, text="Cek bahan yang mendekati kadaluarsa melalui MCP."),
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
                        text="Bahan dengan sisa masa simpan <= 2 hari wajib diprioritaskan berdasarkan stok dapur saat ini."
                    )
                ]
            ),
            # Citation repair 1x oleh agen karena jawaban awal belum menyertakan tag sitasi
            _make_response(
                [
                    _make_part(
                        text="Bahan dengan sisa masa simpan <= 2 hari wajib diprioritaskan berdasarkan stok dapur saat ini [SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]."
                    )
                ]
            ),
        ]
    )

    guard = HallucinationGuard()
    agent = create_grounded_nutrinexa_agent(
        retriever=rag_retriever,  # type: ignore[arg-type]
        guard=guard,
        genai_client=fake_client,
    )

    result = agent.run("Bagaimana aturan FEFO dan bahan apa yang harus diprioritaskan?")

    assert result.terminated_reason == "final_answer"
    assert result.steps[0].action_source == "rag"
    assert result.steps[1].action_source == "mcp"
    assert result.steps[1].observation is not None
    assert result.steps[1].observation["status"] == "ok"
    assert result.metadata["citation_repairs_count"] == 1
    assert "SOP-INVENTORY-FEFO-2026" in result.answer
    assert "SOP-INVENTORY-FEFO-2026_p001_c0000" in result.answer
    assert guard.last_audit is not None
    assert guard.last_audit.grounding_verified is True
