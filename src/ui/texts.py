"""Seluruh teks antarmuka (Bahasa Indonesia) di satu tempat agar konsisten dan mudah disunting."""

from __future__ import annotations

__all__ = [
    "APP_SUBTITLE",
    "APP_TITLE",
    "AUDIT_LABELS",
    "BUTTONS",
    "DISCLAIMER",
    "EMPTY_STATES",
    "EXAMPLE_QUESTIONS",
    "FAKE_BACKEND_BANNER",
    "INPUT_ERRORS",
    "TERMINATION_MESSAGES",
    "TOOL_STATUS_LABELS",
]

APP_TITLE = "NutriNexa"
APP_SUBTITLE = "Asisten Operasional Dapur Zero-Waste"
DISCLAIMER = (
    "Data stok, transaksi, dan tarif diskon adalah data simulasi tim. "
    "Jawaban berbasis dokumen selalu disertai sumber yang dapat diperiksa."
)
FAKE_BACKEND_BANNER = "MODE TIRUAN — jawaban berasal dari layanan simulasi, bukan model Gemini."

EXAMPLE_QUESTIONS: list[str] = [
    "Apa aturan prioritas FEFO di gudang NutriNexa? Sertakan sumbernya.",
    "Bahan apa saja yang mendekati kedaluwarsa?",
    (
        "Transaksi TRX-NX-20261111-003 tertahan karena daging sapi habis. Apa pengganti terbaik yang stoknya ada, "
        "berapa total tagihannya jika klien beralih ke bahan prioritas kedaluwarsa, dan apa dasar SOP-nya?"
    ),
    "Susun menu 3 slot hari ini tanpa telur dan ikan, lalu jelaskan dasar regulasi alergennya.",
    "Cek status transaksi TRX-NX-20991231-999.",
    "Bagaimana prediksi harga saham minggu depan?",
]

BUTTONS = {
    "send": "Kirim",
    "stop": "Stop",
    "regenerate": "Ulangi jawaban",
    "new_session": "Sesi baru",
    "recheck": "Periksa ulang",
    "approve": "Setujui",
    "reject": "Tolak",
}

INPUT_ERRORS = {
    "empty": "Tulis pertanyaan terlebih dahulu.",
    "too_long": "Pertanyaan terlalu panjang (maksimal {limit} karakter). Ringkas pertanyaan Anda.",
    "busy": "Agen masih memproses pertanyaan sebelumnya. Tunggu atau tekan Stop.",
    "not_ready": "Sistem belum siap. Lihat status di bagian atas untuk langkah perbaikannya.",
}

TERMINATION_MESSAGES = {
    "final_answer": "",
    "max_steps_reached": "Agen mencapai batas langkah; jawaban disusun dari informasi yang sudah terkumpul.",
    "loop_detected": "Agen menghentikan panggilan berulang dan menyusun jawaban dari informasi yang ada.",
    "model_error": "Layanan model AI sedang tidak dapat dihubungi. Coba lagi beberapa saat lagi.",
    "internal_error": "Terjadi gangguan internal. Silakan coba lagi; detail teknis dicatat di log.",
    "cancelled": "Dihentikan oleh pengguna.",
}

AUDIT_LABELS = {
    True: "Terverifikasi · {count} sitasi",
    False: "Perlu dicek",
    None: "Berbasis data operasional (tanpa dokumen)",
    "repaired": "Jawaban diperbaiki setelah verifikasi sitasi",
}

TOOL_STATUS_LABELS = {
    "pending": "berjalan",
    "awaiting_approval": "menunggu persetujuan",
    "ok": "selesai",
    "recoverable": "argumen diperbaiki",
    "terminal": "data tidak tersedia",
    "rejected": "ditolak pengguna",
    "error": "gagal",
}

EMPTY_STATES = {
    "sources": "Jawaban ini tidak memakai dokumen korpus.",
    "trace": "Jejak penalaran akan muncul setelah Anda mengirim pertanyaan.",
    "tools": "Belum ada alat yang dipanggil pada percakapan ini.",
}
