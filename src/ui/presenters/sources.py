"""
Presenter sitasi grounding: penanda sitasi bernomor, lencana audit, dan panel sumber.

Pemilik: Yesika. Tanda tangan fungsi publik adalah kontrak dan tidak boleh diubah.
"""

from __future__ import annotations

import html
import re
from typing import Any

from src.ui.contracts import AuditView, RunViewState, SourceCard
from src.ui.formatting import format_percent, format_score
from src.ui.texts import EMPTY_STATES, document_type_label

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
  margin-top: 6px;
  padding: 3px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 500;
  background: var(--nx-primary-soft);
  color: var(--nx-primary);
  border: 1px solid var(--nx-border);
}

.nx-audit-ok {
  background: var(--nx-primary-soft);
  color: var(--nx-primary);
  border-color: rgba(16, 163, 127, 0.35);
}

.nx-audit-warn {
  background: var(--nx-amber-bg);
  color: var(--nx-amber-text);
  border-color: var(--nx-amber-border);
}

.nx-audit-err {
  background: var(--nx-danger-soft);
  color: var(--nx-danger-text);
  border-color: rgba(220, 76, 78, 0.35);
}

.nx-audit-neutral {
  background: var(--nx-surface-muted);
  color: var(--nx-muted);
  border-color: var(--nx-border);
}

details.nx-audit-details {
  display: block;
  margin-top: 6px;
}

details.nx-audit-details > summary.nx-audit {
  cursor: pointer;
  list-style: none;
  margin-top: 0;
}

details.nx-audit-details > summary.nx-audit::-webkit-details-marker {
  display: none;
}

.nx-weak-claims {
  margin: 6px 0 0 0;
  padding: 8px 12px 8px 24px;
  border-radius: 8px;
  border: 1px solid var(--nx-amber-border);
  background: var(--nx-amber-bg);
  color: var(--nx-text);
  font-size: 12px;
  line-height: 1.45;
}

.nx-weak-claims li + li {
  margin-top: 4px;
}

.nx-src-summary {
  font-size: 12px;
  font-weight: 500;
  color: var(--nx-muted);
  background: var(--nx-surface-muted);
  border: 1px solid var(--nx-border);
  border-radius: 8px;
  padding: 7px 10px;
  margin-bottom: 10px;
}

.nx-src-warn-box {
  background: var(--nx-danger-soft);
  border: 1px solid rgba(220, 76, 78, 0.35);
  color: var(--nx-danger-text);
  border-radius: 8px;
  padding: 8px 10px;
  margin-bottom: 10px;
  font-size: 12px;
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
  margin: 12px 0 6px 0;
}

