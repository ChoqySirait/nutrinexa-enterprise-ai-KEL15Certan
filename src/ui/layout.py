"""
Konstruksi tata letak `gr.Blocks` dashboard NutriNexa dan pengkabelan event Gradio.

Pemilik: Josua. Fungsi `build_demo(service, config, initial_health)` adalah kontrak antarmuka.
"""

from __future__ import annotations

import html
from pathlib import Path

import gradio as gr

from src.ui.config import UiConfig
from src.ui.contracts import ELEM_IDS, AgentServiceProtocol, HealthView, UiSessionState
from src.ui.handlers import UiHandlers, format_model_readonly
from src.ui.presenters import sources as sources_presenter
from src.ui.presenters import status as status_presenter
from src.ui.presenters import trace as trace_presenter
from src.ui.runner import RunController
from src.ui.texts import APP_SUBTITLE, APP_TITLE, BUTTONS, DISCLAIMER, EXAMPLE_QUESTIONS
from src.ui.theme import LIGHT_INIT_JS, THEME_CSS_VARS, THEME_TOGGLE_JS

__all__ = ["PASTIS_PLACEHOLDER_HTML", "build_demo", "load_combined_css"]

_STYLES_PATH = Path(__file__).resolve().parent / "assets" / "styles.css"

PASTIS_PLACEHOLDER_HTML = """
<div class="nx-hero">
  <div class="nx-hero-badge" aria-hidden="true">
    <svg width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="#10a37f" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">
      <path d="M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10Z"/>
      <path d="M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12"/>
    </svg>
  </div>
  <div class="nx-hero-hi">Halo Tim NutriNexa</div>
  <h2 class="nx-hero-title">Asisten Operasional Dapur Zero-Waste</h2>
  <p class="nx-hero-sub">
    Optimalkan menu zero-waste, cek stok FEFO, substitusi nutrisi, dan verifikasi SOP dapur.
  </p>
</div>
"""


def load_combined_css() -> str:
    """Menggabungkan `styles.css`, variabel tema, dan CSS seluruh presenter kontrak."""
    base_css = _STYLES_PATH.read_text(encoding="utf-8") if _STYLES_PATH.exists() else ""
    parts = [
        base_css,
        THEME_CSS_VARS,
        sources_presenter.CSS,
        trace_presenter.CSS,
        status_presenter.CSS,
    ]
    return "\n".join(part for part in parts if part and part.strip())


def _new_session_state() -> UiSessionState:
    return UiSessionState()


