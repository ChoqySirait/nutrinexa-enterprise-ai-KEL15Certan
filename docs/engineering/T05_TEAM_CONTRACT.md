# Kontrak Tim Milestone 5 — Dashboard Gradio NutriNexa

Dokumen ini adalah acuan bersama untuk seluruh anggota dan asisten kode masing-masing.
Jika ada yang bertentangan dengan dokumen ini, ikuti dokumen ini dan tulis usulan perubahan di deskripsi Pull Request.

## 1. Alur data

```
NutriNexaAgentService.arun(query, session, on_event, stream=True, approval_handler, max_steps)
        │  AgentEvent (lihat src/ui/contracts.py)
        ▼
RunController.stream()  ── asyncio.Queue + throttle ±80 ms ──►  RunViewState (snapshot)
        │                                                        │
        │  reducer.apply_event / finalize_run                    ▼
        │                                         presenters (fungsi murni → HTML/Markdown)
        ▼                                                        │
handlers.py (Gradio async generator) ◄───────────────────────────┘
        ▼
layout.py (gr.Blocks)  ◄── app.py (bootstrap)
```

- Presenter **hanya** membaca `RunViewState`, `HealthView`, `UiSessionState`. Presenter tidak pernah membaca `AgentEvent` atau `AgentRunResult` secara langsung.
- Keadaan per pengguna disimpan di `gr.State(UiSessionState)`. Tidak ada state global yang bisa berubah.
- `FakeAgentService` (`src/ui/fakes.py`) memenuhi protokol yang sama dengan backend asli. Layanan ini dipakai untuk pengembangan dan test, dan dijalankan lewat `python app.py --fake-backend`, yang **selalu** menampilkan banner MODE TIRUAN. Hasil mode tiruan tidak boleh dipakai sebagai bukti laporan.

## 2. Kepemilikan berkas

| Anggota | Peran | Berkas milik (boleh diubah) |
|---|---|---|
| Choqy | AI Architect & Model Lead | `src/agent_core.py`, `src/agent_service.py`, `src/ui/contracts.py`, `src/ui/reducer.py`, `src/ui/runner.py`, `src/ui/fakes.py`, `tests/test_streaming.py`, `tests/test_ui_contracts.py`, `pyproject.toml`, `uv.lock` |
| Josua | Integration & Interface Engineer | `app.py`, `src/ui/layout.py`, `src/ui/handlers.py`, `src/ui/theme.py`, `src/ui/assets/styles.css`, `src/ui/presenters/chat.py`, `src/ui/config.py`, `tests/test_ui_handlers.py`, `tests/test_ui_layout.py`, `tests/test_ui_chat.py` |
| Yesika | Data & Knowledge Engineer | `src/ui/presenters/sources.py`, `src/ui/presenters/trace.py`, `tests/test_ui_sources.py`, `tests/test_ui_trace.py` |
| Jaya | QA, Evaluation & Ethics Lead | `src/ui/presenters/status.py`, `src/ui/validation.py`, `src/ui/feedback.py`, `src/ui/texts.py`, `tests/test_ui_status.py`, `tests/test_ui_validation.py`, `tests/test_ui_feedback.py`, `scripts/probe_ui_stability.py`, `scripts/capture_ui_evidence.py`, `docs/DEMO_SCRIPT.md`, bagian **Milestone 5** di `README.md` |

Berkas di luar daftar milikmu **tidak boleh diubah**. Bila kontrak perlu berubah, tulis usulannya di deskripsi PR. Choqy yang memutuskan dan mengubah kontraknya.

## 3. Antarmuka antar-modul (tanda tangan tetap)

