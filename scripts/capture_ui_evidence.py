"""
Skrip Pengambilan Bukti Tangkapan Layar Otomatis Dashboard Gradio NutriNexa (Playwright).

Menangkap bukti antarmuka pada viewport desktop (1440x900) dan mobile (390x844),
memverifikasi visibilitas elemen kontrak (`ELEM_IDS`), dan mencatat error konsol browser.

Cara Eksekusi:
    # Menjalankan server lokal otomatis lalu mengambil screenshot (mode live)
    uv run python scripts/capture_ui_evidence.py

    # Mode tiruan cepat tanpa API key
    uv run python scripts/capture_ui_evidence.py --fake-backend

    # Terhubung ke server yang sudah berjalan
    uv run python scripts/capture_ui_evidence.py --url http://127.0.0.1:7860
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.ui.contracts import ELEM_IDS

DEFAULT_OUTPUT_DIR = PROJECT_ROOT / "reports" / "ui_evidence"
DEFAULT_QUERY = "Apa aturan prioritas FEFO di gudang NutriNexa? Sertakan sumbernya."


def _wait_for_server(url: str, timeout_s: float = 45.0) -> None:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if resp.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError):
            time.sleep(0.5)
    raise RuntimeError(f"Server Gradio di {url} tidak merespons dalam {timeout_s:.0f} detik.")


def _launch_app_subprocess(port: int, fake_backend: bool) -> subprocess.Popen[str]:
    cmd = [sys.executable, str(PROJECT_ROOT / "app.py"), "--host", "127.0.0.1", "--port", str(port)]
    if fake_backend:
        cmd.append("--fake-backend")
    return subprocess.Popen(
        cmd,
        cwd=str(PROJECT_ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )


def capture_evidence(
    *,
    url: str | None,
    port: int,
    fake_backend: bool,
    output_dir: Path,
    query: str,
    timeout_ms: int,
) -> int:
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(
            "Playwright belum terpasang. Pasang terlebih dahulu dengan:\n"
            "  uv add --dev playwright && uv run playwright install chromium",
            file=sys.stderr,
        )
        return 1

    output_dir.mkdir(parents=True, exist_ok=True)
    target_url = url or f"http://127.0.0.1:{port}"
    proc: subprocess.Popen[str] | None = None
    screenshots: list[dict[str, Any]] = []
    console_errors: list[str] = []
    page_errors: list[str] = []

    try:
        if url is None:
            proc = _launch_app_subprocess(port, fake_backend)
            _wait_for_server(target_url)

        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))

            page.goto(target_url, wait_until="networkidle", timeout=timeout_ms)
            page.locator(f"#{ELEM_IDS['health']}").wait_for(state="visible", timeout=timeout_ms)

            def _snap(filename: str, label: str) -> None:
                dest = output_dir / filename
                page.screenshot(path=str(dest), full_page=True)
                screenshots.append({"file": filename, "label": label})

            # 1. Tampilan awal desktop (1440x900)
            _snap("01_desktop_initial_1440.png", "Tampilan awal desktop (health chips & composer)")

            # 2. Kirim pertanyaan dan tunggu jawaban selesai
            input_box = page.locator(f"#{ELEM_IDS['input']} textarea, #{ELEM_IDS['input']} input").first
            input_box.fill(query)
            page.locator(f"#{ELEM_IDS['send']}").click()
            page.wait_for_function(
                """(sendId) => {
                    const btn = document.querySelector(`#${sendId}`);
                    return btn && !btn.disabled;
                }""",
                arg=ELEM_IDS["send"],
                timeout=timeout_ms,
            )
            page.wait_for_timeout(400)
            _snap("02_desktop_chat_sources_1440.png", "Chat & tab Sumber setelah respons selesai")

            # 3. Tab Jejak Penalaran
            page.locator(f"#{ELEM_IDS['tab_trace']}-button, button:has-text('Jejak Penalaran')").first.click()
            page.locator(f"#{ELEM_IDS['trace']}").wait_for(state="visible", timeout=timeout_ms)
            _snap("03_desktop_trace_tab_1440.png", "Tab Jejak Penalaran (accordion ReAct)")

            # 4. Tab Status Alat
            page.locator(f"#{ELEM_IDS['tab_tools']}-button, button:has-text('Status Alat')").first.click()
            page.locator(f"#{ELEM_IDS['tools']}").wait_for(state="visible", timeout=timeout_ms)
            _snap("04_desktop_tools_tab_1440.png", "Tab Status Alat & daftar alat MCP")

            # 5. Viewport mobile responsif (390x844)
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            _snap("05_mobile_responsive_390.png", "Tata letak responsif satu kolom (390x844)")

            browser.close()
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    manifest = {
        "timestamp": datetime.now(UTC).isoformat(),
        "url": target_url,
        "fake_backend": fake_backend,
        "screenshots": screenshots,
        "console_errors": console_errors,
        "page_errors": page_errors,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Tangkapan layar selesai: {len(screenshots)} berkas di {output_dir}")
    print(f"Console errors: {len(console_errors)} | Page errors: {len(page_errors)}")
    return 0 if not page_errors else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ambil screenshot otomatis UI NutriNexa dengan Playwright.")
    parser.add_argument("--url", default=None, help="URL server Gradio yang sudah aktif (lewati peluncuran otomatis).")
    parser.add_argument("--port", type=int, default=7861, help="Port lokal saat meluncurkan app.py otomatis.")
    parser.add_argument("--fake-backend", action="store_true", help="Gunakan FakeAgentService saat meluncurkan app.py.")
    parser.add_argument("--output-dir", type=Path, default=DEFAULT_OUTPUT_DIR, help="Direktori output tangkapan layar.")
    parser.add_argument("--query", default=DEFAULT_QUERY, help="Pertanyaan uji yang dikirim ke chat.")
    parser.add_argument("--timeout-ms", type=int, default=60000, help="Batas waktu tunggu Playwright (ms).")
    args = parser.parse_args(argv)
    return capture_evidence(
        url=args.url,
        port=args.port,
        fake_backend=args.fake_backend,
        output_dir=args.output_dir,
        query=args.query,
        timeout_ms=args.timeout_ms,
    )


if __name__ == "__main__":
    raise SystemExit(main())
