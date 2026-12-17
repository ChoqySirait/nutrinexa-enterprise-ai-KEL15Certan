"""
Presenter jejak penalaran ReAct: accordion `<details>` per langkah dan ringkasan run.

Pemilik: Yesika. Tanda tangan fungsi publik adalah kontrak dan tidak boleh diubah.
"""

from __future__ import annotations

import html
import json
from typing import Any

from src.ui.contracts import RunViewState, StepView, ToolCallView
from src.ui.formatting import format_duration_ms
from src.ui.texts import (
    EMPTY_STATES,
    TOOL_STATUS_LABELS,
    error_message_for_code,
    tool_label,
)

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
  font-size: 12px;
  color: var(--nx-muted);
  transition: transform 0.15s ease;
}

.nx-trace-accordion[open] .nx-trace-chevron {
  transform: rotate(90deg);
  color: var(--nx-primary);
}

.nx-trace-head-title {
  font-size: 13px;
  font-weight: 500;
  color: var(--nx-text);
  overflow-wrap: anywhere;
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
  font-size: 12px;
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
  font-size: 12px;
  font-weight: 600;
  color: var(--nx-muted);
  margin-bottom: 3px;
}

.nx-trace-thought,
.nx-trace-action,
.nx-trace-obs {
  font-size: 12.5px;
  color: var(--nx-text);
  line-height: 1.45;
  white-space: pre-wrap;
  word-break: break-word;
}

.nx-kv-list {
  margin: 5px 0 0 0;
  padding-left: 16px;
  font-size: 12px;
  color: var(--nx-text);
  line-height: 1.45;
}

.nx-trace-obs-err {
  border-color: rgba(220, 76, 78, 0.35);
  border-left-color: var(--nx-danger);
}

.nx-trace-tech-details {
  font-size: 12px;
}

.nx-trace-tech-details > summary {
  cursor: pointer;
  color: var(--nx-muted);
  font-weight: 500;
  user-select: none;
}

.nx-trace-tech-details > summary:hover {
  color: var(--nx-text);
}

.nx-trace-args {
  margin: 6px 0 0 0;
  padding: 6px 8px;
  border-radius: 6px;
  border: 1px solid var(--nx-border);
  background: var(--nx-surface-muted);
  color: var(--nx-text);
  font-family: monospace;
  font-size: 11.5px;
  line-height: 1.4;
  white-space: pre-wrap;
  overflow-x: auto;
  max-height: 180px;
}

