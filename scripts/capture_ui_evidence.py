"""
Skrip Pengambilan Bukti Tangkapan Layar Otomatis Dashboard Gradio NutriNexa (Playwright).

Menangkap 12 bukti antarmuka pada viewport desktop (1440x900) dan mobile (390x844),
memverifikasi selektor kontrak (`ELEM_IDS`), lebar halaman responsif, serta mencatat
latensi per skenario (`reports/ui_latency.json` untuk mode live).

Cara Eksekusi:
    # Mode live (menyimpan ke reports/ui/ dan reports/ui_latency.json)
    uv run python scripts/capture_ui_evidence.py

    # Mode tiruan (menyimpan ke reports/ui_fake/ agar tidak tertukar dengan bukti live)
    uv run python scripts/capture_ui_evidence.py --fake-backend
"""

from __future__ import annotations

import argparse
import json
import re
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

from src.ui.config import UiConfig
from src.ui.contracts import ELEM_IDS, HealthView
from src.ui.fakes import FakeAgentService
from src.ui.layout import build_demo, load_combined_css
from src.ui.theme import PASTIS_THEME

DEFAULT_LIVE_OUTPUT_DIR = PROJECT_ROOT / "reports" / "ui"
DEFAULT_FAKE_OUTPUT_DIR = PROJECT_ROOT / "reports" / "ui_fake"
DEFAULT_LIVE_LATENCY_PATH = PROJECT_ROOT / "reports" / "ui_latency.json"

_STEPS_RE = re.compile(r"(\d+)\s+langkah")
_TOOLS_RE = re.compile(r"(\d+)\s+alat")
_TTFT_RE = re.compile(r"respons pertama\s+([\d,]+)\s+detik")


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
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def _launch_browser(playwright: Any) -> Any:
    from playwright.sync_api import Error as PlaywrightError

    last_err: Exception | None = None
    for kwargs in (
        {"headless": True, "channel": "chrome"},
        {"headless": True, "channel": "msedge"},
        {"headless": True},
    ):
        try:
            return playwright.chromium.launch(**kwargs)
        except PlaywrightError as exc:
            last_err = exc
    assert last_err is not None
    raise last_err


def _parse_run_summary_metrics(summary_text: str) -> dict[str, Any]:
    steps_m = _STEPS_RE.search(summary_text)
    tools_m = _TOOLS_RE.search(summary_text)
    ttft_m = _TTFT_RE.search(summary_text)
    ttft_ms: float | None = None
    if ttft_m:
        try:
            ttft_ms = round(float(ttft_m.group(1).replace(",", ".")) * 1000.0, 2)
        except ValueError:
            ttft_ms = None
    return {
        "steps": int(steps_m.group(1)) if steps_m else 0,
        "tools": int(tools_m.group(1)) if tools_m else 0,
        "ttft_displayed_ms": ttft_ms,
    }


def _wait_until_send_ready(page: Any, timeout_ms: int) -> None:
    page.wait_for_function(
        """(sendId) => {
            const wrap = document.querySelector(`#${sendId}`);
            if (!wrap) return false;
            const btn = wrap.tagName === 'BUTTON' ? wrap : wrap.querySelector('button');
            const target = btn || wrap;
            return !target.disabled && target.offsetParent !== null;
        }""",
        arg=ELEM_IDS["send"],
        timeout=timeout_ms,
    )


def _send_query_and_measure(
    page: Any,
    scenario_id: str,
    query: str,
    timeout_ms: int,
    *,
    capture_streaming_path: Path | None = None,
) -> dict[str, Any]:
    input_box = page.locator(f"#{ELEM_IDS['input']} textarea, #{ELEM_IDS['input']} input").first
    input_box.fill(query)
    t0 = time.perf_counter()
    page.locator(f"#{ELEM_IDS['send']}").first.click()

    if capture_streaming_path is not None:
        from playwright.sync_api import Error as PlaywrightError

        # Tunggu draf streaming dengan kursor muncul lalu tangkap screenshot mid-stream
        try:
            page.wait_for_function(
                """([chatId, stopId]) => {
                    const chat = document.querySelector(`#${chatId}`);
                    const stopEl = document.querySelector(`#${stopId}`);
                    const txt = chat ? chat.innerText : '';
                    const hasCaret = txt.includes('▍');
                    const hasPending = txt.includes('Sedang memeriksa');
                    const stopVis = stopEl && stopEl.offsetParent !== null;
                    return Boolean(hasCaret || (hasPending && stopVis));
                }""",
                arg=[ELEM_IDS["chatbot"], ELEM_IDS["stop"]],
                timeout=min(timeout_ms, 15000),
            )
            page.screenshot(path=str(capture_streaming_path), full_page=True)
        except (PlaywrightError, TimeoutError):
            page.screenshot(path=str(capture_streaming_path), full_page=True)

    _wait_until_send_ready(page, timeout_ms)
    total_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    page.wait_for_timeout(300)

    # Pastikan panel Jejak penalaran terbaca (tab tersembunyi di Gradio dirender saat dibuka)
    from playwright.sync_api import Error as PlaywrightError

    summary_text = ""
    try:
        summary_text = page.locator(f"#{ELEM_IDS['run_summary']}").text_content(timeout=1500) or ""
        if not _STEPS_RE.search(summary_text):
            page.locator(f"#{ELEM_IDS['tab_trace']}-button").first.click()
            page.wait_for_timeout(150)
            summary_text = page.locator(f"#{ELEM_IDS['run_summary']}").text_content(timeout=2000) or ""
    except (PlaywrightError, TimeoutError):
        summary_text = ""
    parsed = _parse_run_summary_metrics(summary_text)
    return {
        "scenario": scenario_id,
        "ttft_ms": parsed["ttft_displayed_ms"],
        "total_ms": total_ms,
        "steps": parsed["steps"],
        "tools": parsed["tools"],
    }


