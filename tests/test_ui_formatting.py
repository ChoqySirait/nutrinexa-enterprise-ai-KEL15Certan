"""Unit tests untuk pemformat angka, kebersihan teks UI, dan larangan emoji/tanda pisah."""

from __future__ import annotations

import re

from src.ui import texts
from src.ui.contracts import (
    AuditView,
    HealthView,
    RunViewState,
    SourceCard,
    StepView,
    ToolCallView,
    UiSessionState,
)
from src.ui.formatting import format_duration_ms, format_percent, format_score
from src.ui.presenters.chat import build_chat_messages
from src.ui.presenters.sources import render_audit_badge, render_sources_panel
from src.ui.presenters.status import (
    render_health_banner,
    render_health_chips,
    render_tool_table,
)
from src.ui.presenters.trace import render_run_summary, render_trace_panel

_EMOJI_PATTERN = re.compile(
    "["
    "\U0001F300-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\u2600-\u26FF"
    "\u2700-\u27BF"
    "]"
)


def _iter_strings(obj: object) -> list[str]:
    if isinstance(obj, str):
        return [obj]
    if isinstance(obj, dict):
        items: list[str] = []
        for k, v in obj.items():
            items.extend(_iter_strings(k))
            items.extend(_iter_strings(v))
        return items
    if isinstance(obj, (list, tuple)):
        items = []
        for el in obj:
            items.extend(_iter_strings(el))
        return items
    return []


def test_formatting_percent_duration_and_score() -> None:
    assert format_percent(0.891) == "89%"
    assert format_percent(0.848) == "85%"
    assert format_duration_ms(40) == "0,04 detik"
    assert format_duration_ms(426) == "0,4 detik"
    assert format_duration_ms(1530) == "1,5 detik"
    assert format_duration_ms(65000) == "1 menit 5 detik"
    assert format_score(0.8912) == "0,891"


def test_texts_module_has_no_emoji_and_no_em_dash() -> None:
    for name in texts.__all__:
        val = getattr(texts, name)
        for s in _iter_strings(val):
            assert not _EMOJI_PATTERN.search(s), f"Emoji ditemukan di texts.{name}: {s!r}"
            assert "—" not in s, f"Tanda pisah panjang ditemukan di texts.{name}: {s!r}"


def test_presenter_outputs_have_no_emoji() -> None:
    health = HealthView(
        ready=True,
        model_selected="gemini-2.5-flash",
        models_rejected=[],
        chroma_chunk_count=51,
        ops_db_ready=True,
        mcp_tool_count=6,
        mcp_tool_names=["check_inventory_stock"],
        api_key_present=True,
        issues=[],
        fake_backend=True,
    )
    run = RunViewState(
        query="Apa aturan FEFO?",
        final_answer="Gunakan FEFO [SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000].",
        status="completed",
        terminated_reason="final_answer",
        model_name="gemini-2.5-flash",
        time_to_first_token_ms=426.0,
        total_latency_ms=1530.0,
        steps=[
            StepView(
                step_number=1,
                thought="Cari dokumen.",
                action_name="retrieve_knowledge_base",
                action_source="rag",
                observation_summary='{"status": "ok", "results": [{}]}',
                latency_ms=40.0,
                finished=True,
            )
        ],
        tool_calls=[
            ToolCallView(
                call_id="c1",
                tool_name="retrieve_knowledge_base",
                source="rag",
                status="ok",
                latency_ms=40.0,
            )
        ],
        cited=[
            SourceCard(
                index=1,
                source_id="SOP-INVENTORY-FEFO-2026",
                chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                title="SOP FEFO",
                document_type="team_authored_sop",
                similarity=0.8912,
                decision="accept",
                text_snippet="Prinsip FEFO.",
            )
        ],
        audit=AuditView(grounding_verified=True, verified_citations_count=1, claims_fully_supported=True),
    )
    session = UiSessionState(runs=[run])

    outputs = [
        render_audit_badge(run),
        render_sources_panel(run),
        render_trace_panel(run),
        render_run_summary(run),
        render_health_chips(health),
        render_health_banner(health),
        render_tool_table(run, health),
        *[str(m.get("content") or "") for m in build_chat_messages(session)],
        *[str((m.get("metadata") or {}).get("title") or "") for m in build_chat_messages(session)],
    ]
    for out in outputs:
        assert not _EMOJI_PATTERN.search(out), f"Emoji ditemukan pada output presenter: {out!r}"
