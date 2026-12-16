"""
Presenter jejak penalaran ReAct: accordion `<details>` per langkah dan ringkasan run.

Pemilik: Yesika. Tanda tangan fungsi publik adalah kontrak dan tidak boleh diubah.
"""

from __future__ import annotations

import html
import json

from src.ui.contracts import RunViewState, StepView, ToolCallView
from src.ui.texts import EMPTY_STATES

__all__ = ["CSS", "render_run_summary", "render_trace_panel"]

CSS = """
.nx-trace-summary {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 500;
  color: var(--nx-muted);
  background: var(--nx-surface-muted);
  border: 1px solid var(--nx-border);
  border-radius: 8px;
  padding: 7px 10px;
  margin-bottom: 10px;
  overflow-wrap: anywhere;
}

.nx-trace-accordion {
  padding: 0;
  overflow: hidden;
}

.nx-trace-accordion[open] {
  border-color: var(--nx-primary);
}

summary.nx-trace-head {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 10px 12px;
  cursor: pointer;
  list-style: none;
  user-select: none;
  background: var(--nx-surface);
}

.nx-trace-card .nx-code-inline {
  overflow-wrap: anywhere;
  word-break: break-word;
}

summary.nx-trace-head::-webkit-details-marker {
  display: none;
}

summary.nx-trace-head:hover {
  background: var(--nx-surface-muted);
}

.nx-trace-head-left {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
  flex-wrap: wrap;
}

.nx-trace-chevron {
  display: inline-block;
  font-size: 11px;
  color: var(--nx-muted);
  transition: transform 0.15s ease;
}

.nx-trace-accordion[open] .nx-trace-chevron {
  transform: rotate(90deg);
  color: var(--nx-primary);
}

.nx-trace-step-action {
  font-size: 11.5px;
  color: var(--nx-muted);
  overflow-wrap: anywhere;
}

.nx-trace-head-right {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
  flex-wrap: wrap;
}

.nx-trace-body {
  padding: 10px 12px 12px;
  border-top: 1px solid var(--nx-border);
  background: var(--nx-surface);
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.nx-trace-correction {
  padding: 6px 9px;
  border-radius: 7px;
  border: 1px solid var(--nx-amber-border);
  background: var(--nx-amber-bg);
  color: var(--nx-amber-text);
  font-size: 11.5px;
  line-height: 1.4;
}

.nx-trace-stage {
  padding: 7px 9px;
  border-radius: 0 8px 8px 0;
  background: var(--nx-surface-muted);
  border: 1px solid var(--nx-border);
  border-left: 3px solid var(--nx-border);
  overflow-wrap: anywhere;
}

.nx-trace-stage-thought {
  border-left-color: var(--nx-muted);
}

.nx-trace-stage-action {
  border-left-color: var(--nx-primary);
}

.nx-trace-stage-obs {
  border-left-color: var(--nx-success);
}

.nx-trace-stage-label {
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.03em;
  color: var(--nx-muted);
  margin-bottom: 3px;
}

.nx-trace-thought {
  font-size: 12.5px;
  color: var(--nx-text);
  line-height: 1.45;
  white-space: pre-wrap;
}

.nx-trace-action {
  font-size: 12px;
  color: var(--nx-text);
  line-height: 1.45;
}

.nx-trace-args {
  margin: 6px 0 0 0;
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid var(--nx-border);
  background: var(--nx-surface);
  color: var(--nx-text);
  font-family: monospace;
  font-size: 11px;
  line-height: 1.4;
  white-space: pre-wrap;
  overflow-x: auto;
  max-height: 150px;
}

.nx-trace-obs {
  font-size: 12px;
  color: var(--nx-text);
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
}

.nx-trace-obs-err {
  border-color: var(--nx-danger);
  border-left-color: var(--nx-danger);
}

.nx-trace-meta {
  font-size: 11px;
  color: var(--nx-muted);
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}

.nx-trace-postprocess {
  margin-top: 2px;
  padding: 7px 10px;
  border-radius: 8px;
  border: 1px solid var(--nx-border);
  background: var(--nx-surface-muted);
  color: var(--nx-muted);
  font-size: 11.5px;
  line-height: 1.4;
}
"""

