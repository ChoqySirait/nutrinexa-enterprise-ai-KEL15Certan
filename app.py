"""
NutriNexa Enterprise AI — Dashboard Web Interaktif Gradio (Milestone T05).

Kerangka aplikasi `app.py` berbasis `gr.Blocks` + `gr.Chatbot` dengan estetika
terinspirasi Claude Desktop:
- Sidebar lipat (`gr.Sidebar`) untuk sesi baru, pengaturan agen, dan toggle tema
- Kolom kiri: alur percakapan, panel persetujuan alat (HITL), dan composer kontrol
  (Kirim, Stop, Ulangi, Sesi Baru)
- Kolom kanan: panel inspector bergaya Artifacts berisi 3 tab
  (Sumber, Jejak Penalaran, Status Alat)
- Responsif untuk desktop & HP dengan alur event defensif berbasis `gr.State`
"""

from __future__ import annotations

import html
import json
import os
import time
from collections.abc import Generator
from copy import deepcopy
from typing import Any

import gradio as gr

from src.agent_core import DEFAULT_FALLBACK_MODELS, DEFAULT_MODEL_NAME

AVAILABLE_MODELS: list[str] = [DEFAULT_MODEL_NAME, *DEFAULT_FALLBACK_MODELS]

REGISTERED_TOOLS: list[dict[str, str]] = [
    {
        "name": "retrieve_knowledge_base",
        "source": "RAG / ChromaDB",
        "description": "Pencarian dokumen SOP gizi, alergen, HACCP, dan zero-waste.",
    },
    {
        "name": "check_inventory_stock",
        "source": "MCP Server",
        "description": "Mengecek ketersediaan stok bahan pangan dan tanggal kedaluwarsa.",
    },
    {
        "name": "calculate_operational_discount",
        "source": "MCP Server",
        "description": "Menghitung diskon operasional untuk bahan mendekati kedaluwarsa.",
    },
    {
        "name": "check_transaction_status",
        "source": "MCP Server",
        "description": "Memeriksa status transaksi pengadaan atau distribusi katering.",
    },
    {
        "name": "list_food_catalog",
        "source": "MCP Server",
        "description": "Menampilkan katalog bahan pangan beserta profil nutrisi dasar.",
    },
    {
        "name": "find_ingredient_substitution",
        "source": "MCP Server (A*)",
        "description": "Mencari rute substitusi bahan pangan paling hemat biaya & nutrisi.",
    },
    {
        "name": "optimize_daily_menu",
        "source": "MCP Server (CSP)",
        "description": "Menyusun optimasi menu harian patuh kalori, stok, dan alergen.",
    },
]

SENSITIVE_TOOLS: frozenset[str] = frozenset(
    {
        "optimize_daily_menu",
        "calculate_operational_discount",
    }
)

QUICK_PROMPTS: list[list[str]] = [
    ["Susun menu harian zero-waste bebas kacang untuk 1.800 kkal dari stok tersedia."],
    ["Cari substitusi daging ayam yang setara protein jika stok dapur menipis."],
    ["Apa aturan SOP penyimpanan dingin & rotasi FEFO untuk bahan segar?"],
]

CLAUDE_PLACEHOLDER_HTML = """
<div class="nx-welcome">
  <div class="nx-welcome-badge">NutriNexa Enterprise AI</div>
  <h2>Asisten Gizi, SOP Dapur &amp; Optimasi Zero-Waste</h2>
  <p>
    Ajukan pertanyaan seputar stok bahan, substitusi nutrisi, optimasi menu katering,
    atau regulasi SOP pangan. Pantau sitasi sumber, jejak penalaran ReAct, dan status
    alat secara langsung di panel kanan.
  </p>
</div>
"""

CLAUDE_THEME = gr.themes.Soft(
    primary_hue=gr.themes.colors.emerald,
    secondary_hue=gr.themes.colors.stone,
    neutral_hue=gr.themes.colors.stone,
    font=[gr.themes.GoogleFont("Inter"), "system-ui", "sans-serif"],
    font_mono=[gr.themes.GoogleFont("JetBrains Mono"), "monospace"],
).set(
    body_background_fill="#FAF9F5",
    body_background_fill_dark="#1A1918",
    block_background_fill="#FFFFFF",
    block_background_fill_dark="#232220",
    block_border_color="#E6E4DD",
    block_border_color_dark="#34322F",
    block_radius="14px",
    button_primary_background_fill="#0F766E",
    button_primary_background_fill_hover="#115E59",
    button_primary_background_fill_dark="#10B981",
    button_primary_text_color="#FFFFFF",
    button_primary_text_color_dark="#0B1110",
)

