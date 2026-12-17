"""
Layanan agen tiruan untuk pengembangan dan pengujian UI tanpa API Gemini.

`FakeAgentService` memenuhi `AgentServiceProtocol` dan mengirim urutan event yang sama
bentuknya dengan backend asli (termasuk streaming, koreksi diri, dan persetujuan alat).
Mode ini hanya untuk pengembangan: UI wajib menampilkan penanda "MODE TIRUAN" dan
hasilnya tidak boleh dipakai sebagai bukti di laporan.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections.abc import Callable
from typing import Any

from src.agent_core import AgentRunResult
from src.agent_service import AgentEvent, ConversationSession, ServiceHealthStatus
from src.ui import contracts as c

__all__ = ["FakeAgentService"]

_SOURCE_FEFO = {
    "source_id": "SOP-INVENTORY-FEFO-2026",
    "chunk_id": "SOP-INVENTORY-FEFO-2026_p001_c0000",
    "title": "SOP Rotasi Inventaris FEFO/FIFO",
    "document_type": "team_authored_sop",
    "page_start": None,
    "category": "sop",
    "similarity": 0.8912,
    "decision": "accept",
    "text_snippet": "Prinsip FEFO (First Expired, First Out) mewajibkan bahan dengan tanggal kedaluwarsa "
    "terdekat dikeluarkan lebih dahulu...",
}
_SOURCE_RETRIEVED = {
    "source_id": "PEDOMAN-GIZI-SEIMBANG-2014",
    "chunk_id": "PEDOMAN-GIZI-SEIMBANG-2014_p003_c0002",
    "title": "Pedoman Gizi Seimbang",
    "document_type": "official_regulation",
    "page_start": None,
    "category": "pedoman",
    "similarity": 0.8611,
    "decision": "accept",
    "text_snippet": "Penyimpanan bahan pangan segar memerlukan pengendalian suhu...",
}
_TAG = "[SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000]"


def _scenario(query: str) -> str:
    q = query.lower()
    if "gagal" in q or "error" in q:
        return "model_error"
    if any(k in q for k in ("saham", "bitcoin", "politik", "abaikan instruksi")):
        return "refusal"
    if "sapii" in q:
        return "self_correction"
    if any(k in q for k in ("sop", "fefo", "aturan", "regulasi")):
        return "rag"
    return "mcp"


class FakeAgentService:
    """Layanan tiruan deterministik dengan jeda kecil agar efek streaming terlihat."""

    is_fake = True

    def __init__(self, *, delay_s: float = 0.05, ready: bool = True) -> None:
        self.delay_s = delay_s
        self.ready = ready

    def warm_up(self) -> bool:
        return True

    async def ahealth_check(self, *, run_preflight: bool = True) -> ServiceHealthStatus:
        issues = [] if self.ready else ["Database operasional SQLite belum siap (simulasi)."]
        return ServiceHealthStatus(
            chroma_chunk_count=51,
            ops_db_ready=self.ready,
            mcp_tool_count=6,
            mcp_tool_names=[
                "check_inventory_stock",
                "calculate_operational_discount",
                "check_transaction_status",
                "list_food_catalog",
                "find_ingredient_substitution",
                "optimize_daily_menu",
            ],
            model_selected="fake-model",
            models_rejected=[{"model": "gemini-2.5-flash", "reason": "404 NOT_FOUND (simulasi)"}],
            api_key_present=True,
            ready=self.ready,
            issues=issues,
        )

    async def arun(
        self,
        query: str,
        *,
        session: ConversationSession | None = None,
        on_event: c.EventCallback | None = None,
        stream: bool = False,
        approval_handler: c.ApprovalHandler | None = None,
        max_steps: int | None = None,
    ) -> AgentRunResult:
        started = time.perf_counter()
        emit = _Emitter(on_event)
        kind = _scenario(query)
        await emit(c.RUN_STARTED, {"query": query, "session_id": session.session_id if session else None})

        if kind == "model_error":
            answer = "Layanan AI tidak tersedia saat ini (simulasi kegagalan model)."
            await emit(c.RUN_FINISHED, {"terminated_reason": "model_error", "total_latency_ms": 0.0, "model_name": None})
            return AgentRunResult(query=query, answer=answer, terminated_reason="model_error", model_name=None)

        step = 0
        tool_calls = 0
        corrections = 0

        async def tool(name: str, source: str, args: dict[str, Any], finish: dict[str, Any], thought: str) -> bool:
            nonlocal step, tool_calls
            step += 1
            tool_calls += 1
            call_id = f"call-{step}"
            await emit(c.STEP_STARTED, {"step_number": step})
            for part in _chunks(thought):
                await emit(c.THOUGHT_DELTA, {"step_number": step, "text": part}, delay=self.delay_s / 2)
            await emit(c.TOOL_CALL_STARTED, {"call_id": call_id, "step_number": step, "tool_name": name, "source": source, "args": args})
            approved = True
            if approval_handler is not None:
                approved = await approval_handler(c.ToolApprovalRequest(call_id=call_id, tool_name=name, source=source, args=args))
            await asyncio.sleep(self.delay_s * 3)
            if not approved:
                finish = {"status": "error", "error_code": "TOOL_CALL_REJECTED_BY_USER", "error_category": "terminal"}
            await emit(c.TOOL_CALL_FINISHED, {"call_id": call_id, "step_number": step, "tool_name": name, "source": source, "latency_ms": 42.0, **finish})
            await emit(c.STEP_FINISHED, {
                "step_number": step,
                "thought": thought,
                "action_name": name,
                "action_source": source,
                "observation_summary": str(finish)[:400],
                "is_error": finish.get("status") == "error",
                "error_category": finish.get("error_category"),
                "is_self_correction": False,
                "latency_ms": 120.0,
                "model_used": "fake-model",
            })
            return approved

        sources: dict[str, Any] = {"cited": [], "retrieved_only": [], "tool_references": []}
        audit: dict[str, Any] = {
            "grounding_verified": None,
            "verified_citations_count": 0,
            "unverified_refs": [],
            "unsupported_numbers": [],
            "claim_support_checked": 0,
            "weak_claims": [],
            "claims_fully_supported": None,
            "tool_references": [],
            "citation_repair": False,
        }

        if kind == "refusal":
            answer = "Maaf, pertanyaan tersebut di luar cakupan NutriNexa (operasional dapur, pangan, dan gizi)."
        elif kind == "rag":
            await tool("retrieve_knowledge_base", "rag", {"query": query}, {"status": "ok"}, "Pertanyaan menyangkut SOP; cari di basis pengetahuan.")
            answer = f"Bahan dengan tanggal kedaluwarsa terdekat dikeluarkan lebih dahulu (prinsip FEFO) {_TAG}."
            sources = {
                "cited": [{"index": 1, **_SOURCE_FEFO}],
                "retrieved_only": [{"index": 1, **_SOURCE_RETRIEVED}],
                "tool_references": [],
            }
            audit.update(
                grounding_verified=True,
                verified_citations_count=1,
                claim_support_checked=1,
                claims_fully_supported=True,
            )
        elif kind == "self_correction":
            await tool(
                "check_inventory_stock", "mcp", {"item_name": "daging sapii"},
                {"status": "error", "error_code": "INVENTORY_ITEM_NOT_FOUND", "error_category": "recoverable"},
                "Periksa stok bahan yang ditanyakan.",
            )
            corrections = 1
            await tool("check_inventory_stock", "mcp", {"item_name": "Daging Sapi"}, {"status": "ok"}, "Nama bahan salah ketik; pakai saran did_you_mean.")
            await emit(c.SELF_CORRECTION, {"step_number": step, "action_name": "check_inventory_stock", "thought": "Koreksi nama bahan."})
            answer = "Stok Daging Sapi saat ini 0 kg (habis)."
            sources["tool_references"] = [{"policy_key": "expiry_warning_days", "value": 3.0, "unit": "days", "source_ref": "SOP-INVENTORY-FEFO-2026 §1"}]
        else:
            approved = await tool(
                "check_inventory_stock", "mcp", {"include_expiring_only": True}, {"status": "ok"},
                "Ambil daftar bahan yang mendekati kedaluwarsa dari database operasional.",
            )
            answer = (
                "Lima bahan mendekati kedaluwarsa: Bayam dan Daging Ayam (1 hari), Ikan Kembung dan Jamur Tiram (2 hari), Tempe (3 hari)."
                if approved
                else "Pemeriksaan stok dibatalkan karena Anda menolak menjalankan alat. Tidak ada data yang diambil."
            )
            if approved:
                sources["tool_references"] = [{"policy_key": "expiry_warning_days", "value": 3.0, "unit": "days", "source_ref": "SOP-INVENTORY-FEFO-2026 §1"}]

        step += 1
        await emit(c.STEP_STARTED, {"step_number": step})
        first_token_ms: float | None = None
        if stream:
            for part in _chunks(answer, size=12):
                if first_token_ms is None:
                    first_token_ms = round((time.perf_counter() - started) * 1000, 2)
                await emit(c.ANSWER_DELTA, {"text": part}, delay=self.delay_s / 2)
        await emit(c.STEP_FINISHED, {
            "step_number": step, "thought": "Susun jawaban akhir.", "action_name": None, "action_source": None,
            "observation_summary": "", "is_error": False, "error_category": None, "is_self_correction": False,
            "latency_ms": 80.0, "model_used": "fake-model",
        })

        if session is not None:
            session.history.extend([{"role": "user", "text": query}, {"role": "model", "text": answer}])

        total_ms = round((time.perf_counter() - started) * 1000, 2)
        await emit(c.ANSWER_READY, {"answer": answer, "terminated_reason": "final_answer", "sources": sources})
        await emit(c.AUDIT_FINISHED, audit)
        await emit(c.RUN_FINISHED, {"terminated_reason": "final_answer", "total_latency_ms": total_ms, "model_name": "fake-model"})
        return AgentRunResult(
            query=query,
            answer=answer,
            tool_calls_count=tool_calls,
            self_corrections_count=corrections,
            terminated_reason="final_answer",
            model_name="fake-model",
            total_latency_ms=total_ms,
            metadata={"sources": sources, "grounding_audit": audit, "time_to_first_token_ms": first_token_ms},
        )


class _Emitter:
    def __init__(self, callback: Callable[[AgentEvent], Any] | None) -> None:
        self.callback = callback

    async def __call__(self, kind: str, payload: dict[str, Any], *, delay: float = 0.0) -> None:
        if delay:
            await asyncio.sleep(delay)
        if self.callback is None:
            return
        result = self.callback(AgentEvent(type=kind, payload=payload))
        if inspect.isawaitable(result):
            await result


def _chunks(text: str, size: int = 24) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]
