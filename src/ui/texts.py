"""Seluruh teks antarmuka Bahasa Indonesia di satu tempat agar konsisten dan alami."""

from __future__ import annotations

__all__ = [
    "APP_SUBTITLE",
    "APP_TITLE",
    "AUDIT_LABELS",
    "BUTTONS",
    "DEFAULT_ERROR_MESSAGE",
    "DISCLAIMER",
    "DOCUMENT_TYPE_LABELS",
    "EMPTY_STATES",
    "ERROR_MESSAGES",
    "EXAMPLE_PROMPTS",
    "EXAMPLE_QUESTIONS",
    "FAKE_BACKEND_BANNER",
    "HERO_SUBTITLE",
    "HERO_TITLE",
    "INPUT_ERRORS",
    "INPUT_PLACEHOLDER",
    "TERMINATION_MESSAGES",
    "TOOL_LABELS",
    "TOOL_STATUS_LABELS",
    "document_type_label",
    "error_message_for_code",
    "tool_label",
]

APP_TITLE = "NutriNexa"
APP_SUBTITLE = "Asisten operasional dapur"

HERO_TITLE = "Apa yang perlu dicek hari ini?"
HERO_SUBTITLE = (
    "Tanyakan stok, transaksi, menu, atau aturan SOP. "
    "Setiap jawaban dokumen disertai sumbernya."
)

INPUT_PLACEHOLDER = "Tulis pertanyaan, misalnya: cek stok daging sapi"

DISCLAIMER = (
    "Stok, transaksi, dan tarif diskon adalah data simulasi tim. "
    "Informasi gizi bersifat umum dan tidak menggantikan ahli gizi."
)

FAKE_BACKEND_BANNER = (
    "Mode pengembangan: jawaban berasal dari layanan simulasi, bukan model Gemini."
)

TOOL_LABELS: dict[str, str] = {
    "check_inventory_stock": "Cek stok bahan",
    "calculate_operational_discount": "Hitung diskon",
    "check_transaction_status": "Cek status transaksi",
    "list_food_catalog": "Lihat katalog bahan",
    "find_ingredient_substitution": "Cari bahan pengganti",
    "optimize_daily_menu": "Susun menu harian",
    "retrieve_knowledge_base": "Cari di dokumen SOP dan regulasi",
}

TOOL_STATUS_LABELS: dict[str, str] = {
    "pending": "Berjalan",
    "awaiting_approval": "Menunggu persetujuan Anda",
    "ok": "Selesai",
    "recoverable": "Diperbaiki agen",
    "terminal": "Data tidak tersedia",
    "rejected": "Tidak dijalankan",
    "error": "Gagal",
}

DEFAULT_ERROR_MESSAGE = "Alat mengalami kendala."

ERROR_MESSAGES: dict[str, str] = {
    "INVENTORY_ITEM_NOT_FOUND": "Nama bahan tidak ditemukan. Agen mencoba ejaan yang mirip.",
    "INVALID_ARGUMENTS": "Parameter tidak sesuai aturan. Agen memperbaikinya.",
    "TRANSACTION_NOT_FOUND": "Nomor transaksi tidak terdaftar.",
    "NO_FEASIBLE_MENU": "Tidak ada kombinasi menu yang memenuhi semua batasan.",
    "SUBSTITUTION_PATH_NOT_FOUND": "Tidak ada bahan pengganti yang terhubung.",
    "TOOL_CALL_REJECTED_BY_USER": "Tidak dijalankan karena Anda menolaknya.",
    "DUPLICATE_TOOL_CALL_BLOCKED": "Panggilan berulang dicegah agar tidak boros.",
    "REDUNDANT_CALL_BLOCKED": "Panggilan berulang dicegah agar tidak boros.",
    "OPERATIONS_DB_UNAVAILABLE": "Database operasional belum siap.",
}

DOCUMENT_TYPE_LABELS: dict[str, str] = {
    "official_regulation": "Regulasi resmi",
    "national_guideline": "Pedoman nasional",
    "official_reference_data": "Data referensi resmi",
    "team_authored_sop": "SOP simulasi tim",
}

