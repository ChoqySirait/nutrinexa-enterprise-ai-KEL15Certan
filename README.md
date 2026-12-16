# NutriNexa (CERTAN-KEL-15)

NutriNexa (*Enterprise Food Waste & Recipe Optimizer*) adalah Sistem Informasi Cerdas Enterprise berbasis AI yang dirancang untuk meminimalkan limbah makanan (*zero-waste culinary*), mengoptimalkan perencanaan menu katering/institusi, dan menegakkan kepatuhan terhadap Standard Operating Procedure (SOP) gizi.

Sistem NutriNexa mengintegrasikan subsistem cerdas modular:
1. **Milestone T01 — Baseline A* Search Engine (`src/search_solver.py`):** Algoritma pencarian graf rute substitusi bahan pangan terhemat berdasarkan fungsi evaluasi biaya dan selisih nutrisi ($f(n) = g(n) + h(n)$).
2. **Milestone T02 — CSP Optimization Engine (`src/csp_solver.py`):** Mesin pemecah batasan berbasis *Constraint Satisfaction Problem* (AC-3 Arc Consistency, Backtracking Search, MRV Heuristic, dan LCV Prioritas Zero-Waste) untuk menyusun alokasi menu yang patuh 100% pada inventaris, kalori, dan restriksi alergen.
3. **Milestone T03 — Enterprise Knowledge Base Subsystem (`src/knowledge_base/`):** Subsistem pengetahuan modular berbasis pembersihan teks, word-aware chunking dengan kuota 512 token, dense embeddings asimetris (`intfloat/multilingual-e5-small`), penyimpanan vektor persisten ChromaDB, dan semantic retrieval dengan perankingan kosinus, penyaringan ambang batas, serta diversifikasi MMR.
4. **Milestone T04 — Orkestrasi Agen Cerdas ReAct + RAG + MCP (`src/agent_core.py`, `src/mcp_server.py`, `src/rag_knowledge_tool.py`):** Agen ReAct berbasis `google-genai` yang terhubung ke server FastMCP read-only (SQLite + A* Search + CSP Solver) dan ChromaDB RAG dengan audit sitasi berbasis manifest, citation repair, serta verifikasi klaim angka.

---

## 👥 Tim Pengembang (Kelompok 15 — Institut Teknologi Del)
- **AI Architect & Model Lead:** Choqy Pananda Sirait (12S24012)
- **Data & Knowledge Engineer:** Yesika Nadia Saragih (12S24024)
- **Integration & Interface Engineer:** Josua Sianturi (12S24035)
- **QA, Evaluation & Ethics Lead:** Jaya Bestina Simbolon (12S24023)

---

## 📐 Arsitektur Sistem (System Architecture)

```mermaid
graph TD
    User([Pengguna Enterprise / Ahli Gizi / Katering]) -->|Kueri SOP / Parameter Menu| KB_Retriever[Semantic Retriever]
    
    subgraph NutriNexa T03 Knowledge Base Subsystem
        DocRaw[Dokumen SOP MD / TXT / PDF] --> Loader[DocumentLoader & Preprocessing]
        Loader --> Chunker[Word-Aware Chunker 512 Tokens]
        Chunker --> Engine[EmbeddingEngine multilingual-e5-small]
        Engine --> VectorStore[(ChromaDB Persistent Store storage/chroma_db)]
        VectorStore --> KB_Retriever
    end

    subgraph Optimization Engines
        KB_Retriever --> Context[Konteks Regulasi & Pedoman Gizi]
        Context --> CSPSolver[CSP Solver: AC-3 + MRV + LCV]
        Context --> AStarSolver[A* Search Solver: Substitusi Bahan]
    end

    CSPSolver --> Output[Rekomendasi Menu Zero-Waste & Solusi Nutrisi]
    AStarSolver --> Output
```

---

## 🛠 Struktur Direktori Proyek

