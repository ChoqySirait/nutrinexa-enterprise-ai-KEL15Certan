"""Unit tests untuk presenter jejak penalaran ReAct (`src/ui/presenters/trace.py`)."""

from __future__ import annotations

from src.ui.contracts import RunViewState, StepView, ToolCallView
from src.ui.presenters.trace import CSS, render_run_summary, render_trace_panel
from src.ui.texts import EMPTY_STATES


def test_render_trace_panel_empty_and_details_accordion() -> None:
    assert EMPTY_STATES["trace"] in render_trace_panel(None)
    assert EMPTY_STATES["trace"] in render_trace_panel(RunViewState(query="q"))

    state = RunViewState(
        query="Cek stok dan aturan",
        steps=[
            StepView(
                step_number=1,
                thought="Periksa katalog dulu.",
                action_name="list_food_catalog",
                action_source="mcp",
                observation_summary="status=ok, 10 bahan",
                latency_ms=45.2,
                finished=True,
            ),
            StepView(
                step_number=2,
                thought="Susun jawaban akhir.",
                action_name=None,
                action_source="internal",
                latency_ms=82.4,
                model_used="gemini-2.5-flash",
                finished=True,
            ),
        ],
        tool_calls=[
            ToolCallView(
                call_id="c1",
                tool_name="list_food_catalog",
                source="mcp",
                args={"limit": 10},
                step_number=1,
                status="ok",
            )
        ],
    )

    html_out = render_trace_panel(state)
    assert html_out.count("<details ") == 2
    assert html_out.count("<summary class='nx-trace-head'>") == 2
    assert "Langkah 1" in html_out
    assert "Langkah 2" in html_out
    assert "Thought" in html_out
    assert "nx-trace-stage-thought" in html_out
    assert "Action (mcp)" in html_out
    assert "nx-trace-stage-action" in html_out
    assert "Observation [OK]" in html_out
    assert "nx-trace-stage-obs" in html_out
    assert "FINAL_ANSWER" in html_out
    assert "gemini-2.5-flash" in html_out
    assert "&quot;limit&quot;: 10" in html_out
    # Langkah selesai pertama tertutup, langkah terakhir terbuka
    first_details, second_details = html_out.split("<details ", 2)[1:]
    assert not first_details.split(">", 1)[0].endswith(" open")
    assert " open" in second_details.split(">", 1)[0]
    assert ".nx-trace-accordion" in CSS


def test_render_trace_panel_self_correction_and_error_step() -> None:
    state = RunViewState(
        query="stok daging sapii",
        self_corrections=1,
        steps=[
            StepView(
                step_number=1,
                thought="Cek stok daging sapii.",
                action_name="check_inventory_stock",
                action_source="mcp",
                observation_summary="Bahan 'daging sapii' tidak ditemukan. Saran: Daging Sapi.",
                is_error=True,
                error_category="recoverable",
                latency_ms=25.0,
                finished=True,
            ),
            StepView(
                step_number=2,
                thought="Perbaiki nama bahan ke 'Daging Sapi' sesuai saran.",
                action_name="check_inventory_stock",
                action_source="mcp",
                observation_summary="Daging Sapi: stock_kg=0.0",
                is_self_correction=True,
                latency_ms=30.0,
                finished=True,
            ),
        ],
        tool_calls=[
            ToolCallView(
                call_id="c1",
                tool_name="check_inventory_stock",
                source="mcp",
                args={"item_name": "daging sapii"},
                step_number=1,
                status="recoverable",
                error_code="INVENTORY_ITEM_NOT_FOUND",
                error_category="recoverable",
            ),
            ToolCallView(
                call_id="c2",
                tool_name="check_inventory_stock",
                source="mcp",
                args={"item_name": "Daging Sapi"},
                step_number=2,
                status="ok",
            ),
        ],
    )

    html_out = render_trace_panel(state)
    assert "ERROR · recoverable" in html_out
    assert "INVENTORY_ITEM_NOT_FOUND" in html_out
    assert "Observation [ERROR] · recoverable" in html_out
    assert "SELF-CORRECTION" in html_out
    assert "Koreksi Diri:" in html_out
    assert "&quot;item_name&quot;: &quot;Daging Sapi&quot;" in html_out
    # Kedua langkah (error & self-correction) otomatis terbuka
    assert html_out.count(" open>") == 2


