"""Unit tests untuk presenter status sistem dan alat MCP (`src/ui/presenters/status.py`)."""

from __future__ import annotations

from src.ui.contracts import HealthView, RunViewState, ToolCallView
from src.ui.presenters.status import (
    CSS,
    render_health_banner,
    render_health_chips,
    render_tool_table,
)
from src.ui.texts import (
    EMPTY_STATES,
    ERROR_MESSAGES,
    FAKE_BACKEND_BANNER,
    TOOL_LABELS,
    TOOL_STATUS_LABELS,
)


def _make_health(
    *,
    ready: bool = True,
    fake_backend: bool = False,
    ops_db_ready: bool = True,
    api_key_present: bool = True,
    model_selected: str | None = "gemini-2.5-flash",
    issues: list[str] | None = None,
    mcp_tool_names: list[str] | None = None,
) -> HealthView:
    names = (
        mcp_tool_names
        if mcp_tool_names is not None
        else ["check_inventory_stock", "find_ingredient_substitution"]
    )
    return HealthView(
        ready=ready,
        model_selected=model_selected,
        models_rejected=[],
        chroma_chunk_count=51,
        ops_db_ready=ops_db_ready,
        mcp_tool_count=len(names),
        mcp_tool_names=names,
        api_key_present=api_key_present,
        issues=issues or [],
        fake_backend=fake_backend,
    )


def test_render_health_chips_variants_and_xss_escape() -> None:
    assert render_health_chips(None) == ""

    live_html = render_health_chips(_make_health(ready=True, api_key_present=True))
    assert "nx-dot-live" in live_html
    assert "Sistem siap" in live_html
    assert "gemini-2.5-flash" in live_html
    assert "51 bagian dari 16 dokumen" in live_html
    assert "2 alat" in live_html

    dev_html = render_health_chips(_make_health(ready=True, fake_backend=True))
    assert "nx-dot-dev" in dev_html
    assert "Mode pengembangan" in dev_html

    warn_html = render_health_chips(
        _make_health(
            ready=False,
            ops_db_ready=False,
            api_key_present=False,
            model_selected="<script>alert(1)</script>",
            issues=["Database belum siap"],
        )
    )
    assert "nx-dot-warn" in warn_html
    assert "Perlu perhatian" in warn_html
    assert "Belum siap" in warn_html
    assert "Belum terpasang" in warn_html
    assert "<script>" not in warn_html
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in warn_html


def test_render_health_banner_variants() -> None:
    assert render_health_banner(None) == ""
    assert render_health_banner(_make_health(ready=True, fake_backend=False, issues=[])) == ""

    fake_html = render_health_banner(_make_health(fake_backend=True, issues=["ChromaDB kosong"]))
    assert FAKE_BACKEND_BANNER in fake_html
    assert "nx-banner-dev" in fake_html
    assert "ChromaDB kosong" in fake_html
    assert fake_html.count("nx-banner") >= 2

    xss_html = render_health_banner(_make_health(issues=["<img src=x onerror=alert(1)>"]))
    assert "<img " not in xss_html
    assert "&lt;img src=x onerror=alert(1)&gt;" in xss_html


def test_render_tool_table_empty_statuses_and_registered_tools() -> None:
    empty_html = render_tool_table(None, None)
    assert EMPTY_STATES["tools"] in empty_html

    health = _make_health(mcp_tool_names=["check_inventory_stock", "optimize_daily_menu"])
    only_registered = render_tool_table(RunViewState(query="halo"), health)
    assert EMPTY_STATES["tools"] in only_registered
    assert "Alat tersedia" in only_registered
    assert TOOL_LABELS["check_inventory_stock"] in only_registered
    assert TOOL_LABELS["optimize_daily_menu"] in only_registered
    assert TOOL_LABELS["retrieve_knowledge_base"] in only_registered
    assert "Belum dipanggil" in only_registered

    state = RunViewState(
        query="cek",
        session_tool_counts={"check_inventory_stock": 2},
        tool_calls=[
            ToolCallView(
                call_id="c1",
                tool_name="check_inventory_stock",
                source="mcp",
                status="ok",
                latency_ms=42.3,
            ),
            ToolCallView(
                call_id="c2",
                tool_name="retrieve_knowledge_base",
                source="rag",
                status="awaiting_approval",
            ),
            ToolCallView(
                call_id="c3",
                tool_name="<bad_tool>",
                source="mcp",
                status="terminal",
                error_code="TRANSACTION_NOT_FOUND",
                latency_ms=11.0,
            ),
        ],
    )
    table_html = render_tool_table(state, health)
    assert "Run terakhir" in table_html
    assert TOOL_STATUS_LABELS["ok"] in table_html
    assert TOOL_STATUS_LABELS["awaiting_approval"] in table_html
    assert TOOL_STATUS_LABELS["terminal"] in table_html
    assert "Server MCP" in table_html
    assert "Basis pengetahuan" in table_html
    assert "0,04 detik" in table_html
    assert ERROR_MESSAGES["TRANSACTION_NOT_FOUND"] in table_html
    assert "Dipanggil 2 kali" in table_html
    assert "<bad_tool>" not in table_html
    assert "&lt;bad_tool&gt;" in table_html
    assert ".nx-status-chip" in CSS
    assert ".nx-banner" in CSS
