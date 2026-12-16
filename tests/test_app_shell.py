"""Unit tests untuk kerangka dashboard Gradio NutriNexa (`app.py`)."""

from __future__ import annotations

import gradio as gr

import app as app_module


def test_build_demo_creates_gradio_blocks() -> None:
    demo = app_module.build_demo()
    assert isinstance(demo, gr.Blocks)


def test_handle_submit_empty_input_does_not_crash() -> None:
    state = app_module.create_initial_state()
    outputs = list(app_module.handle_submit("   ", state))
    assert len(outputs) == 1
    next_state = outputs[0][0]
    assert next_state["messages"] == []
    assert next_state["is_running"] is False


def test_handle_submit_standard_query_populates_sources_and_steps() -> None:
    state = app_module.create_initial_state()
    outputs = list(app_module.handle_submit("Apa aturan SOP penyimpanan dingin FEFO?", state))
    final_state = outputs[-1][0]
    assert final_state["is_running"] is False
    assert len(final_state["messages"]) == 2
    assert len(final_state["sources"]) == 1
    assert len(final_state["thought_steps"]) == 2
    assert final_state["pending_approval"] is None


def test_handle_submit_sensitive_tool_triggers_hitl_and_approve_reject() -> None:
    state = app_module.create_initial_state()
    outputs = list(app_module.handle_submit("Susun optimasi menu harian bebas kacang", state))
    paused_state = outputs[-1][0]
    assert paused_state["pending_approval"] is not None
    assert paused_state["pending_approval"]["tool_name"] == "optimize_daily_menu"

    approved_out = app_module.handle_tool_approval(True, paused_state)
    approved_state = approved_out[0]
    assert approved_state["pending_approval"] is None
    assert "zero-waste" in approved_state["messages"][-1]["content"].lower()

    rejected_out = app_module.handle_tool_approval(False, paused_state)
    rejected_state = rejected_out[0]
    assert rejected_state["pending_approval"] is None
    assert "dibatalkan" in rejected_state["messages"][-1]["content"].lower()


def test_handle_retry_empty_and_populated_state() -> None:
    empty_state = app_module.create_initial_state()
    empty_out = list(app_module.handle_retry(empty_state))
    assert empty_out[-1][0]["messages"] == []

    populated = list(app_module.handle_submit("Cari substitusi daging ayam", empty_state))[-1][0]
    retried = list(app_module.handle_retry(populated))[-1][0]
    assert len(retried["messages"]) == 2
    assert retried["last_user_prompt"] == "Cari substitusi daging ayam"


def test_handle_stop_and_new_session_preserve_preferences() -> None:
    state = app_module.create_initial_state()
    state["theme"] = "dark"
    state["is_running"] = True
    state["messages"] = [
        {"role": "user", "content": "Halo"},
        {"role": "assistant", "content": "Memproses..."},
    ]

    stopped = app_module.handle_stop(state)[0]
    assert stopped["is_running"] is False
    assert "dihentikan" in stopped["messages"][-1]["content"].lower()

    fresh = app_module.handle_new_session(stopped)[0]
    assert fresh["messages"] == []
    assert fresh["theme"] == "dark"
    assert fresh["pending_approval"] is None


def test_handle_settings_and_theme_sync() -> None:
    state = app_module.create_initial_state()
    updated = app_module.handle_settings_change("gemini-3.5-flash", 0.5, 10, "Otomatis", state)
    assert updated["settings"]["model_name"] == "gemini-3.5-flash"
    assert updated["settings"]["temperature"] == 0.5
    assert updated["settings"]["max_steps"] == 10
    assert updated["settings"]["approval_mode"] == "Otomatis"

    next_theme, synced_state, label = app_module.handle_theme_state_sync("dark", updated)
    assert next_theme == "dark"
    assert synced_state["theme"] == "dark"
    assert "Terang" in label


def test_html_renderers_escape_user_content() -> None:
    rendered = app_module.render_sources_html(
        [{"source_id": "<script>x</script>", "source_title": "<b>SOP</b>", "similarity": 0.9}]
    )
    assert "<script>" not in rendered
    assert "&lt;script&gt;x&lt;/script&gt;" in rendered