```
CERTAN-KEL-15/
├── .venv/                         # Virtual environment otomatis dari Astral uv
├── data/                          # Data korpus dan evaluasi
│   ├── evaluation/                # Kumpulan kueri benchmark retrieval
│   │   └── benchmark_queries.json
│   ├── fixtures/                  # Fixture pengujian sintetis
│   │   └── pedoman_gizi_toba_synthetic.txt
│   └── knowledge_base/            # Korpus SOP resmi terverifikasi
│       ├── manifest.json          # Manifest metadata korpus resmi
│       ├── pedoman_standar_gizi_seimbang.md
│       └── sop_reduksi_limbah_pangan_dapur.md
├── docs/                          # Laporan teknis dan kontrak arsitektur
│   ├── engineering/
│   │   └── T03_TECHNICAL_CONTRACT.md
│   ├── Grup15-Tugas01.pdf
│   └── Grup15-Tugas02.pdf
├── reports/                       # Laporan hasil benchmark kuantitatif
│   └── retrieval_benchmark.json
├── scripts/                       # Skrip CLI automasi operasional
│   ├── benchmark_retrieval.py     # Skrip benchmark temu-balik (Hit@K, MRR, Latensi)
│   ├── ingest_corpus.py           # Skrip pipeline ingestion korpus ke ChromaDB
│   └── smoke_test_knowledge_base.py # Smoke test mandiri model riil
├── src/                           # Source code inti NutriNexa
│   ├── csp_solver.py              # CSP Solver (Milestone T02)
│   ├── search_solver.py           # A* Search Solver (Milestone T01)
│   └── knowledge_base/            # Subsistem Knowledge Base (Milestone T03)
│       ├── __init__.py
│       ├── chunker.py             # Word-aware chunking & token budget
│       ├── document_loader.py     # Loader PDF (pypdf), Markdown, Text
│       ├── embedding_engine.py    # intfloat/multilingual-e5-small CPU
│       ├── preprocessing.py       # Pembersihan teks & validasi dokumen
│       ├── retriever.py           # Semantic search, Cosine, MMR & filter
│       ├── schemas.py             # Dataclass kontrak skema ketat
│       └── vector_store.py        # Persistent ChromaDB wrapper
├── tests/                         # Test suite lengkap (72 pytest tests)
│   ├── test_chunker.py
│   ├── test_csp_solver.py
│   ├── test_document_loader.py
│   ├── test_embedding_engine.py
│   ├── test_evaluation_metrics.py
│   ├── test_knowledge_base_schemas.py
│   ├── test_preprocessing.py
│   ├── test_retriever.py
│   ├── test_search_solver.py
│   └── test_vector_store.py
├── pyproject.toml                 # Konfigurasi dependensi uv (CPU-first)
├── README.md                      # Dokumentasi utama proyek
└── uv.lock                        # Lockfile dependensi deterministik
```

---

## 🚀 Setup & Panduan Eksekusi

### 1. Sinkronisasi Environment (Astral uv)
Proyek menggunakan PyTorch versi CPU secara eksplisit untuk efisiensi RAM/VRAM:
```bash
uv sync
```

### 2. Menjalankan Seluruh Unit Test
```bash
uv run pytest -v
```

### 3. Memeriksa Kualitas Kode (Ruff Linter)
```bash
uv run ruff check . --output-format concise
```

### 4. Menjalankan Smoke Test Knowledge Base (Model Riil)
Menguji inisialisasi model `intfloat/multilingual-e5-small`, embedding 384 dimensi, dan persistensi ChromaDB:
```bash
uv run python scripts/smoke_test_knowledge_base.py
```

### 5. Menjalankan Ingestion Korpus Dokumen
Memuat seluruh dokumen terverifikasi pada `data/knowledge_base/manifest.json` ke dalam ChromaDB:
```bash
uv run python scripts/ingest_corpus.py --chunk-size 150 --chunk-overlap 30 --replace
```

### 6. Menjalankan Benchmark Evaluasi Temu-Balik Semantik
Mengukur Hit@K, Recall, Presisi, MRR, Keputusan Tiga Arah OOD, dan distribusi latensi:
```bash
uv run python scripts/benchmark_retrieval.py
```

---

## 📊 Hasil Evaluasi Kuantitatif Benchmark (T03 Final)

Evaluasi kuantitatif diuji pada 16 dokumen korpus terverifikasi (51 chunks terindeks via Config A: 150 kata / overlap 30 kata) dan 35 kueri evaluasi held-out (23 in-domain, 12 out-of-distribution) menggunakan skrip [scripts/benchmark_retrieval.py](scripts/benchmark_retrieval.py):