def build_demo(
    service: AgentServiceProtocol,
    config: UiConfig,
    initial_health: HealthView,
) -> gr.Blocks:
    """Membangun instance `gr.Blocks` NutriNexa dengan gaya Pastis dan handler `RunController`."""
    controller = RunController(
        service,
        update_interval_ms=config.update_interval_ms,
        approval_timeout_s=config.approval_timeout_s,
    )
    handlers = UiHandlers(service, controller, config)
    input_enabled = bool(initial_health.ready or initial_health.fake_backend)

    with gr.Blocks(title=f"{APP_TITLE} — {APP_SUBTITLE}", fill_width=True) as demo:
        session_state = gr.State(value=_new_session_state)
        health_state = gr.State(value=initial_health)
        pending_approval_state = gr.State(value=None)
        theme_state = gr.State(value="light")

        with gr.Sidebar(
            label="Pengaturan & Tema",
            open=False,
            width=300,
            position="left",
            elem_id=ELEM_IDS["settings"],
        ):
            gr.Markdown("### Sesi & Tampilan")
            sidebar_new_btn = gr.Button(f"＋ {BUTTONS['new_session']}", variant="primary")
            theme_toggle_btn = gr.Button("🌙 Mode Gelap", variant="secondary")

            gr.Markdown("### Pengaturan Agen")
            model_info_html = gr.HTML(value=format_model_readonly(initial_health))
            max_steps_slider = gr.Slider(
                label="Batas Langkah ReAct",
                minimum=4,
                maximum=10,
                step=1,
                value=8,
                elem_id=ELEM_IDS["max_steps"],
            )
            approval_toggle = gr.Checkbox(
                label="Minta persetujuan sebelum menjalankan alat",
                value=False,
                elem_id=ELEM_IDS["approval_toggle"],
            )
            trace_toggle = gr.Checkbox(
                label="Tampilkan proses alat di chat",
                value=True,
                elem_id=ELEM_IDS["trace_toggle"],
            )

        with gr.Row(elem_id="nx-topbar"):
            gr.HTML(
                value=(
                    "<div class='nx-brand-wrap'>"
                    "<span class='nx-brand-logo' aria-hidden='true'>"
                    "<svg width='18' height='18' viewBox='0 0 24 24' fill='none' stroke='currentColor' stroke-width='2' stroke-linecap='round' stroke-linejoin='round'>"
                    "<path d='M11 20A7 7 0 0 1 9.8 6.1C15.5 5 17 4.48 19 2c1 2 2 4.18 2 8 0 5.5-4.78 10-10 10Z'/>"
                    "<path d='M2 21c0-3 1.85-5.36 5.08-6C9.5 14.52 12 13 13 12'/>"
                    "</svg>"
                    "</span>"
                    f"<span class='nx-brand-title'>{html.escape(APP_TITLE)}</span>"
                    f"<span class='nx-brand-sub'>{html.escape(APP_SUBTITLE)}</span>"
                    "</div>"
                )
            )
            with gr.Row(elem_classes=["nx-health-bar"]):
                health_html = gr.HTML(
                    value=status_presenter.render_health_chips(initial_health),
                    elem_id=ELEM_IDS["health"],
                )
                recheck_btn = gr.Button(
                    BUTTONS["recheck"],
                    size="sm",
                    variant="secondary",
                    elem_id=ELEM_IDS["recheck"],
                )

        banner_html = gr.HTML(
            value=status_presenter.render_health_banner(initial_health),
            elem_id=ELEM_IDS["banner"],
        )

        with gr.Row(equal_height=False, elem_id="nx-main-row"):
            with gr.Column(scale=0, min_width=54, elem_id="nx-rail-col"):
                rail_new_btn = gr.Button("＋", elem_id="nx-rail-new-btn")
                rail_retry_btn = gr.Button("↻", elem_classes=["nx-rail-btn"])
                rail_stop_btn = gr.Button("⏹", elem_classes=["nx-rail-btn"])

            with gr.Column(scale=3, min_width=340, elem_id="nx-chat-col"):
                chatbot = gr.Chatbot(
                    value=[],
                    label="Percakapan NutriNexa",
                    show_label=False,
                    height=440,
                    layout="bubble",
                    placeholder=PASTIS_PLACEHOLDER_HTML,
                    buttons=["copy", "copy_all"],
                    elem_id=ELEM_IDS["chatbot"],
                )

                with gr.Group(visible=False, elem_id=ELEM_IDS["approval_panel"]) as approval_panel:
                    approval_html = gr.HTML(value="")
                    with gr.Row():
                        approve_btn = gr.Button(
                            f"✅ {BUTTONS['approve']}",
                            variant="primary",
                            size="sm",
                            elem_id=ELEM_IDS["approve"],
                        )
                        reject_btn = gr.Button(
                            f"✕ {BUTTONS['reject']}",
                            variant="stop",
                            size="sm",
                            elem_id=ELEM_IDS["reject"],
                        )

                with gr.Group(elem_id="nx-composer"):
                    msg_input = gr.Textbox(
                        placeholder="Tulis pertanyaan — cek stok bahan, substitusi nutrisi, atau SOP gizi...",
                        show_label=False,
                        lines=1,
                        max_lines=4,
                        autofocus=True,
                        interactive=input_enabled,
                        elem_id=ELEM_IDS["input"],
                    )
                    with gr.Row(elem_classes=["nx-composer-bar"]):
                        stop_btn = gr.Button(
                            BUTTONS["stop"],
                            elem_id=ELEM_IDS["stop"],
                            elem_classes=["nx-chip-action"],
                            size="sm",
                            interactive=False,
                            scale=1,
                        )
                        retry_btn = gr.Button(
                            BUTTONS["regenerate"],
                            elem_id=ELEM_IDS["regenerate"],
                            elem_classes=["nx-chip-action"],
                            size="sm",
                            interactive=False,
                            scale=1,
                        )
                        new_session_btn = gr.Button(
                            BUTTONS["new_session"],
                            elem_id=ELEM_IDS["new_session"],
                            elem_classes=["nx-chip-action"],
                            size="sm",
                            scale=1,
                        )
                        send_btn = gr.Button(
                            f"↑ {BUTTONS['send']}",
                            elem_id=ELEM_IDS["send"],
                            size="sm",
                            interactive=input_enabled,
                            scale=1,
                        )

                gr.Examples(
                    examples=[[q] for q in EXAMPLE_QUESTIONS],
                    inputs=[msg_input],
                    label="Contoh Cepat",
                    elem_id=ELEM_IDS["examples"],
                )

            with (
                gr.Column(scale=2, min_width=300, elem_id="nx-inspector-col"),
                gr.Tabs(elem_id="nx-inspector-tabs"),
            ):
                with gr.Tab("Sumber", elem_id=ELEM_IDS["tab_sources"]):
                    sources_html = gr.HTML(
                        value=sources_presenter.render_sources_panel(None),
                        elem_id=ELEM_IDS["sources"],
                    )
                with gr.Tab("Jejak Penalaran", elem_id=ELEM_IDS["tab_trace"]):
                    run_summary_html = gr.HTML(
                        value=trace_presenter.render_run_summary(None),
                        elem_id=ELEM_IDS["run_summary"],
                    )
                    trace_html = gr.HTML(
                        value=trace_presenter.render_trace_panel(None),
                        elem_id=ELEM_IDS["trace"],
                    )
                with gr.Tab("Status Alat", elem_id=ELEM_IDS["tab_tools"]):
                    tools_html = gr.HTML(
                        value=status_presenter.render_tool_table(None, initial_health),
                        elem_id=ELEM_IDS["tools"],
                    )

        gr.HTML(value=f"<p class='nx-footer'>{html.escape(DISCLAIMER)}</p>")

        ui_outputs = [
            session_state,
            pending_approval_state,
            chatbot,
            msg_input,
            sources_html,
            trace_html,
            run_summary_html,
            tools_html,
            health_html,
            banner_html,
            approval_panel,
            approval_html,
            send_btn,
            stop_btn,
            retry_btn,
        ]

        send_event = send_btn.click(
            fn=handlers.submit,
            inputs=[msg_input, session_state, health_state],
            outputs=ui_outputs,
        )
        submit_event = msg_input.submit(
            fn=handlers.submit,
            inputs=[msg_input, session_state, health_state],
            outputs=ui_outputs,
        )
        retry_event = retry_btn.click(
            fn=handlers.regenerate,
            inputs=[session_state, health_state],
            outputs=ui_outputs,
        )
        rail_retry_event = rail_retry_btn.click(
            fn=handlers.regenerate,
            inputs=[session_state, health_state],
            outputs=ui_outputs,
        )

        agent_events = [send_event, submit_event, retry_event, rail_retry_event]

        stop_btn.click(
            fn=handlers.stop,
            inputs=[session_state, health_state],
            outputs=ui_outputs,
            cancels=agent_events,
            concurrency_limit=None,
            concurrency_id="control",
        )
        rail_stop_btn.click(
            fn=handlers.stop,
            inputs=[session_state, health_state],
            outputs=ui_outputs,
            cancels=agent_events,
            concurrency_limit=None,
            concurrency_id="control",
        )

        for reset_btn in (new_session_btn, sidebar_new_btn, rail_new_btn):
            reset_btn.click(
                fn=handlers.new_session,
                inputs=[session_state, health_state],
                outputs=ui_outputs,
                cancels=agent_events,
                concurrency_limit=None,
                concurrency_id="control",
            )

        approve_btn.click(
            fn=handlers.approve,
            inputs=[pending_approval_state],
            outputs=[pending_approval_state, approval_panel],
            concurrency_limit=None,
            concurrency_id="hitl_approval",
        )
        reject_btn.click(
            fn=handlers.reject,
            inputs=[pending_approval_state],
            outputs=[pending_approval_state, approval_panel],
            concurrency_limit=None,
            concurrency_id="hitl_approval",
        )

        recheck_btn.click(
            fn=handlers.recheck_health,
            inputs=[session_state, health_state],
            outputs=[
                health_state,
                health_html,
                banner_html,
                tools_html,
                model_info_html,
                msg_input,
                send_btn,
                retry_btn,
            ],
            concurrency_limit=None,
            concurrency_id="control",
        )

        for control in (max_steps_slider, approval_toggle, trace_toggle):
            control.change(
                fn=handlers.update_settings,
                inputs=[max_steps_slider, approval_toggle, trace_toggle, session_state],
                outputs=[session_state, chatbot],
                concurrency_limit=None,
                concurrency_id="settings",
            )

        theme_toggle_btn.click(
            fn=handlers.sync_theme,
            inputs=[theme_state],
            outputs=[theme_state, theme_toggle_btn],
            js=THEME_TOGGLE_JS,
            concurrency_limit=None,
            concurrency_id="settings",
        )

        _cite_nav_js = (
            "() => {"
            f"({LIGHT_INIT_JS})();"
            "if (!window.__nxCiteListener) {"
            "  window.__nxCiteListener = true;"
            "  document.addEventListener('click', (e) => {"
            "    const link = e.target && e.target.closest ? e.target.closest('a.nx-cite') : null;"
            "    if (!link) return;"
            "    const href = link.getAttribute('href') || '';"
            "    if (!href.startsWith('#nx-src-')) return;"
            "    const srcTab = document.querySelector('#nx-tab-sources-button') || "
            "      Array.from(document.querySelectorAll('#nx-inspector-tabs button[role=\"tab\"]'))"
            "        .find((b) => b.textContent && b.textContent.trim().startsWith('Sumber'));"
            "    if (srcTab) srcTab.click();"
            "    setTimeout(() => {"
            "      const target = document.querySelector(href);"
            "      if (target) target.scrollIntoView({ behavior: 'smooth', block: 'center' });"
            "    }, 60);"
            "  });"
            "}"
            "}"
        )
        demo.load(fn=None, inputs=None, outputs=None, js=_cite_nav_js)

    return demo
