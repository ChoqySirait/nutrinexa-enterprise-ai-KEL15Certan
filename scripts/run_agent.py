"""
CLI Interaktif Agen ReAct Grounded NutriNexa (Milestone T04 — Bagian D1).

Menjalankan agen ReAct yang terhubung penuh ke server FastMCP SQLite dan ChromaDB RAG
untuk menjawab pertanyaan pengguna beserta jejak penalaran (thought trace).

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

from src.rag_knowledge_tool import create_grounded_nutrinexa_agent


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

    agent = create_grounded_nutrinexa_agent(max_steps=args.max_steps)
    result = agent.run(args.query)
    print(result.format_thought_trace(max_observation_chars=args.max_obs_chars))
    return 0 if result.terminated_reason != "model_error" else 1


if __name__ == "__main__":
    raise SystemExit(main())