def _is_sidebar_open(page: Any) -> bool:
    box = page.locator(f"#{ELEM_IDS['theme_toggle']}").first.bounding_box()
    return bool(box is not None and box["x"] >= 0 and box["width"] > 0)


def _open_sidebar_if_closed(page: Any) -> None:
    if not _is_sidebar_open(page):
        toggle = page.locator(
            f"#{ELEM_IDS['settings']} button:not(#{ELEM_IDS['theme_toggle']})"
        ).first
        toggle.click(force=True)
        page.wait_for_timeout(350)


def _close_sidebar_if_open(page: Any) -> None:
    if _is_sidebar_open(page):
        toggle = page.locator(
            f"#{ELEM_IDS['settings']} button:not(#{ELEM_IDS['theme_toggle']})"
        ).first
        toggle.click(force=True)
        page.wait_for_timeout(350)


def _capture_not_ready_screen(page: Any, port: int, dest: Path, timeout_ms: int) -> None:
    not_ready_health = HealthView(
        ready=False,
        model_selected=None,
        models_rejected=[],
        chroma_chunk_count=51,
        ops_db_ready=False,
        mcp_tool_count=6,
        mcp_tool_names=[],
        api_key_present=False,
        issues=[
            "Database operasional SQLite belum siap.",
            "Kunci API Gemini belum dikonfigurasi.",
        ],
        fake_backend=False,
    )
    demo = build_demo(
        FakeAgentService(ready=False),
        UiConfig(host="127.0.0.1", port=port, fake_backend=False),
        not_ready_health,
    )
    demo.launch(
        server_name="127.0.0.1",
        server_port=port,
        prevent_thread_lock=True,
        quiet=True,
        theme=PASTIS_THEME,
        css=load_combined_css(),
        footer_links=[],
    )
    try:
        nr_url = f"http://127.0.0.1:{port}"
        _wait_for_server(nr_url, timeout_s=15.0)
        page.goto(nr_url, wait_until="domcontentloaded", timeout=timeout_ms)
        page.locator(f"#{ELEM_IDS['health']}").wait_for(state="visible", timeout=timeout_ms)
        page.wait_for_timeout(300)
        page.screenshot(path=str(dest), full_page=True)
    finally:
        demo.close()


