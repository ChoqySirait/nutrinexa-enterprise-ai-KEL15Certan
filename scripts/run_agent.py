"""
CLI Interaktif Agen ReAct Grounded NutriNexa.

Menjalankan preflight model Gemini melalui `NutriNexaAgentService`, lalu mengeksekusi
agen ReAct yang terhubung penuh ke server FastMCP SQLite dan ChromaDB RAG.

Cara Eksekusi:
    uv run python scripts/run_agent.py "Bahan apa saja yang mendekati kedaluwarsa?"
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("HF_HUB_OFFLINE", "1")

from src.agent_service import NutriNexaAgentService


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Jalankan agen grounded NutriNexa (MCP + RAG) untuk satu kueri.")
    parser.add_argument("query", type=str, help="Pertanyaan pengguna dalam bahasa Indonesia.")
    parser.add_argument("--max-steps", type=int, default=8, help="Maksimum langkah ReAct (default: 8).")
    parser.add_argument(
        "--max-obs-chars",
        type=int,
        default=400,
        help="Batas karakter observasi pada tampilan trace (default: 400).",
    )
    return parser.parse_args()


def main() -> int:
    load_dotenv(PROJECT_ROOT / ".env")
    args = parse_args()

    service = NutriNexaAgentService(max_steps=args.max_steps)
    preflight = service.health_check(run_preflight=True)
    if preflight.model_selected is None:
        print("ERROR: Tidak ada model Gemini yang tersedia saat preflight.", file=sys.stderr)
        for rej in preflight.models_rejected:
            print(f"  - {rej['model']} [{rej['category']}]: {rej['reason']}", file=sys.stderr)
        return 2

    print(
        f"[Preflight] Model diminta: {service.model_name} | "
        f"Model dipakai: {preflight.model_selected}"
    )
    result = service.run(args.query, use_preflight=True)
    print(f"[Served Model] {result.model_name}")
    print(result.format_thought_trace(max_observation_chars=args.max_obs_chars))
    return 0 if result.terminated_reason != "model_error" else 1


if __name__ == "__main__":
    raise SystemExit(main())