| Metrik Evaluasi | Target / Budget | Hasil Pengujian Riil | Status |
| :--- | :--- | :--- | :--- |
| **Hit@1 (Macro)** | $\ge 80.0\%$ | **91.3%** | PASS (Optimal) |
| **Hit@3 (Macro)** | $\ge 90.0\%$ | **100.0%** | PASS (Optimal) |
| **Hit@5 (Macro)** | $\ge 95.0\%$ | **100.0%** | PASS (Optimal) |
| **Document Recall@1 (Macro)** | $\ge 70.0\%$ | **79.7%** | PASS |
| **Document Recall@1 (Micro)** | $\ge 70.0\%$ | **72.4%** (21/29 ground truth) | PASS |
| **Document Recall@5 (Macro)** | $\ge 90.0\%$ | **100.0%** ($\le 1.0$) | PASS (Optimal) |
| **Document Recall@5 (Micro)** | $\ge 90.0\%$ | **100.0%** (29/29 ground truth) | PASS (Optimal) |
| **Chunk Precision@5 (Macro)** | $\ge 40.0\%$ | **54.8%** | PASS |
| **Document Precision@5 (Macro)** | N/A | **25.2%** | PASS |
| **Mean Reciprocal Rank (MRR)** | $\ge 0.85$ | **0.9493** | PASS (Optimal) |
| **OOD Decision: True Rejection Rate (TRR)** | $\ge 80.0\%$ | **83.3%** (10/12 $s < 0.840$) | PASS |
| **OOD Decision: Abstention Rate** | N/A | **16.7%** (2/12 dalam $[0.840, 0.855]$) | PASS |
| **OOD Decision: False Acceptance Rate (FAR)** | $\le 5.0\%$ | **0.0%** (0/12 $s > 0.855$) | PASS (Optimal) |
| **In-Domain Decision: True Acceptance Rate** | $\ge 95.0\%$ | **100.0%** (23/23 $s > 0.855$) | PASS (Optimal) |
| **In-Domain Decision: False Rejection (FRR)** | $\le 5.0\%$ | **0.0%** (0/23 $s < 0.840$) | PASS (Optimal) |
| **Akurasi Definitif Keseluruhan** | $\ge 90.0\%$ | **94.3%** (33/35 keputusan tegas) | PASS |
| **Total Cold-Start Latency (Model Load)** | $< 25\text{ s}$ (CPU) | **17.52 s** (Model: 17.48s, Warmup: 37.6ms) | PASS |
| **Warm Mean Latency** | $< 50\text{ ms}$ (CPU) | **31.45 ms** | PASS |
| **Warm Median Latency (P50)** | $< 50\text{ ms}$ (CPU) | **30.29 ms** | PASS |
| **Warm P95 Latency** | $< 100\text{ ms}$ (CPU) | **38.59 ms** | PASS |

---

## 🤖 Milestone 4 — Orkestrasi Agen Cerdas ReAct + RAG + MCP

### Arsitektur Ringkas
```text
Pengguna ──▶ NutriNexaReActAgent (src/agent_core.py, google-genai async)
                 ├──▶ FastMCP Client ──▶ NutriNexa-Operational-MCP (src/mcp_server.py, readOnlyHint=True)
                 │                          ├── SQLite Read-Only (src/operations_db.py -> data/operational/nutrinexa_ops.db)
                 │                          ├── A* Search (src/search_solver.py, T01)
                 │                          └── CSP Solver (src/csp_solver.py, T02)
                 └──▶ LocalToolSpec  ──▶ RAGKnowledgeTool (src/rag_knowledge_tool.py)
                                            ├── ChromaDB + E5-small (T03)
                                            └── HallucinationGuard (manifest citation, 1x citation repair, numeric check)
```

### Daftar 6 Alat Operasional FastMCP (`readOnlyHint=True`)
| Nama Alat | Fungsi Utama | Sumber Data / Solver |
| :--- | :--- | :--- |
| `check_inventory_stock` | Cek stok bahan & filter mendekati kedaluwarsa (`expiry_warning_days`) + saran `did_you_mean` | SQLite `inventory`, `business_policies` |
| `calculate_operational_discount` | Hitung diskon bertingkat (tier, volume, zero-waste, cap 35%) | SQLite `business_policies` |
| `check_transaction_status` | Lacak status & rincian item transaksi berformat `TRX-NX-YYYYMMDD-NNN` | SQLite `transactions`, `transaction_items` |
| `list_food_catalog` | Tampilkan katalog gizi/biaya bahan pangan beserta stok terkini | `DEFAULT_FOOD_CATALOG` + SQLite `inventory` |
| `find_ingredient_substitution` | Rute substitusi bahan optimal + status stok tiap simpul jalur | A* Search (`src/search_solver.py`) + SQLite |
| `optimize_daily_menu` | Susun menu harian bebas alergen, patuh kalori, dan prioritas FEFO | CSP Solver (`src/csp_solver.py`) + SQLite |

