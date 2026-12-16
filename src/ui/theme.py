"""
Definisi tema Pastis, variabel CSS bersama, serta skrip pengalih mode terang/gelap.
"""

from __future__ import annotations

import gradio as gr

__all__ = ["LIGHT_INIT_JS", "PASTIS_THEME", "THEME_CSS_VARS", "THEME_TOGGLE_JS"]

PASTIS_THEME = gr.themes.Base(
    primary_hue=gr.themes.colors.neutral,
    secondary_hue=gr.themes.colors.blue,
    neutral_hue=gr.themes.colors.gray,
    font=[gr.themes.GoogleFont("Geist"), gr.themes.GoogleFont("Inter"), "system-ui", "sans-serif"],
    font_mono=[gr.themes.GoogleFont("JetBrains Mono"), "monospace"],
).set(
    body_background_fill="#e8e9ed",
    body_background_fill_dark="#e8e9ed",
    block_background_fill="#ffffff",
    block_background_fill_dark="#ffffff",
    block_border_color="#ececef",
    block_border_color_dark="#ececef",
    block_radius="12px",
    input_background_fill="#ffffff",
    input_background_fill_dark="#ffffff",
    button_primary_background_fill="#111111",
    button_primary_background_fill_hover="#000000",
    button_primary_background_fill_dark="#111111",
    button_primary_text_color="#ffffff",
    button_primary_text_color_dark="#ffffff",
)

THEME_CSS_VARS = """
:root,
.dark,
body.dark,
.gradio-container {
  --nx-primary: #10a37f;
  --nx-primary-soft: #e6f6f1;
  --nx-accent: #f59e0b;
  --nx-danger: #fa6466;
  --nx-success: #19b866;
  --nx-text: #111111;
  --nx-muted: #555555;
  --nx-surface: #ffffff;
  --nx-border: #e6e7ec;
  --nx-radius: 12px;
}

.gradio-container.nx-dark {
  --nx-primary: #19b866;
  --nx-primary-soft: #14332b;
  --nx-accent: #fcd34d;
  --nx-danger: #fa6466;
  --nx-success: #3cc76a;
  --nx-text: #f1f3f5;
  --nx-muted: #a0a6b2;
  --nx-surface: #20232b;
  --nx-border: #323642;
  --nx-radius: 12px;
}
"""

THEME_TOGGLE_JS = """
(currentTheme) => {
  const nextTheme = currentTheme === "dark" ? "light" : "dark";
  const container = document.querySelector(".gradio-container");
  if (container) {
    if (nextTheme === "dark") {
      container.classList.add("nx-dark");
    } else {
      container.classList.remove("nx-dark");
    }
  }
  return [nextTheme];
}
"""

LIGHT_INIT_JS = (
    "() => { document.body.classList.remove('dark'); "
    "document.documentElement.classList.remove('dark'); }"
)