CUSTOM_CSS = """
:root {
  --nx-bg: #FAF9F5;
  --nx-surface: #FFFFFF;
  --nx-surface-muted: #F3F1EA;
  --nx-border: #E5E3DC;
  --nx-text: #1F1E1D;
  --nx-text-muted: #6B6964;
  --nx-accent: #0F766E;
  --nx-amber-bg: #FEF3C7;
  --nx-amber-border: #F59E0B;
  --nx-amber-text: #92400E;
  --nx-ok-bg: #D1FAE5;
  --nx-ok-text: #065F46;
  --nx-err-bg: #FEE2E2;
  --nx-err-text: #991B1B;
}

.dark {
  --nx-bg: #1A1918;
  --nx-surface: #232220;
  --nx-surface-muted: #2B2A27;
  --nx-border: #363430;
  --nx-text: #ECEBE4;
  --nx-text-muted: #A3A098;
  --nx-accent: #10B981;
  --nx-amber-bg: #3A2C12;
  --nx-amber-border: #D97706;
  --nx-amber-text: #FCD34D;
  --nx-ok-bg: #12352A;
  --nx-ok-text: #6EE7B7;
  --nx-err-bg: #3B1818;
  --nx-err-text: #FCA5A5;
}

.gradio-container {
  background: var(--nx-bg) !important;
  color: var(--nx-text) !important;
  max-width: 1480px !important;
  margin: 0 auto !important;
  padding: 10px 14px !important;
}

#nx-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  padding: 8px 14px;
  background: var(--nx-surface);
  border: 1px solid var(--nx-border);
  border-radius: 12px;
  margin-bottom: 8px;
}

.nx-brand {
  display: flex;
  align-items: center;
  gap: 10px;
}

.nx-logo {
  width: 32px;
  height: 32px;
  border-radius: 9px;
  background: var(--nx-accent);
  color: #FFFFFF;
  font-weight: 700;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  font-size: 14px;
  flex-shrink: 0;
}

.nx-title {
  font-weight: 650;
  font-size: 14.5px;
  color: var(--nx-text);
  line-height: 1.2;
}

.nx-subtitle {
  font-size: 11.5px;
  color: var(--nx-text-muted);
}

.nx-status-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 4px 10px;
  border-radius: 999px;
  font-size: 12px;
  font-weight: 600;
  background: var(--nx-surface-muted);
  color: var(--nx-text);
  border: 1px solid var(--nx-border);
}

#nx-main-row {
  height: calc(100vh - 94px);
  min-height: 500px;
  align-items: stretch !important;
  gap: 12px !important;
}

#nx-chat-col {
  min-width: 0;
  height: 100%;
  display: flex !important;
  flex-direction: column !important;
  gap: 8px !important;
}

#nx-inspector-col {
  min-width: 0;
  height: 100%;
  display: flex !important;
  flex-direction: column !important;
}

#nx-chatbot {
  flex: 1 1 auto !important;
  min-height: 220px !important;
  height: 100% !important;
  border-radius: 14px !important;
  border: 1px solid var(--nx-border) !important;
  background: var(--nx-surface) !important;
}

.nx-welcome {
  max-width: 500px;
  margin: 24px auto;
  padding: 16px 20px;
  text-align: center;
  color: var(--nx-text);
}

.nx-welcome-badge {
  display: inline-block;
  padding: 4px 12px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  background: var(--nx-surface-muted);
  color: var(--nx-accent);
  border: 1px solid var(--nx-border);
  margin-bottom: 10px;
}

.nx-welcome h2 {
  font-size: 19px;
  font-weight: 650;
  margin: 0 0 8px 0;
}

.nx-welcome p {
  font-size: 13px;
  line-height: 1.5;
  color: var(--nx-text-muted);
  margin: 0;
}

#nx-composer {
  flex: 0 0 auto;
  background: var(--nx-surface);
  border: 1px solid var(--nx-border);
  border-radius: 14px;
  padding: 8px 10px;
  margin-top: 0;
}

#nx-examples {
  flex: 0 0 auto;
  margin-top: 0 !important;
}

#nx-examples .gallery {
  gap: 6px !important;
}

#nx-approval-panel {
  flex: 0 0 auto;
  background: var(--nx-amber-bg);
  border: 1px solid var(--nx-amber-border);
  border-radius: 12px;
  padding: 10px 12px;
  margin-top: 0;
}

.nx-approval-title {
  font-weight: 650;
  font-size: 13px;
  color: var(--nx-amber-text);
  margin-bottom: 4px;
}

.nx-approval-body {
  font-size: 12px;
  color: var(--nx-text);
}

.nx-approval-body pre {
  background: var(--nx-surface);
  border: 1px solid var(--nx-border);
  border-radius: 8px;
  padding: 8px;
  margin-top: 6px;
  overflow-x: auto;
  font-size: 11.5px;
  max-height: 120px;
}

#nx-inspector-tabs {
  flex: 1 1 auto;
  height: 100%;
  overflow-y: auto;
  background: var(--nx-surface);
  border: 1px solid var(--nx-border);
  border-radius: 14px;
  padding: 8px 10px;
}

.nx-panel-empty {
  padding: 28px 14px;
  text-align: center;
  color: var(--nx-text-muted);
  font-size: 13px;
  border: 1px dashed var(--nx-border);
  border-radius: 10px;
  margin-top: 8px;
}

.nx-card {
  background: var(--nx-surface-muted);
  border: 1px solid var(--nx-border);
  border-radius: 10px;
  padding: 10px 12px;
  margin-bottom: 8px;
}

.nx-card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}

.nx-card-title {
  font-weight: 600;
  font-size: 13px;
  color: var(--nx-text);
}

.nx-card-meta {
  font-size: 11.5px;
  color: var(--nx-text-muted);
}

.nx-badge {
  display: inline-block;
  padding: 2px 8px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  background: var(--nx-surface);
  border: 1px solid var(--nx-border);
  color: var(--nx-text);
}

.nx-badge-ok {
  background: var(--nx-ok-bg);
  color: var(--nx-ok-text);
  border-color: transparent;
}

.nx-badge-err {
  background: var(--nx-err-bg);
  color: var(--nx-err-text);
  border-color: transparent;
}

.nx-badge-wait {
  background: var(--nx-amber-bg);
  color: var(--nx-amber-text);
  border-color: transparent;
}

.nx-code-inline {
  font-family: monospace;
  font-size: 11.5px;
  background: var(--nx-surface);
  padding: 2px 6px;
  border-radius: 6px;
  border: 1px solid var(--nx-border);
}

@media (max-width: 768px) {
  #nx-header {
    flex-direction: column;
    align-items: flex-start;
  }
  #nx-main-row {
    height: auto;
    min-height: 0;
  }
  #nx-chat-col, #nx-inspector-col {
    height: auto;
  }
  #nx-chatbot {
    height: 360px !important;
  }
  #nx-inspector-tabs {
    min-height: 280px;
    height: auto;
  }
  .nx-action-row {
    gap: 6px !important;
  }
}
"""

