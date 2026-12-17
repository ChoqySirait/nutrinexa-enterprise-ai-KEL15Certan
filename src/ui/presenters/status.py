"""
Presenter status sistem dan status alat MCP.

Pemilik: Jaya. Tanda tangan fungsi publik adalah kontrak dan tidak boleh diubah.
"""

from __future__ import annotations

import html

from src.ui.contracts import HealthView, RunViewState
from src.ui.formatting import format_duration_ms
from src.ui.texts import (
    EMPTY_STATES,
    FAKE_BACKEND_BANNER,
    TOOL_STATUS_LABELS,
    error_message_for_code,
    tool_label,
)

__all__ = ["CSS", "render_health_banner", "render_health_chips", "render_tool_table"]

CSS = """
details.nx-health-details {
  position: relative;
  display: inline-block;
}

details.nx-health-details > summary.nx-status-chip {
  list-style: none;
  cursor: pointer;
  user-select: none;
}

details.nx-health-details > summary.nx-status-chip::-webkit-details-marker {
  display: none;
}

.nx-status-chip {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 5px 12px;
  border-radius: 18px;
  font-size: 12px;
  font-weight: 500;
  background: var(--nx-surface-muted);
  color: var(--nx-text);
  border: 1px solid var(--nx-border);
}

.nx-status-chip:hover {
  border-color: var(--nx-primary);
}

.nx-health-popover {
  position: absolute;
  right: 0;
  top: calc(100% + 6px);
  z-index: 40;
  min-width: 270px;
  max-width: min(340px, 90vw);
  background: var(--nx-surface);
  color: var(--nx-text);
  border: 1px solid var(--nx-border);
  border-radius: 12px;
  padding: 10px 12px;
  box-shadow: 0 8px 24px rgba(15, 41, 34, 0.12);
  font-size: 12px;
  line-height: 1.5;
}

.nx-health-row {
  display: flex;
  justify-content: space-between;
  gap: 10px;
  padding: 2px 0;
}

.nx-health-issues {
  margin: 8px 0 0 0;
  padding: 7px 10px 7px 22px;
  border-radius: 8px;
  background: var(--nx-amber-bg);
  color: var(--nx-amber-text);
  border: 1px solid var(--nx-amber-border);
}

.nx-dot-live,
.nx-dot-warn,
.nx-dot-dev {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  display: inline-block;
  flex-shrink: 0;
}

.nx-dot-live {
  background: var(--nx-success);
}

.nx-dot-warn {
  background: var(--nx-accent);
}

.nx-dot-dev {
  background: var(--nx-muted);
}

.nx-banner {
  background: var(--nx-amber-bg);
  color: var(--nx-amber-text);
  border: 1px solid var(--nx-amber-border);
  border-radius: 10px;
  padding: 7px 12px;
  margin: 0 0 8px 0;
  font-size: 12px;
  font-weight: 500;
}

.nx-banner-dev {
  background: var(--nx-surface-muted);
  color: var(--nx-muted);
  border-color: var(--nx-border);
  font-weight: 400;
}

.nx-tools-section {
  font-size: 12px;
  font-weight: 600;
  color: var(--nx-muted);
  margin: 12px 0 6px 0;
}

.nx-tool-status {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12px;
  font-weight: 500;
  color: var(--nx-text);
}

.nx-tool-tech {
  margin-top: 6px;
  font-size: 12px;
}

.nx-tool-tech > summary {
  cursor: pointer;
  color: var(--nx-muted);
  font-weight: 500;
  user-select: none;
}

@media (max-width: 900px) {
  .nx-health-popover {
    left: 0;
    right: auto;
  }
}
"""


def _status_icon_svg(status: str) -> str:
    """Ikon titik status 12 px seragam tanpa emoji."""
    if status == "ok":
        fill = "var(--nx-success)"
    elif status in {"pending", "awaiting_approval", "recoverable"}:
        fill = "var(--nx-accent)"
    else:
        fill = "var(--nx-danger)"
    return (
        "<svg width='12' height='12' viewBox='0 0 12 12' aria-hidden='true' style='flex-shrink:0;'>"
        f"<circle cx='6' cy='6' r='4.5' fill='{fill}'/></svg>"
    )


