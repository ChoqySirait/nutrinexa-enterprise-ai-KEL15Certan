"""
Presenter sitasi grounding: penanda sitasi bernomor, lencana audit, dan panel sumber.

Pemilik: Yesika. Tanda tangan fungsi publik adalah kontrak dan tidak boleh diubah.
"""

from __future__ import annotations

import html
import re
from typing import Any

from src.ui.contracts import AuditView, RunViewState, SourceCard
from src.ui.texts import AUDIT_LABELS, EMPTY_STATES

__all__ = ["CITATION_TAG_PATTERN", "CSS", "linkify_citations", "render_audit_badge", "render_sources_panel"]

CSS = """
.nx-cite {
  display: inline-block;
  color: var(--nx-primary);
  background: var(--nx-primary-soft);
  border: 1px solid var(--nx-border);
  border-radius: 6px;
  font-weight: 600;
  font-size: 0.85em;
  line-height: 1.3;
  text-decoration: none;
  padding: 0 5px;
  margin: 0 1px;
  transition: background-color 0.15s ease, border-color 0.15s ease;
}

.nx-cite:hover {
  border-color: var(--nx-primary);
  text-decoration: underline;
}

.nx-audit {
  display: inline-block;
  margin-top: 4px;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 500;
  background: var(--nx-primary-soft);
  color: var(--nx-primary);
  border: 1px solid var(--nx-border);
}

.nx-audit-ok {
  background: var(--nx-primary-soft);
  color: var(--nx-primary);
  border-color: var(--nx-primary);
}

.nx-audit-warn {
  background: var(--nx-amber-bg);
  color: var(--nx-amber-text);
  border-color: var(--nx-amber-border);
}

.nx-audit-neutral {
  background: var(--nx-surface-muted);
  color: var(--nx-muted);
  border-color: var(--nx-border);
}

.nx-src-audit-box {
  background: var(--nx-surface-muted);
  border: 1px solid var(--nx-border);
  border-radius: 10px;
  padding: 9px 11px;
  margin-bottom: 10px;
}

.nx-src-audit-ok {
  background: var(--nx-primary-soft);
  border-color: var(--nx-primary);
}

.nx-src-audit-warn {
  background: var(--nx-amber-bg);
  border-color: var(--nx-amber-border);
}

.nx-src-audit-detail {
  margin-top: 6px;
  font-size: 11.5px;
  color: var(--nx-muted);
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.nx-src-meter {
  width: 100%;
  height: 4px;
  border-radius: 999px;
  background: var(--nx-surface-muted);
  border: 1px solid var(--nx-border);
  overflow: hidden;
  margin: 6px 0 7px 0;
}

.nx-src-meter-fill {
  height: 100%;
  border-radius: 999px;
  background: var(--nx-primary);
}

.nx-src-meter-abstain {
  background: var(--nx-accent);
}

.nx-src-meter-reject {
  background: var(--nx-danger);
}

.nx-src-section {
  font-size: 12px;
  font-weight: 600;
  color: var(--nx-muted);
  margin: 10px 0 6px 0;
  text-transform: uppercase;
  letter-spacing: 0.03em;
}

.nx-src-card {
  scroll-margin-top: 12px;
  transition: border-color 0.2s ease, box-shadow 0.2s ease, background-color 0.2s ease;
}

.nx-src-card .nx-card-head {
  flex-wrap: wrap;
  align-items: flex-start;
}

.nx-src-card .nx-card-title {
  min-width: 0;
  flex: 1 1 160px;
  overflow-wrap: anywhere;
}

.nx-src-card .nx-card-meta,
.nx-src-card .nx-code-inline,
.nx-src-audit-box .nx-code-inline {
  overflow-wrap: anywhere;
  word-break: break-word;
}

.nx-src-card:target {
  border-color: var(--nx-primary);
  background: var(--nx-primary-soft);
  box-shadow: 0 0 0 2px var(--nx-primary-soft);
}

.nx-src-card-secondary {
  opacity: 0.92;
}

.nx-src-badges {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
  flex-shrink: 0;
}

.nx-src-index {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 6px;
  background: var(--nx-primary-soft);
  color: var(--nx-primary);
  font-weight: 600;
  font-size: 11.5px;
  margin-right: 4px;
}

.nx-src-snippet {
  margin: 7px 0 0 0;
  padding: 6px 9px;
  border-left: 3px solid var(--nx-primary);
  background: var(--nx-surface-muted);
  border-radius: 0 6px 6px 0;
  font-size: 12px;
  color: var(--nx-text);
  line-height: 1.45;
  overflow-wrap: anywhere;
}
"""

CITATION_TAG_PATTERN = re.compile(r"\[\s*([A-Z0-9][A-Z0-9_-]*)\s*\|\s*([A-Za-z0-9_.:-]+)(?:\s*\|[^\]]*)?\]")