THEME_TOGGLE_JS = """
(currentTheme, sessionState) => {
  const nextTheme = currentTheme === "dark" ? "light" : "dark";
  const root = document.documentElement;
  const body = document.body;
  if (nextTheme === "dark") {
    root.classList.add("dark");
    body.classList.add("dark");
  } else {
    root.classList.remove("dark");
    body.classList.remove("dark");
  }
  return [nextTheme, sessionState];
}
"""


def _default_tool_statuses() -> list[dict[str, str]]:
    return [
        {
            "name": tool["name"],
            "source": tool["source"],
            "description": tool["description"],
            "status": "Siap",
            "detail": "Belum dipanggil pada sesi ini",
        }
        for tool in REGISTERED_TOOLS
    ]


def create_initial_state() -> dict[str, Any]:
    """Membuat state sesi awal yang terisolasi per pengguna (`gr.State`)."""
    return {
        "messages": [],
        "last_user_prompt": "",
        "is_running": False,
        "sources": [],
        "thought_steps": [],
        "tool_statuses": _default_tool_statuses(),
        "pending_approval": None,
        "theme": "light",
        "settings": {
            "model_name": DEFAULT_MODEL_NAME,
            "temperature": 0.2,
            "max_steps": 8,
            "approval_mode": "Manual (Human-in-the-Loop)",
        },
    }


def render_header_status(status_text: str) -> str:
    safe_status = html.escape(status_text)
    return f"""
    <div id="nx-header">
      <div class="nx-brand">
        <div class="nx-logo">N</div>
        <div>
          <div class="nx-title">NutriNexa Enterprise AI</div>
          <div class="nx-subtitle">Zero-Waste Culinary, Nutrition &amp; SOP Assistant</div>
        </div>
      </div>
      <div class="nx-status-pill">● {safe_status}</div>
    </div>
    """


def render_sources_html(sources: list[dict[str, Any]]) -> str:
    """Merender kartu sitasi sumber untuk Tab Sumber."""
    if not sources:
        return (
            '<div class="nx-panel-empty">'
            "Belum ada sumber dokumen yang disitasi pada sesi ini.<br/>"
            "Ajukan pertanyaan terkait SOP gizi, alergen, atau limbah pangan."
            "</div>"
        )

    cards: list[str] = []
    for src in sources:
        source_id = html.escape(str(src.get("source_id", "DOC")))
        chunk_id = html.escape(str(src.get("chunk_id", "-")))
        title = html.escape(str(src.get("source_title", "Dokumen SOP NutriNexa")))
        section = html.escape(str(src.get("section_title", "")))
        snippet = html.escape(str(src.get("snippet", "")))
        similarity = src.get("similarity")
        sim_label = f"{float(similarity) * 100:.1f}% match" if similarity is not None else "Verified"
        page_start = src.get("page_start")
        page_info = f"Hal. {page_start}" if page_start is not None else "Korpus Internal"

        cards.append(
            f"""
            <div class="nx-card">
              <div class="nx-card-head">
                <span class="nx-card-title">{title}</span>
                <span class="nx-badge nx-badge-ok">{html.escape(sim_label)}</span>
              </div>
              <div class="nx-card-meta">
                <span class="nx-code-inline">{source_id} | {chunk_id}</span>
                &nbsp;·&nbsp; {html.escape(page_info)}
                {f" · {section}" if section else ""}
              </div>
              {f'<p style="margin:6px 0 0 0;font-size:12.5px;">{snippet}</p>' if snippet else ""}
            </div>
            """
        )
    return "".join(cards)