def render_health_chips(health: HealthView | None) -> str:
    """Pil status tunggal di header; klik untuk membuka rincian subsistem."""
    if health is None:
        return ""
    if health.fake_backend:
        dot_cls = "nx-dot-dev"
        pill_label = "Mode pengembangan"
    elif health.ready:
        dot_cls = "nx-dot-live"
        pill_label = "Sistem siap"
    else:
        dot_cls = "nx-dot-warn"
        pill_label = "Perlu perhatian"

    model_name = "Layanan simulasi" if health.fake_backend else (health.model_selected or "Belum tersedia")
    ops_label = "Siap" if health.ops_db_ready else "Belum siap"
    api_label = "Terpasang" if health.api_key_present else "Belum terpasang"

    issues_html = ""
    if health.issues:
        items = "".join(f"<li>{html.escape(issue)}</li>" for issue in health.issues)
        issues_html = (
            f"<ul class='nx-health-issues'>{items}</ul>"
            "<div class='nx-card-meta' style='margin-top:6px;'>"
            "Periksa pengaturan kunci API atau jalankan ulang pemeriksaan setelah memperbaiki komponen di atas."
            "</div>"
        )

    return (
        "<details class='nx-health-details'>"
        "<summary class='nx-status-chip'>"
        f"<span class='{dot_cls}' aria-hidden='true'></span>"
        f"<span>{html.escape(pill_label)}</span>"
        "</summary>"
        "<div class='nx-health-popover'>"
        f"<div class='nx-health-row'><span>Model aktif</span><b>{html.escape(model_name)}</b></div>"
        f"<div class='nx-health-row'><span>Dokumen</span><b>{int(health.chroma_chunk_count)} bagian dari 16 dokumen</b></div>"
        f"<div class='nx-health-row'><span>Database operasional</span><b>{html.escape(ops_label)}</b></div>"
        f"<div class='nx-health-row'><span>Alat operasional</span><b>{int(health.mcp_tool_count)} alat</b></div>"
        f"<div class='nx-health-row'><span>Kunci API</span><b>{html.escape(api_label)}</b></div>"
        f"{issues_html}"
        "</div>"
        "</details>"
    )


def render_health_banner(health: HealthView | None) -> str:
    """Banner tipis mode pengembangan atau peringatan kesiapan sistem; kosong bila siap."""
    if health is None:
        return ""
    blocks: list[str] = []
    if health.fake_backend:
        blocks.append(f"<p class='nx-banner nx-banner-dev'>{html.escape(FAKE_BACKEND_BANNER)}</p>")
    for issue in health.issues:
        blocks.append(f"<p class='nx-banner'>{html.escape(issue)}</p>")
    return "".join(blocks)


def render_tool_table(state: RunViewState | None, health: HealthView | None) -> str:
    """Tabel status alat pada run terakhir beserta daftar alat yang tersedia."""
    parts: list[str] = []
    if state is not None and state.tool_calls:
        parts.append("<div class='nx-tools-section'>Run terakhir</div>")
        for call in state.tool_calls:
            label = TOOL_STATUS_LABELS.get(call.status, call.status)
            src_label = "Basis pengetahuan" if call.source == "rag" else "Server MCP"
            meta_bits = [src_label]
            if call.latency_ms is not None:
                meta_bits.append(format_duration_ms(call.latency_ms))
            err_line = ""
            if call.error_code or call.status in {"rejected", "recoverable", "terminal", "error"}:
                code = call.error_code or ("TOOL_CALL_REJECTED_BY_USER" if call.status == "rejected" else None)
                err_line = f"<div class='nx-card-meta' style='margin-top:4px;'>{html.escape(error_message_for_code(code))}</div>"

            tech_bits = [f"Alat: <span class='nx-code-inline'>{html.escape(call.tool_name)}</span>"]
            if call.error_code:
                tech_bits.append(f"Kode: <span class='nx-code-inline'>{html.escape(call.error_code)}</span>")

            parts.append(
                "<div class='nx-card nx-tools-card'>"
                "<div class='nx-card-head'>"
                f"<span class='nx-card-title' title='{html.escape(call.tool_name, quote=True)}'>{html.escape(tool_label(call.tool_name))}</span>"
                f"<span class='nx-tool-status'>{_status_icon_svg(call.status)}<span>{html.escape(label)}</span></span>"
                "</div>"
                f"<div class='nx-card-meta'>{' · '.join(html.escape(bit) for bit in meta_bits)}</div>"
                f"{err_line}"
                "<details class='nx-tool-tech'><summary>Detail teknis</summary>"
                f"<div class='nx-card-meta' style='margin-top:4px;'>{' · '.join(tech_bits)}</div>"
                "</details>"
                "</div>"
            )
    else:
        parts.append(f"<div class='nx-panel-empty'>{html.escape(EMPTY_STATES['tools'])}</div>")

    available_names: list[str] = list(health.mcp_tool_names) if (health and health.mcp_tool_names) else []
    if available_names and "retrieve_knowledge_base" not in available_names:
        available_names.append("retrieve_knowledge_base")

    if available_names:
        session_counts = state.session_tool_counts if state is not None else {}
        if not session_counts and state is not None and state.tool_calls:
            session_counts = {}
            for call in state.tool_calls:
                session_counts[call.tool_name] = session_counts.get(call.tool_name, 0) + 1

        parts.append("<div class='nx-tools-section'>Alat tersedia</div>")
        for tool_name in available_names:
            count = int(session_counts.get(tool_name, 0))
            count_text = f"Dipanggil {count} kali" if count > 0 else "Belum dipanggil"
            parts.append(
                "<div class='nx-card nx-tools-card'>"
                "<div class='nx-card-head'>"
                f"<span class='nx-card-title' title='{html.escape(tool_name, quote=True)}'>{html.escape(tool_label(tool_name))}</span>"
                f"<span class='nx-badge'>{html.escape(count_text)}</span>"
                "</div>"
                "</div>"
            )

    return "".join(parts)
