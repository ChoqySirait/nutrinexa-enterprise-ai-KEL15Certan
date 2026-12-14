# Arsip Evaluasi Parsial Live M4 (`2026-12-14_free-tier-429`)

Direktori ini menyimpan artefak parsial dari dua percobaan evaluasi live pada 14 Desember 2026 (`m4_agent_eval_raw.csv`, `m4_agent_eval_summary.json`, `m4_agent_transcripts.jsonl`, `eval_console.txt`, dan `transcripts/`) agar tidak tercampur dengan hasil final di `reports/`.

## Penyebab Penghentian
- **Kuota Free Tier API Gemini:** Baik `gemini-3.5-flash` maupun `gemini-3.5-flash-lite` terkena batas `429 RESOURCE_EXHAUSTED` pada metrik `GenerateRequestsPerDayPerProjectPerModel-FreeTier` (`limit: 20` request per hari, bucket `gemini-3.6-flash`), dengan jeda pemulihan ~4 jam 22 menit.

## Bug yang Ditemukan & Diperbaiki Selama Percobaan
1. **Audit nomor urut daftar markdown:** Pada `S01` run 1, angka nomor urut daftar (`3. ...`) ikut terbaca sebagai klaim angka faktual oleh `HallucinationGuard`. Diperbaiki dengan mengabaikan awalan daftar `^\s*\d+[.)]\s+` sebelum ekstraksi angka.
2. **Rujukan `policy_applied` dari MCP:** Rujukan `source_ref` (mis. `SOP-INVENTORY-FEFO-2026`) yang muncul dari output MCP kini dicatat terpisah pada `observed_tool_references` / `cited_tool_references` agar tidak menimbulkan peringatan palsu, sementara `verified_citations_count` tetap khusus menghitung sitasi chunk RAG `[source_id | chunk_id]`.
