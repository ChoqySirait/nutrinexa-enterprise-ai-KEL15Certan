"""
Kontrak data bersama antara backend agen dan antarmuka Gradio NutriNexa.

Modul ini adalah satu-satunya sumber kebenaran untuk:
- nama event yang dikirim `NutriNexaAgentService.arun(on_event=...)`,
- bentuk payload event baru untuk streaming dan persetujuan alat,
- model tampilan (`RunViewState` dan turunannya) yang dibaca semua presenter,
- protokol layanan yang harus dipenuhi backend asli maupun layanan tiruan.

Presenter hanya membaca model tampilan; presenter tidak pernah membaca `AgentEvent`
mentah atau `AgentRunResult` secara langsung.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, Protocol, TypedDict
from uuid import uuid4

from src.agent_core import AgentRunResult
from src.agent_service import AgentEvent, ConversationSession, ServiceHealthStatus

__all__ = [
    "ANSWER_DELTA",
    "ANSWER_READY",
    "ANSWER_REPLACED",
    "APPROVAL_REQUESTED",
    "APPROVAL_RESOLVED",
    "AUDIT_FINISHED",
    "ELEM_IDS",
    "RUN_FINISHED",
    "RUN_STARTED",
    "SELF_CORRECTION",
    "STEP_FINISHED",
    "STEP_STARTED",
    "THOUGHT_DELTA",
    "TOOL_CALL_FINISHED",
    "TOOL_CALL_STARTED",
    "AgentServiceProtocol",
    "ApprovalHandler",
    "AuditView",
    "EventCallback",
    "HealthView",
    "RunStatus",
    "RunViewState",
    "SourceCard",
    "StepView",
    "ToolApprovalRequest",
    "ToolCallStatus",
    "ToolCallView",
    "UiSessionState",
    "UiSettings",
]

# ---------------------------------------------------------------------------
# Nama event
# ---------------------------------------------------------------------------
# Sudah dikirim backend M4.
RUN_STARTED = "run_started"
STEP_STARTED = "step_started"
STEP_FINISHED = "step_finished"
TOOL_CALL_STARTED = "tool_call_started"
TOOL_CALL_FINISHED = "tool_call_finished"
SELF_CORRECTION = "self_correction"
ANSWER_READY = "answer_ready"
AUDIT_FINISHED = "audit_finished"
RUN_FINISHED = "run_finished"

# Ditambahkan untuk M5 (streaming dan persetujuan alat).
THOUGHT_DELTA = "thought_delta"
ANSWER_DELTA = "answer_delta"
ANSWER_REPLACED = "answer_replaced"
APPROVAL_REQUESTED = "approval_requested"
APPROVAL_RESOLVED = "approval_resolved"


class ThoughtDeltaPayload(TypedDict):
    step_number: int
    text: str  # potongan teks pemikiran baru (inkremental)


class AnswerDeltaPayload(TypedDict):
    text: str  # potongan teks jawaban baru (inkremental)


class AnswerReplacedPayload(TypedDict):
    final_answer: str
    reason: Literal[
        "citation_repair",
        "verification_warning",
        "enforced_refusal",
        "step_limit",
        "ood_refusal",
        "max_steps_synthesis",
    ]


class ToolCallStartedPayload(TypedDict, total=False):
    call_id: str  # wajib dikirim backend M5; UI tetap toleran bila belum ada
    step_number: int
    tool_name: str
    source: str  # "mcp" | "rag"
    args: dict[str, Any]


class ToolCallFinishedPayload(TypedDict, total=False):
    call_id: str
    step_number: int
    tool_name: str
    source: str
    status: str | None  # "ok" | "error" | "abstain" | "out_of_domain" | ...
    error_code: str | None
    error_category: str | None  # "recoverable" | "terminal" | None
    latency_ms: float


class ApprovalRequestedPayload(TypedDict):
    call_id: str
    tool_name: str
    source: str
    args: dict[str, Any]


class ApprovalResolvedPayload(TypedDict):
    call_id: str
    approved: bool


# ---------------------------------------------------------------------------
# ID elemen UI (dipakai layout, CSS, dan skrip Playwright; jangan diganti namanya)
# ---------------------------------------------------------------------------
ELEM_IDS: dict[str, str] = {
    "health": "nx-health",
    "banner": "nx-banner",
    "recheck": "nx-recheck",
    "chatbot": "nx-chatbot",
    "input": "nx-input",
    "send": "nx-send-btn",
    "stop": "nx-stop",
    "regenerate": "nx-regenerate",
    "new_session": "nx-new-session",
    "examples": "nx-examples",
    "approval_panel": "nx-approval-panel",
    "approve": "nx-approve",
    "reject": "nx-reject",
    "tab_sources": "nx-tab-sources",
    "tab_trace": "nx-tab-trace",
    "tab_tools": "nx-tab-tools",
    "sources": "nx-sources",
    "trace": "nx-trace",
    "run_summary": "nx-run-summary",
    "tools": "nx-tools",
    "settings": "nx-settings",
    "theme_toggle": "nx-theme-toggle",
    "approval_toggle": "nx-approval-toggle",
    "trace_toggle": "nx-trace-toggle",
    "max_steps": "nx-max-steps",
}

# ---------------------------------------------------------------------------
# Persetujuan alat (human-in-the-loop)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class ToolApprovalRequest:
    """Permintaan persetujuan pengguna sebelum agen menjalankan satu alat."""

    call_id: str
    tool_name: str
    source: str
    args: dict[str, Any]


ApprovalHandler = Callable[[ToolApprovalRequest], Awaitable[bool]]
EventCallback = Callable[[AgentEvent], Any]


class AgentServiceProtocol(Protocol):
    """Antarmuka layanan yang dipakai UI. Dipenuhi `NutriNexaAgentService` dan layanan tiruan."""

    def warm_up(self) -> bool: ...

    async def ahealth_check(self, *, run_preflight: bool = True) -> ServiceHealthStatus: ...

    async def arun(
        self,
        query: str,
        *,
        session: ConversationSession | None = None,
        on_event: EventCallback | None = None,
        stream: bool = False,
        approval_handler: ApprovalHandler | None = None,
        max_steps: int | None = None,
    ) -> AgentRunResult: ...


# ---------------------------------------------------------------------------
# Model tampilan
# ---------------------------------------------------------------------------
ToolCallStatus = Literal["pending", "awaiting_approval", "ok", "recoverable", "terminal", "rejected", "error"]
RunStatus = Literal["running", "awaiting_approval", "completed", "cancelled", "failed"]


@dataclass
class ToolCallView:
    call_id: str
    tool_name: str
    source: str
    args: dict[str, Any] = field(default_factory=dict)
    step_number: int | None = None
    status: ToolCallStatus = "pending"
    error_code: str | None = None
    error_category: str | None = None
    latency_ms: float | None = None


@dataclass
class StepView:
    step_number: int
    thought: str = ""
    action_name: str | None = None
    action_source: str | None = None
    observation_summary: str = ""
    is_error: bool = False
    error_category: str | None = None
    is_self_correction: bool = False
    latency_ms: float | None = None
    model_used: str | None = None
    finished: bool = False


@dataclass
class SourceCard:
    index: int
    source_id: str
    chunk_id: str
    title: str
    document_type: str = ""
    page_start: int | None = None
    category: str = ""
    similarity: float | None = None
    decision: str = ""
    text_snippet: str = ""


@dataclass
class AuditView:
    grounding_verified: bool | None
    verified_citations_count: int = 0
    unverified_refs: list[str] = field(default_factory=list)
    unsupported_numbers: list[str] = field(default_factory=list)
    claim_support_checked: int = 0
    weak_claims: list[dict[str, Any]] = field(default_factory=list)
    claims_fully_supported: bool | None = None
    tool_references: list[str] = field(default_factory=list)
    citation_repair: bool = False


@dataclass
class RunViewState:
    """Seluruh keadaan satu giliran tanya-jawab yang ditampilkan UI."""

    query: str
    run_id: str = field(default_factory=lambda: uuid4().hex)
    started_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())
    status: RunStatus = "running"
    answer_draft: str = ""
    final_answer: str | None = None
    answer_replaced_reason: str | None = None
    steps: list[StepView] = field(default_factory=list)
    tool_calls: list[ToolCallView] = field(default_factory=list)
    cited: list[SourceCard] = field(default_factory=list)
    retrieved_only: list[SourceCard] = field(default_factory=list)
    tool_references: list[dict[str, Any]] = field(default_factory=list)
    audit: AuditView | None = None
    terminated_reason: str | None = None
    model_name: str | None = None
    total_latency_ms: float | None = None
    time_to_first_token_ms: float | None = None
    self_corrections: int = 0
    error_message: str | None = None
    history_checkpoint: int = 0  # panjang riwayat percakapan sebelum run ini (untuk "Ulangi jawaban")
    session_tool_counts: dict[str, int] = field(default_factory=dict)

    @property
    def display_answer(self) -> str:
        """Teks jawaban yang sedang ditampilkan: final bila ada, bila belum draf streaming."""
        return self.final_answer if self.final_answer is not None else self.answer_draft

    @property
    def is_finished(self) -> bool:
        return self.status in {"completed", "cancelled", "failed"}

    @property
    def pending_approvals(self) -> list[ToolCallView]:
        return [call for call in self.tool_calls if call.status == "awaiting_approval"]


@dataclass(frozen=True)
class HealthView:
    """Ringkasan kesiapan sistem untuk status chips di header."""

    ready: bool
    model_selected: str | None
    models_rejected: list[dict[str, str]]
    chroma_chunk_count: int
    ops_db_ready: bool
    mcp_tool_count: int
    mcp_tool_names: list[str]
    api_key_present: bool
    issues: list[str]
    fake_backend: bool = False

    @classmethod
    def from_status(cls, status: ServiceHealthStatus, *, fake_backend: bool = False) -> HealthView:
        return cls(
            ready=status.ready,
            model_selected=status.model_selected,
            models_rejected=list(status.models_rejected),
            chroma_chunk_count=status.chroma_chunk_count,
            ops_db_ready=status.ops_db_ready,
            mcp_tool_count=status.mcp_tool_count,
            mcp_tool_names=list(status.mcp_tool_names),
            api_key_present=status.api_key_present,
            issues=list(status.issues),
            fake_backend=fake_backend,
        )


@dataclass
class UiSettings:
    show_trace_in_chat: bool = True
    max_steps: int = 8
    require_tool_approval: bool = False


@dataclass
class UiSessionState:
    """Keadaan per sesi browser. Disimpan di `gr.State`, tidak pernah global."""

    session_id: str = field(default_factory=lambda: uuid4().hex)
    conversation: ConversationSession = field(default_factory=ConversationSession)
    runs: list[RunViewState] = field(default_factory=list)
    settings: UiSettings = field(default_factory=UiSettings)

    @property
    def last_run(self) -> RunViewState | None:
        return self.runs[-1] if self.runs else None

    def reset(self) -> None:
        """Memulai sesi baru: riwayat percakapan dan daftar run dikosongkan, pengaturan dipertahankan."""
        self.conversation.reset()
        self.runs.clear()

    def rollback_last_run(self) -> RunViewState | None:
        """Menghapus run terakhir dan mengembalikan riwayat percakapan ke titik sebelum run itu."""
        if not self.runs:
            return None
        run = self.runs.pop()
        del self.conversation.history[run.history_checkpoint :]
        return run
