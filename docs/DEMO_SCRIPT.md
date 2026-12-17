# Naskah Video Demo Milestone 5 — NutriNexa Dashboard (≤ 3 Menit)

**Durasi Target:** 2 menit 45 detik (maksimal 3 menit 00 detik)  
**Mode Wajib:** Backend asli (`python app.py` tanpa `--fake-backend`)  
**Resolusi Layar:** 1440×900 (browser fullscreen / tanpa bookmark bar)

---

## Persiapan Sebelum Rekam
1. Pastikan `.env` berisi `GEMINI_API_KEY` yang valid dan korpus ChromaDB (`51` chunk) serta SQLite (`data/operational/nutrinexa_ops.db`) sudah siap.
2. Jalankan `python app.py` dan buka `http://127.0.0.1:7860` di browser.
3. Pastikan status header (`#nx-health`) menampilkan titik hijau (`nx-dot-live`) bertuliskan **Sistem siap** (dan klik pil untuk melihat model Gemini aktif, 51 bagian dari 16 dokumen, database operasional, 6 alat operasional, serta kunci API).

---

## Rundown & Narasi Demo

| Segmen | Waktu | Aksi di Layar | Poin Narasi |
| :--- | :--- | :--- | :--- |
| **1. Pembukaan & Status Sistem/MCP** | 0:00 – 0:25 (25 dtk) | Arahkan kursor ke header status (`#nx-health`), tombol *Periksa ulang*, dan footer disclaimer etika. | "Halo, kami Kelompok 15 memperkenalkan **NutriNexa**, asisten operasional dapur *zero-waste*. Di bagian atas terlihat indikator kesehatan real-time: model Gemini aktif, 51 chunk ChromaDB, database SQLite siap, 6 alat FastMCP *read-only*, dan API key terkonfirmasi. Di bagian bawah juga tercantum disclaimer transparansi dan etika data." |
| **2. Skenario Bisnis Nyata (Streaming + Grounding)** | 0:25 – 1:15 (50 dtk) | Klik contoh pertanyaan transaksi `TRX-NX-20261111-003` (atau ketik & klik **Kirim**). Tunjukkan token jawaban yang mengalir (*streaming*) dan panel **Sumber** di kanan. | "Kita uji skenario bisnis nyata: transaksi `TRX-NX-20261111-003` tertahan karena daging sapi habis. Agen memanggil alat MCP dan RAG secara otomatis, lalu mengalirkan jawaban secara *streaming*. Di panel **Sumber**, setiap klaim regulasi terhubung ke sitasi terverifikasi dengan skor kemiripan dan badge audit." |
| **3. Transparansi Penalaran & Tabel Status Alat MCP** | 1:15 – 1:55 (40 dtk) | Klik tab **Jejak penalaran**, buka satu accordion `<details>`, lalu klik tab **Status alat**. | "Untuk transparansi penuh, tab **Jejak penalaran** menampilkan langkah pertimbangan, tindakan, dan hasil dalam accordion `<details>` beserta rincian teknisnya. Pada tab **Status alat**, pengguna dapat memantau status setiap panggilan alat serta daftar seluruh alat yang tersedia." |
| **4. Multi-Turn, Human-in-the-Loop & Validasi** | 1:55 – 2:25 (30 dtk) | Kirim pertanyaan lanjutan singkat (*"Berapa diskon operasionalnya jika beralih ke bahan prioritas?"*), atau tunjukkan toggle **Minta persetujuan sebelum menjalankan alat** di sidebar (*Jalankan*/*Jangan jalankan*), lalu uji input kosong / di luar domain. | "NutriNexa menjaga konteks percakapan *multi-turn*. Pengguna juga memiliki kendali penuh (*Human-in-the-Loop*) melalui persetujuan eksekusi alat, tombol *Hentikan*, *Ulangi jawaban*, serta validasi input yang menolak masukan kosong atau terlalu panjang dengan aman tanpa *crash*." |
| **5. Stabilitas, Mode Gelap/Responsif & Penutup** | 2:25 – 2:45 (20 dtk) | Klik **Tema gelap** di sidebar sebentar, lalu tunjukkan hasil uji stabilitas (`reports/ui_stability_probe.json`) atau tutup di tampilan utama. | "Antarmuka mendukung mode terang/gelap dan tata letak responsif. Seluruh integrasi ujung-ke-ujung telah lolos uji unit dan skrip uji stabilitas untuk input aneh, injeksi, serta sesi paralel. Sekian demo Milestone 5 NutriNexa, terima kasih." |

---

## Checklist Pasca-Rekam
- [ ] Durasi video ≤ 3 menit 00 detik.
- [ ] Tidak menggunakan `--fake-backend` (banner mode tiruan tidak muncul).
- [ ] Audio jelas dan seluruh teks UI terbaca.
- [ ] Unggah ke Google Drive / YouTube *unlisted* dan tautkan pada laporan PDF `Grup15-Tugas05.pdf`.