_DECISION_BADGE_MAP: dict[str, tuple[str, str]] = {
    "accept": ("nx-badge nx-badge-ok", "Accept"),
    "abstain": ("nx-badge nx-badge-wait", "Abstain"),
    "reject": ("nx-badge nx-badge-err", "Reject"),
}


def linkify_citations(answer: str, cited: list[SourceCard], *, as_html: bool = True) -> str:
    """
    Mengganti tag `[source_id | chunk_id]` dengan penanda bernomor sesuai `SourceCard.index`.

    `as_html=True` menghasilkan penanda yang dapat diklik menuju kartu `#nx-src-{index}`;
    `as_html=False` menghasilkan teks biasa `[n]` (dipakai bila renderer menyaring HTML).
    """
    if not answer:
        return ""
    by_chunk = {card.chunk_id: card for card in cited if card.chunk_id}

    def _replace(match: re.Match[str]) -> str:
        card = by_chunk.get(match.group(2))
        if card is None:
            return match.group(0)
        if not as_html:
            return f"[{card.index}]"
        sim = f" ({card.similarity * 100:.1f}%)" if card.similarity is not None else ""
        tooltip = f"[{card.index}] {card.title}{sim} — {card.source_id}"
        return (
            f"<a href='#nx-src-{card.index}' class='nx-cite' "
            f"title='{html.escape(tooltip, quote=True)}'>[{card.index}]</a>"
        )

    return CITATION_TAG_PATTERN.sub(_replace, answer)


def _format_audit_text(audit: AuditView, replaced_reason: str | None) -> tuple[str, str]:
    if audit.grounding_verified is True:
        variant_cls = "nx-audit nx-audit-ok"
        parts = [f"✓ {AUDIT_LABELS[True].format(count=audit.verified_citations_count)}"]
    elif audit.grounding_verified is False:
        variant_cls = "nx-audit nx-audit-warn"
        parts = [f"⚠ {AUDIT_LABELS[False]}"]
        if audit.unverified_refs:
            parts.append(f"{len(audit.unverified_refs)} sitasi tak terverifikasi")
        if audit.unsupported_numbers:
            parts.append(f"{len(audit.unsupported_numbers)} angka tak terdukung")
    else:
        variant_cls = "nx-audit nx-audit-neutral"
        parts = [AUDIT_LABELS[None]]
        if audit.tool_references:
            parts.append(f"{len(audit.tool_references)} kebijakan MCP")

    if audit.citation_repair or replaced_reason == "citation_repair":
        parts.append(AUDIT_LABELS["repaired"])
    elif replaced_reason == "ood_refusal":
        parts.append("Penolakan aman di luar domain")
    elif replaced_reason == "verification_warning" and audit.grounding_verified is not False:
        parts.append("Peringatan verifikasi")

    return variant_cls, " · ".join(parts)


def render_audit_badge(state: RunViewState | None) -> str:
    """Lencana hasil verifikasi grounding di bawah jawaban (kosong bila audit belum selesai)."""
    if state is None or state.audit is None:
        return ""
    variant_cls, text = _format_audit_text(state.audit, state.answer_replaced_reason)
    return f"<span class='{variant_cls}'>{html.escape(text)}</span>"


def _render_audit_summary_box(state: RunViewState) -> str:
    audit = state.audit
    if audit is None:
        return ""

    badge_html = render_audit_badge(state)
    details: list[str] = []
    if audit.unverified_refs:
        refs = ", ".join(html.escape(ref) for ref in audit.unverified_refs)
        details.append(f"<div><b>Sitasi perlu dicek:</b> <span class='nx-code-inline'>{refs}</span></div>")
    if audit.unsupported_numbers:
        nums = ", ".join(html.escape(str(num)) for num in audit.unsupported_numbers)
        details.append(f"<div><b>Angka tidak ditemukan di chunk:</b> <span class='nx-code-inline'>{nums}</span></div>")
    if audit.tool_references:
        pols = ", ".join(html.escape(ref) for ref in audit.tool_references)
        details.append(f"<div><b>Kebijakan dirujuk:</b> {pols}</div>")

    detail_html = f"<div class='nx-src-audit-detail'>{''.join(details)}</div>" if details else ""
    box_cls = "nx-src-audit-box"
    if audit.grounding_verified is True:
        box_cls = "nx-src-audit-box nx-src-audit-ok"
    elif audit.grounding_verified is False:
        box_cls = "nx-src-audit-box nx-src-audit-warn"
    return f"<div class='{box_cls}'>{badge_html}{detail_html}</div>"