.nx-trace-postprocess {
  margin-top: 2px;
  padding: 7px 10px;
  border-radius: 8px;
  border: 1px solid var(--nx-border);
  background: var(--nx-surface-muted);
  color: var(--nx-muted);
  font-size: 12px;
  line-height: 1.4;
}
"""

_POSTPROCESS_NOTES: dict[str, str] = {
    "citation_repair": "Jawaban diperbaiki setelah verifikasi agar sitasi sesuai dokumen sumber.",
    "verification_warning": "Catatan verifikasi ditambahkan karena ada bagian yang perlu diperiksa ulang.",
    "enforced_refusal": "Pertanyaan berada di luar cakupan dokumen dan alat operasional.",
    "ood_refusal": "Pertanyaan berada di luar cakupan dokumen dan alat operasional.",
    "step_limit": "Batas langkah tercapai; jawaban disusun dari hasil langkah yang tersedia.",
    "max_steps_synthesis": "Batas langkah tercapai; jawaban disusun dari hasil langkah yang tersedia.",
}


def _step_status_label(
    step: StepView,
    *,
    run_status: str,
    matched_call: ToolCallView | None,
) -> tuple[str, str]:
    if matched_call is not None and matched_call.status == "rejected":
        return "rejected", TOOL_STATUS_LABELS["rejected"]
    if step.is_self_correction:
        return "ok", TOOL_STATUS_LABELS["ok"]
    if step.is_error:
        if step.error_category == "recoverable":
            return "recoverable", TOOL_STATUS_LABELS["recoverable"]
        if step.error_category == "terminal":
            return "terminal", TOOL_STATUS_LABELS["terminal"]
        return "error", TOOL_STATUS_LABELS["error"]
    if step.finished:
        return "ok", TOOL_STATUS_LABELS["ok"]
    if run_status == "cancelled":
        return "rejected", "Dihentikan"
    if run_status == "failed":
        return "error", TOOL_STATUS_LABELS["error"]
    return "pending", TOOL_STATUS_LABELS["pending"]


def _status_dot_svg(kind: str) -> str:
    colors = {
        "ok": "var(--nx-success)",
        "pending": "var(--nx-accent)",
        "recoverable": "var(--nx-accent)",
        "terminal": "var(--nx-danger)",
        "rejected": "var(--nx-danger)",
        "error": "var(--nx-danger)",
    }
    fill = colors.get(kind, "var(--nx-muted)")
    return (
        "<svg width='12' height='12' viewBox='0 0 12 12' aria-hidden='true' "
        "style='flex-shrink:0;vertical-align:middle;'>"
        f"<circle cx='6' cy='6' r='4.5' fill='{fill}'/></svg>"
    )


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


def _format_arg_value(value: Any) -> str:
    if isinstance(value, bool):
        return "ya" if value else "tidak"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value) if value else "-"
    if value is None:
        return "-"
    return str(value)


def _render_action_stage(step: StepView, matched_call: ToolCallView | None) -> str:
    if step.action_name:
        lbl = html.escape(tool_label(step.action_name))
        args_html = ""
        if matched_call is not None and matched_call.args:
            items = "".join(
                f"<li><b>{html.escape(str(k))}:</b> {html.escape(_format_arg_value(v))}</li>"
                for k, v in matched_call.args.items()
            )
            args_html = f"<ul class='nx-kv-list'>{items}</ul>"
        return (
            "<div class='nx-trace-stage nx-trace-stage-action'>"
            "<div class='nx-trace-stage-label'>Tindakan</div>"
            f"<div class='nx-trace-action'>{lbl}{args_html}</div>"
            "</div>"
        )

    action_label = "Menyusun jawaban akhir" if step.finished else "Menentukan tindakan berikutnya..."
    return (
        "<div class='nx-trace-stage nx-trace-stage-action'>"
        "<div class='nx-trace-stage-label'>Tindakan</div>"
        f"<div class='nx-trace-action'>{html.escape(action_label)}</div>"
        "</div>"
    )


def _parse_obs_json(raw: str) -> dict[str, Any] | None:
    if not raw:
        return None
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except (json.JSONDecodeError, TypeError):
        return None


def _summarize_observation(step: StepView, matched_call: ToolCallView | None) -> str:
    if matched_call is not None and matched_call.status == "rejected":
        return error_message_for_code("TOOL_CALL_REJECTED_BY_USER")
    if step.is_error:
        code = matched_call.error_code if matched_call is not None else None
        if code:
            return error_message_for_code(code)
        parsed_err = _parse_obs_json(step.observation_summary)
        if parsed_err and parsed_err.get("error_code"):
            return error_message_for_code(str(parsed_err["error_code"]))
        return "Alat mengalami kendala saat memproses permintaan."

    if not step.finished:
        return "Sedang menunggu hasil alat."

    parsed = _parse_obs_json(step.observation_summary)
    if parsed is not None:
        decision = str(parsed.get("decision") or "")
        if decision == "reject":
            return "Tidak ditemukan dokumen yang cocok dengan pertanyaan."
        if decision == "abstain":
            results = parsed.get("results") or []
            return f"Ditemukan {len(results)} bagian dokumen dengan kecocokan di batas ambang."
        if isinstance(parsed.get("results"), list):
            return f"Ditemukan {len(parsed['results'])} bagian dokumen yang relevan."
        data_block = parsed.get("data")
        if isinstance(data_block, dict):
            if isinstance(data_block.get("items"), list):
                return f"Ditemukan {len(data_block['items'])} data bahan dari database operasional."
            if isinstance(data_block.get("final_total_idr"), (int, float)):
                total_str = f"Rp{round(float(data_block['final_total_idr'])):,}".replace(",", ".")
                return f"Perhitungan selesai dengan total akhir {total_str}."
            if isinstance(data_block.get("transaction_id"), str):
                status_val = str(data_block.get("status") or "-")
                return f"Data transaksi {data_block['transaction_id']} ditemukan (status: {status_val})."
            if isinstance(data_block.get("best_path"), list):
                return f"Ditemukan jalur bahan pengganti dengan {len(data_block['best_path'])} tahap."
            if isinstance(data_block.get("selected_menu"), dict):
                return f"Tersusun rencana menu untuk {len(data_block['selected_menu'])} waktu makan."
        return "Alat selesai dijalankan dan data diterima."

    return "Langkah selesai." if not step.observation_summary else "Data observasi diterima."


def _render_observation_stage(step: StepView, matched_call: ToolCallView | None) -> str:
    if not step.observation_summary and not step.is_error and not (step.action_name and not step.finished):
        return ""
    stage_cls = (
        "nx-trace-stage nx-trace-stage-obs nx-trace-obs-err"
        if step.is_error
        else "nx-trace-stage nx-trace-stage-obs"
    )
    summary_txt = _summarize_observation(step, matched_call)
    return (
        f"<div class='{stage_cls}'>"
        "<div class='nx-trace-stage-label'>Hasil</div>"
        f"<div class='nx-trace-obs'>{html.escape(summary_txt)}</div>"
        "</div>"
    )


def _render_technical_details(step: StepView, matched_call: ToolCallView | None) -> str:
    tech_lines: list[str] = []
    tech_name = step.action_name or "final_answer"
    tech_lines.append(
        f"<div>Nama alat: <span class='nx-code-inline'>{html.escape(tech_name)}</span></div>"
    )
    if step.model_used:
        tech_lines.append(
            f"<div>Model: <span class='nx-code-inline'>{html.escape(step.model_used)}</span></div>"
        )
    if matched_call is not None and matched_call.error_code:
        tech_lines.append(
            f"<div>Kode galat: <span class='nx-code-inline'>{html.escape(matched_call.error_code)}</span></div>"
        )
    if step.error_category:
        tech_lines.append(
            f"<div>Kategori: <span class='nx-code-inline'>{html.escape(step.error_category)}</span></div>"
        )

    blocks: list[str] = [f"<div class='nx-card-meta'>{''.join(tech_lines)}</div>"]
    if matched_call is not None and matched_call.args:
        args_json = json.dumps(matched_call.args, ensure_ascii=False, indent=2)
        blocks.append(f"<pre class='nx-trace-args'>{html.escape(args_json)}</pre>")
    if step.observation_summary:
        parsed_obs = _parse_obs_json(step.observation_summary)
        obs_pretty = (
            json.dumps(parsed_obs, ensure_ascii=False, indent=2)
            if parsed_obs is not None
            else step.observation_summary
        )
        if len(obs_pretty) > 1500:
            obs_pretty = obs_pretty[:1500] + "\n... [dipotong]"
        blocks.append(f"<pre class='nx-trace-args'>{html.escape(obs_pretty)}</pre>")

    return (
        "<details class='nx-trace-tech-details'>"
        "<summary>Detail teknis</summary>"
        f"{''.join(blocks)}"
        "</details>"
    )


def render_trace_panel(state: RunViewState | None) -> str:
    """HTML accordion `<details>` jejak penalaran per langkah."""
    if state is None:
        return f"<div class='nx-panel-empty'>{html.escape(EMPTY_STATES['trace'])}</div>"

    if not state.steps:
        if state.status == "failed" and state.error_message:
            return (
                "<div class='nx-card nx-trace-card'>"
                "<div class='nx-card-head'>"
                "<span class='nx-card-title'>Eksekusi terhenti</span>"
                "<span class='nx-badge nx-badge-err'>Gagal</span>"
                "</div>"
                f"<div class='nx-trace-obs'>{html.escape(state.error_message)}</div>"
                "</div>"
            )
        if state.status == "cancelled":
            return (
                "<div class='nx-card nx-trace-card'>"
                "<div class='nx-card-head'>"
                "<span class='nx-card-title'>Eksekusi dihentikan</span>"
                "<span class='nx-badge nx-badge-wait'>Dihentikan</span>"
                "</div>"
                "<div class='nx-trace-obs'>Proses dihentikan oleh pengguna sebelum selesai.</div>"
                "</div>"
            )
        return f"<div class='nx-panel-empty'>{html.escape(EMPTY_STATES['trace'])}</div>"

    blocks: list[str] = []
    used_call_ids: set[str] = set()
    total_steps = len(state.steps)

    for idx, step in enumerate(state.steps):
        matched_call = _match_tool_call(step, state.tool_calls, used_call_ids)
        status_kind, status_lbl = _step_status_label(step, run_status=state.status, matched_call=matched_call)
        is_open = (not step.finished) or step.is_error or step.is_self_correction or (idx == total_steps - 1)
        open_attr = " open" if is_open else ""

        action_lbl = tool_label(step.action_name) if step.action_name else "Menyusun jawaban"
        summary_parts = [f"Langkah {step.step_number}", action_lbl, status_lbl]
        if step.latency_ms is not None:
            summary_parts.append(format_duration_ms(step.latency_ms))
        elif not step.finished:
            summary_parts.append("sedang berjalan")
        summary_text = " · ".join(summary_parts)

        correction_html = (
            "<div class='nx-trace-correction'>"
            "Agen memperbaiki langkah sebelumnya berdasarkan hasil pemeriksaan sebelumnya."
            "</div>"
            if step.is_self_correction
            else ""
        )
        default_thought = "Sedang berjalan..." if not step.finished else "Menjalankan langkah sesuai rencana."
        thought_text = step.thought or default_thought
        thought_html = (
            "<div class='nx-trace-stage nx-trace-stage-thought'>"
            "<div class='nx-trace-stage-label'>Pertimbangan</div>"
            f"<div class='nx-trace-thought'>{html.escape(thought_text)}</div>"
            "</div>"
        )
        action_html = _render_action_stage(step, matched_call)
        obs_html = _render_observation_stage(step, matched_call)
        tech_html = _render_technical_details(step, matched_call)

        blocks.append(
            f"<details class='nx-card nx-trace-card nx-trace-accordion'{open_attr}>"
            "<summary class='nx-trace-head'>"
            "<span class='nx-trace-head-left'>"
            "<span class='nx-trace-chevron' aria-hidden='true'>▸</span>"
            f"{_status_dot_svg(status_kind)}"
            f"<span class='nx-trace-head-title'>{html.escape(summary_text)}</span>"
            "</span>"
            "</summary>"
            "<div class='nx-trace-body'>"
            f"{correction_html}"
            f"{thought_html}"
            f"{action_html}"
            f"{obs_html}"
            f"{tech_html}"
            "</div>"
            "</details>"
        )

    if state.answer_replaced_reason:
        note = _POSTPROCESS_NOTES.get(
            state.answer_replaced_reason,
            "Jawaban diperbarui setelah verifikasi akhir.",
        )
        blocks.append(
            "<div class='nx-trace-postprocess'>"
            f"<b>Penyesuaian akhir:</b> {html.escape(note)}"
            "</div>"
        )

    return "".join(blocks)


def render_run_summary(state: RunViewState | None) -> str:
    """Ringkasan run: jumlah langkah, alat, perbaikan, respons pertama, selesai, dan model."""
    if state is None:
        return ""
    parts = [
        f"{len(state.steps)} langkah",
        f"{len(state.tool_calls)} alat",
    ]
    if state.self_corrections:
        parts.append(f"{state.self_corrections} perbaikan")
    if state.time_to_first_token_ms is not None:
        parts.append(f"respons pertama {format_duration_ms(state.time_to_first_token_ms)}")
    if state.total_latency_ms is not None:
        parts.append(f"selesai {format_duration_ms(state.total_latency_ms)}")
    if state.model_name:
        model_disp = "model simulasi" if state.model_name == "fake-model" else f"model {state.model_name}"
        parts.append(model_disp)
    return f"<div class='nx-trace-summary'>{html.escape(' · '.join(parts))}</div>"
