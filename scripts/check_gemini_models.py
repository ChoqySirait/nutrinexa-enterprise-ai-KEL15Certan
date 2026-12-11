"""
Skrip Pemeriksa Ketersediaan Model Gemini Flash (Milestone T04 — Bagian D3).

Memanggil `client.models.list()` menggunakan `GEMINI_API_KEY` dari `.env` atau environment
dan mencetak daftar model Gemini Flash yang tersedia untuk API key aktif.

Cara Eksekusi:
    uv run python scripts/check_gemini_models.py
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from dotenv import load_dotenv
from google import genai

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def main() -> int:
    load_dotenv(PROJECT_ROOT / ".env")
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not api_key:
        print(
            "ERROR: `GEMINI_API_KEY` tidak ditemukan di `.env` atau environment variable.",
            file=sys.stderr,
        )
        return 1

    client = genai.Client(api_key=api_key)
    print("Daftar model Gemini Flash yang tersedia untuk API key ini:")
    flash_models: list[str] = []
    for model in client.models.list():
        name = str(getattr(model, "name", "") or "")
        if "flash" in name.lower():
            display = getattr(model, "display_name", "") or name
            actions = getattr(model, "supported_actions", None) or []
            flash_models.append(name)
            print(f"  - {name} ({display}) | actions={actions}")

    if not flash_models:
        print("  (Tidak ada model Flash yang terdeteksi.)")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
