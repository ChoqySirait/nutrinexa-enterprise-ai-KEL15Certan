"""
NutriNexa RAG Knowledge Tool, Grounded Citations & Hallucination Guard.

Menghubungkan ChromaDB (hasil Milestone T03) ke dalam ekosistem agen ReAct sebagai
tool pencarian pengetahuan (`retrieve_knowledge_base`), menjamin sitasi sumber yang
presisi berbasis manifest korpus, melaksanakan citation repair & verifikasi angka
tingkat kalimat, serta menegakkan penolakan aman (OOD refusal).
"""

from __future__ import annotations

import json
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

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PERSIST_DIR = PROJECT_ROOT / "storage" / "chroma_db"
DEFAULT_MANIFEST_PATH = PROJECT_ROOT / "data" / "knowledge_base" / "manifest.json"

# Ambang batas Three-Way Decision hasil kalibrasi T03 (reports/benchmark_summary.json):
DEFAULT_REJECT_THRESHOLD = 0.84
DEFAULT_ABSTAIN_UPPER_THRESHOLD = 0.855
# Ambang minimal proporsi kata isi kalimat yang harus terkonfirmasi di chunk terujuk;
# cukup toleran bagi parafrasa wajar namun menangkap klaim tambahan di luar sumber.
CLAIM_SUPPORT_THRESHOLD = 0.35

# Pola tag sitasi: [SOURCE_ID | CHUNK_ID] atau [SOURCE_ID | CHUNK_ID | Bag: ... | Hal: ...]
_CITATION_TAG_PATTERN = re.compile(r"\[([^|\]]+?)\s*\|\s*([^|\]]+?)(?:\s*\|[^\]]*)?\]")
# Pola umum untuk menangkap chunk_id atau ID dokumen bernuansa kode (huruf kapital + strip + tahun/angka)
_GENERIC_CHUNK_ID_PATTERN = re.compile(r"\b[A-Z][A-Z0-9-]+_p\d+_c\d+\b")
_GENERIC_SOURCE_ID_PATTERN = re.compile(r"\b[A-Z]{2,}(?:-[A-Z0-9]+){2,}\b")
# Pola angka untuk verifikasi klaim numerik tingkat kalimat (mendukung koma/titik desimal & ribuan)
_NUMBER_PATTERN = re.compile(r"(?<![A-Za-z0-9_-])\d+(?:[.,]\d+)?(?![A-Za-z0-9_-])")

_ID_CLAIM_STOPWORDS = frozenset(
    {
        "yang",
        "dan",
        "di",
        "ke",
        "dari",
        "untuk",
        "pada",
        "dengan",
        "apa",
        "bagaimana",
        "berapa",
        "apakah",
        "adalah",
        "ini",
        "itu",
        "atau",
        "dalam",
        "tentang",
        "mengenai",
        "sebutkan",
        "jelaskan",
        "saja",
        "agar",
        "bila",
        "jika",
        "oleh",
        "karena",
        "serta",
        "sebagai",
        "tidak",
        "bukan",
        "dapat",
        "bisa",
        "akan",
        "telah",
        "sudah",
        "belum",
        "lebih",
        "paling",
        "semua",
        "setiap",
        "antara",
        "melalui",
        "berdasarkan",
        "sesuai",
        "menurut",
        "tersebut",
        "lain",
        "lainnya",
        "yaitu",
        "yakni",
        "maupun",
        "hingga",
        "sampai",
        "saat",
        "ketika",
        "setelah",
        "sebelum",
        "selama",
        "bahwa",
        "sebab",
        "maka",
        "namun",
        "tetapi",
        "sedangkan",
        "juga",
        "hanya",
        "hal",
        "cara",
        "secara",
        "bagi",
        "atas",
        "seperti",
        "merupakan",
        "menjadi",
        "memiliki",
        "terdapat",
        "ada",
        "apabila",
        "kalau",
        "wajib",
        "harus",
        "perlu",
        "boleh",
        "masih",
        "sedang",
        "terlebih",
        "para",
        "tiap",
        "suatu",
    }
)
_ID_PREFIXES = ("meng", "meny", "mem", "men", "peng", "pem", "pen", "ber", "ter", "me", "di", "pe", "se", "ke")
_ID_SUFFIXES = ("kan", "nya", "lah", "kah", "an", "i")

