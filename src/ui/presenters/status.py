"""
Presenter status sistem dan status alat MCP.

Pemilik: Jaya. Tanda tangan fungsi publik adalah kontrak dan tidak boleh diubah.
"""

from __future__ import annotations

import html

from src.ui.contracts import HealthView, RunViewState
from src.ui.texts import EMPTY_STATES, FAKE_BACKEND_BANNER, TOOL_STATUS_LABELS

__all__ = ["CSS", "render_health_banner", "render_health_chips", "render_tool_table"]

CSS = """
.nx-status-chip {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 11px;
  border-radius: 18px;
  font-size: 12px;
  font-weight: 500;
  background: var(--nx-surface-muted);
  color: var(--nx-text);
  border: 1px solid var(--nx-border);
}

.nx-dot-live,
.nx-dot-warn,
.nx-dot-err {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
}

.nx-dot-live {
  background: var(--nx-success);
}

.nx-dot-warn {
  background: var(--nx-accent);
}

.nx-dot-err {
  background: var(--nx-danger);
}

.nx-banner {
  background: var(--nx-amber-bg);
  color: var(--nx-amber-text);
  border: 1px solid var(--nx-accent);
  border-radius: 10px;
  padding: 8px 12px;
  margin: 0 0 6px 0;
  font-size: 12.5px;
  font-weight: 500;
}

.nx-tools-section {
  font-size: 12px;
  font-weight: 600;
  color: var(--nx-muted);
  margin: 10px 0 6px 0;
  text-transform: uppercase;
  letter-spacing: 0.03em;
}
"""


def render_health_chips(health: HealthView | None) -> str:
    """Baris status di header: model, ChromaDB, SQLite, server MCP, API key."""
    if health is None:
        return ""
    if health.fake_backend:
        dot_cls = "nx-dot-warn"
    elif health.ready:
        dot_cls = "nx-dot-live"
    else:
        dot_cls = "nx-dot-err"

    ops_label = "SQLite OK" if health.ops_db_ready else "SQLite belum siap"
    api_label = "API Key OK" if health.api_key_present else "API Key belum ada"
    summary = (
        f"Model: {health.model_selected or '-'} · "
        f"ChromaDB: {health.chroma_chunk_count} chunk · "
        f"{ops_label} · "
        f"MCP: {health.mcp_tool_count} alat · "
        f"{api_label}"
    )
    return (
        "<span class='nx-status-chip'>"
        f"<span class='{dot_cls}'></span>"
        f"<span>{html.escape(summary)}</span>"
        "</span>"
    )


def render_health_banner(health: HealthView | None) -> str:
    """Banner peringatan bila sistem belum siap atau berjalan dengan layanan tiruan; kosong bila normal."""
    if health is None:
        return ""
    messages = list(health.issues)
    if health.fake_backend:
        messages.insert(0, FAKE_BACKEND_BANNER)
    return "".join(f"<p class='nx-banner'>{html.escape(m)}</p>" for m in messages)


def render_tool_table(state: RunViewState | None, health: HealthView | None) -> str:
    """Status panggilan alat pada run terakhir beserta daftar alat MCP terdaftar."""
    parts: list[str] = []
    if state is not None and state.tool_calls:
        parts.append("<div class='nx-tools-section'>Panggilan Alat Run Terakhir</div>")
        for call in state.tool_calls:
            label = TOOL_STATUS_LABELS.get(call.status, call.status)
            if call.status == "ok":
                badge_cls = "nx-badge nx-badge-ok"
            elif call.status in {"pending", "awaiting_approval", "recoverable"}:
                badge_cls = "nx-badge nx-badge-wait"
            else:
                badge_cls = "nx-badge nx-badge-err"

            meta_bits = [html.escape(call.source or "mcp")]
            if call.latency_ms is not None:
                meta_bits.append(f"{call.latency_ms:.0f} ms")
            if call.error_code:
                meta_bits.append(html.escape(call.error_code))

            parts.append(
                "<div class='nx-card nx-tools-card'>"
                "<div class='nx-card-head'>"
                f"<span class='nx-card-title'><span class='nx-code-inline'>{html.escape(call.tool_name)}</span></span>"
                f"<span class='{badge_cls}'>{html.escape(label)}</span>"
                "</div>"
                f"<div class='nx-card-meta'>{' · '.join(meta_bits)}</div>"
                "</div>"
            )
    else:
        parts.append(f"<div class='nx-panel-empty'>{html.escape(EMPTY_STATES['tools'])}</div>")

    if health is not None and health.mcp_tool_names:
        parts.append("<div class='nx-tools-section'>Alat MCP Terdaftar</div>")
        for tool_name in health.mcp_tool_names:
            parts.append(
                "<div class='nx-card nx-tools-card'>"
                "<div class='nx-card-head'>"
                f"<span class='nx-card-title'><span class='nx-code-inline'>{html.escape(tool_name)}</span></span>"
                "<span class='nx-badge'>Terdaftar</span>"
                "</div>"
                "</div>"
            )

    return "".join(parts)
