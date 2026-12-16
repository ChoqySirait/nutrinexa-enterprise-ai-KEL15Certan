"""
Validasi dan pemeriksaan keamanan masukan pengguna sebelum diteruskan ke agen.

Pemilik: Jaya. Tanda tangan fungsi adalah kontrak; handler UI wajib memanggilnya sebelum menjalankan agen.
"""

from __future__ import annotations

from src.ui.contracts import HealthView
from src.ui.texts import INPUT_ERRORS

__all__ = ["normalize_query", "validate_query"]


def normalize_query(text: str | None) -> str:
    """Merapikan spasi di awal/akhir dan karakter kontrol tak terlihat."""
    cleaned = "".join(ch for ch in (text or "") if ch in "\n\t" or ch.isprintable())
    return cleaned.strip()


def validate_query(text: str | None, *, max_chars: int, health: HealthView | None, busy: bool = False) -> str | None:
    """Mengembalikan pesan galat yang ramah pengguna, atau None bila masukan boleh diproses."""
    query = normalize_query(text)
    if busy:
        return INPUT_ERRORS["busy"]
    if health is not None and not health.ready and not health.fake_backend:
        return INPUT_ERRORS["not_ready"]
    if not query:
        return INPUT_ERRORS["empty"]
    if len(query) > max_chars:
        return INPUT_ERRORS["too_long"].format(limit=max_chars)
    return None
