"""
Presenter jejak penalaran ReAct: satu kartu per langkah dan ringkasan run.

Pemilik: Yesika. Tanda tangan fungsi publik adalah kontrak dan tidak boleh diubah.
"""

from __future__ import annotations

import html

from src.ui.contracts import RunViewState
from src.ui.texts import EMPTY_STATES

__all__ = ["CSS", "render_run_summary", "render_trace_panel"]

CSS = """
.nx-trace-summary {
  font-size: 12px;
  font-weight: 500;
  color: var(--nx-muted);
  background: var(--nx-surface-muted);
  border: 1px solid var(--nx-border);
  border-radius: 8px;
  padding: 6px 10px;
  margin-bottom: 8px;
}

.nx-trace-thought {
  font-size: 12.5px;
  color: var(--nx-text);
  line-height: 1.45;
}

.nx-trace-obs {
  margin-top: 5px;
  font-size: 11.5px;
  color: var(--nx-muted);
  word-break: break-word;
}
"""


def render_trace_panel(state: RunViewState | None) -> str:
    """HTML accordion/kartu jejak penalaran untuk satu run."""
    if state is None or not state.steps:
        return f"<div class='nx-panel-empty'>{html.escape(EMPTY_STATES['trace'])}</div>"

    blocks: list[str] = []
    for step in state.steps:
        if step.is_self_correction:
            badge_cls, badge_txt = "nx-badge nx-badge-wait", "SELF-CORRECTION"
        elif step.is_error:
            badge_cls, badge_txt = "nx-badge nx-badge-err", "ERROR"
        elif step.finished:
            badge_cls, badge_txt = "nx-badge nx-badge-ok", "OK"
        else:
            badge_cls, badge_txt = "nx-badge nx-badge-wait", "PROSES"

        latency_html = (
            f"<span class='nx-card-meta'>&nbsp;{step.latency_ms:.0f} ms</span>"
            if step.latency_ms is not None
            else ""
        )
        thought_text = step.thought or "Menjalankan langkah penalaran..."
        action_html = ""
        if step.action_name:
            src_label = html.escape(step.action_source or "tool")
            action_html = (
                "<div class='nx-card-meta' style='margin-top:5px;'>"
                f"<b>Action ({src_label}):</b> "
                f"<span class='nx-code-inline'>{html.escape(step.action_name)}</span></div>"
            )
        obs_html = (
            f"<div class='nx-trace-obs'><b>Observation:</b> {html.escape(step.observation_summary)}</div>"
            if step.observation_summary
            else ""
        )
        blocks.append(
            "<div class='nx-card nx-trace-card'>"
            "<div class='nx-card-head'>"
            f"<span class='nx-card-title'>Langkah {step.step_number}</span>"
            f"<span><span class='{badge_cls}'>{badge_txt}</span>{latency_html}</span>"
            "</div>"
            f"<div class='nx-trace-thought'><b>Thought:</b> {html.escape(thought_text)}</div>"
            f"{action_html}"
            f"{obs_html}"
            "</div>"
        )
    return "".join(blocks)


def render_run_summary(state: RunViewState | None) -> str:
    """Ringkasan angka run: langkah, panggilan alat, koreksi diri, TTFT, total latensi."""
    if state is None:
        return ""
    parts = [
        f"{len(state.steps)} langkah",
        f"{len(state.tool_calls)} panggilan alat",
    ]
    if state.self_corrections:
        parts.append(f"{state.self_corrections} koreksi diri")
    if state.time_to_first_token_ms is not None:
        parts.append(f"TTFT {state.time_to_first_token_ms:.0f} ms")
    if state.total_latency_ms is not None:
        parts.append(f"Total {state.total_latency_ms:.0f} ms")
    return f"<div class='nx-trace-summary'>{html.escape(' · '.join(parts))}</div>"