EXAMPLE_PROMPTS: list[tuple[str, str]] = [
    (
        "Aturan FEFO di gudang",
        "Apa aturan prioritas FEFO di gudang NutriNexa? Sertakan sumbernya.",
    ),
    (
        "Bahan hampir kedaluwarsa",
        "Bahan apa saja yang mendekati kedaluwarsa?",
    ),
    (
        "Transaksi tertahan",
        (
            "Transaksi TRX-NX-20261111-003 tertahan karena daging sapi habis. Apa pengganti terbaik yang stoknya ada, "
            "berapa total tagihannya jika klien beralih ke bahan prioritas kedaluwarsa, dan apa dasar SOP-nya?"
        ),
    ),
    (
        "Menu tanpa telur dan ikan",
        "Susun menu 3 slot hari ini tanpa telur dan ikan, lalu jelaskan dasar regulasi alergennya.",
    ),
    (
        "Transaksi tidak terdaftar",
        "Cek status transaksi TRX-NX-20991231-999.",
    ),
    (
        "Di luar topik",
        "Bagaimana prediksi harga saham minggu depan?",
    ),
]

EXAMPLE_QUESTIONS: list[str] = [question for _, question in EXAMPLE_PROMPTS]

BUTTONS = {
    "send": "Kirim",
    "stop": "Hentikan",
    "regenerate": "Ulangi jawaban",
    "new_session": "Percakapan baru",
    "recheck": "Periksa ulang",
    "approve": "Jalankan",
    "reject": "Jangan jalankan",
}

INPUT_ERRORS = {
    "empty": "Tulis pertanyaan terlebih dahulu.",
    "too_long": "Pertanyaan terlalu panjang. Maksimal {limit} karakter.",
    "busy": "Tunggu jawaban sebelumnya selesai, atau tekan Hentikan.",
    "not_ready": "Sistem belum siap. Lihat status di kanan atas.",
}

TERMINATION_MESSAGES = {
    "final_answer": "",
    "max_steps_reached": "Batas langkah tercapai; jawaban disusun dari informasi yang sudah terkumpul.",
    "loop_detected": "Pengulangan panggilan alat dihentikan; jawaban disusun dari informasi yang ada.",
    "model_error": "Layanan model tidak dapat dihubungi saat ini. Coba lagi beberapa saat lagi.",
    "internal_error": "Terjadi kendala internal. Silakan coba lagi.",
    "cancelled": "Dihentikan. Percakapan sebelumnya tetap tersimpan.",
}

EMPTY_STATES = {
    "sources": "Belum ada sumber. Sumber dokumen muncul di sini saat jawaban merujuk SOP atau regulasi.",
    "trace": "Jejak penalaran muncul setelah Anda mengirim pertanyaan.",
    "tools": "Belum ada alat yang dijalankan pada percakapan ini.",
}

AUDIT_LABELS = {
    True: "Sumber terverifikasi",
    False: "Perlu dicek",
    None: "Berdasarkan data operasional",
    "weak_claims": "Sumber valid, {n} kalimat perlu dicek",
    "repaired": "diperbaiki setelah verifikasi",
}


def tool_label(name: str) -> str:
    """Mengembalikan label manusiawi untuk nama alat teknis."""
    return TOOL_LABELS.get(name, name)


def error_message_for_code(error_code: str | None) -> str:
    """Mengembalikan pesan galat ramah pengguna untuk `error_code` tertentu."""
    if not error_code:
        return DEFAULT_ERROR_MESSAGE
    return ERROR_MESSAGES.get(error_code, DEFAULT_ERROR_MESSAGE)


def document_type_label(document_type: str | None, fallback: str = "Dokumen") -> str:
    """Mengembalikan label jenis dokumen manusiawi untuk kode `document_type`."""
    if not document_type:
        return fallback
    return DOCUMENT_TYPE_LABELS.get(document_type, fallback)
