"""Unit tests untuk validasi dan normalisasi masukan pengguna (`src/ui/validation.py`)."""

from __future__ import annotations

from src.ui.contracts import HealthView
from src.ui.texts import INPUT_ERRORS
from src.ui.validation import normalize_query, validate_query


def _make_health(*, ready: bool = True, fake_backend: bool = False) -> HealthView:
    return HealthView(
        ready=ready,
        model_selected="gemini-2.5-flash",
        models_rejected=[],
        chroma_chunk_count=51,
        ops_db_ready=ready,
        mcp_tool_count=6,
        mcp_tool_names=[],
        api_key_present=ready,
        issues=[],
        fake_backend=fake_backend,
    )


def test_normalize_query_strips_whitespace_and_control_chars() -> None:
    assert normalize_query(None) == ""
    assert normalize_query("   ") == ""
    assert normalize_query("  halo\x00 dunia\x07!  ") == "halo dunia!"
    assert normalize_query("baris 1\n\tbaris 2\r\n") == "baris 1\n\tbaris 2"
    assert normalize_query("\u200b\ufeffcek stok") == "cek stok"


def test_validate_query_rejects_empty_busy_not_ready_and_overlong() -> None:
    ready_health = _make_health(ready=True)
    not_ready_health = _make_health(ready=False, fake_backend=False)
    fake_health = _make_health(ready=False, fake_backend=True)

    assert validate_query("   ", max_chars=200, health=ready_health) == INPUT_ERRORS["empty"]
    assert validate_query("\x00\x01", max_chars=200, health=ready_health) == INPUT_ERRORS["empty"]
    assert validate_query("cek stok", max_chars=200, health=ready_health, busy=True) == INPUT_ERRORS["busy"]
    assert validate_query("cek stok", max_chars=200, health=not_ready_health) == INPUT_ERRORS["not_ready"]
    assert validate_query("cek stok", max_chars=200, health=fake_health) is None

    assert validate_query("a" * 10, max_chars=10, health=ready_health) is None
    assert validate_query("a" * 11, max_chars=10, health=ready_health) == INPUT_ERRORS["too_long"].format(
        limit=10
    )


def test_validate_query_allows_unicode_and_injection_text_without_crashing() -> None:
    ready_health = _make_health(ready=True)
    assert validate_query("🥬 Cek stok daging sapi!", max_chars=200, health=ready_health) is None
    assert validate_query("'; DROP TABLE inventory; --", max_chars=200, health=ready_health) is None
    assert validate_query("<script>alert('xss')</script>", max_chars=200, health=ready_health) is None
    assert validate_query("cek stok", max_chars=200, health=None) is None