### Setup `.env` & Pemilihan Model (`check -> preflight -> fallback`)
1. Salin `.env.example` menjadi `.env`, lalu isi `GEMINI_API_KEY`:
   ```bash
   cp .env.example .env
   ```
2. Periksa model Flash yang tersedia untuk API key Anda:
   ```bash
   uv run python scripts/check_gemini_models.py
   ```
3. Model utama tetap `GEMINI_MODEL=gemini-2.5-flash`. Apabila `gemini-2.5-flash` mengembalikan `404 NOT_FOUND` pada akun baru, isi `GEMINI_FALLBACK_MODELS` di `.env` dengan model Flash yang muncul dari `check_gemini_models.py`.
4. Skrip `run_agent.py` dan `run_agent_eval.py` otomatis menjalankan **model preflight** (`resolve_working_model`) sebelum eksekusi serta menerapkan *sticky fallback* bila model utama tidak tersedia.

### Perintah Operasional & Evaluasi M4
```bash
# 1. Bangun database SQLite operasional dari seed JSON
uv run python scripts/seed_operations_db.py

# 2. Uji ketahanan 14 kasus protokol MCP
uv run python scripts/probe_mcp_robustness.py

# 3. Jalankan agen untuk satu pertanyaan (CLI)
uv run python scripts/run_agent.py "Bahan apa saja yang mendekati kedaluwarsa?"

# 4. Jalankan evaluasi 10 skenario (mode dry-run tanpa API / mode live dengan API, mendukung --resume dan --scenarios)
uv run python scripts/run_agent_eval.py --dry-run --runs 1
uv run python scripts/run_agent_eval.py --runs 3 --delay-between-runs 5
uv run python scripts/run_agent_eval.py --resume --scenarios S03,S04 --runs 3 --delay-between-runs 5
```

### Hasil Evaluasi Live M4
Tabel hasil evaluasi live akan diperbarui langsung dari `reports/m4_agent_eval_summary.json` setelah eksekusi evaluasi penuh selesai tanpa pembatasan kuota.

### Lokasi Artefak Laporan (`reports/`)
- `reports/mcp_robustness_probe.json` — Hasil uji ketahanan 14 kasus FastMCP & audit konsistensi transaksi.
- `reports/m4_agent_eval_summary.json` — Ringkasan metrik evaluasi M4, preflight model, `generation_config`, & model yang melayani.
- `reports/m4_agent_eval_raw.csv` — Log per-eksekusi skenario (pass/fail, langkah, latensi, token, sitasi, grounding).
- `reports/m4_agent_transcripts.jsonl` — Rekaman JSONL seluruh langkah Thought–Action–Observation.
- `reports/transcripts/SXX_run1.md` — Transkrip run pertama tiap skenario yang mudah dibaca.
- `reports/archive/` — Arsip bukti eksekusi historis (`2026-12-12_gemini-2.5-flash_404/` dan `2026-12-14_free-tier-429/`).

---

## 🧩 Integrasi Backend untuk Antarmuka

Seluruh akses antarmuka pengguna (termasuk dashboard pada milestone berikutnya) menggunakan satu fasad tunggal pada `src/agent_service.py` agar perakitan agen, MCP, RAG, dan audit sitasi terpusat:

