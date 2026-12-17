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
  --nx-accent: #d97706;
  --nx-danger: #dc4c4e;
  --nx-danger-soft: #fdecec;
  --nx-danger-text: #991b1b;
  --nx-success: #16a34a;
  --nx-text: #111827;
  --nx-muted: #4b5563;
  --nx-surface: #ffffff;
  --nx-border: #e5e7eb;
  --nx-radius: 12px;
}

.gradio-container.nx-dark {
  --nx-primary: #22c55e;
  --nx-primary-soft: #14332b;
  --nx-accent: #fbbf24;
  --nx-danger: #f87171;
  --nx-danger-soft: #3b1c20;
  --nx-danger-text: #fecaca;
  --nx-success: #34d399;
  --nx-text: #f3f4f6;
  --nx-muted: #b0b7c3;
  --nx-surface: #1f242d;
  --nx-border: #323846;
  --nx-radius: 12px;
}
"""

THEME_TOGGLE_JS = """
(currentTheme) => {
  const container = document.querySelector(".gradio-container");
  const isDark = container ? container.classList.contains("nx-dark") : currentTheme === "dark";
  const nextTheme = isDark ? "light" : "dark";
  if (container) {
    container.classList.toggle("nx-dark", nextTheme === "dark");
  }
  return [nextTheme];
}
"""

LIGHT_INIT_JS = (
    "() => { document.body.classList.remove('dark'); "
    "document.documentElement.classList.remove('dark'); }"
)
