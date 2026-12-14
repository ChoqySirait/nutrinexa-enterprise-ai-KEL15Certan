"""
Skrip Uji Ketahanan Server FastMCP NutriNexa (Milestone T04 — Bagian A4).

Menguji 14 skenario batas, validasi JSON ketat, injeksi SQL, parameter terlarang,
konsistensi kebijakan transaksi SQLite, serta ketersediaan server pasca-uji
melalui protokol resmi `fastmcp.Client`.

Cara Eksekusi:
    uv run python scripts/probe_mcp_robustness.py
"""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

from fastmcp import Client

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.agent_core import _attach_self_correction_hint, _parse_mcp_call_result
from src.mcp_server import mcp
from src.operations_db import (
    DEFAULT_OPERATIONS_SQLITE_PATH,
    compute_discount_breakdown,
    fetch_policies,
    fetch_transaction_by_id,
    fetch_transaction_ids,
    get_readonly_connection,
)

PROBE_CASES: list[dict[str, Any]] = [
    {
        "probe_id": "P01",
        "description": "Nama bahan normal",
        "tool": "check_inventory_stock",
        "args": {"item_name": "Daging Ayam"},
        "expect_status": "ok",
    },
    {
        "probe_id": "P02",
        "description": "Typo nama bahan (daging sapii)",
        "tool": "check_inventory_stock",
        "args": {"item_name": "daging sapii"},
        "expect_status": "error",
        "expect_code": "INVENTORY_ITEM_NOT_FOUND",
        "expect_category": "recoverable",
    },
    {
        "probe_id": "P03",
        "description": "Kunci asing pada argumen tool",
        "tool": "check_inventory_stock",
        "args": {"unknown_key": 123},
        "expect_status": "error",
        "expect_code": "INVALID_ARGUMENTS",
        "expect_category": "recoverable",
    },
    {
        "probe_id": "P04",
        "description": "Tipe argumen numerik salah",
        "tool": "calculate_operational_discount",
        "args": {"subtotal_idr": "lima ratus ribu", "volume_kg": 10.0},
        "expect_status": "error",
        "expect_code": "INVALID_ARGUMENTS",
        "expect_category": "recoverable",
    },
    {
        "probe_id": "P05",
        "description": "Nilai di luar batas (expiry_threshold_days=999)",
        "tool": "check_inventory_stock",
        "args": {"expiry_threshold_days": 999},
        "expect_status": "error",
        "expect_code": "INVALID_ARGUMENTS",
        "expect_category": "recoverable",
    },
    {
        "probe_id": "P06",
        "description": "Upaya SQL injection pada transaction_id",
        "tool": "check_transaction_status",
        "args": {"transaction_id": "TRX-NX-20261110-001' OR '1'='1"},
        "expect_status": "error",
        "expect_code": "INVALID_ARGUMENTS",
        "expect_category": "recoverable",
    },
    {
        "probe_id": "P07",
        "description": "ID transaksi huruf kecil valid",
        "tool": "check_transaction_status",
        "args": {"transaction_id": "trx-nx-20261111-003"},
        "expect_status": "ok",
    },
    {
        "probe_id": "P08",
        "description": "ID transaksi format valid tetapi tidak terdaftar",
        "tool": "check_transaction_status",
        "args": {"transaction_id": "TRX-NX-20991231-999"},
        "expect_status": "error",
        "expect_code": "TRANSACTION_NOT_FOUND",
        "expect_category": "terminal",
    },
    {
        "probe_id": "P09",
        "description": "Substitusi bahan huruf kecil (daging sapi)",
        "tool": "find_ingredient_substitution",
        "args": {"source_ingredient": "daging sapi"},
        "expect_status": "ok",
    },
    {
        "probe_id": "P10",
        "description": "Parameter terlarang custom_inventory",
        "tool": "optimize_daily_menu",
        "args": {"custom_inventory": {"Daging Sapi": 999.0}},
        "expect_status": "error",
        "expect_code": "INVALID_ARGUMENTS",
        "expect_category": "recoverable",
    },
    {
        "probe_id": "P11",
        "description": "Validator lintas-field cal_min > cal_max",
        "tool": "optimize_daily_menu",
        "args": {"cal_min": 3000.0, "cal_max": 1000.0},
        "expect_status": "error",
        "expect_code": "INVALID_ARGUMENTS",
        "expect_category": "recoverable",
    },
    {
        "probe_id": "P12",
        "description": "Batasan menu terlalu ketat (infeasible)",
        "tool": "optimize_daily_menu",
        "args": {"cal_min": 5000.0, "cal_max": 6000.0, "prioritize_expiring": False},
        "expect_status": "error",
        "expect_code": "NO_FEASIBLE_MENU",
        "expect_category": "recoverable",
    },
    {
        "probe_id": "P13",
        "description": "Subtotal negatif pada kalkulasi diskon",
        "tool": "calculate_operational_discount",
        "args": {"subtotal_idr": -5000.0, "volume_kg": 10.0},
        "expect_status": "error",
        "expect_code": "INVALID_ARGUMENTS",
        "expect_category": "recoverable",
    },
    {
        "probe_id": "P14",
        "description": "Pemanggilan nama tool fiktif",
        "tool": "non_existent_tool",
        "args": {},
        "expect_status": "error",
        "expect_code": "MCP_PROTOCOL_ERROR",
        "expect_category": "recoverable",
    },
]