- **Fasad & Factory:** `NutriNexaAgentService` (atau helper `build_grounded_agent()`) merakit preflight model Gemini, `NutriNexaReActAgent`, klien `FastMCP`, `RAGKnowledgeTool` (ChromaDB), dan `HallucinationGuard`. Seluruh eksekusi `run()` / `arun()` menjamin tidak ada exception yang lolos ke pemanggil (kegagalan model berakhir dengan `terminated_reason="model_error"`, sedangkan galat internal tak terduga berakhir dengan `terminated_reason="internal_error"`).
- **Audit & Sumber Per Run (`result.metadata`):**
  - `result.metadata["grounding_audit"]`: berisi `grounding_verified` (`True`/`False` bila RAG dipakai, atau `None` bila tidak ada observasi RAG), `verified_citations_count`, `unverified_refs`, `unsupported_numbers`, `tool_references`, dan `citation_repair`.
  - `result.metadata["sources"]`: berisi `cited` (chunk RAG yang disitasi), `retrieved_only` (chunk RAG yang diambil tetapi tidak disitasi), serta `tool_references` (rujukan `policy_applied` dari alat MCP). Setiap entri chunk memuat `index`, `source_id`, `chunk_id`, `title`, `category`, `similarity`, `decision`, dan `text_snippet`.
- **`warm_up()` dan `health_check()`:**
  - `warm_up()` memuat model embedding sekali di awal agar kueri pertama responsif.
  - `health_check()` mengembalikan `ServiceHealthStatus` berisi `chroma_chunk_count`, `ops_db_ready`, `mcp_tool_count`, `mcp_tool_names`, `model_selected`, `models_rejected`, `api_key_present` (boolean), `ready`, dan `issues`.
- **Sesi Multi-Turn (`ConversationSession`):** Menyimpan riwayat percakapan per sesi tanpa state global dan menyediakan `reset()` untuk mengosongkan riwayat.
- **Hook Event `on_event` (opsional, sync atau async):** Mengirim objek `AgentEvent(type, payload, timestamp)` secara real-time tanpa mengganggu jalannya agen bila callback melempar exception:

| Tipe Event | Isi `payload` |
| :--- | :--- |
| `run_started` | `query`, `session_id` |
| `step_started` | `step_number` |
| `tool_call_started` | `tool_name`, `source` (`mcp`/`rag`), `args` |
| `tool_call_finished` | `tool_name`, `source`, `status`, `error_code`, `error_category`, `latency_ms` |
| `step_finished` | `step_number`, `thought`, `action_name`, `action_source`, `observation_summary`, `is_error`, `error_category`, `is_self_correction`, `latency_ms`, `model_used` |
| `self_correction` | `step_number`, `action_name`, `thought` |
| `answer_ready` | `answer`, `terminated_reason`, `sources` |
| `audit_finished` | `grounding_verified`, `verified_citations_count`, `unverified_refs`, `unsupported_numbers`, `tool_references`, `citation_repair` |
| `run_finished` | `terminated_reason`, `total_latency_ms`, `model_name` |

### Contoh Penggunaan Singkat
```python
from src.agent_service import ConversationSession, NutriNexaAgentService

service = NutriNexaAgentService()
service.warm_up()
status = service.health_check()

if status.ready:
    session = ConversationSession()
    result = service.run(
        "Bahan apa saja yang mendekati kedaluwarsa?",
        session=session,
        on_event=lambda ev: print(f"[{ev.type}] {ev.payload}"),
    )
    print(result.answer)
```

---

## 🖥️ Milestone 5 — Purwarupa Antarmuka Web Gradio & Integrasi Sistem

Milestone 5 mengemas seluruh *pipeline* agen cerdas (M1–M4) ke dalam dashboard web interaktif berbasis **Gradio** (`app.py`) dengan transparansi penuh, kendali *Human-in-the-Loop*, validasi masukan, dan ketahanan ujung-ke-ujung.

### Arsitektur & Alur Data UI
```text
NutriNexaAgentService.arun(stream=True, approval_handler=...)
        │  AgentEvent (src/ui/contracts.py)
        ▼
RunController.stream()  ── asyncio.Queue + throttle ±80 ms ──►  RunViewState
        │                                                            │
        ▼                                                            ▼
UiHandlers (src/ui/handlers.py) ◄── presenters (sources, trace, status, chat)
        │
        ▼
build_demo() (src/ui/layout.py) ◄── app.py
```