| Modul | Fungsi/kelas publik |
|---|---|
| `contracts.py` | konstanta event, `ELEM_IDS` (termasuk `"send": "nx-send-btn"`), `RunViewState`, `StepView`, `ToolCallView`, `SourceCard`, `AuditView`, `HealthView.from_status()`, `UiSettings`, `UiSessionState.reset()/rollback_last_run()`, `ToolApprovalRequest`, `AgentServiceProtocol` |
| `runner.py` | `RunController(service, update_interval_ms, approval_timeout_s)`, `stream(query, session) -> AsyncIterator[RunViewState]`, `resolve_approval(session_id, call_id, approved) -> bool` |
| `presenters/sources.py` | `linkify_citations(answer, cited, *, as_html=True)`, `render_audit_badge(state)`, `render_sources_panel(state)`, `CSS` |
| `presenters/trace.py` | `render_trace_panel(state)`, `render_run_summary(state)`, `CSS` |
| `presenters/status.py` | `render_health_chips(health)`, `render_health_banner(health)`, `render_tool_table(state, health)`, `CSS` |
| `presenters/chat.py` | `build_chat_messages(session) -> list[dict]` (format messages: `role`, `content`, `metadata` opsional) |
| `validation.py` | `normalize_query(text)`, `validate_query(text, *, max_chars, health, busy=False) -> str | None` |
| `feedback.py` | `FeedbackLogger(path).record(session_id, run, liked) -> bool` |
| `texts.py` | konstanta teks UI (kunci yang sudah ada tidak boleh dihapus; boleh ditambah) |
| `layout.py` | `build_demo(service, config, initial_health) -> gr.Blocks` |
| `app.py` | `main(argv=None) -> int` |

## 4. Event M5 yang ditambahkan backend

| Event | Payload |
|---|---|
| `thought_delta` | `step_number`, `text` (potongan baru) |
| `answer_delta` | `text` (potongan baru) |
| `answer_replaced` | `final_answer`, `reason` ∈ `citation_repair`, `verification_warning`, `ood_refusal`, `max_steps_synthesis` |
| `tool_call_started` / `tool_call_finished` | ditambah `call_id` dan `step_number` |
| `approval_requested` / `approval_resolved` | dikirim oleh `RunController`, bukan oleh backend |

Bila pengguna menolak sebuah alat, backend mengembalikan observasi `{"status":"error","error_code":"TOOL_CALL_REJECTED_BY_USER","error_category":"terminal",...}` dan agen melanjutkan dengan jujur.

## 5. Gaya visual bersama

- Setiap presenter mengekspor konstanta `CSS`. `layout.py` menggabungkan `styles.css` dengan `sources.CSS`, `trace.CSS`, dan `status.CSS`.
- Awalan kelas: `nx-src-`, `nx-cite`, `nx-audit-` (Yesika); `nx-trace-` (Yesika); `nx-status-`, `nx-tools-`, `nx-banner` (Jaya); `nx-layout-`, `nx-chat-` (Josua).
- Semua warna memakai variabel CSS yang didefinisikan Josua di `styles.css`. Variabel ini wajib ada dan nilainya mendukung mode terang dan gelap:
  `--nx-primary` (hijau-teal), `--nx-primary-soft`, `--nx-accent` (amber), `--nx-danger`, `--nx-success`, `--nx-text`, `--nx-muted`, `--nx-surface`, `--nx-border`, `--nx-radius`.
- Lebar sempit (≤ 768 px): satu kolom bertumpuk. Uji di 390 px dan 1440 px.
- Seluruh teks yang berasal dari model, dokumen, atau pengguna **wajib di-escape** (`html.escape`) sebelum masuk HTML.

## 6. Git

- Branch integrasi: `feature/t05-gradio-dashboard`.
- Branch pribadi dibuat dari branch integrasi:
  - `t05/choqy-backend-streaming`
  - `t05/josua-ui-shell`
  - `t05/yesika-grounding-trace`
  - `t05/jaya-qa-status`
- Satu commit per anggota, tanpa trailer dan tanpa penyebutan AI. Format pesan: `feat(m5): <ringkasan>` atau `test(m5): <ringkasan>`.
- Pull Request ke `feature/t05-gradio-dashboard`, di-review dan di-merge oleh Choqy dengan "Squash and merge". Tanpa force push.
- Sebelum PR: `uv run ruff check .` dan `uv run pytest -q` wajib hijau.