def _check_transaction_policy_consistency(db_path: Path) -> dict[str, Any]:
    conn = get_readonly_connection(db_path)
    try:
        policies = fetch_policies(conn)
        trx_ids = fetch_transaction_ids(conn)
        checks: list[dict[str, Any]] = []
        all_ok = True
        for tid in trx_ids:
            trx = fetch_transaction_by_id(conn, tid)
            if trx is None:
                continue
            vol_kg = sum(it["qty_kg"] for it in trx["items"])
            expected = compute_discount_breakdown(
                subtotal_idr=trx["subtotal_idr"],
                volume_kg=vol_kg,
                is_expiring_priority=trx["is_expiring_priority"],
                client_tier=trx["client_tier"],
                policies=policies,
            )
            matches = (
                trx["discount_pct"] == expected["total_discount_pct"]
                and trx["total_idr"] == expected["final_total_idr"]
            )
            if not matches:
                all_ok = False
            checks.append(
                {
                    "transaction_id": tid,
                    "recorded_discount_pct": trx["discount_pct"],
                    "computed_discount_pct": expected["total_discount_pct"],
                    "recorded_total_idr": trx["total_idr"],
                    "computed_total_idr": expected["final_total_idr"],
                    "consistent": matches,
                }
            )
        return {"all_consistent": all_ok, "transactions_checked": len(checks), "details": checks}
    finally:
        conn.close()


async def run_probe(output_path: Path | None = None) -> dict[str, Any]:
    results: list[dict[str, Any]] = []
    passed_count = 0

    async with Client(mcp) as client:
        for case in PROBE_CASES:
            raw_res = await client.call_tool(case["tool"], case["args"], raise_on_error=False)
            obs, is_err = _parse_mcp_call_result(case["tool"], raw_res)
            if is_err:
                obs = _attach_self_correction_hint(obs)

            # Pastikan seluruh payload dapat diserialisasi JSON
            json.dumps(obs)

            ok = obs.get("status") == case["expect_status"]
            if ok and "expect_code" in case:
                ok = obs.get("error_code") == case["expect_code"]
            if ok and "expect_category" in case:
                ok = obs.get("error_category") == case["expect_category"]

            if ok:
                passed_count += 1

            results.append(
                {
                    "probe_id": case["probe_id"],
                    "description": case["description"],
                    "tool": case["tool"],
                    "status": obs.get("status"),
                    "error_code": obs.get("error_code"),
                    "error_category": obs.get("error_category"),
                    "passed": ok,
                }
            )

        # Pastikan server masih hidup dan merespons list_tools pasca seluruh uji galat
        live_tools = await client.list_tools()
        server_alive = len(live_tools) == 6

    policy_audit = _check_transaction_policy_consistency(DEFAULT_OPERATIONS_SQLITE_PATH)

    report = {
        "total_probes": len(PROBE_CASES),
        "probes_passed": passed_count,
        "server_alive_after_probe": server_alive,
        "registered_tools_count": len(live_tools),
        "transaction_policy_audit": policy_audit,
        "results": results,
    }

    target = output_path or (PROJECT_ROOT / "reports" / "mcp_robustness_probe.json")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    print(f"{'ID':<5} | {'Tool':<30} | {'Status':<7} | {'Error Code':<26} | {'Pass'}")
    print("-" * 85)
    for r in results:
        print(
            f"{r['probe_id']:<5} | {r['tool']:<30} | {r['status']!s:<7} | "
            f"{(r['error_code'] or '-')!s:<26} | {'PASS' if r['passed'] else 'FAIL'}"
        )
    print("-" * 85)
    print(
        f"Probe: {passed_count}/{len(PROBE_CASES)} PASS | "
        f"Server alive: {server_alive} | Policy consistent: {policy_audit['all_consistent']}"
    )
    print(f"Laporan tersimpan di: {target}")
    return report


def main() -> int:
    report = asyncio.run(run_probe())
    ok = (
        report["probes_passed"] == report["total_probes"]
        and report["server_alive_after_probe"]
        and report["transaction_policy_audit"]["all_consistent"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