RAG_GROUNDING_INSTRUCTIONS = """ATURAN SITASI & ANTI-HALUSINASI (WAJIB):
1. Untuk pertanyaan terkait SOP dapur, regulasi pangan, alergen, gizi, atau pengurangan food waste, WAJIB panggil tool `retrieve_knowledge_base` terlebih dahulu.
2. Setiap klaim kebijakan atau angka gizi dari dokumen pengetahuan WAJIB menyertakan sitasi presisi dalam format `[source_id | chunk_id]` sesuai hasil observasi tool.
3. JANGAN pernah mengarang `source_id`, `chunk_id`, isi regulasi, atau angka yang tidak muncul pada observasi tool.
4. Jika `retrieve_knowledge_base` mengembalikan `"decision": "reject"` (di luar domain) atau tidak ada alat operasional MCP yang relevan, TOLAK secara sopan dan jujur dengan menyatakan bahwa topik tersebut berada di luar cakupan pengetahuan NutriNexa.
5. Jika pertanyaan masih berada dalam domain pangan/gizi tetapi informasi spesifik yang diminta TIDAK TERSEDIA di korpus maupun alat operasional, nyatakan secara jujur bahwa informasi tersebut tidak tersedia di korpus/database — JANGAN mengisi kekosongan dari pengetahuan umum model.
6. Jika `retrieve_knowledge_base` mengembalikan `"decision": "abstain"`, sampaikan keterbatasan keyakinan dan minta klarifikasi pengguna tanpa berspekulasi."""


def load_manifest_source_ids(manifest_path: Path | None = None) -> set[str]:
    """Membaca himpunan `source_id` resmi dari `data/knowledge_base/manifest.json`."""
    return set(load_manifest_document_types(manifest_path).keys())


def load_manifest_document_types(manifest_path: Path | None = None) -> dict[str, str]:
    """Membaca pemetaan `source_id -> document_type` dari `data/knowledge_base/manifest.json`."""
    target = Path(manifest_path or DEFAULT_MANIFEST_PATH)
    if not target.exists():
        return {}
    try:
        with target.open("r", encoding="utf-8") as fh:
            payload = json.load(fh)
        mapping: dict[str, str] = {}
        for doc in payload.get("documents", []):
            if isinstance(doc, dict) and doc.get("source_id"):
                sid = str(doc["source_id"]).strip()
                dtype = str(doc.get("document_type") or "").strip()
                mapping[sid] = dtype
        return mapping
    except Exception as exc:  # noqa: BLE001 - fallback aman jika manifest rusak
        logger.warning("Gagal membaca manifest document_type dari %s: %s", target, exc)
        return {}


def _light_stem_indonesian(word: str) -> str:
    """Stem ringan kata Bahasa Indonesia dengan sisa minimal 4 huruf."""
    stem = word
    for prefix in _ID_PREFIXES:
        if stem.startswith(prefix) and len(stem) - len(prefix) >= 4:
            stem = stem[len(prefix) :]
            break
    for suffix in _ID_SUFFIXES:
        if stem.endswith(suffix) and len(stem) - len(suffix) >= 4:
            stem = stem[: -len(suffix)]
            break
    return stem


def _extract_content_tokens(text: str) -> set[str]:
    """Menormalisasi teks non-numerik menjadi himpunan akar kata isi Bahasa Indonesia."""
    cleaned = _CITATION_TAG_PATTERN.sub(" ", text).lower()
    tokens: set[str] = set()
    for raw in re.findall(r"[a-z0-9]+", cleaned):
        if len(raw) <= 2 or raw.isdigit() or raw in _ID_CLAIM_STOPWORDS:
            continue
        stemmed = _light_stem_indonesian(raw)
        if len(stemmed) <= 2 or stemmed in _ID_CLAIM_STOPWORDS:
            continue
        tokens.add(stemmed)
    return tokens


