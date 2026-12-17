"""
Lapisan Layanan Backend Tunggal Agen NutriNexa (Facade untuk CLI, Evaluasi, & Antarmuka).

Menyediakan satu pintu masuk terstandar (`NutriNexaAgentService` dan `build_grounded_agent`)
yang merakit preflight model Gemini, agen ReAct, klien FastMCP, alat RAG ChromaDB,
serta penjaga halusinasi (`HallucinationGuard`) tanpa duplikasi perakitan.

Contoh penggunaan singkat:
    from src.agent_service import ConversationSession, NutriNexaAgentService

    service = NutriNexaAgentService()
    service.warm_up()
    status = service.health_check()
    if status.ready:
        session = ConversationSession()
        result = service.run(
            "Bahan apa saja yang mendekati kedaluwarsa?",
            session=session,
            on_event=lambda ev: print(ev.type, ev.payload),
        )
"""

from __future__ import annotations

import asyncio
import inspect
import json
import logging
import os
import sqlite3
from collections.abc import Awaitable, Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import uuid4

if TYPE_CHECKING:
    from src.ui.contracts import ApprovalHandler

from fastmcp import Client

from src.agent_core import (
    AgentRunResult,
    ModelPreflightResult,
    NutriNexaReActAgent,
    ThoughtStep,
    aresolve_working_model,
    resolve_model_config_from_env,
)
from src.knowledge_base.retriever import SemanticRetriever
from src.knowledge_base.vector_store import ChromaVectorStore
from src.mcp_server import mcp as default_mcp_server
from src.operations_db import (
    DEFAULT_OPERATIONS_SQLITE_PATH,
    OperationsDBUnavailableError,
    get_readonly_connection,
)
from src.rag_knowledge_tool import (
    DEFAULT_ABSTAIN_UPPER_THRESHOLD,
    DEFAULT_PERSIST_DIR,
    DEFAULT_REJECT_THRESHOLD,
    RAG_GROUNDING_INSTRUCTIONS,
    GuardAuditSummary,
    HallucinationGuard,
    RAGKnowledgeTool,
    load_manifest_document_types,
)

__all__ = [
    "AgentEvent",
    "ConversationSession",
    "NutriNexaAgentService",
    "ServiceHealthStatus",
    "build_grounded_agent",
]

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class AgentEvent:
    """Representasi event terstruktur selama siklus eksekusi agen."""

    type: str
    payload: dict[str, Any] = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


@dataclass
class ConversationSession:
    """Menyimpan riwayat percakapan multi-turn secara terisolasi per sesi."""

    session_id: str = field(default_factory=lambda: uuid4().hex)
    history: list[Any] = field(default_factory=list)

    def reset(self) -> None:
        """Mengosongkan seluruh riwayat percakapan sesi."""
        self.history.clear()


@dataclass(frozen=True)
class ServiceHealthStatus:
    """Ringkasan kesiapan seluruh komponen backend agen NutriNexa."""

    chroma_chunk_count: int
    ops_db_ready: bool
    mcp_tool_count: int
    mcp_tool_names: list[str]
    model_selected: str | None
    models_rejected: list[dict[str, str]]
    api_key_present: bool
    ready: bool
    issues: list[str]


EventCallback = Callable[[AgentEvent], Any]