### Fitur Cerdas, Transparansi & Indikator Status MCP (Bobot 40%)
- **Indikator Status Sistem & Alat MCP (`src/ui/presenters/status.py`):**
  - **Header Status (`render_health_chips`):** Menampilkan kesiapan **Model Gemini** aktif, jumlah chunk **ChromaDB**, status **SQLite** (`SQLite OK` / `SQLite belum siap`), jumlah alat **MCP**, dan status **API Key** (`API Key OK` / `API Key belum ada`) dengan indikator warna (*live*, *warning*, *error*).
  - **Banner Kesehatan (`render_health_banner`):** Memberi peringatan eksplisit bila ada subsistem yang belum siap atau bila aplikasi dijalankan dalam mode simulasi (`--fake-backend`).
  - **Tabel Panggilan & Daftar Alat MCP (`render_tool_table`):** Menampilkan riwayat panggilan alat pada *run* terakhir (nama alat, sumber `mcp`/`rag`, status berlabel Bahasa Indonesia, latensi `ms`, dan `error_code`) serta daftar seluruh alat MCP terdaftar.
- **Transparansi Penalaran & Sitasi Grounding (`src/ui/presenters/sources.py`, `trace.py`):**
  - Pengaliran token jawaban (*streaming*), panel kutipan dokumen terhubung (*grounded sources*) beserta badge audit sitasi, dan accordion jejak berpikir ReAct (`<details>` Thought–Action–Observation).

### Desain Interaksi Human-AI, Validasi Input & Etika (Bobot 30%)
- **Validasi & Normalisasi Masukan (`src/ui/validation.py`):** `normalize_query()` membersihkan karakter kontrol tak terlihat dan spasi berlebih; `validate_query()` menolak masukan kosong, melebihi batas karakter (`max_input_chars`), kondisi agen sedang sibuk, atau sistem belum siap sebelum memanggil backend.
- **Teks Etika & Kendali Pengguna (`src/ui/texts.py`, `src/ui/feedback.py`):**
  - *Disclaimer* antarmuka menegaskan sifat data simulasi dan kewajiban rujukan sumber.
  - Persetujuan alat *Human-in-the-Loop* (`Setujui`/`Tolak`), tombol *Stop*, *Ulangi jawaban*, *Sesi baru*, serta pencatat umpan balik *like/dislike* (`FeedbackLogger` -> `reports/ui_feedback.jsonl`) tanpa menyimpan data sensitif.
  - Tata letak responsif pada viewport desktop (`1440 px`) dan mobile satu kolom (`390 px`), dengan seluruh teks dinamis di-*escape* (`html.escape`).

### Stabilitas Integrasi Ujung-ke-Ujung (Bobot 30%)
- **Batas Penanganan Error & Isolasi Sesi:** Seluruh pengecualian non-pembatalan ditangkap di batas `UiHandlers` agar antarmuka tidak pernah *crash*; state percakapan disimpan per sesi di `gr.State(UiSessionState)` tanpa state global.
- **Uji Stabilitas (`scripts/probe_ui_stability.py`):** Menguji input aneh (kosong, spasi, karakter kontrol, melebihi batas, Unicode/emoji, payload XSS), upaya injeksi (SQL injection & prompt injection), **5 sesi paralel** (`asyncio.gather`) untuk memastikan isolasi state, serta siklus `rollback_last_run()` / `reset()` dan `FeedbackLogger`.
- **Bukti Tangkapan Layar Otomatis (`scripts/capture_ui_evidence.py`):** Skrip Playwright untuk memverifikasi elemen kontrak (`ELEM_IDS`), memeriksa nol *page error*, dan mengambil screenshot desktop (`1440x900`) serta mobile (`390x844`).

### Perintah Peluncuran & Pengujian Milestone 5
```bash
# 1. Jalankan dashboard Gradio (backend asli, memerlukan .env GEMINI_API_KEY)
uv run python app.py

# 2. Jalankan dashboard dalam mode tiruan (pengembangan UI tanpa API key)
uv run python app.py --fake-backend

# 3. Jalankan seluruh unit test & linter
uv run ruff check . --output-format concise
uv run pytest -q

# 4. Jalankan uji stabilitas antarmuka (simpan laporan ke reports/ui_stability_probe.json)
uv run python scripts/probe_ui_stability.py

# 5. Ambil bukti tangkapan layar otomatis dengan Playwright
uv run python scripts/capture_ui_evidence.py --fake-backend
```

- Naskah video demo (≤ 3 menit): [docs/DEMO_SCRIPT.md](docs/DEMO_SCRIPT.md)

---

## 🔒 Lisensi & Integritas Akademik
Dikembangkan untuk mata kuliah Kecerdasan Buatan / Capstone Enterprise AI — Institut Teknologi Del.  
Hak Cipta © 2026 Kelompok 15. Dilindungi lisensi akademik IT Del.