def _normalize_number_tokens(text: str) -> set[str]:
    """Menormalisasi representasi angka (koma/titik desimal) agar perbandingan tahan format."""
    normalized: set[str] = set()
    for match in _NUMBER_PATTERN.findall(text):
        raw = match.strip()
        normalized.add(raw)
        # Normalisasi koma desimal Indonesia (misal "5,5" -> "5.5")
        if "," in raw and "." not in raw:
            dot_form = raw.replace(",", ".")
            normalized.add(dot_form)
            try:
                normalized.add(str(float(dot_form)).rstrip("0").rstrip("."))
            except ValueError:
                pass
        elif "." in raw:
            # Cek apakah ribuan (mis. 2.000) atau desimal (mis. 1.5)
            parts = raw.split(".")
            if len(parts) == 2 and len(parts[1]) == 3 and parts[1].isdigit():
                normalized.add(raw.replace(".", ""))
            else:
                try:
                    normalized.add(str(float(raw)).rstrip("0").rstrip("."))
                except ValueError:
                    pass
    return normalized


def _split_sentences(text: str) -> list[str]:
    """Memecah teks jawaban menjadi kalimat tanpa memotong tag sitasi atau angka desimal."""
    # Pecah berdasarkan baris baru atau tanda titik/tanya/seru yang diikuti spasi + huruf/bracket
    chunks = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\[])|\n+", text)
    return [c.strip() for c in chunks if c and c.strip()]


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
    document_type: str = ""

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
            "document_type": self.document_type,
            "section_title": self.section_title,
            "category": self.category,
            "page_start": self.page_start,
            "page_end": self.page_end,
            "similarity": round(self.similarity, 4),
            "citation_tag": self.format_tag(),
        }


def _result_to_citation(
    result: RetrievalResult,
    manifest_doc_types: dict[str, str] | None = None,
) -> CitationRecord:
    """Mengonversi RetrievalResult menjadi CitationRecord terstruktur."""
    meta = result.metadata or {}
    source_id = str(meta.get("source_id") or result.chunk_id.split("_")[0])
    page_start = meta.get("page_start")
    page_end = meta.get("page_end")
    doc_type = str(meta.get("document_type") or (manifest_doc_types or {}).get(source_id, "") or "")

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
        document_type=doc_type,
    )


