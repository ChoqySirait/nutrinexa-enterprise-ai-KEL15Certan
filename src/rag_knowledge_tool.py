"""
NutriNexa RAG Knowledge Tool, Grounded Citations & Hallucination Guard (Milestone T04 — Bagian 3).

Menghubungkan ChromaDB (hasil Milestone T03) ke dalam ekosistem agen ReAct sebagai
tool pencarian pengetahuan (`retrieve_knowledge_base`), menjamin sitasi sumber yang
presisi (source_id & chunk_id), serta menegakkan penolakan aman (OOD refusal) dan
penjaga halusinasi berbasis ambang batas kemiripan terkalibrasi.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from src.agent_core import LocalToolSpec, NutriNexaReActAgent, ThoughtStep
from src.knowledge_base.embedding_engine import EmbeddingEngine
from src.knowledge_base.retriever import SemanticRetriever
from src.knowledge_base.schemas import RetrievalResult
from src.knowledge_base.vector_store import ChromaVectorStore

logger = logging.getLogger(__name__)

# Ambang batas Three-Way Decision hasil kalibrasi T03 (reports/benchmark_summary.json):
# - similarity < 0.840  -> Reject (Out-of-Domain / di luar cakupan korpus)
# - 0.840 <= sim < 0.855 -> Abstain (Confidence rendah / perlu klarifikasi)
# - similarity >= 0.855 -> Accept (Grounded evidence siap disitasi)
DEFAULT_REJECT_THRESHOLD = 0.84
DEFAULT_ABSTAIN_UPPER_THRESHOLD = 0.855

# Pola regex untuk mendeteksi ID dokumen & ID chunk korpus NutriNexa pada teks jawaban
_KNOWN_CHUNK_ID_PATTERN = re.compile(
    r"\b(?:REG|SOP|PEDOMAN|PANDUAN|PERMENKES|TKPI)-[A-Z0-9-]+_p\d+_c\d+\b"
)
_KNOWN_SOURCE_ID_PATTERN = re.compile(
    r"\b(?:REG|SOP|PEDOMAN|PANDUAN|PERMENKES|TKPI)-[A-Z0-9-]+\b"
)

# Instruksi sistem tambahan untuk menegakkan sitasi presisi dan penolakan aman
RAG_GROUNDING_INSTRUCTIONS = """ATURAN SITASI & ANTI-HALUSINASI (WAJIB):
1. Untuk pertanyaan terkait SOP dapur, regulasi pangan, alergen, gizi, atau pengurangan food waste, WAJIB panggil tool `retrieve_knowledge_base` terlebih dahulu.
2. Setiap klaim kebijakan atau angka gizi dari dokumen pengetahuan WAJIB menyertakan sitasi presisi dalam format `[source_id | chunk_id]` sesuai hasil observasi tool.
3. JANGAN pernah mengarang `source_id`, `chunk_id`, isi regulasi, atau angka yang tidak muncul pada observasi tool.
4. Jika `retrieve_knowledge_base` mengembalikan `"decision": "reject"` (di luar domain) atau tidak ada alat operasional MCP yang relevan, TOLAK secara sopan dan jujur dengan menyatakan bahwa topik tersebut berada di luar cakupan pengetahuan NutriNexa.
5. Jika `retrieve_knowledge_base` mengembalikan `"decision": "abstain"`, sampaikan keterbatasan keyakinan dan minta klarifikasi pengguna tanpa berspekulasi."""


@dataclass(frozen=True)
class CitationRecord:
    """Representasi sitasi presisi untuk satu chunk dokumen hasil retrieval."""

    source_id: str
    chunk_id: str
    source_title: str
    issuer: str
    year: int | str | None
    section_title: str
    category: str
    page_start: int | None
    page_end: int | None
    similarity: float

    def format_tag(self) -> str:
        """Menghasilkan tag sitasi ringkas dan presisi untuk disematkan pada jawaban."""
        parts = [self.source_id, self.chunk_id]
        if self.section_title:
            parts.append(f"Bag: {self.section_title}")
        if self.page_start is not None:
            page_str = (
                f"Hal: {self.page_start}"
                if self.page_end is None or self.page_end == self.page_start
                else f"Hal: {self.page_start}-{self.page_end}"
            )
            parts.append(page_str)
        return f"[{' | '.join(parts)}]"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_id": self.source_id,
            "chunk_id": self.chunk_id,
            "source_title": self.source_title,
            "issuer": self.issuer,
            "year": self.year,
            "section_title": self.section_title,
            "category": self.category,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "similarity": round(self.similarity, 4),
            "citation_tag": self.format_tag(),
        }


def _result_to_citation(result: RetrievalResult) -> CitationRecord:
    """Mengonversi RetrievalResult dari T03 menjadi CitationRecord terstruktur."""
    meta = result.metadata or {}
    source_id = str(meta.get("source_id") or result.chunk_id.split("_")[0])
    page_start = meta.get("page_start")
    page_end = meta.get("page_end")

    return CitationRecord(
        source_id=source_id,
        chunk_id=result.chunk_id,
        source_title=str(meta.get("source_title") or source_id),
        issuer=str(meta.get("issuer") or "Internal NutriNexa"),
        year=meta.get("year"),  # type: ignore[arg-type]
        section_title=str(meta.get("section_title") or ""),
        category=str(meta.get("category") or ""),
        page_start=int(page_start) if isinstance(page_start, (int, float)) else None,
        page_end=int(page_end) if isinstance(page_end, (int, float)) else None,
        similarity=float(result.similarity),
    )


class RAGKnowledgeTool:
    """
    Pembungkus SemanticRetriever + ChromaDB (T03) menjadi tool RAG siap pakai untuk agen ReAct.

    Menangani:
    - Lazy initialization EmbeddingEngine & ChromaVectorStore agar ringan saat konstruksi
    - Three-way OOD gating (accept / abstain / reject) berbasis skor kemiripan kosinus
    - Pembentukan sitasi presisi (source_id, chunk_id, section, halaman)
    """

    def __init__(
        self,
        retriever: SemanticRetriever | None = None,
        *,
        persist_directory: str | Path = ChromaVectorStore.DEFAULT_PERSIST_DIR,
        collection_name: str = ChromaVectorStore.DEFAULT_COLLECTION_NAME,
        default_top_k: int = 4,
        reject_threshold: float = DEFAULT_REJECT_THRESHOLD,
        abstain_upper_threshold: float = DEFAULT_ABSTAIN_UPPER_THRESHOLD,
        enable_mmr: bool = True,
        mmr_lambda: float = 0.65,
    ) -> None:
        if not (0.0 <= reject_threshold <= abstain_upper_threshold <= 1.0):
            raise ValueError(
                "Threshold tidak valid: wajib memenuhi 0.0 <= reject_threshold <= abstain_upper_threshold <= 1.0."
            )
        if default_top_k < 1:
            raise ValueError("`default_top_k` minimal bernilai 1.")

        self._retriever = retriever
        self.persist_directory = Path(persist_directory)
        self.collection_name = collection_name
        self.default_top_k = default_top_k
        self.reject_threshold = reject_threshold
        self.abstain_upper_threshold = abstain_upper_threshold
        self.enable_mmr = enable_mmr
        self.mmr_lambda = mmr_lambda

    @property
    def retriever(self) -> SemanticRetriever:
        """Inisialisasi malas (lazy) komponen T03 agar pengujian tanpa GPU/model tetap cepat."""
        if self._retriever is None:
            embedding_engine = EmbeddingEngine()
            vector_store = ChromaVectorStore(
                persist_directory=self.persist_directory,
                collection_name=self.collection_name,
            )
            self._retriever = SemanticRetriever(
                embedding_engine=embedding_engine,
                vector_store=vector_store,
                default_top_k=self.default_top_k,
            )
        return self._retriever

    def _classify_confidence(
        self, max_similarity: float
    ) -> Literal["accept", "abstain", "reject"]:
        """Mengklasifikasikan skor kemiripan tertinggi ke zona keputusan tiga arah."""
        if max_similarity < self.reject_threshold:
            return "reject"
        if max_similarity < self.abstain_upper_threshold:
            return "abstain"
        return "accept"

    def search(
        self,
        query: str,
        top_k: int | None = None,
        category: str | None = None,
        source_id: str | None = None,
    ) -> dict[str, Any]:
        """
        Mengeksekusi pencarian semantik pada ChromaDB dan mengembalikan observasi terstruktur
        lengkap dengan status keputusan OOD dan daftar sitasi presisi.
        """
        if not isinstance(query, str) or not query.strip():
            return {
                "status": "error",
                "tool": "retrieve_knowledge_base",
                "error_code": "INVALID_ARGUMENTS",
                "message": "Parameter `query` wajib berupa string non-kosong.",
            }

        effective_top_k = max(1, min(int(top_k or self.default_top_k), 10))

        # Bangun filter metadata ChromaDB jika pengguna/agen memfilter kategori atau source_id
        where_clauses: list[dict[str, Any]] = []
        if isinstance(category, str) and category.strip():
            where_clauses.append({"category": category.strip()})
        if isinstance(source_id, str) and source_id.strip():
            where_clauses.append({"source_id": source_id.strip()})

        where_filter: dict[str, Any] | None = None
        if len(where_clauses) == 1:
            where_filter = where_clauses[0]
        elif len(where_clauses) > 1:
            where_filter = {"$and": where_clauses}

        try:
            # Cek apakah koleksi vector store sudah terisi dokumen sebelum query
            total_docs = self.retriever.vector_store.count()
            if total_docs == 0:
                return {
                    "status": "error",
                    "tool": "retrieve_knowledge_base",
                    "error_code": "KNOWLEDGE_BASE_EMPTY",
                    "message": (
                        "Basis pengetahuan ChromaDB masih kosong. Jalankan pipeline ingesti "
                        "`scripts/ingest_corpus.py` terlebih dahulu."
                    ),
                }

            # Ambil kandidat teratas tanpa memotong di bawah reject_threshold dulu agar
            # max_similarity tetap dapat diukur untuk keputusan OOD yang akurat
            candidates = self.retriever.retrieve(
                query=query.strip(),
                top_k=effective_top_k,
                where=where_filter,
                min_similarity=None,
                enable_mmr=self.enable_mmr,
                mmr_lambda=self.mmr_lambda,
            )
        except Exception as exc:  # Isolasi error agar loop ReAct tetap aman
            logger.exception("Gagal melakukan retrieval ChromaDB untuk query '%s'", query)
            return {
                "status": "error",
                "tool": "retrieve_knowledge_base",
                "error_code": "KNOWLEDGE_BASE_UNAVAILABLE",
                "message": f"Gagal mengakses basis pengetahuan ChromaDB: {exc}",
            }

        if not candidates:
            return {
                "status": "out_of_domain",
                "tool": "retrieve_knowledge_base",
                "decision": "reject",
                "query": query.strip(),
                "max_similarity": 0.0,
                "thresholds": {
                    "reject_below": self.reject_threshold,
                    "abstain_upper": self.abstain_upper_threshold,
                },
                "results": [],
                "citations": [],
                "refusal_message": (
                    "Maaf, informasi yang Anda tanyakan tidak ditemukan dalam basis pengetahuan "
                    "resmi NutriNexa (SOP dapur, regulasi pangan, gizi, maupun pedoman food waste). "
                    "Saya tidak dapat berspekulasi di luar dokumen terverifikasi."
                ),
            }

        max_similarity = max(float(item.similarity) for item in candidates)
        decision = self._classify_confidence(max_similarity)

        # Zona REJECT: skor kemiripan di bawah ambang batas -> tolak aman sebagai OOD
        if decision == "reject":
            return {
                "status": "out_of_domain",
                "tool": "retrieve_knowledge_base",
                "decision": "reject",
                "query": query.strip(),
                "max_similarity": round(max_similarity, 4),
                "thresholds": {
                    "reject_below": self.reject_threshold,
                    "abstain_upper": self.abstain_upper_threshold,
                },
                "results": [],
                "citations": [],
                "refusal_message": (
                    "Maaf, pertanyaan ini berada di luar cakupan domain pengetahuan NutriNexa "
                    f"(skor relevansi tertinggi {max_similarity:.3f} < ambang batas {self.reject_threshold:.3f}). "
                    "Silakan ajukan pertanyaan seputar gizi, alergen, SOP dapur, atau pengelolaan limbah pangan."
                ),
            }

        # Saring hanya chunk yang minimal lolos reject_threshold agar evidence tidak tercemar noise
        grounded_candidates = [
            item for item in candidates if float(item.similarity) >= self.reject_threshold
        ]
        citations = [_result_to_citation(item) for item in grounded_candidates]

        serialized_results: list[dict[str, Any]] = []
        for item, citation in zip(grounded_candidates, citations, strict=True):
            serialized_results.append(
                {
                    "rank": item.rank,
                    "source_id": citation.source_id,
                    "chunk_id": citation.chunk_id,
                    "source_title": citation.source_title,
                    "section_title": citation.section_title,
                    "category": citation.category,
                    "page_start": citation.page_start,
                    "page_end": citation.page_end,
                    "similarity": round(float(item.similarity), 4),
                    "citation_tag": citation.format_tag(),
                    "text": item.text,
                }
            )

        citation_dicts = [c.to_dict() for c in citations]

        # Zona ABSTAIN: kemiripan di zona abu-abu -> kembalikan hasil dengan peringatan kehati-hatian
        if decision == "abstain":
            return {
                "status": "abstain",
                "tool": "retrieve_knowledge_base",
                "decision": "abstain",
                "query": query.strip(),
                "max_similarity": round(max_similarity, 4),
                "thresholds": {
                    "reject_below": self.reject_threshold,
                    "abstain_upper": self.abstain_upper_threshold,
                },
                "results": serialized_results,
                "citations": citation_dicts,
                "guard_instruction": (
                    "Relevansi dokumen berada di zona kepercayaan sedang (abstain). "
                    "Sampaikan hanya fakta yang benar-benar tertulis pada cuplikan, nyatakan "
                    "keterbatasan konteks, dan minta klarifikasi bila diperlukan."
                ),
            }

        # Zona ACCEPT: bukti terverifikasi siap digunakan dengan sitasi presisi
        return {
            "status": "ok",
            "tool": "retrieve_knowledge_base",
            "decision": "accept",
            "query": query.strip(),
            "max_similarity": round(max_similarity, 4),
            "thresholds": {
                "reject_below": self.reject_threshold,
                "abstain_upper": self.abstain_upper_threshold,
            },
            "total_results": len(serialized_results),
            "results": serialized_results,
            "citations": citation_dicts,
        }

    def to_local_tool_spec(self, name: str = "retrieve_knowledge_base") -> LocalToolSpec:
        """Mengonversi RAGKnowledgeTool menjadi LocalToolSpec untuk NutriNexaReActAgent."""
        return LocalToolSpec(
            name=name,
            description=(
                "Mencari informasi terverifikasi dari basis pengetahuan ChromaDB NutriNexa "
                "(SOP dapur, FEFO/FIFO, HACCP, regulasi alergen BPOM, AKG Kemenkes, diet diabetes, "
                "dan panduan pengurangan food waste). Mengembalikan potongan teks berserta `source_id`, "
                "`chunk_id`, dan status kepercayaan OOD."
            ),
            parameters_json_schema={
                "type": "object",
                "properties": {
                    "query": {
                        "type": "string",
                        "description": "Kueri pencarian semantik dalam bahasa Indonesia atau istilah teknis pangan/gizi.",
                    },
                    "top_k": {
                        "type": "integer",
                        "description": "Jumlah potongan dokumen teratas yang diambil (1-10, default 4).",
                    },
                    "category": {
                        "type": "string",
                        "description": "Filter kategori opsional (misal: allergen_management, food_waste, nutritional_standards).",
                    },
                    "source_id": {
                        "type": "string",
                        "description": "Filter ID dokumen spesifik opsional (misal: REG-BPOM-ALERGEN-2018).",
                    },
                },
                "required": ["query"],
            },
            handler=self.search,
            source="rag",
        )


@dataclass
class GuardAuditSummary:
    """Ringkasan hasil audit anti-halusinasi terhadap jawaban agen."""

    rag_invoked: bool = False
    rag_decisions: list[str] = field(default_factory=list)
    observed_source_ids: set[str] = field(default_factory=set)
    observed_chunk_ids: set[str] = field(default_factory=set)
    cited_source_ids: set[str] = field(default_factory=set)
    unverified_source_ids: set[str] = field(default_factory=set)
    cited_chunk_ids: set[str] = field(default_factory=set)
    unverified_chunk_ids: set[str] = field(default_factory=set)
    mcp_succeeded: bool = False
    enforced_ood_refusal: bool = False
    appended_citations: bool = False


class HallucinationGuard:
    """
    Penjaga anti-halusinasi & penegak sitasi presisi pada tingkat observasi dan jawaban akhir.

    Bekerja sebagai `post_observation_hook` dan `post_answer_hook` pada `NutriNexaReActAgent`:
    1. Menolak jawaban spekulatif ketika RAG memutuskan OOD (`reject`) dan tidak ada data MCP pendukung.
    2. Mendeteksi `source_id` palsu/tidak pernah diobservasi (fabricated citation) pada jawaban LLM.
    3. Menyisipkan daftar sitasi presisi (`source_id` & `chunk_id`) secara otomatis bila LLM lupa mencantumkannya.
    """

    def __init__(
        self,
        *,
        rag_tool_name: str = "retrieve_knowledge_base",
        auto_append_citations: bool = True,
        strict_ood_refusal: bool = True,
        flag_unverified_citations: bool = True,
    ) -> None:
        self.rag_tool_name = rag_tool_name
        self.auto_append_citations = auto_append_citations
        self.strict_ood_refusal = strict_ood_refusal
        self.flag_unverified_citations = flag_unverified_citations
        self.last_audit: GuardAuditSummary | None = None

    def post_observation_hook(
        self,
        tool_name: str,
        tool_args: dict[str, Any],
        observation: dict[str, Any],
    ) -> dict[str, Any]:
        """Menormalkan sinyal pengaman pada observasi RAG sebelum dibaca ulang oleh LLM."""
        if tool_name != self.rag_tool_name:
            return observation

        updated = dict(observation)
        decision = updated.get("decision")
        if decision == "reject" and "refusal_message" not in updated:
            updated["refusal_message"] = (
                "Maaf, pertanyaan ini berada di luar cakupan basis pengetahuan NutriNexa."
            )
        return updated

    @staticmethod
    def _collect_rag_evidence(
        steps: list[ThoughtStep],
        rag_tool_name: str,
    ) -> tuple[GuardAuditSummary, dict[str, dict[str, Any]], str | None]:
        """Mengumpulkan seluruh bukti RAG dan status MCP dari riwayat ThoughtStep."""
        summary = GuardAuditSummary()
        citation_by_key: dict[str, dict[str, Any]] = {}
        latest_refusal_message: str | None = None

        for step in steps:
            obs = step.observation or {}
            if step.action_name == rag_tool_name or step.action_source == "rag":
                summary.rag_invoked = True
                decision = str(obs.get("decision") or "")
                if decision:
                    summary.rag_decisions.append(decision)
                if obs.get("refusal_message"):
                    latest_refusal_message = str(obs["refusal_message"])

                for item in obs.get("results") or []:
                    if not isinstance(item, dict):
                        continue
                    src_id = str(item.get("source_id") or "").strip()
                    chk_id = str(item.get("chunk_id") or "").strip()
                    if src_id:
                        summary.observed_source_ids.add(src_id)
                    if chk_id:
                        summary.observed_chunk_ids.add(chk_id)
                    key = f"{src_id}|{chk_id}"
                    if key not in citation_by_key and src_id:
                        citation_by_key[key] = item
            elif step.action_source == "mcp" and not step.is_error:
                summary.mcp_succeeded = True

        return summary, citation_by_key, latest_refusal_message

    def post_answer_hook(self, answer: str, steps: list[ThoughtStep]) -> str:
        """Memvalidasi jawaban akhir agen terhadap bukti observasi RAG & MCP."""
        summary, citation_by_key, latest_refusal_message = self._collect_rag_evidence(
            steps, self.rag_tool_name
        )
        cleaned_answer = (answer or "").strip()

        # 1. Penolakan aman OOD: jika seluruh panggilan RAG ditolak (reject) dan tidak ada MCP yang berhasil
        if (
            self.strict_ood_refusal
            and summary.rag_invoked
            and summary.rag_decisions
            and all(d == "reject" for d in summary.rag_decisions)
            and not summary.mcp_succeeded
        ):
            summary.enforced_ood_refusal = True
            self.last_audit = summary
            return latest_refusal_message or (
                "Maaf, pertanyaan tersebut berada di luar domain pengetahuan dan layanan "
                "operasional NutriNexa sehingga saya tidak dapat memberikan jawaban."
            )

        # 2. Audit sitasi: deteksi source_id maupun chunk_id yang disebut namun tidak ada di observasi
        # Hapus chunk_id terlebih dahulu sebelum mencocokkan source_id agar prefix chunk tidak terhitung ganda
        cited_chunks = set(_KNOWN_CHUNK_ID_PATTERN.findall(cleaned_answer))
        answer_without_chunks = _KNOWN_CHUNK_ID_PATTERN.sub("", cleaned_answer)
        cited_ids = set(_KNOWN_SOURCE_ID_PATTERN.findall(answer_without_chunks)) | {
            chk.split("_p")[0] for chk in cited_chunks
        }
        summary.cited_source_ids = cited_ids
        summary.cited_chunk_ids = cited_chunks
        unverified_sources = cited_ids - summary.observed_source_ids
        unverified_chunks = cited_chunks - summary.observed_chunk_ids
        summary.unverified_source_ids = unverified_sources
        summary.unverified_chunk_ids = unverified_chunks

        unverified_refs = sorted(unverified_sources | unverified_chunks)
        if self.flag_unverified_citations and unverified_refs:
            logger.warning("Terdeteksi sitasi tidak terverifikasi pada jawaban agen: %s", unverified_refs)
            unverified_list = ", ".join(unverified_refs)
            cleaned_answer = (
                f"{cleaned_answer}\n\n"
                f"[Peringatan Verifikasi: Referensi `{unverified_list}` tidak ditemukan dalam hasil observasi alat.]"
            )

        # 3. Pastikan sitasi presisi selalu muncul saat jawaban bersumber dari RAG yang diterima
        has_accepted_or_abstain_rag = any(d in {"accept", "abstain"} for d in summary.rag_decisions)
        if (
            self.auto_append_citations
            and has_accepted_or_abstain_rag
            and citation_by_key
            and not (cited_ids & summary.observed_source_ids)
        ):
            summary.appended_citations = True
            citation_lines = ["Sumber Terverifikasi:"]
            for item in citation_by_key.values():
                tag = item.get("citation_tag") or f"[{item.get('source_id')} | {item.get('chunk_id')}]"
                title = item.get("source_title") or item.get("source_id")
                sim = item.get("similarity")
                sim_text = f" (skor: {sim:.3f})" if isinstance(sim, (int, float)) else ""
                citation_lines.append(f"- {tag} — {title}{sim_text}")
            cleaned_answer = f"{cleaned_answer}\n\n" + "\n".join(citation_lines)

        # 4. Tambahkan catatan kehati-hatian bila seluruh bukti RAG berada pada zona abstain
        if (
            summary.rag_decisions
            and all(d == "abstain" for d in summary.rag_decisions)
            and "keterbatasan" not in cleaned_answer.lower()
            and "klarifikasi" not in cleaned_answer.lower()
        ):
            cleaned_answer = (
                f"{cleaned_answer}\n\n"
                "Catatan: Kecocokan dokumen berada pada tingkat kepercayaan sedang; "
                "mohon perjelas konteks jika Anda memerlukan ketentuan yang lebih spesifik."
            )

        self.last_audit = summary
        return cleaned_answer


def create_rag_knowledge_tool(
    retriever: SemanticRetriever | None = None,
    *,
    persist_directory: str | Path = ChromaVectorStore.DEFAULT_PERSIST_DIR,
    collection_name: str = ChromaVectorStore.DEFAULT_COLLECTION_NAME,
    reject_threshold: float = DEFAULT_REJECT_THRESHOLD,
    abstain_upper_threshold: float = DEFAULT_ABSTAIN_UPPER_THRESHOLD,
    tool_name: str = "retrieve_knowledge_base",
) -> tuple[RAGKnowledgeTool, LocalToolSpec]:
    """Factory ringkas untuk membuat instance RAGKnowledgeTool beserta LocalToolSpec-nya."""
    rag_tool = RAGKnowledgeTool(
        retriever=retriever,
        persist_directory=persist_directory,
        collection_name=collection_name,
        reject_threshold=reject_threshold,
        abstain_upper_threshold=abstain_upper_threshold,
    )
    return rag_tool, rag_tool.to_local_tool_spec(name=tool_name)


def create_grounded_nutrinexa_agent(
    *,
    retriever: SemanticRetriever | None = None,
    persist_directory: str | Path = ChromaVectorStore.DEFAULT_PERSIST_DIR,
    collection_name: str = ChromaVectorStore.DEFAULT_COLLECTION_NAME,
    reject_threshold: float = DEFAULT_REJECT_THRESHOLD,
    abstain_upper_threshold: float = DEFAULT_ABSTAIN_UPPER_THRESHOLD,
    guard: HallucinationGuard | None = None,
    extra_instructions: str | None = None,
    **agent_kwargs: Any,
) -> NutriNexaReActAgent:
    """
    Merakit NutriNexaReActAgent yang sudah terhubung penuh dengan:
    - RAG Knowledge Tool berbasis ChromaDB (T03)
    - Instruksi sitasi presisi & penolakan OOD
    - HallucinationGuard pada hook observasi & jawaban akhir
    """
    _, rag_spec = create_rag_knowledge_tool(
        retriever=retriever,
        persist_directory=persist_directory,
        collection_name=collection_name,
        reject_threshold=reject_threshold,
        abstain_upper_threshold=abstain_upper_threshold,
    )
    active_guard = guard or HallucinationGuard()

    existing_extra_tools = list(agent_kwargs.pop("extra_tools", []) or [])
    existing_extra_tools.append(rag_spec)

    combined_instructions = RAG_GROUNDING_INSTRUCTIONS
    if extra_instructions and extra_instructions.strip():
        combined_instructions = f"{RAG_GROUNDING_INSTRUCTIONS}\n\n{extra_instructions.strip()}"

    return NutriNexaReActAgent(
        extra_tools=existing_extra_tools,
        extra_instructions=combined_instructions,
        post_observation_hook=active_guard.post_observation_hook,
        post_answer_hook=active_guard.post_answer_hook,
        **agent_kwargs,
    )
