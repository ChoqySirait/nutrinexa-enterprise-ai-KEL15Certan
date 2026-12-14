# Arsip Kegagalan Evaluasi Live M4 (`2026-12-12_gemini-2.5-flash_404`)

Direktori ini menyimpan artefak mentah hasil percobaan evaluasi live pertama (`m4_agent_eval_raw.csv`, `m4_agent_eval_summary.json`, `m4_agent_transcripts.jsonl`, dan `transcripts/`) sebelum perbaikan preflight & fallback model.

## Ringkasan Kejadian
- **Hasil:** `0 / 30` lulus, `total_tokens = 0`, rata-rata 1 langkah.
- **Penyebab:** API Gemini mengembalikan galat `404 NOT_FOUND` untuk `models/gemini-2.5-flash` pada akun/proyek API key baru (*"This model models/gemini-2.5-flash is no longer available to new users"*).
- **Tujuan Arsip:** Bukti sah alasan penggunaan mekanisme *model preflight* dan *sticky fallback* ke model Flash yang tersedia di akun aktif tanpa menghapus rekam jejak eksperimen.
