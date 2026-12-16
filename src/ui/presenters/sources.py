"""
Presenter sitasi grounding: penanda sitasi bernomor, lencana audit, dan panel sumber.

Pemilik: Yesika. Tanda tangan fungsi publik adalah kontrak dan tidak boleh diubah.
"""

from __future__ import annotations

import html
import re

from src.ui.contracts import RunViewState, SourceCard
from src.ui.texts import AUDIT_LABELS, EMPTY_STATES

__all__ = ["CITATION_TAG_PATTERN", "CSS", "linkify_citations", "render_audit_badge", "render_sources_panel"]

CSS = """
.nx-cite {
  color: var(--nx-primary);
  font-weight: 600;
  text-decoration: none;
  padding: 0 2px;
}

.nx-cite:hover {
  text-decoration: underline;
}

.nx-audit {
  display: inline-block;
  margin-top: 4px;
  padding: 2px 9px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 500;
  background: var(--nx-primary-soft);
  color: var(--nx-primary);
  border: 1px solid var(--nx-border);
}

.nx-src-section {
  font-size: 12px;
  font-weight: 600;
  color: var(--nx-muted);
  margin: 10px 0 6px 0;
  text-transform: uppercase;
  letter-spacing: 0.03em;
}

.nx-src-snippet {
  margin: 6px 0 0 0;
  font-size: 12px;
  color: var(--nx-muted);
  line-height: 1.45;
}
"""

CITATION_TAG_PATTERN = re.compile(r"\[\s*([A-Z0-9][A-Z0-9-]*)\s*\|\s*([A-Za-z0-9_.-]+)\s*\]")


def linkify_citations(answer: str, cited: list[SourceCard], *, as_html: bool = True) -> str:
    """
    Mengganti tag `[source_id | chunk_id]` dengan penanda bernomor sesuai `SourceCard.index`.

    `as_html=True` menghasilkan penanda yang dapat diklik menuju kartu `#nx-src-{index}`;
    `as_html=False` menghasilkan teks biasa `[n]` (dipakai bila renderer menyaring HTML).
    """
    by_chunk = {card.chunk_id: card.index for card in cited}

    def _replace(match: re.Match[str]) -> str:
        index = by_chunk.get(match.group(2))
        if index is None:
            return match.group(0)
        return f"<a href='#nx-src-{index}' class='nx-cite'>[{index}]</a>" if as_html else f"[{index}]"

    return CITATION_TAG_PATTERN.sub(_replace, answer or "")


def render_audit_badge(state: RunViewState | None) -> str:
    """Lencana hasil verifikasi grounding di bawah jawaban (kosong bila audit belum selesai)."""
    if state is None or state.audit is None:
        return ""
    audit = state.audit
    label = AUDIT_LABELS[audit.grounding_verified]
    text = label.format(count=audit.verified_citations_count)
    if audit.citation_repair or state.answer_replaced_reason:
        text = f"{text} · {AUDIT_LABELS['repaired']}"
    return f"<span class='nx-audit'>{html.escape(text)}</span>"


def _render_source_card(card: SourceCard, *, anchor: bool) -> str:
    sim_label = f"{card.similarity * 100:.1f}%" if card.similarity is not None else "Tersedia"
    id_attr = f" id='nx-src-{card.index}'" if anchor else ""
    badge_cls = "nx-badge nx-badge-ok" if card.decision == "accept" else "nx-badge"
    cat_part = f" · {html.escape(card.category)}" if card.category else ""
    snippet_part = (
        f"<p class='nx-src-snippet'>{html.escape(card.text_snippet)}</p>"
        if card.text_snippet
        else ""
    )
    return (
        f"<div{id_attr} class='nx-card nx-src-card'>"
        f"<div class='nx-card-head'>"
        f"<span class='nx-card-title'>[{card.index}] {html.escape(card.title)}</span>"
        f"<span class='{badge_cls}'>{html.escape(sim_label)}</span>"
        f"</div>"
        f"<div class='nx-card-meta'>"
        f"<span class='nx-code-inline'>{html.escape(card.source_id)} | {html.escape(card.chunk_id)}</span>"
        f"{cat_part}"
        f"</div>"
        f"{snippet_part}"
        f"</div>"
    )


def render_sources_panel(state: RunViewState | None) -> str:
    """HTML panel sumber: kartu sitasi bernomor, sumber yang hanya diambil, dan rujukan kebijakan MCP."""
    if state is None or not (state.cited or state.retrieved_only or state.tool_references):
        return f"<div class='nx-panel-empty'>{html.escape(EMPTY_STATES['sources'])}</div>"

    parts: list[str] = []
    if state.cited:
        parts.append("<div class='nx-src-section'>Sumber Disitasi</div>")
        parts.extend(_render_source_card(card, anchor=True) for card in state.cited)

    if state.retrieved_only:
        parts.append("<div class='nx-src-section'>Dokumen Terambil Lainnya</div>")
        parts.extend(_render_source_card(card, anchor=False) for card in state.retrieved_only)

    if state.tool_references:
        parts.append("<div class='nx-src-section'>Rujukan Kebijakan Alat</div>")
        for ref in state.tool_references:
            key = html.escape(str(ref.get("policy_key") or "policy"))
            val = html.escape(str(ref.get("value") if ref.get("value") is not None else "-"))
            unit = html.escape(str(ref.get("unit") or ""))
            src_ref = html.escape(str(ref.get("source_ref") or "-"))
            parts.append(
                "<div class='nx-card nx-src-card'>"
                f"<div class='nx-card-head'><span class='nx-card-title'><span class='nx-code-inline'>{key}</span></span>"
                f"<span class='nx-badge'>{val} {unit}</span></div>"
                f"<div class='nx-card-meta'>Rujukan: {src_ref}</div>"
                "</div>"
            )

    return "".join(parts)