_POSTPROCESS_NOTES: dict[str, str] = {
    "citation_repair": "Jawaban diperbaiki satu kali melalui tahap citation repair agar sitasi sesuai manifest korpus.",
    "verification_warning": "Peringatan verifikasi ditambahkan karena masih ada klaim atau angka yang belum terkonfirmasi.",
    "ood_refusal": "Penolakan aman diterapkan karena kueri berada di luar cakupan korpus dan alat operasional.",
    "max_steps_synthesis": "Batas langkah atau loop tercapai; jawaban disintesis dari observasi yang tersedia.",
}


def _step_badge(
    step: StepView,
    *,
    run_status: str,
    matched_call: ToolCallView | None,
) -> tuple[str, str]:
    if matched_call is not None and matched_call.status == "rejected":
        return "nx-badge nx-badge-err", "DITOLAK PENGGUNA"
    if step.is_self_correction:
        return "nx-badge nx-badge-wait", "SELF-CORRECTION"
    if step.is_error:
        txt = f"ERROR · {step.error_category}" if step.error_category else "ERROR"
        return "nx-badge nx-badge-err", txt
    if step.finished:
        return "nx-badge nx-badge-ok", "OK"
    if run_status == "cancelled":
        return "nx-badge nx-badge-wait", "DIBATALKAN"
    if run_status == "failed":
        return "nx-badge nx-badge-err", "GAGAL"
    return "nx-badge nx-badge-wait", "PROSES"


def _match_tool_call(step: StepView, calls: list[ToolCallView], used_ids: set[str]) -> ToolCallView | None:
    if not step.action_name:
        return None
    for call in calls:
        if call.call_id not in used_ids and call.step_number == step.step_number and call.tool_name == step.action_name:
            used_ids.add(call.call_id)
            return call
    for call in calls:
        if call.call_id not in used_ids and call.tool_name == step.action_name:
            used_ids.add(call.call_id)
            return call
    return None


def _render_action_stage(step: StepView, matched_call: ToolCallView | None) -> str:
    if step.action_name:
        src_label = html.escape(step.action_source or "tool")
        tool_html = f"<span class='nx-code-inline'>{html.escape(step.action_name)}</span>"
        args_html = ""
        if matched_call is not None and matched_call.args:
            args_text = json.dumps(matched_call.args, ensure_ascii=False, indent=2)
            args_html = f"<pre class='nx-trace-args'>{html.escape(args_text)}</pre>"
        err_code_html = ""
        if matched_call is not None and matched_call.error_code:
            err_code_html = (
                "<div class='nx-card-meta' style='margin-top:5px;'>"
                f"Kode galat: <span class='nx-code-inline'>{html.escape(matched_call.error_code)}</span>"
                "</div>"
            )
        return (
            "<div class='nx-trace-stage nx-trace-stage-action'>"
            f"<div class='nx-trace-stage-label'>Action ({src_label})</div>"
            f"<div class='nx-trace-action'>{tool_html}{args_html}{err_code_html}</div>"
            "</div>"
        )

    action_label = (
        "<span class='nx-code-inline'>FINAL_ANSWER</span>"
        if step.finished
        else "Menunggu keputusan alat atau jawaban akhir..."
    )
    return (
        "<div class='nx-trace-stage nx-trace-stage-action'>"
        "<div class='nx-trace-stage-label'>Action</div>"
        f"<div class='nx-trace-action'>{action_label}</div>"
        "</div>"
    )


def _render_observation_stage(step: StepView) -> str:
    if not step.observation_summary and not step.is_error and not (step.action_name and not step.finished):
        return ""

    status_tag = "ERROR" if step.is_error else ("OK" if step.finished else "PROSES")
    cat_part = f" · {html.escape(step.error_category)}" if step.error_category else ""
    stage_cls = (
        "nx-trace-stage nx-trace-stage-obs nx-trace-obs-err"
        if step.is_error
        else "nx-trace-stage nx-trace-stage-obs"
    )
    body = (
        html.escape(step.observation_summary)
        if step.observation_summary
        else ("Langkah mengalami galat tanpa ringkasan tambahan." if step.is_error else "Menunggu hasil eksekusi...")
    )
    return (
        f"<div class='{stage_cls}'>"
        f"<div class='nx-trace-stage-label'>Observation [{status_tag}]{cat_part}</div>"
        f"<div class='nx-trace-obs'>{body}</div>"
        "</div>"
    )