def render_reasoning_html(steps: list[dict[str, Any]]) -> str:
    """Merender jejak penalaran Thought -> Action -> Observation untuk Tab Jejak Penalaran."""
    if not steps:
        return (
            '<div class="nx-panel-empty">'
            "Jejak penalaran ReAct akan tampil di sini saat agen memproses pertanyaan."
            "</div>"
        )

    blocks: list[str] = []
    for step in steps:
        num = html.escape(str(step.get("step_number", "?")))
        thought = html.escape(str(step.get("thought", "")))
        action_name = step.get("action_name")
        action_input = step.get("action_input")
        is_error = bool(step.get("is_error", False))
        is_self_corr = bool(step.get("is_self_correction", False))
        latency = step.get("latency_ms", 0.0)

        badge_cls = "nx-badge-err" if is_error else "nx-badge-ok"
        badge_txt = "ERROR" if is_error else "OK"
        if is_self_corr:
            badge_txt = "SELF-CORRECTION"
            badge_cls = "nx-badge-wait"

        action_html = ""
        if action_name:
            args_str = html.escape(json.dumps(action_input or {}, ensure_ascii=False))
            action_html = (
                f'<div class="nx-card-meta" style="margin-top:4px;">'
                f'<b>Action:</b> <span class="nx-code-inline">{html.escape(str(action_name))}</span> '
                f'<span class="nx-code-inline">{args_str}</span></div>'
            )

        blocks.append(
            f"""
            <div class="nx-card">
              <div class="nx-card-head">
                <span class="nx-card-title">Step {num}</span>
                <span>
                  <span class="nx-badge {badge_cls}">{badge_txt}</span>
                  <span class="nx-card-meta">&nbsp;{float(latency):.0f} ms</span>
                </span>
              </div>
              <div style="font-size:12.5px;"><b>Thought:</b> {thought}</div>
              {action_html}
            </div>
            """
        )
    return "".join(blocks)


def render_tools_html(tool_statuses: list[dict[str, str]]) -> str:
    """Merender status seluruh tool MCP dan RAG pada Tab Status Alat."""
    if not tool_statuses:
        tool_statuses = _default_tool_statuses()

    cards: list[str] = []
    for item in tool_statuses:
        name = html.escape(item.get("name", "tool"))
        source = html.escape(item.get("source", "MCP"))
        desc = html.escape(item.get("description", ""))
        status = item.get("status", "Siap")
        detail = html.escape(item.get("detail", ""))

        badge_cls = "nx-badge"
        if status in {"Selesai", "Disetujui"}:
            badge_cls = "nx-badge nx-badge-ok"
        elif status in {"Menunggu Izin", "Berjalan"}:
            badge_cls = "nx-badge nx-badge-wait"
        elif status in {"Error", "Ditolak"}:
            badge_cls = "nx-badge nx-badge-err"

        cards.append(
            f"""
            <div class="nx-card">
              <div class="nx-card-head">
                <span class="nx-card-title"><span class="nx-code-inline">{name}</span></span>
                <span class="{badge_cls}">{html.escape(status)}</span>
              </div>
              <div class="nx-card-meta">{source} · {desc}</div>
              {f'<div class="nx-card-meta" style="margin-top:4px;">{detail}</div>' if detail else ""}
            </div>
            """
        )
    return "".join(cards)


def render_approval_html(pending: dict[str, Any] | None) -> str:
    """Merender isi panel persetujuan alat (Human-in-the-Loop)."""
    if not pending:
        return ""
    tool_name = html.escape(str(pending.get("tool_name", "")))
    reason = html.escape(str(pending.get("reason", "Alat ini mengubah atau menghitung rencana operasional.")))
    args_pretty = html.escape(json.dumps(pending.get("args", {}), indent=2, ensure_ascii=False))
    return f"""
    <div class="nx-approval-title">⏳ Menunggu Persetujuan Alat: <span class="nx-code-inline">{tool_name}</span></div>
    <div class="nx-approval-body">
      <div>{reason}</div>
      <pre>{args_pretty}</pre>
    </div>
    """


def _update_tool_status(
    tool_statuses: list[dict[str, str]],
    tool_name: str,
    status: str,
    detail: str,
) -> list[dict[str, str]]:
    updated = deepcopy(tool_statuses)
    for item in updated:
        if item["name"] == tool_name:
            item["status"] = status
            item["detail"] = detail
            break
    return updated


