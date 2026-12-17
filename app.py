"""
Titik masuk tipis aplikasi Dashboard Web Interaktif Gradio NutriNexa.
"""

from __future__ import annotations

import asyncio
import logging

from dotenv import load_dotenv

from src.agent_service import NutriNexaAgentService
from src.ui.config import UiConfig
from src.ui.contracts import AgentServiceProtocol, HealthView
from src.ui.fakes import FakeAgentService
from src.ui.layout import build_demo, load_combined_css
from src.ui.theme import PASTIS_THEME

logger = logging.getLogger(__name__)


def main(argv: list[str] | None = None) -> int:
    """Menginisialisasi layanan, memeriksa kesehatan sistem, lalu meluncurkan server Gradio."""
    load_dotenv()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    config = UiConfig.from_args(argv)
    service: AgentServiceProtocol = (
        FakeAgentService() if config.fake_backend else NutriNexaAgentService()
    )
    service.warm_up()
    status = asyncio.run(service.ahealth_check())
    health = HealthView.from_status(status, fake_backend=config.fake_backend)

    demo = build_demo(service, config, health)
    demo.queue(default_concurrency_limit=config.concurrency_limit)
    try:
        demo.launch(
            server_name=config.host,
            server_port=config.port,
            share=config.share,
            theme=PASTIS_THEME,
            css=load_combined_css(),
            footer_links=[],
        )
    except OSError as exc:
        logger.error(
            "Gagal membuka port %s:%d (%s). Tutup proses lain atau pilih port berbeda dengan `--port`.",
            config.host,
            config.port,
            exc,
        )
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