class RAGKnowledgeTool:
    """
    Pembungkus SemanticRetriever + ChromaDB (T03) menjadi tool RAG siap pakai untuk agen ReAct.
    """

    def __init__(
        self,
        retriever: SemanticRetriever | None = None,
        *,
        persist_directory: str | Path = DEFAULT_PERSIST_DIR,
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
        raw_dir = Path(persist_directory)
        self.persist_directory = raw_dir if raw_dir.is_absolute() else (PROJECT_ROOT / raw_dir)
        self.collection_name = collection_name
        self.default_top_k = default_top_k
        self.reject_threshold = reject_threshold
        self.abstain_upper_threshold = abstain_upper_threshold
        self.enable_mmr = enable_mmr
        self.mmr_lambda = mmr_lambda
        self._manifest_doc_types = load_manifest_document_types()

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
                "error_category": "recoverable",
                "message": "Parameter `query` wajib berupa string non-kosong.",
                "hint": "Masukkan kata kunci pencarian bahasa Indonesia yang valid pada `query`.",
            }

        effective_top_k = max(1, min(int(top_k or self.default_top_k), 10))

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
            total_docs = self.retriever.vector_store.count()
            if total_docs == 0:
                return {
                    "status": "error",
                    "tool": "retrieve_knowledge_base",
                    "error_code": "KNOWLEDGE_BASE_EMPTY",
                    "error_category": "terminal",
                    "message": (
                        "Basis pengetahuan ChromaDB masih kosong. Jalankan pipeline ingesti "
                        "`scripts/ingest_corpus.py` terlebih dahulu."
                    ),
                    "hint": "Jalankan `uv run python scripts/ingest_corpus.py --chunk-size 150 --chunk-overlap 30 --replace`.",
                }

            candidates = self.retriever.retrieve(
                query=query.strip(),
                top_k=effective_top_k,
                where=where_filter,
                min_similarity=None,
                enable_mmr=self.enable_mmr,
                mmr_lambda=self.mmr_lambda,
            )
        except Exception as exc:
            logger.exception("Gagal melakukan retrieval ChromaDB untuk query '%s'", query)
            return {
                "status": "error",
                "tool": "retrieve_knowledge_base",
                "error_code": "KNOWLEDGE_BASE_UNAVAILABLE",
                "error_category": "terminal",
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

        grounded_candidates = [
            item for item in candidates if float(item.similarity) >= self.reject_threshold
        ]
        citations = [_result_to_citation(item, self._manifest_doc_types) for item in grounded_candidates]

        serialized_results: list[dict[str, Any]] = []
        for item, citation in zip(grounded_candidates, citations, strict=True):
            serialized_results.append(
                {
                    "rank": item.rank,
                    "source_id": citation.source_id,
                    "chunk_id": citation.chunk_id,
                    "source_title": citation.source_title,
                    "document_type": citation.document_type,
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
                    "keterbatasan konteks (atau bahwa informasi spesifik tidak tersedia), "
                    "dan minta klarifikasi bila diperlukan."
                ),
            }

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
                "(SOP dapur, FEFO/FIFO, HACCP, regulasi alergen BPOM, AKG Kemenkes, TKPI, diet diabetes, "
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
    observed_tool_references: set[str] = field(default_factory=set)
    cited_source_ids: set[str] = field(default_factory=set)
    cited_tool_references: set[str] = field(default_factory=set)
    unverified_source_ids: set[str] = field(default_factory=set)
    cited_chunk_ids: set[str] = field(default_factory=set)
    unverified_chunk_ids: set[str] = field(default_factory=set)
    unverified_refs: list[str] = field(default_factory=list)
    unsupported_numbers: list[str] = field(default_factory=list)
    claim_support_checked: int = 0
    weak_claims: list[dict[str, Any]] = field(default_factory=list)
    claims_fully_supported: bool | None = None
    claim_support_ratios: list[float] = field(default_factory=list)
    missing_citations: bool = False
    grounding_verified: bool | None = None
    mcp_succeeded: bool = False
    enforced_ood_refusal: bool = False
    citation_repair_requested: bool = False
    appended_citations: bool = False


class HallucinationGuard:
    """
    Penjaga anti-halusinasi & penegak sitasi presisi pada tingkat observasi dan jawaban akhir.
    """

    def __init__(
        self,
        *,
        rag_tool_name: str = "retrieve_knowledge_base",
        auto_append_citations: bool = False,
        strict_ood_refusal: bool = True,
        flag_unverified_citations: bool = True,
        verify_numeric_claims: bool = True,
        verify_claim_support: bool = True,
        manifest_path: Path | None = None,
    ) -> None:
        self.rag_tool_name = rag_tool_name
        self.auto_append_citations = auto_append_citations
        self.strict_ood_refusal = strict_ood_refusal
        self.flag_unverified_citations = flag_unverified_citations
        self.verify_numeric_claims = verify_numeric_claims
        self.verify_claim_support = verify_claim_support
        self.manifest_source_ids = load_manifest_source_ids(manifest_path)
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
    ) -> tuple[GuardAuditSummary, dict[str, dict[str, Any]], dict[str, str], str | None]:
        """Mengumpulkan seluruh bukti RAG, teks chunk, dan status MCP dari riwayat ThoughtStep."""
        summary = GuardAuditSummary()
        citation_by_key: dict[str, dict[str, Any]] = {}
        chunk_texts: dict[str, str] = {}
        latest_refusal_message: str | None = None

        for step in steps:
            obs = step.observation or {}
            if step.action_name == rag_tool_name or step.action_source == "rag":
                if obs.get("error_code") == "TOOL_CALL_REJECTED_BY_USER":
                    continue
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
                    txt = str(item.get("text") or "")
                    if src_id:
                        summary.observed_source_ids.add(src_id)
                    if chk_id:
                        summary.observed_chunk_ids.add(chk_id)
                        chunk_texts[chk_id] = txt
                    key = f"{src_id}|{chk_id}"
                    if key not in citation_by_key and src_id:
                        citation_by_key[key] = item
            elif step.action_source == "mcp" and not step.is_error:
                summary.mcp_succeeded = True
                data_block = obs.get("data")
                if isinstance(data_block, dict):
                    for pol in data_block.get("policy_applied") or []:
                        if isinstance(pol, dict) and pol.get("source_ref"):
                            for ref_id in _GENERIC_SOURCE_ID_PATTERN.findall(str(pol["source_ref"])):
                                summary.observed_tool_references.add(ref_id)

        return summary, citation_by_key, chunk_texts, latest_refusal_message

    def _audit_answer_text(
        self,
        answer_text: str,
        summary: GuardAuditSummary,
        citation_by_key: dict[str, dict[str, Any]],
        chunk_texts: dict[str, str],
    ) -> GuardAuditSummary:
        """Mengaudit sitasi terstruktur `[source_id | chunk_id]` serta klaim angka tingkat kalimat."""
        # 1. Ekstrak pasangan [source_id | chunk_id ...] yang ditulis oleh model
        cited_sources: set[str] = set()
        cited_chunks: set[str] = set()

        for match in _CITATION_TAG_PATTERN.finditer(answer_text):
            src_part = match.group(1).strip()
            chk_part = match.group(2).strip()
            if src_part:
                cited_sources.add(src_part)
            if chk_part:
                cited_chunks.add(chk_part)

        # 2. Deteksi pula penyebutan ID di luar bracket (misal "SOP-PALSU-2099" atau chunk_id standalone)
        text_without_tags = _CITATION_TAG_PATTERN.sub("", answer_text)
        standalone_chunks = set(_GENERIC_CHUNK_ID_PATTERN.findall(text_without_tags))
        cited_chunks |= standalone_chunks
        text_without_chunks = _GENERIC_CHUNK_ID_PATTERN.sub("", text_without_tags)

        for chk in standalone_chunks:
            inferred_src = chk.split("_p")[0]
            if inferred_src:
                cited_sources.add(inferred_src)

        known_valid_sources = (
            self.manifest_source_ids | summary.observed_source_ids | summary.observed_tool_references
        )
        cited_tool_refs: set[str] = set()
        for token in _GENERIC_SOURCE_ID_PATTERN.findall(text_without_chunks):
            # Hindari false positive pada ID transaksi TRX-NX-... atau ID batch BATCH-...
            if token.startswith(("TRX-NX-", "BATCH-")):
                continue
            if token in summary.observed_tool_references and token not in summary.observed_source_ids:
                cited_tool_refs.add(token)
            elif token in known_valid_sources or re.search(r"-\d{4}\b", token):
                cited_sources.add(token)

        summary.cited_source_ids = cited_sources
        summary.cited_chunk_ids = cited_chunks
        summary.cited_tool_references = cited_tool_refs
        summary.unverified_source_ids = (
            cited_sources - summary.observed_source_ids - summary.observed_tool_references
        )
        summary.unverified_chunk_ids = cited_chunks - summary.observed_chunk_ids
        summary.unverified_refs = sorted(summary.unverified_source_ids | summary.unverified_chunk_ids)

        has_accepted_or_abstain_rag = any(d in {"accept", "abstain"} for d in summary.rag_decisions)
        if has_accepted_or_abstain_rag and citation_by_key:
            has_verified_citation = bool(
                (cited_chunks & summary.observed_chunk_ids)
                or (cited_sources & summary.observed_source_ids)
            )
            summary.missing_citations = not has_verified_citation
        else:
            summary.missing_citations = False

        # 3. Cek klaim angka dan dukungan klaim non-numerik per kalimat yang memuat sitasi
        unsupported_numbers: list[str] = []
        weak_claims: list[dict[str, Any]] = []
        claim_support_ratios: list[float] = []
        claim_support_checked = 0

        if has_accepted_or_abstain_rag and chunk_texts and (self.verify_numeric_claims or self.verify_claim_support):
            for sentence in _split_sentences(answer_text):
                tags_in_sentence = _CITATION_TAG_PATTERN.findall(sentence)
                if not tags_in_sentence:
                    continue
                sentence_body = _CITATION_TAG_PATTERN.sub("", sentence)
                # Abaikan nomor urut daftar markdown di awal baris/kalimat (mis. "3. Pemisahan...")
                sentence_body = re.sub(r"^\s*\d+[.)]\s+", "", sentence_body).strip()

                pool_parts: list[str] = []
                seen_pool_ids: set[str] = set()
                for src_part, chk_part in tags_in_sentence:
                    chk_key = chk_part.strip()
                    if chk_key in chunk_texts:
                        if chk_key not in seen_pool_ids:
                            seen_pool_ids.add(chk_key)
                            pool_parts.append(chunk_texts[chk_key])
                    else:
                        # Fallback bila model menyitir source_id yang sah namun chunk_id sedikit berbeda
                        for cid, ctext in chunk_texts.items():
                            if cid.startswith(src_part.strip()) and cid not in seen_pool_ids:
                                seen_pool_ids.add(cid)
                                pool_parts.append(ctext)

                cited_chunk_pool = " ".join(pool_parts)
                if not cited_chunk_pool.strip():
                    continue

                if self.verify_numeric_claims:
                    raw_numbers = _NUMBER_PATTERN.findall(sentence_body)
                    if raw_numbers:
                        allowed_nums = _normalize_number_tokens(cited_chunk_pool)
                        for num in raw_numbers:
                            num_forms = _normalize_number_tokens(num)
                            if not (num_forms & allowed_nums) and num not in unsupported_numbers:
                                unsupported_numbers.append(num)

                if self.verify_claim_support:
                    sentence_tokens = _extract_content_tokens(sentence_body)
                    if len(sentence_tokens) >= 3:
                        chunk_tokens = _extract_content_tokens(cited_chunk_pool)
                        ratio = len(sentence_tokens & chunk_tokens) / len(sentence_tokens)
                        claim_support_checked += 1
                        claim_support_ratios.append(ratio)
                        if ratio < CLAIM_SUPPORT_THRESHOLD:
                            weak_claims.append(
                                {
                                    "sentence": sentence_body[:200],
                                    "support_ratio": round(ratio, 4),
                                    "source_id": tags_in_sentence[0][0].strip(),
                                }
                            )

        summary.unsupported_numbers = unsupported_numbers
        summary.claim_support_checked = claim_support_checked
        summary.weak_claims = weak_claims
        summary.claim_support_ratios = claim_support_ratios
        summary.claims_fully_supported = None if claim_support_checked == 0 else (len(weak_claims) == 0)
        if not summary.rag_invoked:
            summary.grounding_verified = None
        else:
            summary.grounding_verified = (
                not summary.missing_citations
                and not summary.unverified_refs
                and not summary.unsupported_numbers
            )
        return summary

    def build_citation_repair_prompt(self, answer: str, steps: list[ThoughtStep]) -> str | None:
        """
        Memeriksa apakah jawaban membutuhkan 1x citation repair oleh model.
        Mengembalikan prompt perbaikan jika RAG dipakai (`accept`/`abstain`) tetapi
        sitasi hilang atau terdapat referensi tak terverifikasi; None jika sudah valid.
        """
        summary, citation_by_key, chunk_texts, _ = self._collect_rag_evidence(steps, self.rag_tool_name)
        if not summary.rag_invoked or not citation_by_key:
            return None
        if summary.rag_decisions and all(d == "reject" for d in summary.rag_decisions) and not summary.mcp_succeeded:
            return None

        self._audit_answer_text(answer or "", summary, citation_by_key, chunk_texts)
        if not summary.missing_citations and not summary.unverified_refs:
            return None

        summary.citation_repair_requested = True
        allowed_tag_lines: list[str] = []
        for item in citation_by_key.values():
            fallback_tag = f"[{item.get('source_id')} | {item.get('chunk_id')}]"
            tag = item.get("citation_tag") or fallback_tag
            allowed_tag_lines.append(f"- {tag}")
        allowed_tags = "\n".join(allowed_tag_lines)
        return (
            "[SISTEM — PERBAIKAN SITASI WAJIB]\n"
            "Jawaban Anda belum menyertakan tag sitasi terverifikasi atau mengandung referensi yang tidak ada "
            "di hasil observasi. Tulis ulang jawaban Anda dengan tetap mempertahankan isi yang akurat, "
            "dan HANYA gunakan tag sitasi resmi berikut pada setiap klaim dari dokumen:\n"
            f"{allowed_tags}\n"
            "Jangan mengarang sumber atau angka baru."
        )

    def post_answer_hook(self, answer: str, steps: list[ThoughtStep]) -> str:
        """Memvalidasi jawaban akhir agen terhadap bukti observasi RAG & MCP."""
        summary, citation_by_key, chunk_texts, latest_refusal_message = self._collect_rag_evidence(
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
            summary.grounding_verified = True
            self.last_audit = summary
            return latest_refusal_message or (
                "Maaf, pertanyaan tersebut berada di luar domain pengetahuan dan layanan "
                "operasional NutriNexa sehingga saya tidak dapat memberikan jawaban."
            )

        # 2. Audit sitasi & angka
        self._audit_answer_text(cleaned_answer, summary, citation_by_key, chunk_texts)

        warnings: list[str] = []
        if self.flag_unverified_citations and summary.unverified_refs:
            logger.warning("Terdeteksi sitasi tidak terverifikasi pada jawaban agen: %s", summary.unverified_refs)
            warnings.append(
                f"Referensi `{', '.join(summary.unverified_refs)}` tidak ditemukan dalam hasil observasi alat."
            )

        if summary.unsupported_numbers:
            logger.warning("Terdeteksi angka tanpa dukungan chunk tersitasi: %s", summary.unsupported_numbers)
            warnings.append(
                f"Angka `{', '.join(summary.unsupported_numbers)}` pada kalimat bersitasi tidak ditemukan di teks chunk yang dirujuk."
            )

        if summary.missing_citations:
            if self.auto_append_citations and citation_by_key:
                summary.appended_citations = True
                citation_lines = ["Sumber Terverifikasi (legacy auto-append):"]
                for item in citation_by_key.values():
                    tag = item.get("citation_tag") or f"[{item.get('source_id')} | {item.get('chunk_id')}]"
                    title = item.get("source_title") or item.get("source_id")
                    citation_lines.append(f"- {tag} — {title}")
                cleaned_answer = f"{cleaned_answer}\n\n" + "\n".join(citation_lines)
            else:
                warnings.append(
                    "Jawaban menggunakan bukti basis pengetahuan tetapi tidak menyertakan sitasi `[source_id | chunk_id]` yang terverifikasi."
                )

        if warnings:
            cleaned_answer = f"{cleaned_answer}\n\n[Peringatan Verifikasi: {' '.join(warnings)}]"

        # 3. Catatan kehati-hatian bila seluruh bukti RAG berada pada zona abstain
        if (
            summary.rag_decisions
            and all(d == "abstain" for d in summary.rag_decisions)
            and "keterbatasan" not in cleaned_answer.lower()
            and "klarifikasi" not in cleaned_answer.lower()
            and "tidak tersedia" not in cleaned_answer.lower()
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
    persist_directory: str | Path = DEFAULT_PERSIST_DIR,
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
    persist_directory: str | Path = DEFAULT_PERSIST_DIR,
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
    - HallucinationGuard (citation repair, verifikasi angka, & audit jawaban akhir)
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
        citation_repair_prompt_builder=active_guard.build_citation_repair_prompt,
        **agent_kwargs,
    )
