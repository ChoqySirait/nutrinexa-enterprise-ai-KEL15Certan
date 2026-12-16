"""Konfigurasi peluncuran dan perilaku antarmuka, dibaca dari argumen CLI dan environment."""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass

__all__ = ["UiConfig"]


def _env_int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except (TypeError, ValueError):
        return default


@dataclass(frozen=True)
class UiConfig:
    host: str = "127.0.0.1"
    port: int = 7860
    share: bool = False
    fake_backend: bool = False
    max_input_chars: int = 2000
    update_interval_ms: int = 80
    approval_timeout_s: float = 120.0
    concurrency_limit: int = 4

    @classmethod
    def from_args(cls, argv: list[str] | None = None) -> UiConfig:
        parser = argparse.ArgumentParser(description="Dashboard NutriNexa (Gradio)")
        parser.add_argument("--host", default=os.getenv("GRADIO_SERVER_NAME", cls.host))
        parser.add_argument("--port", type=int, default=_env_int("GRADIO_SERVER_PORT", cls.port))
        parser.add_argument("--share", action="store_true", help="Buat tautan publik sementara Gradio.")
        parser.add_argument(
            "--fake-backend",
            action="store_true",
            help="Pakai layanan tiruan tanpa API (khusus pengembangan; UI menampilkan penanda MODE TIRUAN).",
        )
        args = parser.parse_args(argv)
        return cls(
            host=args.host,
            port=args.port,
            share=args.share,
            fake_backend=args.fake_backend,
            max_input_chars=_env_int("NUTRINEXA_MAX_INPUT_CHARS", cls.max_input_chars),
            update_interval_ms=_env_int("NUTRINEXA_UI_UPDATE_MS", cls.update_interval_ms),
        )
