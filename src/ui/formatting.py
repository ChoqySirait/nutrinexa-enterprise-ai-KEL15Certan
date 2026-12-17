"""Pemformat angka bergaya Indonesia untuk antarmuka pengguna NutriNexa."""

from __future__ import annotations

__all__ = ["format_duration_ms", "format_percent", "format_score"]


def format_percent(value: float) -> str:
    """Memformat rasio 0..1 menjadi persentase bulat, misalnya 0.891 -> '89%'."""
    pct = round(max(0.0, min(1.0, float(value))) * 100.0)
    return f"{pct}%"


def format_duration_ms(ms: float) -> str:
    """Memformat durasi milidetik ke satuan detik atau menit dengan koma desimal Indonesia."""
    safe_ms = max(0.0, float(ms))
    if safe_ms < 100.0:
        seconds = safe_ms / 1000.0
        return f"{seconds:.2f}".replace(".", ",") + " detik"
    if safe_ms < 60_000.0:
        seconds = safe_ms / 1000.0
        return f"{seconds:.1f}".replace(".", ",") + " detik"
    total_seconds = round(safe_ms / 1000.0)
    minutes, secs = divmod(total_seconds, 60)
    if secs == 0:
        return f"{minutes} menit"
    return f"{minutes} menit {secs} detik"


def format_score(value: float) -> str:
    """Memformat skor kemiripan 3 angka di belakang koma untuk rincian teknis."""
    return f"{float(value):.3f}".replace(".", ",")