def test_render_run_summary_formats_all_metrics() -> None:
    assert render_run_summary(None) == ""
    state = RunViewState(
        query="q",
        steps=[StepView(step_number=1), StepView(step_number=2)],
        tool_calls=[ToolCallView(call_id="c1", tool_name="t", source="mcp")],
        self_corrections=1,
        time_to_first_token_ms=312.4,
        total_latency_ms=980.7,
        model_name="gemini-2.5-flash",
    )
    summary = render_run_summary(state)
    assert "2 langkah" in summary
    assert "1 panggilan alat" in summary
    assert "1 koreksi diri" in summary
    assert "TTFT 312 ms" in summary
    assert "Total 981 ms" in summary
    assert "Model gemini-2.5-flash" in summary


def test_trace_presenter_escapes_xss_payloads() -> None:
    state = RunViewState(
        query="q",
        model_name="<script>m</script>",
        steps=[
            StepView(
                step_number=1,
                thought="<script>alert('thought')</script>",
                action_name="<img src=x onerror=alert(1)>",
                action_source="<svg onload=alert(1)>",
                observation_summary="<details open ontoggle=alert(1)>obs</details>",
                is_error=True,
                error_category="<b>recoverable</b>",
                model_used="<script>model</script>",
                finished=True,
            )
        ],
        tool_calls=[
            ToolCallView(
                call_id="c1",
                tool_name="<img src=x onerror=alert(1)>",
                source="mcp",
                args={"query": "<script>alert('args')</script>"},
                step_number=1,
                error_code="<script>ERR</script>",
            )
        ],
    )

    panel = render_trace_panel(state)
    assert "<script>" not in panel
    assert "<img " not in panel
    assert "<svg " not in panel
    assert "ontoggle=" not in panel or "&lt;details open ontoggle=" in panel
    assert "&lt;script&gt;alert(&#x27;thought&#x27;)&lt;/script&gt;" in panel
    assert "&lt;script&gt;alert(&#x27;args&#x27;)&lt;/script&gt;" in panel
    assert "&lt;script&gt;ERR&lt;/script&gt;" in panel

    summary = render_run_summary(state)
    assert "<script>" not in summary
    assert "&lt;script&gt;m&lt;/script&gt;" in summary


def test_trace_panel_handles_failed_cancelled_rejected_and_postprocess() -> None:
    failed_empty = RunViewState(query="q", status="failed", error_message="<script>err</script>")
    failed_html = render_trace_panel(failed_empty)
    assert "GAGAL" in failed_html
    assert "<script>" not in failed_html
    assert "&lt;script&gt;err&lt;/script&gt;" in failed_html

    cancelled_empty = RunViewState(query="q", status="cancelled")
    assert "DIBATALKAN" in render_trace_panel(cancelled_empty)

    rejected_state = RunViewState(
        query="q",
        answer_replaced_reason="citation_repair",
        steps=[
            StepView(
                step_number=1,
                thought="Jalankan alat.",
                action_name="check_inventory_stock",
                action_source="mcp",
                observation_summary="Ditolak oleh pengguna.",
                is_error=True,
                error_category="terminal",
                finished=True,
            )
        ],
        tool_calls=[
            ToolCallView(
                call_id="c1",
                tool_name="check_inventory_stock",
                source="mcp",
                step_number=1,
                status="rejected",
            )
        ],
    )
    rejected_html = render_trace_panel(rejected_state)
    assert "DITOLAK PENGGUNA" in rejected_html
    assert "citation repair" in rejected_html