def _build_structured_sources(
    steps: list[ThoughtStep],
    audit: GuardAuditSummary | None,
    manifest_doc_types: dict[str, str] | None = None,
) -> dict[str, Any]:
    """
    Menyusun daftar sumber terstruktur dari seluruh langkah observasi RAG dan MCP:
    - `cited`: chunk RAG yang disitasi pada jawaban akhir.
    - `retrieved_only`: chunk RAG yang diambil tetapi tidak disitasi pada jawaban akhir.
    - `tool_references`: rujukan kebijakan operasional (`policy_applied`) dari alat MCP.
    """
    cited_chunks = audit.cited_chunk_ids if audit else set()
    cited_sources = audit.cited_source_ids if audit else set()
    doc_types = manifest_doc_types if manifest_doc_types is not None else load_manifest_document_types()

    seen_chunks: set[str] = set()
    cited_list: list[dict[str, Any]] = []
    retrieved_only_list: list[dict[str, Any]] = []

    seen_policy_keys: set[str] = set()
    tool_references: list[dict[str, Any]] = []

    for step in steps:
        obs = step.observation
        if not isinstance(obs, dict):
            continue

        if step.action_source == "rag" or step.action_name == "retrieve_knowledge_base":
            decision = str(obs.get("decision") or "")
            for item in obs.get("results") or []:
                if not isinstance(item, dict):
                    continue
                chunk_id = str(item.get("chunk_id") or "").strip()
                source_id = str(item.get("source_id") or "").strip()
                if not chunk_id or chunk_id in seen_chunks:
                    continue
                seen_chunks.add(chunk_id)

                raw_text = str(item.get("text") or "").strip()
                snippet = raw_text[:240] + "..." if len(raw_text) > 240 else raw_text
                is_cited = (chunk_id in cited_chunks) or (not cited_chunks and source_id in cited_sources)
                raw_page = item.get("page_start")
                page_start = int(raw_page) if isinstance(raw_page, (int, float)) else None
                doc_type = str(item.get("document_type") or doc_types.get(source_id, "") or "")

                entry: dict[str, Any] = {
                    "index": 0,
                    "source_id": source_id,
                    "chunk_id": chunk_id,
                    "title": str(item.get("source_title") or source_id),
                    "document_type": doc_type,
                    "page_start": page_start,
                    "category": str(item.get("category") or ""),
                    "similarity": item.get("similarity"),
                    "decision": decision,
                    "text_snippet": snippet,
                }
                if is_cited:
                    entry["index"] = len(cited_list) + 1
                    cited_list.append(entry)
                else:
                    entry["index"] = len(retrieved_only_list) + 1
                    retrieved_only_list.append(entry)

        elif step.action_source == "mcp" and not step.is_error:
            data_block = obs.get("data")
            if isinstance(data_block, dict):
                for pol in data_block.get("policy_applied") or []:
                    if not isinstance(pol, dict):
                        continue
                    pol_key = str(pol.get("policy_key") or "")
                    if pol_key and pol_key not in seen_policy_keys:
                        seen_policy_keys.add(pol_key)
                        tool_references.append(dict(pol))

    return {
        "cited": cited_list,
        "retrieved_only": retrieved_only_list,
        "tool_references": tool_references,
    }


def _build_grounding_audit_dict(
    result: AgentRunResult,
    audit: GuardAuditSummary | None,
) -> dict[str, Any]:
    """Menyusun ringkasan audit grounding per run untuk `result.metadata['grounding_audit']`."""
    verified_count = len(audit.cited_chunk_ids & audit.observed_chunk_ids) if audit else 0
    if result.terminated_reason in {"model_error", "internal_error"} or not (result.answer or "").strip():
        grounding_verified: bool | None = False
    elif audit is None or not audit.rag_invoked:
        grounding_verified = None
    else:
        grounding_verified = audit.grounding_verified

    ratios = list(audit.claim_support_ratios) if audit else []
    avg_ratio = round(sum(ratios) / len(ratios), 4) if ratios else None

    return {
        "grounding_verified": grounding_verified,
        "verified_citations_count": verified_count,
        "unverified_refs": list(audit.unverified_refs) if audit else [],
        "unsupported_numbers": list(audit.unsupported_numbers) if audit else [],
        "claim_support_checked": audit.claim_support_checked if audit else 0,
        "weak_claims": list(audit.weak_claims) if audit else [],
        "claims_fully_supported": audit.claims_fully_supported if audit else None,
        "avg_claim_support_ratio": avg_ratio,
        "tool_references": sorted(audit.cited_tool_references) if audit else [],
        "citation_repair": result.metadata.get("citation_repairs_count", 0) > 0,
    }