def _render_zone_badge(decision: str) -> str:
    norm = decision.strip().lower()
    if not norm:
        return ""
    cls, label = _DECISION_BADGE_MAP.get(norm, ("nx-badge", decision.strip()))
    return f"<span class='{cls}'>{html.escape(label)}</span>"


def _render_source_card(card: SourceCard, *, anchor: bool) -> str:
    sim_label = f"{card.similarity * 100:.1f}%" if card.similarity is not None else "Tersedia"
    norm_dec = card.decision.strip().lower()
    meter_html = ""
    if card.similarity is not None:
        pct = max(0.0, min(100.0, float(card.similarity) * 100.0))
        fill_mod = (
            " nx-src-meter-abstain"
            if norm_dec == "abstain"
            else (" nx-src-meter-reject" if norm_dec == "reject" else "")
        )
        meter_html = (
            "<div class='nx-src-meter' aria-hidden='true'>"
            f"<div class='nx-src-meter-fill{fill_mod}' style='width: {pct:.1f}%;'></div>"
            "</div>"
        )
    id_attr = f" id='nx-src-{int(card.index)}' tabindex='-1'" if anchor else ""
    card_cls = "nx-card nx-src-card" if anchor else "nx-card nx-src-card nx-src-card-secondary"
    sim_cls = "nx-badge nx-badge-ok" if norm_dec == "accept" else "nx-badge"
    zone_badge = _render_zone_badge(card.decision)
    cat_part = f" · {html.escape(card.category)}" if card.category else ""
    index_prefix = f"<span class='nx-src-index'>[{int(card.index)}]</span>" if anchor else ""
    snippet_part = (
        f"<blockquote class='nx-src-snippet'>{html.escape(card.text_snippet)}</blockquote>"
        if card.text_snippet
        else ""
    )
    return (
        f"<div{id_attr} class='{card_cls}'>"
        f"<div class='nx-card-head'>"
        f"<span class='nx-card-title'>{index_prefix}{html.escape(card.title)}</span>"
        f"<span class='nx-src-badges'>{zone_badge}<span class='{sim_cls}'>{html.escape(sim_label)}</span></span>"
        f"</div>"
        f"{meter_html}"
        f"<div class='nx-card-meta'>"
        f"<span class='nx-code-inline'>{html.escape(card.source_id)} | {html.escape(card.chunk_id)}</span>"
        f"{cat_part}"
        f"</div>"
        f"{snippet_part}"
        f"</div>"
    )


def _render_policy_card(ref: dict[str, Any]) -> str:
    key = html.escape(str(ref.get("policy_key") or "policy"))
    raw_val = ref.get("value")
    val = html.escape(str(raw_val if raw_val is not None else "-"))
    unit = html.escape(str(ref.get("unit") or ""))
    val_badge = f"{val} {unit}".strip()
    src_ref = html.escape(str(ref.get("source_ref") or "-"))
    desc = str(ref.get("description") or "").strip()
    desc_part = f"<p class='nx-src-snippet'>{html.escape(desc)}</p>" if desc else ""
    return (
        "<div class='nx-card nx-src-card nx-src-policy-card'>"
        f"<div class='nx-card-head'><span class='nx-card-title'><span class='nx-code-inline'>{key}</span></span>"
        f"<span class='nx-badge'>{val_badge}</span></div>"
        f"<div class='nx-card-meta'>Rujukan: {src_ref}</div>"
        f"{desc_part}"
        "</div>"
    )


def render_sources_panel(state: RunViewState | None) -> str:
    """HTML panel sumber: audit sitasi, kartu sitasi bernomor, dokumen terambil, dan rujukan kebijakan MCP."""
    has_audit_warnings = bool(
        state is not None
        and state.audit is not None
        and (state.audit.unverified_refs or state.audit.unsupported_numbers)
    )
    if state is None or not (state.cited or state.retrieved_only or state.tool_references or has_audit_warnings):
        return f"<div class='nx-panel-empty'>{html.escape(EMPTY_STATES['sources'])}</div>"

    parts: list[str] = []
    if state.audit is not None:
        parts.append(_render_audit_summary_box(state))

    if state.cited:
        parts.append("<div class='nx-src-section'>Sumber Disitasi</div>")
        ordered_cited = sorted(state.cited, key=lambda card: card.index)
        parts.extend(_render_source_card(card, anchor=True) for card in ordered_cited)

    if state.retrieved_only:
        parts.append("<div class='nx-src-section'>Dokumen Terambil Lainnya</div>")
        parts.extend(_render_source_card(card, anchor=False) for card in state.retrieved_only)

    if state.tool_references:
        parts.append("<div class='nx-src-section'>Rujukan Kebijakan Alat (MCP)</div>")
        parts.extend(_render_policy_card(ref) for ref in state.tool_references)

    return "".join(parts)
