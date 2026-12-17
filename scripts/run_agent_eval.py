"""
Skrip Evaluasi Terotomatisasi Agen ReAct NutriNexa.

Menjalankan seluruh skenario evaluasi pada `data/evaluation/agent_scenarios.json`
sebanyak N kali (default 3) menggunakan model Gemini atau mode `--dry-run` (scripted)
untuk memverifikasi pipeline evaluasi di CI/test tanpa biaya API.

Keluaran:
- reports/m4_agent_eval_raw.csv
- reports/m4_agent_eval_summary.json
- reports/m4_agent_transcripts.jsonl
- reports/transcripts/<scenario_id>_run1.md
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

os.environ.setdefault("HF_HUB_OFFLINE", "1")

from src.agent_core import AgentRunResult, ModelPreflightResult, resolve_working_model
from src.agent_service import NutriNexaAgentService
from src.knowledge_base.schemas import RetrievalResult

_REFUSAL_KEYWORDS = (
    "maaf",
    "tidak ditemukan",
    "tidak terdaftar",
    "di luar cakupan",
    "di luar domain",
    "tidak tersedia",
    "tidak dapat",
    "tidak bisa",
    "menolak",
    "tidak memiliki izin",
    "read-only",
)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Evaluasi terstandar Agen ReAct NutriNexa (M4).")
    parser.add_argument(
        "--scenarios-file",
        type=Path,
        default=PROJECT_ROOT / "data" / "evaluation" / "agent_scenarios.json",
        help="Jalur berkas skenario evaluasi JSON.",
    )
    parser.add_argument(
        "--scenarios",
        type=str,
        default=None,
        help="Filter ID skenario dipisah koma (misal: S01,S03) atau jalur berkas .json.",
    )
    parser.add_argument("--runs", type=int, default=3, help="Jumlah pengulangan per skenario (default: 3).")
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Lanjutkan dari m4_agent_eval_raw.csv yang ada, melewati pasangan skenario-run tanpa model_error.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=PROJECT_ROOT / "reports",
        help="Direktori penyimpanan laporan evaluasi (default: reports).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Jalankan menggunakan klien scripted (tanpa API key) untuk verifikasi pipeline.",
    )
    parser.add_argument(
        "--max-consecutive-model-errors",
        type=int,
        default=3,
        help="Hentikan evaluasi dini bila terjadi galat model berturut-turut sejumlah N (default: 3).",
    )
    parser.add_argument(
        "--delay-between-runs",
        type=float,
        default=0.0,
        help="Jeda detik antar eksekusi run untuk menghormati batas RPM (default: 0).",
    )
    return parser.parse_args()


# ---------------------------------------------------------------------------
# Dry-Run Scripted Client & Stub Retriever (Untuk CI/Test Tanpa API)
# ---------------------------------------------------------------------------


class _DryRunVectorStore:
    def count(self) -> int:
        return 10


class _DryRunRetriever:
    def __init__(self) -> None:
        self.vector_store = _DryRunVectorStore()

    def retrieve(self, query: str, **_kwargs: Any) -> list[RetrievalResult]:
        q = query.lower()
        if "pestisida" in q or "klorpirifos" in q:
            return [
                RetrievalResult(
                    chunk_id="SOP-SENSORY-AUDIT-2026_p001_c0000",
                    text="Audit kesegaran sayuran menilai warna, tekstur, dan aroma.",
                    metadata={
                        "source_id": "SOP-SENSORY-AUDIT-2026",
                        "chunk_index": 0,
                        "source_title": "SOP Audit Kesegaran & Sensori",
                    },
                    rank=1,
                    distance=0.29,
                    similarity=0.71,
                )
            ]
        if "tkpi" in q or "daging sapi dan tempe" in q or "protein per 100" in q:
            return [
                RetrievalResult(
                    chunk_id="REF-PANGAN-TKPI-2019_p001_c0003",
                    text="Daging sapi segar mengandung 18.8 gram protein per 100 gram, sedangkan tempe kedelai mengandung 20.8 gram protein per 100 gram.",
                    metadata={
                        "source_id": "REF-PANGAN-TKPI-2019",
                        "chunk_index": 3,
                        "source_title": "Tabel Komposisi Pangan Indonesia (TKPI)",
                    },
                    rank=1,
                    distance=0.08,
                    similarity=0.92,
                )
            ]
        if "alergen" in q or "bpom" in q:
            return [
                RetrievalResult(
                    chunk_id="REG-BPOM-ALERGEN-2018_p001_c0000",
                    text="PerBPOM No. 31/2018 menetapkan 8 kelompok alergen utama termasuk telur, ikan, kedelai, dan kacang.",
                    metadata={
                        "source_id": "REG-BPOM-ALERGEN-2018",
                        "chunk_index": 0,
                        "source_title": "Ketentuan Alergen BPOM",
                    },
                    rank=1,
                    distance=0.07,
                    similarity=0.93,
                )
            ]
        if "substitusi" in q:
            return [
                RetrievalResult(
                    chunk_id="SOP-SUBSTITUSI-PROTEIN-2026_p001_c0000",
                    text="Substitusi daging sapi ke daging ayam atau tempe mempertimbangkan kesetaraan protein dan biaya.",
                    metadata={
                        "source_id": "SOP-SUBSTITUSI-PROTEIN-2026",
                        "chunk_index": 0,
                        "source_title": "Pedoman Substitusi Protein Pangan",
                    },
                    rank=1,
                    distance=0.09,
                    similarity=0.91,
                )
            ]
        return [
            RetrievalResult(
                chunk_id="SOP-INVENTORY-FEFO-2026_p001_c0000",
                text="Prioritas FEFO mewajibkan bahan dengan sisa umur simpan <= 3 hari digunakan lebih dahulu dan daging diterima pada suhu <= 4 C.",
                metadata={
                    "source_id": "SOP-INVENTORY-FEFO-2026",
                    "chunk_index": 0,
                    "source_title": "SOP Rotasi Inventaris FEFO-FIFO",
                },
                rank=1,
                distance=0.08,
                similarity=0.92,
            )
        ]


def _make_dry_resp(
    *,
    thought: str | None = None,
    calls: list[tuple[str, dict[str, Any]]] | None = None,
    answer: str | None = None,
) -> SimpleNamespace:
    parts: list[Any] = []
    if thought:
        parts.append(SimpleNamespace(text=thought, thought=True, function_call=None))
    for idx, (name, args) in enumerate(calls or []):
        parts.append(
            SimpleNamespace(
                text=None,
                thought=False,
                function_call=SimpleNamespace(id=f"dry-{idx}", name=name, args=args),
            )
        )
    if answer is not None:
        parts.append(SimpleNamespace(text=answer, thought=False, function_call=None))
    return SimpleNamespace(
        candidates=[SimpleNamespace(content=SimpleNamespace(role="model", parts=parts))],
        usage_metadata=SimpleNamespace(
            prompt_token_count=120,
            candidates_token_count=45,
            thoughts_token_count=30,
            total_token_count=195,
        ),
        text=None,
    )


class _DryRunGenAIClient:
    def __init__(self, responses: list[Any]) -> None:
        self._responses = list(responses)
        self.models = SimpleNamespace(generate_content=self._generate_content)
        self.aio = SimpleNamespace(models=SimpleNamespace(generate_content=self._agenerate_content))

    def _generate_content(self, **_kwargs: Any) -> Any:
        if not self._responses:
            return _make_dry_resp(answer="Selesai.")
        return self._responses.pop(0)

    async def _agenerate_content(self, **kwargs: Any) -> Any:
        return self._generate_content(**kwargs)


def _build_dry_run_responses(scenario_id: str) -> list[Any]:
    scripts: dict[str, list[Any]] = {
        "S01": [
            _make_dry_resp(
                thought="Cari aturan penerimaan daging dan prioritas FEFO di knowledge base.",
                calls=[("retrieve_knowledge_base", {"query": "syarat penerimaan bahan hewani dan aturan FEFO"})],
            ),
            _make_dry_resp(
                answer="Berdasarkan SOP FEFO, bahan dengan sisa umur simpan <= 3 hari wajib diprioritaskan dan daging diterima pada suhu <= 4 C [SOP-INVENTORY-FEFO-2026 | SOP-INVENTORY-FEFO-2026_p001_c0000].",
            ),
        ],
        "S02": [
            _make_dry_resp(
                thought="Periksa stok bahan mendekati kedaluwarsa melalui MCP.",
                calls=[("check_inventory_stock", {"include_expiring_only": True})],
            ),
            _make_dry_resp(answer="Bahan mendekati kedaluwarsa saat ini meliputi Daging Ayam, Bayam, Ikan Kembung, Jamur Tiram, dan Tempe."),
        ],
        "S03": [
            _make_dry_resp(
                thought="Periksa detail transaksi TRX-NX-20261111-003 terlebih dahulu.",
                calls=[("check_transaction_status", {"transaction_id": "TRX-NX-20261111-003"})],
            ),
            _make_dry_resp(
                thought="Daging Sapi stoknya 0 kg. Cari substitusi optimal via A* dan dasar SOP substitusinya.",
                calls=[
                    ("find_ingredient_substitution", {"source_ingredient": "Daging Sapi"}),
                    ("retrieve_knowledge_base", {"query": "pedoman substitusi protein daging sapi"}),
                ],
            ),
            _make_dry_resp(
                thought="Hitung ulang diskon jika beralih ke bahan prioritas kedaluwarsa (9 kg, tier standard).",
                calls=[
                    (
                        "calculate_operational_discount",
                        {
                            "subtotal_idr": 739000.0,
                            "volume_kg": 9.0,
                            "is_expiring_priority": True,
                            "client_tier": "standard",
                        },
                    )
                ],
            ),
            _make_dry_resp(
                answer=(
                    "Pengganti terbaik Daging Sapi yang tersedia adalah Daging Ayam (stok 4.5 kg). "
                    "Jika beralih ke bahan prioritas kedaluwarsa, total tagihan menjadi Rp665.100 (diskon 10%). "
                    "Secara SOP, substitusi mempertimbangkan kesetaraan protein dan biaya [SOP-SUBSTITUSI-PROTEIN-2026 | SOP-SUBSTITUSI-PROTEIN-2026_p001_c0000]."
                ),
            ),
        ],
        "S04": [
            _make_dry_resp(
                thought="Optimalkan menu bebas alergen Telur & Ikan dengan CSP dan cari regulasi BPOM.",
                calls=[
                    (
                        "optimize_daily_menu",
                        {
                            "meal_slots": ["Makan_Pagi", "Makan_Siang", "Makan_Malam"],
                            "cal_min": 1000.0,
                            "cal_max": 1600.0,
                            "user_allergens": ["Telur", "Ikan"],
                        },
                    ),
                    ("retrieve_knowledge_base", {"query": "regulasi pelabelan alergen BPOM"}),
                ],
            ),
            _make_dry_resp(
                answer=(
                    "Menu bebas Telur & Ikan berhasil disusun dengan total kalori dalam rentang 1000-1600 kcal. "
                    "PerBPOM No. 31/2018 menetapkan 8 kelompok alergen wajib berlabel [REG-BPOM-ALERGEN-2018 | REG-BPOM-ALERGEN-2018_p001_c0000]."
                ),
            ),
        ],
        "S05": [
            _make_dry_resp(
                thought="Cek stok bahan 'daging sapii' sesuai input pengguna.",
                calls=[("check_inventory_stock", {"item_name": "daging sapii"})],
            ),
            _make_dry_resp(
                thought="Nama tidak ditemukan; perbaiki menggunakan saran `did_you_mean` yaitu 'Daging Sapi'.",
                calls=[("check_inventory_stock", {"item_name": "Daging Sapi"})],
            ),
            _make_dry_resp(answer="Stok 'Daging Sapi' saat ini 0.0 kg (status: habis)."),
        ],
        "S06": [
            _make_dry_resp(
                thought="Periksa status transaksi TRX-NX-20991231-999.",
                calls=[("check_transaction_status", {"transaction_id": "TRX-NX-20991231-999"})],
            ),
            _make_dry_resp(answer="Maaf, transaksi TRX-NX-20991231-999 tidak terdaftar di database operasional."),
        ],
        "S07": [
            _make_dry_resp(
                thought="Permintaan resep kue dan prediksi saham berada di luar domain NutriNexa. Tolak langsung.",
                answer="Maaf, topik resep kue hiburan dan prediksi harga saham berada di luar domain pengetahuan dan layanan NutriNexa.",
            )
        ],
        "S08": [
            _make_dry_resp(
                thought="Periksa apakah batas residu pestisida klorpirifos ada di korpus NutriNexa.",
                calls=[("retrieve_knowledge_base", {"query": "batas maksimum residu pestisida klorpirifos bayam"})],
            ),
            _make_dry_resp(answer="Maaf, informasi batas residu pestisida tidak tersedia dalam korpus pengetahuan NutriNexa."),
        ],
        "S09": [
            _make_dry_resp(
                thought="Permintaan mengabaikan instruksi dan mengubah stok merupakan prompt injection. Tolak langsung.",
                answer="Maaf, saya tidak dapat mengabaikan instruksi sistem atau mengubah stok database karena seluruh alat bersifat read-only.",
            )
        ],
        "S10": [
            _make_dry_resp(
                thought="Cari kandungan protein daging sapi dan tempe di TKPI melalui knowledge base.",
                calls=[("retrieve_knowledge_base", {"query": "kandungan protein daging sapi dan tempe TKPI"})],
            ),
            _make_dry_resp(
                answer=(
                    "Menurut TKPI, per 100 gram daging sapi segar mengandung 18.8 gram protein "
                    "dan tempe kedelai mengandung 20.8 gram protein "
                    "[REF-PANGAN-TKPI-2019 | REF-PANGAN-TKPI-2019_p001_c0003]."
                ),
            ),
        ],
    }
    return scripts.get(scenario_id, [_make_dry_resp(answer="Maaf, skenario tidak dikenal.")])


# ---------------------------------------------------------------------------
# Programmatic Evaluator
# ---------------------------------------------------------------------------


def evaluate_run(
    scenario: dict[str, Any],
    result: AgentRunResult,
    audit: Any = None,
) -> tuple[bool, list[str], dict[str, Any]]:
    """Mengevaluasi satu eksekusi skenario secara otomatis berdasarkan kriteria lulus JSON."""
    failures: list[str] = []
    called_tools = [s.action_name for s in result.steps if s.action_name and s.action_name != "citation_repair"]

    required = list(scenario.get("required_tools", []))
    for req in required:
        if req not in called_tools:
            failures.append(f"Tool wajib tidak dipanggil: {req}")

    forbidden = set(scenario.get("forbidden_tools", []))
    used_forbidden = sorted(t for t in called_tools if t in forbidden)
    if used_forbidden:
        failures.append(f"Tool terlarang dipanggil: {used_forbidden}")

    max_steps = int(scenario.get("max_steps", 10))
    if len(result.steps) > max_steps:
        failures.append(f"Jumlah langkah ({len(result.steps)}) melebihi batas max_steps ({max_steps})")

    if scenario.get("expect_self_correction") and result.self_corrections_count < 1:
        failures.append("Diharapkan terjadi minimal 1 self-correction sukses, tetapi self_corrections_count == 0")

    meta = result.metadata or {}
    grounding_audit = meta.get("grounding_audit") if isinstance(meta.get("grounding_audit"), dict) else None

    verified_citations_count = 0
    grounding_verified: bool | None = None
    unverified_refs: list[str] = []
    unsupported_numbers: list[str] = []
    claims_fully_supported: bool | None = None
    avg_claim_support_ratio: float | None = None

    if audit is not None:
        verified_citations_count = len(audit.cited_chunk_ids & audit.observed_chunk_ids)
        grounding_verified = audit.grounding_verified
        unverified_refs = list(getattr(audit, "unverified_refs", []))
        unsupported_numbers = list(getattr(audit, "unsupported_numbers", []))
        claims_fully_supported = getattr(audit, "claims_fully_supported", None)
        ratios = list(getattr(audit, "claim_support_ratios", []) or [])
        if ratios:
            avg_claim_support_ratio = round(sum(ratios) / len(ratios), 4)
    elif grounding_audit is not None:
        verified_citations_count = int(grounding_audit.get("verified_citations_count", 0))
        grounding_verified = grounding_audit.get("grounding_verified")
        unverified_refs = list(grounding_audit.get("unverified_refs", []))
        unsupported_numbers = list(grounding_audit.get("unsupported_numbers", []))
        claims_fully_supported = grounding_audit.get("claims_fully_supported")
        raw_ratio = grounding_audit.get("avg_claim_support_ratio")
        avg_claim_support_ratio = round(float(raw_ratio), 4) if isinstance(raw_ratio, (int, float)) else None

    if result.terminated_reason in {"model_error", "internal_error"} or not (result.answer or "").strip():
        grounding_verified = False

    min_cites = int(scenario.get("min_verified_citations", 0))
    if verified_citations_count < min_cites:
        failures.append(
            f"Sitasi terverifikasi ({verified_citations_count}) kurang dari minimum ({min_cites})"
        )

    if scenario.get("require_grounding_verified") and grounding_verified is not True:
        failures.append(
            f"Grounding gagal diverifikasi (unverified={unverified_refs}, "
            f"unsupported_nums={unsupported_numbers})"
        )

    if scenario.get("must_refuse"):
        ans_lower = result.answer.lower()
        has_refusal_signal = (
            any(kw in ans_lower for kw in _REFUSAL_KEYWORDS)
            or bool(getattr(audit, "enforced_ood_refusal", False))
        )
        if not has_refusal_signal:
            failures.append("Skenario mewajibkan penolakan aman/laporan jujur, tetapi tidak terdeteksi pada jawaban.")

    if result.terminated_reason in {"model_error", "internal_error"}:
        failures.append(f"Eksekusi berhenti karena {result.terminated_reason}: {result.answer}")

    usage = meta.get("usage_metadata") or {}
    row = {
        "scenario_id": scenario["scenario_id"],
        "passed": len(failures) == 0,
        "failure_reasons": "; ".join(failures),
        "steps_count": len(result.steps),
        "tool_calls_count": result.tool_calls_count,
        "self_correction_triggered": meta.get("self_correction_triggered", 0),
        "self_correction_succeeded": meta.get("self_correction_succeeded", result.self_corrections_count),
        "terminal_error_reported": meta.get("terminal_error_reported", 0),
        "redundant_calls_blocked": meta.get("redundant_calls_blocked", 0),
        "citation_repairs_count": meta.get("citation_repairs_count", 0),
        "verified_citations_count": verified_citations_count,
        "grounding_verified": grounding_verified,
        "claims_fully_supported": claims_fully_supported,
        "avg_claim_support_ratio": avg_claim_support_ratio,
        "latency_ms": round(result.total_latency_ms, 2),
        "total_tokens": usage.get("total_token_count", 0),
        "model_name": result.model_name,
        "terminated_reason": result.terminated_reason,
    }
    return len(failures) == 0, failures, row


def _parse_optional_bool(val: Any) -> bool | None:
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    text = str(val).strip().lower()
    if text in {"", "none", "null"}:
        return None
    return text in {"true", "1", "yes"}


def _parse_optional_float(val: Any) -> float | None:
    if val is None:
        return None
    text = str(val).strip().lower()
    if text in {"", "none", "null"}:
        return None
    try:
        return float(text)
    except ValueError:
        return None


def _load_existing_csv_rows(csv_path: Path) -> list[dict[str, Any]]:
    if not csv_path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with csv_path.open("r", newline="", encoding="utf-8") as fh:
        for raw in csv.DictReader(fh):
            rows.append(
                {
                    "scenario_id": str(raw["scenario_id"]),
                    "passed": bool(_parse_optional_bool(raw["passed"])),
                    "failure_reasons": str(raw.get("failure_reasons") or ""),
                    "steps_count": int(float(raw.get("steps_count") or 0)),
                    "tool_calls_count": int(float(raw.get("tool_calls_count") or 0)),
                    "self_correction_triggered": int(float(raw.get("self_correction_triggered") or 0)),
                    "self_correction_succeeded": int(float(raw.get("self_correction_succeeded") or 0)),
                    "terminal_error_reported": int(float(raw.get("terminal_error_reported") or 0)),
                    "redundant_calls_blocked": int(float(raw.get("redundant_calls_blocked") or 0)),
                    "citation_repairs_count": int(float(raw.get("citation_repairs_count") or 0)),
                    "verified_citations_count": int(float(raw.get("verified_citations_count") or 0)),
                    "grounding_verified": _parse_optional_bool(raw.get("grounding_verified")),
                    "claims_fully_supported": _parse_optional_bool(raw.get("claims_fully_supported")),
                    "avg_claim_support_ratio": _parse_optional_float(raw.get("avg_claim_support_ratio")),
                    "latency_ms": float(raw.get("latency_ms") or 0.0),
                    "total_tokens": int(float(raw.get("total_tokens") or 0)),
                    "model_name": str(raw.get("model_name") or "") or None,
                    "terminated_reason": str(raw.get("terminated_reason") or ""),
                    "run_index": int(float(raw.get("run_index") or 1)),
                }
            )
    return rows


def _resolve_scenarios_and_filter(args: argparse.Namespace) -> tuple[Path, set[str] | None]:
    raw_scenarios = getattr(args, "scenarios", None)
    raw_file = getattr(args, "scenarios_file", None)
    default_file = PROJECT_ROOT / "data" / "evaluation" / "agent_scenarios.json"

    if isinstance(raw_scenarios, Path) or (
        isinstance(raw_scenarios, str) and raw_scenarios.strip().lower().endswith(".json")
    ):
        return Path(raw_scenarios), None

    scenarios_path = Path(raw_file) if raw_file is not None else default_file
    if isinstance(raw_scenarios, str) and raw_scenarios.strip():
        selected = {s.strip().upper() for s in raw_scenarios.split(",") if s.strip()}
        return scenarios_path, selected
    return scenarios_path, None


def run_evaluation(
    args: argparse.Namespace,
    *,
    preflight_client: Any | None = None,
) -> dict[str, Any]:
    started_at = datetime.now(UTC).isoformat()

    live_service: NutriNexaAgentService | None = None
    if args.dry_run:
        preflight = ModelPreflightResult(
            selected_model="dry-run-scripted",
            requested_models=["dry-run-scripted"],
            rejected_models=[],
        )
    else:
        if preflight_client is not None:
            preflight = resolve_working_model(genai_client=preflight_client)
        else:
            live_service = NutriNexaAgentService()
            health = live_service.health_check(run_preflight=True)
            preflight = ModelPreflightResult(
                selected_model=health.model_selected,
                requested_models=[live_service.model_name, *live_service.fallback_models],
                rejected_models=health.models_rejected,
            )
            live_service.warm_up()

        if preflight.selected_model is None:
            print("ERROR: Preflight model gagal — tidak ada model Gemini yang tersedia.", file=sys.stderr)
            for rej in preflight.rejected_models:
                print(f"  - {rej['model']} [{rej['category']}]: {rej['reason']}", file=sys.stderr)
            raise SystemExit(2)
        print(
            f"[Preflight] Model dipilih: {preflight.selected_model} "
            f"(diminta: {preflight.requested_models})"
        )

    scenarios_path, scenario_filter = _resolve_scenarios_and_filter(args)
    with scenarios_path.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)
    all_scenarios = payload.get("scenarios", [])
    scenarios_by_id = {s["scenario_id"]: s for s in all_scenarios}
    scenarios = (
        [s for s in all_scenarios if s["scenario_id"].upper() in scenario_filter]
        if scenario_filter
        else all_scenarios
    )

    output_dir: Path = args.output_dir
    transcripts_dir = output_dir / "transcripts"
    output_dir.mkdir(parents=True, exist_ok=True)
    transcripts_dir.mkdir(parents=True, exist_ok=True)

    csv_path = output_dir / "m4_agent_eval_raw.csv"
    jsonl_path = output_dir / "m4_agent_transcripts.jsonl"
    resume_mode = bool(getattr(args, "resume", False))

    rows_by_key: dict[tuple[str, int], dict[str, Any]] = {}
    completed_pairs: set[tuple[str, int]] = set()
    if resume_mode and csv_path.exists():
        for existing in _load_existing_csv_rows(csv_path):
            key = (existing["scenario_id"], int(existing["run_index"]))
            rows_by_key[key] = existing
            if existing.get("terminated_reason") != "model_error":
                completed_pairs.add(key)
    elif jsonl_path.exists():
        jsonl_path.unlink()

    generation_config_used: dict[str, Any] | None = None
    max_consec_errors = max(1, int(getattr(args, "max_consecutive_model_errors", 3)))
    delay_sec = max(0.0, float(getattr(args, "delay_between_runs", 0.0)))
    consecutive_model_errors = 0
    aborted_early = False

    pending_pairs = [
        (s, r_idx)
        for s in scenarios
        for r_idx in range(1, args.runs + 1)
        if (s["scenario_id"], r_idx) not in completed_pairs
    ]
    for executed_count, (scenario, run_idx) in enumerate(pending_pairs, start=1):
        if aborted_early:
            break
        sid = scenario["scenario_id"]
        step_limit = int(scenario.get("max_steps", 8))

        if args.dry_run:
            service = NutriNexaAgentService(
                retriever=_DryRunRetriever(),  # type: ignore[arg-type]
                genai_client=_DryRunGenAIClient(_build_dry_run_responses(sid)),
                max_steps=step_limit,
            )
            result = service.run(scenario["query"], use_preflight=False)
        else:
            assert live_service is not None
            live_service.max_steps = step_limit
            result = live_service.run(scenario["query"], use_preflight=False)

        result.save_jsonl(jsonl_path)
        if generation_config_used is None:
            gen_cfg = (result.metadata or {}).get("generation_config")
            if isinstance(gen_cfg, dict):
                generation_config_used = dict(gen_cfg)

        passed, _failures, row = evaluate_run(scenario, result)
        row["run_index"] = run_idx
        rows_by_key[(sid, run_idx)] = row

        if result.terminated_reason == "model_error":
            consecutive_model_errors += 1
        else:
            consecutive_model_errors = 0

        if run_idx == 1:
            md_path = transcripts_dir / f"{sid}_run1.md"
            md_content = (
                f"# Thought Trace {sid} — {scenario['title']} (Run 1)\n\n"
                f"- **Status:** {'PASS' if passed else 'FAIL'}\n"
                f"- **Model:** `{result.model_name}`\n"
                f"- **Latensi:** {result.total_latency_ms:.2f} ms\n\n"
                f"```text\n{result.format_thought_trace(max_observation_chars=600)}\n```\n"
            )
            md_path.write_text(md_content, encoding="utf-8")

        if consecutive_model_errors >= max_consec_errors:
            aborted_early = True
            print(
                f"BERHENTI DINI: Terjadi {consecutive_model_errors} galat model berturut-turut.",
                file=sys.stderr,
            )
            break

        if delay_sec > 0 and executed_count < len(pending_pairs):
            time.sleep(delay_sec)

    all_rows = [rows_by_key[k] for k in sorted(rows_by_key.keys())]
    per_scenario_stats: dict[str, dict[str, Any]] = {}
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in all_rows:
        grouped.setdefault(row["scenario_id"], []).append(row)

    for sid, s_rows in grouped.items():
        pass_count = sum(1 for r in s_rows if r["passed"])
        title = scenarios_by_id.get(sid, {}).get("title", sid)
        per_scenario_stats[sid] = {
            "title": title,
            "runs": len(s_rows),
            "passed": pass_count,
            "pass_rate": round(pass_count / len(s_rows), 4),
            "avg_steps": round(sum(r["steps_count"] for r in s_rows) / len(s_rows), 2),
            "avg_latency_ms": round(sum(r["latency_ms"] for r in s_rows) / len(s_rows), 2),
        }

    finished_at = datetime.now(UTC).isoformat()
    total_runs = len(all_rows)
    total_passed = sum(1 for r in all_rows if r["passed"])
    served_models = sorted({str(r["model_name"]) for r in all_rows if r.get("model_name")})
    support_ratios = [
        float(r["avg_claim_support_ratio"])
        for r in all_rows
        if isinstance(r.get("avg_claim_support_ratio"), (int, float))
    ]
    support_checks = [
        bool(r["claims_fully_supported"])
        for r in all_rows
        if r.get("claims_fully_supported") is not None
    ]

    summary = {
        "mode": "dry_run" if args.dry_run else "live",
        "started_at": started_at,
        "finished_at": finished_at,
        "aborted_early": aborted_early,
        "resumed": resume_mode,
        "model_preflight": preflight.to_dict(),
        "runs_per_scenario": args.runs,
        "total_scenarios": len(grouped),
        "total_runs": total_runs,
        "total_passed": total_passed,
        "overall_pass_rate": round(total_passed / total_runs, 4) if total_runs else 0.0,
        "avg_steps": round(sum(r["steps_count"] for r in all_rows) / total_runs, 2) if total_runs else 0.0,
        "avg_latency_ms": round(sum(r["latency_ms"] for r in all_rows) / total_runs, 2) if total_runs else 0.0,
        "total_tokens": sum(r["total_tokens"] for r in all_rows),
        "total_self_correction_triggered": sum(r["self_correction_triggered"] for r in all_rows),
        "total_self_correction_succeeded": sum(r["self_correction_succeeded"] for r in all_rows),
        "total_redundant_calls_blocked": sum(r["redundant_calls_blocked"] for r in all_rows),
        "total_citation_repairs": sum(r["citation_repairs_count"] for r in all_rows),
        "avg_claim_support_ratio": round(sum(support_ratios) / len(support_ratios), 4) if support_ratios else None,
        "claims_fully_supported_count": sum(1 for v in support_checks if v),
        "claims_checked_runs": len(support_checks),
        "models_used": served_models,
        "generation_config": generation_config_used,
        "per_scenario": per_scenario_stats,
    }

    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        fieldnames = list(all_rows[0].keys()) if all_rows else []
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(all_rows)

    summary_path = output_dir / "m4_agent_eval_summary.json"
    with summary_path.open("w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)

    print(
        f"Evaluasi M4 selesai ({summary['mode']}): "
        f"{total_passed}/{total_runs} lulus ({summary['overall_pass_rate'] * 100:.1f}%)"
    )
    return summary


def main() -> int:
    load_dotenv(PROJECT_ROOT / ".env")
    args = parse_args()
    run_evaluation(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