def render_trace_panel(state: RunViewState | None) -> str:
    """HTML accordion `<details>` jejak penalaran Thought → Action → Observation per langkah."""
    if state is None:
        return f"<div class='nx-panel-empty'>{html.escape(EMPTY_STATES['trace'])}</div>"

    if not state.steps:
        if state.status == "failed" and state.error_message:
            return (
                "<div class='nx-card nx-trace-card'>"
                "<div class='nx-card-head'>"
                "<span class='nx-card-title'>Eksekusi Terhenti</span>"
                "<span class='nx-badge nx-badge-err'>GAGAL</span>"
                "</div>"
                f"<div class='nx-trace-obs'>{html.escape(state.error_message)}</div>"
                "</div>"
            )
        if state.status == "cancelled":
            return (
                "<div class='nx-card nx-trace-card'>"
                "<div class='nx-card-head'>"
                "<span class='nx-card-title'>Eksekusi Dihentikan</span>"
                "<span class='nx-badge nx-badge-wait'>DIBATALKAN</span>"
                "</div>"
                "<div class='nx-trace-obs'>Run dibatalkan oleh pengguna sebelum langkah penalaran selesai.</div>"
                "</div>"
            )
        return f"<div class='nx-panel-empty'>{html.escape(EMPTY_STATES['trace'])}</div>"

    blocks: list[str] = []
    used_call_ids: set[str] = set()
    total_steps = len(state.steps)

    for idx, step in enumerate(state.steps):
        matched_call = _match_tool_call(step, state.tool_calls, used_call_ids)
        badge_cls, badge_txt = _step_badge(step, run_status=state.status, matched_call=matched_call)
        is_open = (not step.finished) or step.is_error or step.is_self_correction or (idx == total_steps - 1)
        open_attr = " open" if is_open else ""

        action_preview = (
            f"→ {step.action_name}"
            if step.action_name
            else ("→ FINAL_ANSWER" if step.finished else "→ Berpikir...")
        )
        latency_html = (
            f"<span class='nx-card-meta'>{step.latency_ms:.0f} ms</span>"
            if step.latency_ms is not None
            else ""
        )
        correction_html = (
            "<div class='nx-trace-correction'>"
            "<b>Koreksi Diri:</b> Agen memperbaiki argumen atau strategi berdasarkan galat pada langkah sebelumnya."
            "</div>"
            if step.is_self_correction
            else ""
        )
        thought_text = step.thought or "Menjalankan langkah penalaran..."
        thought_html = (
            "<div class='nx-trace-stage nx-trace-stage-thought'>"
            "<div class='nx-trace-stage-label'>Thought</div>"
            f"<div class='nx-trace-thought'>{html.escape(thought_text)}</div>"
            "</div>"
        )
        action_html = _render_action_stage(step, matched_call)
        obs_html = _render_observation_stage(step)
        meta_html = (
            "<div class='nx-trace-meta'>"
            f"<span>Model: <span class='nx-code-inline'>{html.escape(step.model_used)}</span></span>"
            "</div>"
            if step.model_used
            else ""
        )

        blocks.append(
            f"<details class='nx-card nx-trace-card nx-trace-accordion'{open_attr}>"
            "<summary class='nx-trace-head'>"
            "<span class='nx-trace-head-left'>"
            "<span class='nx-trace-chevron' aria-hidden='true'>▸</span>"
            f"<span class='nx-card-title'>Langkah {step.step_number}</span>"
            f"<span class='nx-trace-step-action'>{html.escape(action_preview)}</span>"
            "</span>"
            "<span class='nx-trace-head-right'>"
            f"<span class='{badge_cls}'>{html.escape(badge_txt)}</span>"
            f"{latency_html}"
            "</span>"
            "</summary>"
            "<div class='nx-trace-body'>"
            f"{correction_html}"
            f"{thought_html}"
            f"{action_html}"
            f"{obs_html}"
            f"{meta_html}"
            "</div>"
            "</details>"
        )

    if state.answer_replaced_reason:
        note = _POSTPROCESS_NOTES.get(
            state.answer_replaced_reason,
            f"Jawaban diperbarui oleh penjaga akhir ({state.answer_replaced_reason}).",
        )
        blocks.append(
            "<div class='nx-trace-postprocess'>"
            f"<b>Pasca-proses:</b> {html.escape(note)}"
            "</div>"
        )

    return "".join(blocks)


def render_run_summary(state: RunViewState | None) -> str:
    """Ringkasan angka run: langkah, panggilan alat, koreksi diri, TTFT, total latensi, dan model."""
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
    if state.model_name:
        parts.append(f"Model {state.model_name}")
    return f"<div class='nx-trace-summary'>{html.escape(' · '.join(parts))}</div>"