class NutriNexaAgentService:
    """
    Fasad tunggal backend agen NutriNexa untuk CLI, evaluasi, dan antarmuka pengguna.
    Menjamin pengecualian internal dari model, MCP, ChromaDB, maupun SQLite tidak
    bocor ke pemanggil.
    """

    def __init__(
        self,
        *,
        mcp_target: Any = None,
        persist_directory: str | Path = DEFAULT_PERSIST_DIR,
        collection_name: str = ChromaVectorStore.DEFAULT_COLLECTION_NAME,
        ops_db_path: str | Path = DEFAULT_OPERATIONS_SQLITE_PATH,
        model_name: str | None = None,
        fallback_models: Sequence[str] | None = None,
        api_key: str | None = None,
        genai_client: Any | None = None,
        retriever: SemanticRetriever | None = None,
        guard: HallucinationGuard | None = None,
        reject_threshold: float = DEFAULT_REJECT_THRESHOLD,
        abstain_upper_threshold: float = DEFAULT_ABSTAIN_UPPER_THRESHOLD,
        extra_instructions: str | None = None,
        max_steps: int = 8,
        temperature: float | None = None,
        thinking_budget: int | None = 1024,
        include_thoughts: bool = True,
    ) -> None:
        resolved_model, resolved_fallbacks = resolve_model_config_from_env(model_name, fallback_models)
        self.mcp_target = mcp_target if mcp_target is not None else default_mcp_server
        self.persist_directory = Path(persist_directory)
        self.collection_name = collection_name
        self.ops_db_path = Path(ops_db_path)
        self.model_name = resolved_model
        self.fallback_models = resolved_fallbacks
        self.api_key = api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
        self._genai_client = genai_client
        self.max_steps = max_steps
        self.temperature = temperature
        self.thinking_budget = thinking_budget
        self.include_thoughts = include_thoughts
        self.extra_instructions = extra_instructions

        self.rag_tool = RAGKnowledgeTool(
            retriever=retriever,
            persist_directory=self.persist_directory,
            collection_name=self.collection_name,
            reject_threshold=reject_threshold,
            abstain_upper_threshold=abstain_upper_threshold,
        )
        self.guard = guard or HallucinationGuard()
        self._preflight_result: ModelPreflightResult | None = None

    def warm_up(self) -> bool:
        """Memuat model embedding sekali di awal agar kueri pertama lebih responsif."""
        try:
            engine = getattr(self.rag_tool.retriever, "embedding_engine", None)
            if engine is not None and hasattr(engine, "load_model"):
                engine.load_model()
            return True
        except Exception:
            logger.exception("Gagal memuat model embedding saat warm_up")
            return False

    async def ahealth_check(self, *, run_preflight: bool = True) -> ServiceHealthStatus:
        """Memeriksa kesiapan ChromaDB, SQLite operasional, server FastMCP, dan model Gemini."""
        issues: list[str] = []
        api_key_present = bool(
            self.api_key or os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY") or self._genai_client is not None
        )
        if not api_key_present:
            issues.append("API key Gemini belum dikonfigurasi (`GEMINI_API_KEY`).")

        ops_db_ready = False
        try:
            conn = get_readonly_connection(self.ops_db_path)
            try:
                conn.execute("SELECT 1").fetchone()
                ops_db_ready = True
            finally:
                conn.close()
        except (OperationsDBUnavailableError, sqlite3.Error, OSError) as exc:
            issues.append(f"Database operasional SQLite belum siap: {exc}")

        chroma_chunk_count = 0
        try:
            chroma_chunk_count = int(self.rag_tool.retriever.vector_store.count())
            if chroma_chunk_count == 0:
                issues.append("Basis pengetahuan ChromaDB kosong (0 chunk).")
        except Exception as exc:  # noqa: BLE001 - tangkap error akses ChromaDB agar status terstruktur
            issues.append(f"ChromaDB gagal diakses: {exc}")

        mcp_tool_names: list[str] = []
        try:
            async with Client(self.mcp_target) as client:
                tools = await client.list_tools()
                mcp_tool_names = [str(t.name) for t in tools]
        except Exception as exc:  # noqa: BLE001 - tangkap error koneksi MCP
            issues.append(f"Server FastMCP gagal dijangkau: {exc}")

        model_selected: str | None = None
        models_rejected: list[dict[str, str]] = []
        if run_preflight:
            if self._preflight_result is None:
                self._preflight_result = await aresolve_working_model(
                    model_name=self.model_name,
                    fallback_models=self.fallback_models,
                    api_key=self.api_key,
                    genai_client=self._genai_client,
                )
            model_selected = self._preflight_result.selected_model
            models_rejected = list(self._preflight_result.rejected_models)
            if model_selected is None:
                issues.append("Tidak ada model Gemini yang tersedia saat preflight.")
        elif self._preflight_result is not None:
            model_selected = self._preflight_result.selected_model
            models_rejected = list(self._preflight_result.rejected_models)

        return ServiceHealthStatus(
            chroma_chunk_count=chroma_chunk_count,
            ops_db_ready=ops_db_ready,
            mcp_tool_count=len(mcp_tool_names),
            mcp_tool_names=mcp_tool_names,
            model_selected=model_selected,
            models_rejected=models_rejected,
            api_key_present=api_key_present,
            ready=len(issues) == 0,
            issues=issues,
        )

    def health_check(self, *, run_preflight: bool = True) -> ServiceHealthStatus:
        """Wrapper sinkron untuk `ahealth_check()`."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.ahealth_check(run_preflight=run_preflight))

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(asyncio.run, self.ahealth_check(run_preflight=run_preflight))
            return future.result()

    async def ensure_preflight(self) -> ModelPreflightResult:
        """Menjalankan preflight model sekali dan menyimpan hasilnya pada instance layanan."""
        if self._preflight_result is None:
            self._preflight_result = await aresolve_working_model(
                model_name=self.model_name,
                fallback_models=self.fallback_models,
                api_key=self.api_key,
                genai_client=self._genai_client,
            )
        return self._preflight_result

    def build_agent(
        self,
        *,
        active_model: str | None = None,
        guard: HallucinationGuard | None = None,
        max_steps: int | None = None,
        on_step: Callable[[ThoughtStep], None] | None = None,
        on_step_start: Callable[[int], Any] | None = None,
        on_tool_start: Callable[..., Any] | None = None,
        on_tool_finish: Callable[..., Any] | None = None,
        on_thought_delta: Callable[[int, str], Any] | None = None,
        on_answer_delta: Callable[[str], Any] | None = None,
        on_answer_replaced: Callable[[str, str], Any] | None = None,
        tool_approval_hook: Callable[[str, str, str, dict[str, Any]], Awaitable[bool]] | None = None,
    ) -> NutriNexaReActAgent:
        """Merakit instance `NutriNexaReActAgent` terhubung penuh ke MCP, RAG, dan HallucinationGuard."""
        active_guard = guard or self.guard
        rag_spec = self.rag_tool.to_local_tool_spec()

        combined_instructions = RAG_GROUNDING_INSTRUCTIONS
        if self.extra_instructions and self.extra_instructions.strip():
            combined_instructions = f"{RAG_GROUNDING_INSTRUCTIONS}\n\n{self.extra_instructions.strip()}"

        selected = active_model or (
            self._preflight_result.selected_model if self._preflight_result is not None else None
        ) or self.model_name
        effective_max_steps = self.max_steps if max_steps is None else max_steps

        return NutriNexaReActAgent(
            mcp_target=self.mcp_target,
            model_name=selected,
            fallback_models=self.fallback_models,
            api_key=self.api_key,
            genai_client=self._genai_client,
            extra_tools=[rag_spec],
            extra_instructions=combined_instructions,
            max_steps=effective_max_steps,
            temperature=self.temperature,
            thinking_budget=self.thinking_budget,
            include_thoughts=self.include_thoughts,
            on_step=on_step,
            on_step_start=on_step_start,
            on_tool_start=on_tool_start,
            on_tool_finish=on_tool_finish,
            on_thought_delta=on_thought_delta,
            on_answer_delta=on_answer_delta,
            on_answer_replaced=on_answer_replaced,
            tool_approval_hook=tool_approval_hook,
            post_observation_hook=active_guard.post_observation_hook,
            post_answer_hook=active_guard.post_answer_hook,
            citation_repair_prompt_builder=active_guard.build_citation_repair_prompt,
        )

    @staticmethod
    async def _emit_event(
        callback: EventCallback | None,
        event_type: str,
        payload: dict[str, Any],
    ) -> None:
        if callback is None:
            return
        event = AgentEvent(type=event_type, payload=payload)
        try:
            maybe_coro = callback(event)
            if inspect.isawaitable(maybe_coro):
                await maybe_coro
        except Exception as exc:  # noqa: BLE001 - kegagalan callback tidak boleh menghentikan eksekusi agen
            logger.warning("Callback `on_event` gagal pada event '%s': %s", event_type, exc)

    async def arun(
        self,
        query: str,
        *,
        session: ConversationSession | None = None,
        on_event: EventCallback | None = None,
        stream: bool = False,
        approval_handler: ApprovalHandler | None = None,
        max_steps: int | None = None,
        use_preflight: bool = True,
    ) -> AgentRunResult:
        """
        Menjalankan satu siklus kueri pengguna secara aman dengan dukungan sesi multi-turn,
        streaming token opsional, persetujuan alat opsional, dan hook event `on_event`.
        """
        await self._emit_event(
            on_event,
            "run_started",
            {
                "query": query,
                "session_id": session.session_id if session is not None else None,
            },
        )

        pending_tasks: set[asyncio.Task[Any]] = set()
        try:
            selected_model = self.model_name
            if use_preflight and self._genai_client is None:
                preflight = await self.ensure_preflight()
                if preflight.selected_model is None:
                    err_result = AgentRunResult(
                        query=query,
                        answer=(
                            "Layanan AI tidak tersedia saat ini karena tidak ada model Gemini yang "
                            "dapat dihubungi pada preflight."
                        ),
                        terminated_reason="model_error",
                        model_name=None,
                        model_requested=self.model_name,
                        metadata={
                            "model_preflight": preflight.to_dict(),
                            "models_used": [],
                            "grounding_audit": {
                                "grounding_verified": False,
                                "verified_citations_count": 0,
                                "unverified_refs": [],
                                "unsupported_numbers": [],
                                "claim_support_checked": 0,
                                "weak_claims": [],
                                "claims_fully_supported": None,
                                "avg_claim_support_ratio": None,
                                "tool_references": [],
                                "citation_repair": False,
                            },
                            "sources": {"cited": [], "retrieved_only": [], "tool_references": []},
                        },
                    )
                    await self._emit_event(
                        on_event,
                        "run_finished",
                        {
                            "terminated_reason": err_result.terminated_reason,
                            "total_latency_ms": err_result.total_latency_ms,
                            "model_name": err_result.model_name,
                        },
                    )
                    return err_result
                selected_model = preflight.selected_model

            active_guard = HallucinationGuard(
                rag_tool_name=self.guard.rag_tool_name,
                auto_append_citations=self.guard.auto_append_citations,
                strict_ood_refusal=self.guard.strict_ood_refusal,
                flag_unverified_citations=self.guard.flag_unverified_citations,
                verify_numeric_claims=self.guard.verify_numeric_claims,
                verify_claim_support=self.guard.verify_claim_support,
            )

            loop = asyncio.get_running_loop()

            def _schedule_event(event_type: str, payload: dict[str, Any]) -> None:
                if on_event is None:
                    return
                event = AgentEvent(type=event_type, payload=payload)
                try:
                    maybe_coro = on_event(event)
                    if inspect.isawaitable(maybe_coro):
                        task = loop.create_task(maybe_coro)
                        pending_tasks.add(task)
                        task.add_done_callback(pending_tasks.discard)
                except Exception as exc:  # noqa: BLE001 - isolasi galat callback
                    logger.warning("Callback `on_event` gagal pada event '%s': %s", event_type, exc)

            def _on_step(step: ThoughtStep) -> None:
                obs_summary: str | None = None
                if step.observation is not None:
                    raw_obs = json.dumps(step.observation, ensure_ascii=False)
                    obs_summary = raw_obs[:400] + "..." if len(raw_obs) > 400 else raw_obs
                err_cat = (
                    step.observation.get("error_category")
                    if isinstance(step.observation, dict)
                    else None
                )
                _schedule_event(
                    "step_finished",
                    {
                        "step_number": step.step_number,
                        "thought": step.thought,
                        "action_name": step.action_name,
                        "action_source": step.action_source,
                        "observation_summary": obs_summary,
                        "is_error": step.is_error,
                        "error_category": err_cat,
                        "is_self_correction": step.is_self_correction,
                        "latency_ms": round(step.latency_ms, 2),
                        "model_used": step.model_used,
                    },
                )
                if step.is_self_correction:
                    _schedule_event(
                        "self_correction",
                        {
                            "step_number": step.step_number,
                            "action_name": step.action_name,
                            "thought": step.thought,
                        },
                    )

            async def _on_step_start(step_idx: int) -> None:
                await self._emit_event(on_event, "step_started", {"step_number": step_idx})

            async def _on_tool_start(
                tool_name: str,
                source: str,
                args: dict[str, Any],
                call_id: str,
                step_number: int,
            ) -> None:
                await self._emit_event(
                    on_event,
                    "tool_call_started",
                    {
                        "call_id": call_id,
                        "step_number": step_number,
                        "tool_name": tool_name,
                        "source": source,
                        "args": dict(args),
                    },
                )

            async def _on_tool_finish(
                tool_name: str,
                source: str,
                obs: dict[str, Any],
                latency_ms: float,
                call_id: str,
                step_number: int,
            ) -> None:
                await self._emit_event(
                    on_event,
                    "tool_call_finished",
                    {
                        "call_id": call_id,
                        "step_number": step_number,
                        "tool_name": tool_name,
                        "source": source,
                        "status": obs.get("status"),
                        "error_code": obs.get("error_code"),
                        "error_category": obs.get("error_category"),
                        "latency_ms": round(latency_ms, 2),
                    },
                )

            async def _on_thought_delta(step_number: int, text: str) -> None:
                await self._emit_event(
                    on_event,
                    "thought_delta",
                    {"step_number": step_number, "text": text},
                )

            async def _on_answer_delta(text: str) -> None:
                await self._emit_event(
                    on_event,
                    "answer_delta",
                    {"text": text},
                )

            async def _on_answer_replaced(final_answer: str, reason: str) -> None:
                await self._emit_event(
                    on_event,
                    "answer_replaced",
                    {"final_answer": final_answer, "reason": reason},
                )

            tool_approval_hook = None
            if approval_handler is not None:

                async def _tool_approval_hook(
                    call_id: str,
                    tool_name: str,
                    source: str,
                    args: dict[str, Any],
                ) -> bool:
                    from src.ui.contracts import ToolApprovalRequest

                    req = ToolApprovalRequest(
                        call_id=call_id,
                        tool_name=tool_name,
                        source=source,
                        args=dict(args),
                    )
                    return bool(await approval_handler(req))

                tool_approval_hook = _tool_approval_hook

            agent = self.build_agent(
                active_model=selected_model,
                guard=active_guard,
                max_steps=max_steps,
                on_step=_on_step,
                on_step_start=_on_step_start if on_event is not None else None,
                on_tool_start=_on_tool_start if on_event is not None else None,
                on_tool_finish=_on_tool_finish if on_event is not None else None,
                on_thought_delta=_on_thought_delta if (stream and on_event is not None) else None,
                on_answer_delta=_on_answer_delta if (stream and on_event is not None) else None,
                on_answer_replaced=_on_answer_replaced if (stream and on_event is not None) else None,
                tool_approval_hook=tool_approval_hook,
            )
            history = list(session.history) if session is not None else None
            result = await agent.arun(query, conversation_history=history, stream=stream)

            if pending_tasks:
                await asyncio.gather(*list(pending_tasks), return_exceptions=True)

            audit = active_guard.last_audit
            grounding_audit = _build_grounding_audit_dict(result, audit)
            structured_sources = _build_structured_sources(result.steps, audit)

            result.metadata["grounding_audit"] = grounding_audit
            result.metadata["sources"] = structured_sources

            if session is not None and result.conversation_history:
                session.history = list(result.conversation_history)

            await self._emit_event(
                on_event,
                "answer_ready",
                {
                    "answer": result.answer,
                    "terminated_reason": result.terminated_reason,
                    "sources": structured_sources,
                },
            )
            await self._emit_event(on_event, "audit_finished", grounding_audit)
            await self._emit_event(
                on_event,
                "run_finished",
                {
                    "terminated_reason": result.terminated_reason,
                    "total_latency_ms": round(result.total_latency_ms, 2),
                    "model_name": result.model_name,
                },
            )
            return result
        except asyncio.CancelledError:
            for task in list(pending_tasks):
                if not task.done():
                    task.cancel()
            if pending_tasks:
                await asyncio.gather(*list(pending_tasks), return_exceptions=True)
            raise
        except Exception as exc:
            logger.exception("Kegagalan tidak terduga pada NutriNexaAgentService.arun")
            if pending_tasks:
                await asyncio.gather(*list(pending_tasks), return_exceptions=True)
            err_result = AgentRunResult(
                query=str(query or ""),
                answer="Maaf, terjadi gangguan internal saat memproses permintaan Anda. Silakan coba lagi.",
                terminated_reason="internal_error",
                model_name=None,
                model_requested=self.model_name,
                metadata={
                    "models_used": [],
                    "internal_error": str(exc),
                    "grounding_audit": {
                        "grounding_verified": False,
                        "verified_citations_count": 0,
                        "unverified_refs": [],
                        "unsupported_numbers": [],
                        "claim_support_checked": 0,
                        "weak_claims": [],
                        "claims_fully_supported": None,
                        "avg_claim_support_ratio": None,
                        "tool_references": [],
                        "citation_repair": False,
                    },
                    "sources": {"cited": [], "retrieved_only": [], "tool_references": []},
                },
            )
            await self._emit_event(
                on_event,
                "run_finished",
                {
                    "terminated_reason": err_result.terminated_reason,
                    "total_latency_ms": err_result.total_latency_ms,
                    "model_name": None,
                },
            )
            return err_result

    def run(
        self,
        query: str,
        *,
        session: ConversationSession | None = None,
        on_event: EventCallback | None = None,
        use_preflight: bool = True,
    ) -> AgentRunResult:
        """Wrapper sinkron untuk `arun()`."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(
                self.arun(
                    query,
                    session=session,
                    on_event=on_event,
                    use_preflight=use_preflight,
                )
            )

        with ThreadPoolExecutor(max_workers=1) as executor:
            future = executor.submit(
                asyncio.run,
                self.arun(
                    query,
                    session=session,
                    on_event=on_event,
                    use_preflight=use_preflight,
                ),
            )
            return future.result()


def build_grounded_agent(**kwargs: Any) -> NutriNexaAgentService:
    """Factory ringkas untuk membuat instance `NutriNexaAgentService` siap pakai."""
    return NutriNexaAgentService(**kwargs)