.nx-src-card {
  scroll-margin-top: 12px;
  transition: border-color 0.2s ease, background-color 0.2s ease;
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
.nx-src-card .nx-code-inline {
  overflow-wrap: anywhere;
  word-break: break-word;
}

.nx-src-card:target {
  border-color: var(--nx-primary);
  background: var(--nx-primary-soft);
}

.nx-src-card-secondary {
  opacity: 0.94;
}

.nx-src-index {
  display: inline-block;
  padding: 1px 6px;
  border-radius: 6px;
  background: var(--nx-primary-soft);
  color: var(--nx-primary);
  font-weight: 600;
  font-size: 12px;
  margin-right: 5px;
}

.nx-src-abstain-note {
  margin-top: 4px;
  font-size: 12px;
  color: var(--nx-amber-text);
}

.nx-src-details {
  margin-top: 6px;
  font-size: 12px;
}

.nx-src-details > summary {
  cursor: pointer;
  color: var(--nx-muted);
  font-weight: 500;
  user-select: none;
}

.nx-src-details > summary:hover {
  color: var(--nx-text);
}

.nx-src-snippet {
  margin: 6px 0 0 0;
  padding: 6px 9px;
  border-left: 3px solid var(--nx-primary);
  background: var(--nx-surface-muted);
  border-radius: 0 6px 6px 0;
  font-size: 12px;
  color: var(--nx-text);
  line-height: 1.45;
  overflow-wrap: anywhere;
}

.nx-src-collapsible {
  margin-top: 10px;
}

.nx-src-collapsible > summary {
  cursor: pointer;
  font-size: 12px;
  font-weight: 600;
  color: var(--nx-muted);
  margin-bottom: 6px;
  user-select: none;
}

.nx-src-tech-body {
  margin-top: 5px;
  padding: 6px 8px;
  border-radius: 6px;
  background: var(--nx-surface-muted);
  border: 1px solid var(--nx-border);
  font-size: 12px;
  color: var(--nx-muted);
  line-height: 1.45;
  overflow-wrap: anywhere;
}
"""

CITATION_TAG_PATTERN = re.compile(r"\[\s*([A-Z0-9][A-Z0-9_-]*)\s*\|\s*([A-Za-z0-9_.:-]+)(?:\s*\|[^\]]*)?\]")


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
        sim = f" ({format_percent(card.similarity)})" if card.similarity is not None else ""
        tooltip = f"[{card.index}] {card.title}{sim} · {card.source_id}"
        return (
            f"<a href='#nx-src-{card.index}' class='nx-cite' "
            f"title='{html.escape(tooltip, quote=True)}'>[{card.index}]</a>"
        )

    return CITATION_TAG_PATTERN.sub(_replace, answer)


def _failure_reason(audit: AuditView) -> str:
    if audit.unverified_refs and audit.unsupported_numbers:
        return (
            f"{len(audit.unverified_refs)} sitasi tidak ditemukan "
            f"dan {len(audit.unsupported_numbers)} angka belum cocok"
        )
    if audit.unverified_refs:
        return f"{len(audit.unverified_refs)} sitasi tidak ditemukan di dokumen"
    if audit.unsupported_numbers:
        return f"{len(audit.unsupported_numbers)} angka tidak cocok dengan kutipan"
    return "klaim dokumen perlu sitasi terverifikasi"


def _format_audit_badge_parts(audit: AuditView, replaced_reason: str | None) -> tuple[str, str]:
    suffix = " · diperbaiki setelah verifikasi" if (audit.citation_repair or replaced_reason) else ""
    if audit.grounding_verified is True:
        if audit.weak_claims:
            n = len(audit.weak_claims)
            return "nx-audit nx-audit-warn", f"Sumber valid, {n} kalimat perlu dicek{suffix}"
        return "nx-audit nx-audit-ok", f"Sumber terverifikasi{suffix}"
    if audit.grounding_verified is False:
        reason = _failure_reason(audit)
        return "nx-audit nx-audit-err", f"Perlu dicek: {reason}{suffix}"
    return "nx-audit nx-audit-neutral", f"Berdasarkan data operasional{suffix}"


def render_audit_badge(state: RunViewState | None) -> str:
    """Lencana hasil verifikasi grounding di bawah jawaban (kosong bila audit belum selesai)."""
    if state is None or state.audit is None:
        return ""
    audit = state.audit
    variant_cls, text = _format_audit_badge_parts(audit, state.answer_replaced_reason)
    if audit.grounding_verified is True and audit.weak_claims:
        items: list[str] = []
        for claim in audit.weak_claims:
            sentence = html.escape(str(claim.get("sentence") or ""))
            ratio_raw = claim.get("support_ratio")
            ratio_str = format_percent(float(ratio_raw)) if isinstance(ratio_raw, int | float) else "-"
            source_id = html.escape(str(claim.get("source_id") or ""))
            src_part = f" ({source_id}, kecocokan kata {ratio_str})" if source_id else f" (kecocokan kata {ratio_str})"
            items.append(f"<li>{sentence}<span class='nx-card-meta'>{src_part}</span></li>")
        return (
            "<details class='nx-audit-details'>"
            f"<summary class='{variant_cls}'>{html.escape(text)}</summary>"
            f"<ul class='nx-weak-claims'>{''.join(items)}</ul>"
            "</details>"
        )
    return f"<span class='{variant_cls}'>{html.escape(text)}</span>"


def _render_source_card(card: SourceCard, *, anchor: bool) -> str:
    sim_label = f"Kecocokan {format_percent(card.similarity)}" if card.similarity is not None else "Tersedia"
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
    index_prefix = f"<span class='nx-src-index'>[{int(card.index)}]</span>" if anchor else ""

    doc_label = document_type_label(card.document_type, fallback="Dokumen")
    meta_line = html.escape(doc_label)
    if card.page_start is not None:
        meta_line += f" · halaman {int(card.page_start)}"

    abstain_note = (
        "<div class='nx-src-abstain-note'>Kecocokan di batas ambang, dijawab hati-hati.</div>"
        if norm_dec == "abstain"
        else ""
    )

    snippet_part = (
        "<details class='nx-src-details'>"
        "<summary>Lihat kutipan</summary>"
        f"<blockquote class='nx-src-snippet'>{html.escape(card.text_snippet)}</blockquote>"
        "</details>"
        if card.text_snippet
        else ""
    )

    score_str = format_score(card.similarity) if card.similarity is not None else "-"
    zone_str = html.escape(card.decision or "-")
    tech_part = (
        "<details class='nx-src-details'>"
        "<summary>Detail teknis</summary>"
        "<div class='nx-src-tech-body'>"
        f"<div>Dokumen: <span class='nx-code-inline'>{html.escape(card.source_id)}</span></div>"
        f"<div>Bagian: <span class='nx-code-inline'>{html.escape(card.chunk_id)}</span></div>"
        f"<div>Skor: {html.escape(score_str)} · Zona: {zone_str}</div>"
        "</div>"
        "</details>"
    )

    return (
        f"<div{id_attr} class='{card_cls}'>"
        f"<div class='nx-card-head'>"
        f"<span class='nx-card-title'>{index_prefix}{html.escape(card.title)}</span>"
        f"<span class='{sim_cls}'>{html.escape(sim_label)}</span>"
        f"</div>"
        f"{meter_html}"
        f"<div class='nx-card-meta'>{meta_line}</div>"
        f"{abstain_note}"
        f"{snippet_part}"
        f"{tech_part}"
        f"</div>"
    )


def _render_policy_card(ref: dict[str, Any]) -> str:
    key = html.escape(str(ref.get("policy_key") or "kebijakan"))
    raw_val = ref.get("value")
    val = html.escape(str(raw_val if raw_val is not None else "-"))
    unit = html.escape(str(ref.get("unit") or ""))
    val_badge = f"{val} {unit}".strip()
    raw_src_ref = str(ref.get("source_ref") or "-")
    src_ref = html.escape(raw_src_ref)
    is_sim = raw_src_ref.upper().startswith("SOP-")
    origin_note = "kebijakan simulasi tim" if is_sim else "kebijakan operasional"
    desc = str(ref.get("description") or "").strip()
    desc_part = f"<p class='nx-src-snippet'>{html.escape(desc)}</p>" if desc else ""
    return (
        "<div class='nx-card nx-src-card nx-src-policy-card'>"
        f"<div class='nx-card-head'><span class='nx-card-title'>{html.escape(origin_note)}</span>"
        f"<span class='nx-badge'>{val_badge}</span></div>"
        f"<div class='nx-card-meta'>Rujukan: {src_ref}</div>"
        f"{desc_part}"
        "<details class='nx-src-details'><summary>Detail teknis</summary>"
        f"<div class='nx-src-tech-body'>Kunci kebijakan: <span class='nx-code-inline'>{key}</span></div>"
        "</details>"
        "</div>"
    )


def render_sources_panel(state: RunViewState | None) -> str:
    """HTML panel sumber: ringkasan sitasi, kartu sumber, dokumen terambil, dan kebijakan operasional."""
    has_audit_warnings = bool(
        state is not None
        and state.audit is not None
        and (state.audit.unverified_refs or state.audit.unsupported_numbers)
    )
    if state is None or not (state.cited or state.retrieved_only or state.tool_references or has_audit_warnings):
        return f"<div class='nx-panel-empty'>{html.escape(EMPTY_STATES['sources'])}</div>"

    parts: list[str] = []
    total_docs = len(state.cited) + len(state.retrieved_only)
    if total_docs > 0:
        parts.append(
            f"<div class='nx-src-summary'>{len(state.cited)} sumber dikutip · {total_docs} diambil</div>"
        )
    elif state.tool_references:
        parts.append(
            f"<div class='nx-src-summary'>{len(state.tool_references)} kebijakan operasional dirujuk</div>"
        )

    if has_audit_warnings and state.audit is not None:
        warn_lines: list[str] = []
        if state.audit.unverified_refs:
            refs = ", ".join(html.escape(ref) for ref in state.audit.unverified_refs)
            warn_lines.append(f"<div>Sitasi tidak ditemukan di dokumen: <span class='nx-code-inline'>{refs}</span></div>")
        if state.audit.unsupported_numbers:
            nums = ", ".join(html.escape(str(num)) for num in state.audit.unsupported_numbers)
            warn_lines.append(f"<div>Angka tidak cocok dengan kutipan: <span class='nx-code-inline'>{nums}</span></div>")
        parts.append(f"<div class='nx-src-warn-box'>{''.join(warn_lines)}</div>")

    if state.cited:
        parts.append("<div class='nx-src-section'>Sumber dikutip</div>")
        ordered_cited = sorted(state.cited, key=lambda card: card.index)
        parts.extend(_render_source_card(card, anchor=True) for card in ordered_cited)

    if state.retrieved_only:
        cards_html = "".join(_render_source_card(card, anchor=False) for card in state.retrieved_only)
        parts.append(
            "<details class='nx-src-collapsible'>"
            f"<summary>Diambil tetapi tidak dikutip ({len(state.retrieved_only)})</summary>"
            f"{cards_html}"
            "</details>"
        )

    if state.tool_references:
        parts.append("<div class='nx-src-section'>Kebijakan operasional</div>")
        parts.extend(_render_policy_card(ref) for ref in state.tool_references)

    return "".join(parts)