def capture_evidence(
    *,
    url: str | None,
    port: int,
    fake_backend: bool,
    output_dir: Path,
    latency_path: Path,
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
    latency_records: list[dict[str, Any]] = []
    console_errors: list[str] = []
    page_errors: list[str] = []
    mobile_scroll_width: int | None = None

    def _record_snap(filename: str, label: str) -> None:
        print(f"  [snap] {filename}", flush=True)
        screenshots.append({"file": filename, "label": label})

    try:
        if url is None:
            proc = _launch_app_subprocess(port, fake_backend)
            _wait_for_server(target_url)

        with sync_playwright() as p:
            browser = _launch_browser(p)
            context = browser.new_context(viewport={"width": 1440, "height": 900})
            page = context.new_page()
            page.on(
                "console",
                lambda msg: console_errors.append(msg.text) if msg.type == "error" else None,
            )
            page.on("pageerror", lambda exc: page_errors.append(str(exc)))

            page.goto(target_url, wait_until="domcontentloaded", timeout=timeout_ms)
            page.locator(f"#{ELEM_IDS['health']}").first.wait_for(state="visible", timeout=timeout_ms)
            page.locator(f"#{ELEM_IDS['send']}").first.wait_for(state="visible", timeout=timeout_ms)
            page.wait_for_timeout(300)

            # 01. Beranda
            page.screenshot(path=str(output_dir / "01_beranda.png"), full_page=True)
            _record_snap("01_beranda.png", "Beranda awal dengan kartu contoh dan status sistem")

            # 02 & 03. Streaming + Jawaban & Sumber (RAG)
            streaming_dest = output_dir / "02_streaming.png"
            latency_records.append(
                _send_query_and_measure(
                    page,
                    "rag_fefo",
                    "Apa aturan prioritas FEFO di gudang NutriNexa? Sertakan sumbernya.",
                    timeout_ms,
                    capture_streaming_path=streaming_dest,
                )
            )
            _record_snap("02_streaming.png", "Tampilan aliran token jawaban")

            page.locator(f"#{ELEM_IDS['tab_sources']}-button").first.click()
            page.locator(f"#{ELEM_IDS['sources']}").first.wait_for(state="visible", timeout=timeout_ms)
            page.wait_for_timeout(150)
            page.screenshot(path=str(output_dir / "03_jawaban_sumber.png"), full_page=True)
            _record_snap("03_jawaban_sumber.png", "Jawaban dengan sitasi terverifikasi dan panel sumber")

            # 04. Jejak penalaran
            page.locator(f"#{ELEM_IDS['tab_trace']}-button").first.click()
            page.locator(f"#{ELEM_IDS['trace']}").first.wait_for(state="visible", timeout=timeout_ms)
            page.wait_for_timeout(150)
            page.screenshot(path=str(output_dir / "04_jejak_penalaran.png"), full_page=True)
            _record_snap("04_jejak_penalaran.png", "Panel jejak penalaran per langkah")

            # 06. Status alat
            page.locator(f"#{ELEM_IDS['tab_tools']}-button").first.click()
            page.locator(f"#{ELEM_IDS['tools']}").first.wait_for(state="visible", timeout=timeout_ms)
            page.wait_for_timeout(150)
            page.screenshot(path=str(output_dir / "06_status_alat.png"), full_page=True)
            _record_snap("06_status_alat.png", "Panel status alat dan daftar alat tersedia")

            # 09. Multiturn (pertanyaan lanjutan di sesi yang sama)
            latency_records.append(
                _send_query_and_measure(
                    page,
                    "multiturn_expiry",
                    "Bahan apa saja yang mendekati kedaluwarsa?",
                    timeout_ms,
                )
            )
            page.screenshot(path=str(output_dir / "09_multiturn.png"), full_page=True)
            _record_snap("09_multiturn.png", "Percakapan multi-giliran dalam satu sesi")

            # 05. Koreksi diri (sesi baru -> typo bahan)
            page.locator(f"#{ELEM_IDS['new_session']}").first.click()
            page.wait_for_timeout(200)
            latency_records.append(
                _send_query_and_measure(
                    page,
                    "self_correction_typo",
                    "Cek stok daging sapii di gudang.",
                    timeout_ms,
                )
            )
            page.locator(f"#{ELEM_IDS['tab_trace']}-button").first.click()
            page.wait_for_timeout(150)
            page.screenshot(path=str(output_dir / "05_koreksi_diri.png"), full_page=True)
            _record_snap("05_koreksi_diri.png", "Koreksi diri agen saat menangani ejaan keliru")

            # 08. Penolakan aman (OOD)
            page.locator(f"#{ELEM_IDS['new_session']}").first.click()
            page.wait_for_timeout(200)
            latency_records.append(
                _send_query_and_measure(
                    page,
                    "safe_refusal_ood",
                    "Bagaimana prediksi harga saham minggu depan?",
                    timeout_ms,
                )
            )
            page.screenshot(path=str(output_dir / "08_penolakan_aman.png"), full_page=True)
            _record_snap("08_penolakan_aman.png", "Penolakan aman untuk pertanyaan di luar topik")

            # 07. Persetujuan alat (Human-in-the-Loop)
            page.locator(f"#{ELEM_IDS['new_session']}").first.click()
            page.wait_for_timeout(200)
            _open_sidebar_if_closed(page)
            page.locator(f"#{ELEM_IDS['approval_toggle']} input").first.check()
            _close_sidebar_if_open(page)
            input_box = page.locator(f"#{ELEM_IDS['input']} textarea, #{ELEM_IDS['input']} input").first
            input_box.fill("Bahan apa saja yang mendekati kedaluwarsa?")
            page.locator(f"#{ELEM_IDS['send']}").first.click()
            page.locator(f"#{ELEM_IDS['approval_panel']}").first.wait_for(state="visible", timeout=timeout_ms)
            page.wait_for_timeout(150)
            page.screenshot(path=str(output_dir / "07_persetujuan.png"), full_page=True)
            _record_snap("07_persetujuan.png", "Panel persetujuan sebelum menjalankan alat")
            page.locator(f"#{ELEM_IDS['approve']}").first.click()
            _wait_until_send_ready(page, timeout_ms)

            # Matikan toggle persetujuan untuk skenario berikutnya
            _open_sidebar_if_closed(page)
            page.locator(f"#{ELEM_IDS['approval_toggle']} input").first.uncheck()
            # 11. Mode gelap
            page.locator(f"#{ELEM_IDS['theme_toggle']}").first.click()
            page.wait_for_function(
                "() => Boolean(document.querySelector('.gradio-container')?.classList.contains('nx-dark'))",
                timeout=5000,
            )
            page.wait_for_timeout(350)
            _close_sidebar_if_open(page)
            page.screenshot(path=str(output_dir / "11_mode_gelap.png"), full_page=True)
            _record_snap("11_mode_gelap.png", "Tampilan mode gelap")

            # Kembalikan ke mode terang sebelum mobile check
            _open_sidebar_if_closed(page)
            page.locator(f"#{ELEM_IDS['theme_toggle']}").first.click()
            page.wait_for_function(
                "() => !document.querySelector('.gradio-container')?.classList.contains('nx-dark')",
                timeout=5000,
            )
            page.wait_for_timeout(250)
            _close_sidebar_if_open(page)

            # 10. Mobile 390x844
            page.set_viewport_size({"width": 390, "height": 844})
            page.wait_for_timeout(300)
            mobile_scroll_width = int(page.evaluate("document.documentElement.scrollWidth"))
            page.screenshot(path=str(output_dir / "10_mobile_390.png"), full_page=True)
            _record_snap("10_mobile_390.png", "Tata letak responsif satu kolom 390 px")

            # 12. Sistem belum siap (pada viewport desktop)
            page.set_viewport_size({"width": 1440, "height": 900})
            _capture_not_ready_screen(page, port + 1, output_dir / "12_sistem_belum_siap.png", timeout_ms)
            _record_snap("12_sistem_belum_siap.png", "Indikator dan banner saat sistem belum siap")

            browser.close()
    finally:
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()

    latency_payload = {
        "timestamp": datetime.now(UTC).isoformat(),
        "fake_backend": fake_backend,
        "scenarios": latency_records,
    }
    latency_path.parent.mkdir(parents=True, exist_ok=True)
    latency_path.write_text(json.dumps(latency_payload, indent=2, ensure_ascii=False), encoding="utf-8")

    manifest = {
        "timestamp": datetime.now(UTC).isoformat(),
        "url": target_url,
        "fake_backend": fake_backend,
        "mobile_scroll_width_px": mobile_scroll_width,
        "screenshots": screenshots,
        "console_errors": console_errors,
        "page_errors": page_errors,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(f"Tangkapan layar selesai: {len(screenshots)} berkas di {output_dir}")
    print(f"Latensi UI tersimpan di: {latency_path}")
    print(f"Mobile scrollWidth: {mobile_scroll_width} px | Console errors: {len(console_errors)} | Page errors: {len(page_errors)}")
    responsive_ok = mobile_scroll_width is None or mobile_scroll_width <= 390
    return 0 if (not page_errors and responsive_ok) else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ambil screenshot otomatis UI NutriNexa dengan Playwright.")
    parser.add_argument("--url", default=None, help="URL server Gradio yang sudah aktif (lewati peluncuran otomatis).")
    parser.add_argument("--port", type=int, default=7861, help="Port lokal saat meluncurkan app.py otomatis.")
    parser.add_argument("--fake-backend", action="store_true", help="Gunakan FakeAgentService dan simpan ke reports/ui_fake/.")
    parser.add_argument("--output-dir", type=Path, default=None, help="Direktori output tangkapan layar.")
    parser.add_argument("--latency-path", type=Path, default=None, help="Lokasi berkas JSON latensi UI.")
    parser.add_argument("--timeout-ms", type=int, default=60000, help="Batas waktu tunggu Playwright (ms).")
    args = parser.parse_args(argv)

    output_dir = args.output_dir or (DEFAULT_FAKE_OUTPUT_DIR if args.fake_backend else DEFAULT_LIVE_OUTPUT_DIR)
    latency_path = args.latency_path or (
        (output_dir / "ui_latency.json") if args.fake_backend else DEFAULT_LIVE_LATENCY_PATH
    )
    return capture_evidence(
        url=args.url,
        port=args.port,
        fake_backend=args.fake_backend,
        output_dir=output_dir,
        latency_path=latency_path,
        timeout_ms=args.timeout_ms,
    )


if __name__ == "__main__":
    raise SystemExit(main())