def _select_simulated_plan(prompt: str) -> dict[str, Any]:
    """
    Menyusun rencana respon terstruktur berbasis konteks prompt.
    Memudahkan uji UX shell & panel persetujuan alat sebelum integrasi penuh tim.
    """
    lower = prompt.lower()
    if any(k in lower for k in ("menu", "optimasi", "kalori", "alergen", "kacang")):
        return {
            "tool_name": "optimize_daily_menu",
            "args": {
                "target_calories": 1800,
                "excluded_allergens": ["kacang"],
                "prioritize_zero_waste": True,
            },
            "reason": "Menjalankan solver CSP optimasi menu harian berdasarkan stok inventaris & batasan alergen.",
            "sources": [
                {
                    "source_id": "PEDOMAN-PGRS-2013",
                    "chunk_id": "PEDOMAN-PGRS-2013_p4_c2",
                    "source_title": "Pedoman Pelayanan Gizi Rumah Sakit (PGRS)",
                    "section_title": "Perencanaan Menu & Restriksi Alergen",
                    "page_start": 4,
                    "similarity": 0.92,
                    "snippet": "Menu katering institusi wajib memverifikasi bebas alergen prioritas serta menyesuaikan porsi kalori harian.",
                }
            ],
            "answer": (
                "Rekomendasi menu harian **zero-waste** bebas kacang (±1.800 kkal) telah disusun "
                "berdasarkan prioritas stok FEFO [PEDOMAN-PGRS-2013 | PEDOMAN-PGRS-2013_p4_c2].\n\n"
                "- **Pagi:** Bubur oat rempah + telur rebus + buah pepaya\n"
                "- **Siang:** Nasi merah, pepes tahu kemangi, tumis labu siam\n"
                "- **Malam:** Sup ikan kuah bening + tempe panggang"
            ),
        }

    if any(k in lower for k in ("substitusi", "ganti", "ayam", "protein")):
        return {
            "tool_name": "find_ingredient_substitution",
            "args": {"ingredient": "daging_ayam", "max_cost_delta": 0.15},
            "reason": "Mencari rute substitusi bahan pangan terhemat via graf A*.",
            "sources": [
                {
                    "source_id": "PEDOMAN-SUBSTITUSI-PROTEIN",
                    "chunk_id": "PEDOMAN-SUBSTITUSI-PROTEIN_p2_c1",
                    "source_title": "Pedoman Substitusi Protein Pangan",
                    "section_title": "Padanan Protein Hewani & Nabati",
                    "page_start": 2,
                    "similarity": 0.90,
                    "snippet": "Daging ayam dapat disubstitusi dengan kombinasi ikan kembung atau tahu-tempe terfortifikasi.",
                }
            ],
            "answer": (
                "Jalur substitusi paling optimal untuk **daging ayam** adalah kombinasi "
                "**ikan kembung** atau **tempe + telur** dengan selisih nutrisi minimal "
                "[PEDOMAN-SUBSTITUSI-PROTEIN | PEDOMAN-SUBSTITUSI-PROTEIN_p2_c1]."
            ),
        }

    return {
        "tool_name": "retrieve_knowledge_base",
        "args": {"query": prompt, "top_k": 3},
        "reason": "Mengambil rujukan SOP resmi NutriNexa dari ChromaDB.",
        "sources": [
            {
                "source_id": "SOP-ROTASI-FEFO-FIFO",
                "chunk_id": "SOP-ROTASI-FEFO-FIFO_p1_c1",
                "source_title": "SOP Rotasi Inventaris FEFO & FIFO Dapur",
                "section_title": "Standar Penyimpanan Dingin",
                "page_start": 1,
                "similarity": 0.94,
                "snippet": "Bahan segar wajib menerapkan prinsip First-Expired-First-Out (FEFO) pada suhu chiller 0–4 °C.",
            }
        ],
        "answer": (
            "Berdasarkan SOP rotasi inventaris dapur, bahan pangan segar wajib disimpan "
            "pada suhu chiller **0–4 °C** dengan label tanggal masuk dan urutan pakai **FEFO** "
            "(*First-Expired-First-Out*) untuk menekan limbah pangan "
            "[SOP-ROTASI-FEFO-FIFO | SOP-ROTASI-FEFO-FIFO_p1_c1]."
        ),
    }


def _try_live_agent_response(prompt: str, state: dict[str, Any]) -> dict[str, Any] | None:
    """
    Mencoba memanggil `NutriNexaReActAgent` bila GEMINI_API_KEY aktif dan `USE_LIVE_AGENT=1`.
    Jika belum diaktifkan, mengembalikan `None` agar UI tetap berjalan aman via mode simulasi.
    """
    if os.getenv("NUTRINEXA_LIVE_AGENT") != "1":
        return None
    if not (os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")):
        return None

    from src.agent_core import NutriNexaReActAgent
    from src.rag_knowledge_tool import build_rag_local_tool

    settings = state["settings"]
    rag_tool = build_rag_local_tool()
    agent = NutriNexaReActAgent(
        model_name=settings["model_name"],
        temperature=float(settings["temperature"]),
        max_steps=int(settings["max_steps"]),
        extra_tools=[rag_tool],
    )
    result = agent.run(prompt)
    return {
        "answer": result.answer,
        "thought_steps": [s.to_dict() for s in result.steps],
        "sources": [],
    }


_KEEP_TEXTBOX = object()


def _build_ui_outputs(
    state: dict[str, Any],
    status_text: str,
    textbox_value: Any = _KEEP_TEXTBOX,
) -> tuple[Any, ...]:
    pending = state.get("pending_approval")
    is_running = bool(state.get("is_running", False))
    has_history = bool(state.get("last_user_prompt"))
    resolved_textbox = gr.skip() if textbox_value is _KEEP_TEXTBOX else textbox_value

    return (
        state,
        state["messages"],
        resolved_textbox,
        render_header_status(status_text),
        render_sources_html(state["sources"]),
        render_reasoning_html(state["thought_steps"]),
        render_tools_html(state["tool_statuses"]),
        gr.update(visible=pending is not None),
        render_approval_html(pending),
        gr.update(interactive=not is_running),
        gr.update(interactive=is_running),
        gr.update(interactive=(not is_running) and has_history),
    )


def handle_submit(
    user_message: str,
    state: dict[str, Any] | None,
) -> Generator[tuple[Any, ...], None, None]:
    """Menjalankan alur kirim pesan dengan streaming progres, HITL, dan guard anti-crash."""
    state = deepcopy(state) if isinstance(state, dict) else create_initial_state()

    try:
        cleaned = (user_message or "").strip()
        if not cleaned:
            gr.Warning("Masukkan pertanyaan terlebih dahulu sebelum mengirim.")
            yield _build_ui_outputs(state, "Siap", textbox_value="")
            return

        if state.get("is_running"):
            gr.Warning("Agen sedang memproses permintaan sebelumnya. Tekan Stop jika ingin membatalkan.")
            yield _build_ui_outputs(state, "Sedang memproses...")
            return

        if state.get("pending_approval") is not None:
            gr.Warning("Selesaikan persetujuan alat (Izinkan / Tolak) terlebih dahulu.")
            yield _build_ui_outputs(state, "Menunggu persetujuan alat")
            return

        state["is_running"] = True
        state["last_user_prompt"] = cleaned
        state["messages"].append({"role": "user", "content": cleaned})
        state["messages"].append({"role": "assistant", "content": "⏳ *Menganalisis kebutuhan & menyusun rencana ReAct...*"})

        plan = _select_simulated_plan(cleaned)
        tool_name = plan["tool_name"]

        state["thought_steps"] = [
            {
                "step_number": 1,
                "thought": f"Mengidentifikasi kebutuhan kueri dan memilih alat `{tool_name}`.",
                "action_name": tool_name,
                "action_input": plan["args"],
                "is_error": False,
                "is_self_correction": False,
                "latency_ms": 42.0,
            }
        ]
        state["tool_statuses"] = _update_tool_status(
            state["tool_statuses"],
            tool_name,
            "Berjalan",
            "Menyiapkan parameter eksekusi...",
        )

        yield _build_ui_outputs(state, f"Memproses ({tool_name})...", textbox_value="")
        time.sleep(0.25)

        manual_approval = state["settings"]["approval_mode"].startswith("Manual")
        if manual_approval and tool_name in SENSITIVE_TOOLS:
            state["is_running"] = False
            state["pending_approval"] = {
                "tool_name": tool_name,
                "args": plan["args"],
                "reason": plan["reason"],
                "plan": plan,
            }
            state["tool_statuses"] = _update_tool_status(
                state["tool_statuses"],
                tool_name,
                "Menunggu Izin",
                "Menunggu persetujuan pengguna pada panel HITL.",
            )
            state["messages"][-1] = {
                "role": "assistant",
                "content": (
                    f"⏸️ Eksekusi alat `{tool_name}` dijeda untuk persetujuan Anda. "
                    "Silakan klik **Izinkan & Jalankan** atau **Tolak** di bawah."
                ),
            }
            yield _build_ui_outputs(state, "Menunggu persetujuan alat")
            return

        live_result = _try_live_agent_response(cleaned, state)
        if live_result is not None:
            state["messages"][-1] = {"role": "assistant", "content": live_result["answer"]}
            state["thought_steps"] = live_result["thought_steps"] or state["thought_steps"]
            state["sources"] = live_result["sources"]
        else:
            state["sources"] = plan["sources"]
            state["thought_steps"].append(
                {
                    "step_number": 2,
                    "thought": "Hasil observasi alat valid; menyusun jawaban terverifikasi.",
                    "action_name": None,
                    "action_input": None,
                    "is_error": False,
                    "is_self_correction": False,
                    "latency_ms": 38.0,
                }
            )
            state["messages"][-1] = {"role": "assistant", "content": plan["answer"]}

        state["tool_statuses"] = _update_tool_status(
            state["tool_statuses"],
            tool_name,
            "Selesai",
            "Eksekusi berhasil pada giliran terakhir.",
        )
        state["is_running"] = False
        yield _build_ui_outputs(state, "Siap")

    except Exception as exc:  # noqa: BLE001 — batas UI defensif agar event Gradio tidak crash
        state["is_running"] = False
        state["pending_approval"] = None
        gr.Warning(f"Terjadi kendala saat memproses permintaan: {exc}")
        if state["messages"] and state["messages"][-1].get("role") == "assistant":
            state["messages"][-1] = {
                "role": "assistant",
                "content": f"⚠️ Permintaan tidak dapat diselesaikan karena kendala internal: `{exc}`",
            }
        yield _build_ui_outputs(state, "Kendala ditangani dengan aman")


def handle_stop(state: dict[str, Any] | None) -> tuple[Any, ...]:
    """Menghentikan proses yang berjalan tanpa merusak riwayat chat."""
    state = deepcopy(state) if isinstance(state, dict) else create_initial_state()
    try:
        was_running = bool(state.get("is_running"))
        state["is_running"] = False
        if was_running and state["messages"] and state["messages"][-1].get("role") == "assistant":
            state["messages"][-1] = {
                "role": "assistant",
                "content": "⏹️ Generasi dihentikan oleh pengguna.",
            }
        elif not was_running:
            gr.Info("Tidak ada proses yang sedang berjalan.")
        return _build_ui_outputs(state, "Dihentikan oleh pengguna")
    except Exception as exc:  # noqa: BLE001 — batas UI defensif agar event Gradio tidak crash
        state["is_running"] = False
        gr.Warning(f"Gagal menghentikan proses: {exc}")
        return _build_ui_outputs(state, "Siap")


def handle_retry(state: dict[str, Any] | None) -> Generator[tuple[Any, ...], None, None]:
    """Mengulang pertanyaan terakhir pengguna secara aman."""
    state = deepcopy(state) if isinstance(state, dict) else create_initial_state()
    last_prompt = (state.get("last_user_prompt") or "").strip()

    if not last_prompt:
        gr.Info("Belum ada pertanyaan sebelumnya untuk diulangi.")
        yield _build_ui_outputs(state, "Siap")
        return

    if state.get("is_running"):
        gr.Warning("Tunggu proses selesai atau tekan Stop sebelum mengulangi.")
        yield _build_ui_outputs(state, "Sedang memproses...")
        return

    state["pending_approval"] = None
    if state["messages"] and state["messages"][-1].get("role") == "assistant":
        state["messages"].pop()
    if state["messages"] and state["messages"][-1].get("role") == "user":
        state["messages"].pop()

    yield from handle_submit(last_prompt, state)


def handle_new_session(state: dict[str, Any] | None) -> tuple[Any, ...]:
    """Mereset sesi percakapan dengan mempertahankan preferensi tema & pengaturan."""
    prev_state = state if isinstance(state, dict) else create_initial_state()
    fresh = create_initial_state()
    fresh["theme"] = prev_state.get("theme", "light")
    fresh["settings"] = deepcopy(prev_state.get("settings", fresh["settings"]))
    return _build_ui_outputs(fresh, "Sesi baru siap", textbox_value="")


def handle_tool_approval(approved: bool, state: dict[str, Any] | None) -> tuple[Any, ...]:
    """Memproses keputusan Setujui atau Tolak pada panel persetujuan alat (HITL)."""
    state = deepcopy(state) if isinstance(state, dict) else create_initial_state()
    try:
        pending = state.get("pending_approval")
        if not pending:
            gr.Info("Tidak ada permintaan persetujuan alat yang tertunda.")
            return _build_ui_outputs(state, "Siap")

        tool_name = pending["tool_name"]
        plan = pending["plan"]
        state["pending_approval"] = None

        if approved:
            state["sources"] = plan["sources"]
            state["thought_steps"].append(
                {
                    "step_number": len(state["thought_steps"]) + 1,
                    "thought": f"Pengguna menyetujui eksekusi `{tool_name}`; mengeksekusi dan menyusun jawaban.",
                    "action_name": tool_name,
                    "action_input": pending["args"],
                    "is_error": False,
                    "is_self_correction": False,
                    "latency_ms": 64.0,
                }
            )
            state["tool_statuses"] = _update_tool_status(
                state["tool_statuses"],
                tool_name,
                "Disetujui",
                "Disetujui pengguna dan selesai dijalankan.",
            )
            if state["messages"] and state["messages"][-1].get("role") == "assistant":
                state["messages"][-1] = {"role": "assistant", "content": plan["answer"]}
            return _build_ui_outputs(state, "Alat disetujui & selesai")

        state["thought_steps"].append(
            {
                "step_number": len(state["thought_steps"]) + 1,
                "thought": f"Pengguna menolak eksekusi `{tool_name}`; proses dihentikan sesuai prinsip Human Agency.",
                "action_name": tool_name,
                "action_input": pending["args"],
                "is_error": True,
                "is_self_correction": False,
                "latency_ms": 5.0,
            }
        )
        state["tool_statuses"] = _update_tool_status(
            state["tool_statuses"],
            tool_name,
            "Ditolak",
            "Eksekusi dibatalkan oleh pengguna.",
        )
        if state["messages"] and state["messages"][-1].get("role") == "assistant":
            state["messages"][-1] = {
                "role": "assistant",
                "content": f"🚫 Eksekusi alat `{tool_name}` dibatalkan atas permintaan Anda.",
            }
        return _build_ui_outputs(state, "Alat ditolak pengguna")
    except Exception as exc:  # noqa: BLE001 — batas UI defensif agar event Gradio tidak crash
        state["pending_approval"] = None
        gr.Warning(f"Gagal memproses persetujuan alat: {exc}")
        return _build_ui_outputs(state, "Siap")


def handle_settings_change(
    model_name: str,
    temperature: float,
    max_steps: int,
    approval_mode: str,
    state: dict[str, Any] | None,
) -> dict[str, Any]:
    """Menyimpan pengaturan agen ke state sesi secara aman."""
    state = deepcopy(state) if isinstance(state, dict) else create_initial_state()
    state["settings"] = {
        "model_name": model_name or DEFAULT_MODEL_NAME,
        "temperature": max(0.0, min(1.0, float(temperature))),
        "max_steps": max(1, min(12, int(max_steps))),
        "approval_mode": approval_mode or "Manual (Human-in-the-Loop)",
    }
    return state


def handle_theme_state_sync(next_theme: str, state: dict[str, Any] | None) -> tuple[str, dict[str, Any], str]:
    """Menyinkronkan state tema saat tombol Light/Dark ditekan."""
    state = deepcopy(state) if isinstance(state, dict) else create_initial_state()
    normalized = "dark" if next_theme == "dark" else "light"
    state["theme"] = normalized
    label = "☀️ Mode Terang" if normalized == "dark" else "🌙 Mode Gelap"
    return normalized, state, label


def build_demo() -> gr.Blocks:
    """Membangun dan mengembalikan instance `gr.Blocks` NutriNexa Dashboard."""
    initial = create_initial_state()

    with gr.Blocks(title="NutriNexa Enterprise AI", fill_width=True) as demo:
        session_state = gr.State(value=initial)
        theme_state = gr.State(value=initial["theme"])

        with gr.Sidebar(label="NutriNexa Kontrol", open=False, width=300, position="left"):
            gr.Markdown("### Sesi & Tampilan")
            sidebar_new_btn = gr.Button("＋ Sesi Baru", variant="primary")
            theme_toggle_btn = gr.Button("🌙 Mode Gelap", variant="secondary")

            gr.Markdown("### Pengaturan Agen")
            model_dropdown = gr.Dropdown(
                label="Model Gemini",
                choices=AVAILABLE_MODELS,
                value=DEFAULT_MODEL_NAME,
            )
            temperature_slider = gr.Slider(
                label="Temperature",
                minimum=0.0,
                maximum=1.0,
                step=0.05,
                value=0.2,
            )
            max_steps_slider = gr.Slider(
                label="Batas Langkah ReAct (max_steps)",
                minimum=1,
                maximum=12,
                step=1,
                value=8,
            )
            approval_radio = gr.Radio(
                label="Mode Persetujuan Alat",
                choices=["Manual (Human-in-the-Loop)", "Otomatis"],
                value="Manual (Human-in-the-Loop)",
            )

        header_html = gr.HTML(value=render_header_status("Siap"))

        with gr.Row(equal_height=True, elem_id="nx-main-row"):
            with gr.Column(scale=3, min_width=340, elem_id="nx-chat-col"):
                chatbot = gr.Chatbot(
                    value=[],
                    label="Percakapan NutriNexa",
                    show_label=False,
                    height=None,
                    layout="panel",
                    placeholder=CLAUDE_PLACEHOLDER_HTML,
                    buttons=["copy", "copy_all"],
                    elem_id="nx-chatbot",
                )

                with gr.Group(visible=False, elem_id="nx-approval-panel") as approval_panel:
                    approval_html = gr.HTML(value="")
                    with gr.Row():
                        approve_btn = gr.Button("✅ Izinkan & Jalankan", variant="primary", size="sm")
                        reject_btn = gr.Button("✕ Tolak", variant="stop", size="sm")

                with gr.Group(elem_id="nx-composer"):
                    msg_input = gr.Textbox(
                        placeholder="Tanyakan soal stok bahan, substitusi nutrisi, optimasi menu, atau SOP gizi...",
                        show_label=False,
                        lines=1,
                        max_lines=4,
                        autofocus=True,
                    )
                    with gr.Row(elem_classes=["nx-action-row"]):
                        send_btn = gr.Button("Kirim", variant="primary", size="sm", scale=2)
                        stop_btn = gr.Button("Stop", variant="stop", size="sm", interactive=False, scale=1)
                        retry_btn = gr.Button("Ulangi", variant="secondary", size="sm", interactive=False, scale=1)
                        new_session_btn = gr.Button("Sesi Baru", variant="secondary", size="sm", scale=1)

                gr.Examples(
                    examples=QUICK_PROMPTS,
                    inputs=[msg_input],
                    label="Contoh Cepat",
                    elem_id="nx-examples",
                )

            with (
                gr.Column(scale=2, min_width=300, elem_id="nx-inspector-col"),
                gr.Tabs(elem_id="nx-inspector-tabs"),
            ):
                with gr.Tab("Sumber"):
                    sources_html = gr.HTML(value=render_sources_html([]))
                with gr.Tab("Jejak Penalaran"):
                    reasoning_html = gr.HTML(value=render_reasoning_html([]))
                with gr.Tab("Status Alat"):
                    tools_html = gr.HTML(value=render_tools_html(initial["tool_statuses"]))

        ui_outputs = [
            session_state,
            chatbot,
            msg_input,
            header_html,
            sources_html,
            reasoning_html,
            tools_html,
            approval_panel,
            approval_html,
            send_btn,
            stop_btn,
            retry_btn,
        ]

        send_event = send_btn.click(
            fn=handle_submit,
            inputs=[msg_input, session_state],
            outputs=ui_outputs,
        )
        submit_event = msg_input.submit(
            fn=handle_submit,
            inputs=[msg_input, session_state],
            outputs=ui_outputs,
        )
        retry_event = retry_btn.click(
            fn=handle_retry,
            inputs=[session_state],
            outputs=ui_outputs,
        )

        stop_btn.click(
            fn=handle_stop,
            inputs=[session_state],
            outputs=ui_outputs,
            cancels=[send_event, submit_event, retry_event],
        )

        new_session_btn.click(
            fn=handle_new_session,
            inputs=[session_state],
            outputs=ui_outputs,
            cancels=[send_event, submit_event, retry_event],
        )
        sidebar_new_btn.click(
            fn=handle_new_session,
            inputs=[session_state],
            outputs=ui_outputs,
            cancels=[send_event, submit_event, retry_event],
        )

        approve_btn.click(
            fn=lambda st: handle_tool_approval(True, st),
            inputs=[session_state],
            outputs=ui_outputs,
        )
        reject_btn.click(
            fn=lambda st: handle_tool_approval(False, st),
            inputs=[session_state],
            outputs=ui_outputs,
        )

        for control in (model_dropdown, temperature_slider, max_steps_slider, approval_radio):
            control.change(
                fn=handle_settings_change,
                inputs=[model_dropdown, temperature_slider, max_steps_slider, approval_radio, session_state],
                outputs=[session_state],
            )

        theme_toggle_btn.click(
            fn=handle_theme_state_sync,
            inputs=[theme_state, session_state],
            outputs=[theme_state, session_state, theme_toggle_btn],
            js=THEME_TOGGLE_JS,
        )

    return demo


if __name__ == "__main__":
    app = build_demo()
    app.launch(theme=CLAUDE_THEME, css=CUSTOM_CSS)
