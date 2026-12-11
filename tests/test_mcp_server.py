"""
Unit & Integration Tests for NutriNexa Operational FastMCP Server (`src/mcp_server.py`).

Menguji registrasi alat pada protokol FastMCP, validasi argumen JSON ketat,
integrasi ke database operasional serta solver T01 (A*) dan T02 (CSP),
dan ketahanan penanganan galat (error handling).
"""

from __future__ import annotations

import asyncio
import json

import pytest
from fastmcp import Client

from src.mcp_server import (
    calculate_operational_discount,
    check_inventory_stock,
    check_transaction_status,
    find_ingredient_substitution,
    list_food_catalog,
    mcp,
    optimize_daily_menu,
)


def _get_registered_tools() -> dict:
    """Mengambil komponen tool yang terdaftar pada instance FastMCP."""
    components = getattr(mcp, "_local_provider", None)
    if components is not None and hasattr(components, "_components"):
        return {
            comp.name: comp
            for key, comp in components._components.items()
            if key.startswith("tool:")
        }
    return {}


# ---------------------------------------------------------------------------
# 1. FastMCP Server Registration & Schema Interoperability Tests
# ---------------------------------------------------------------------------


def test_mcp_server_registers_all_operational_tools():
    """Memastikan seluruh tool operasional NutriNexa terdaftar di FastMCP."""
    tools = _get_registered_tools()
    expected = {
        "check_inventory_stock",
        "calculate_operational_discount",
        "check_transaction_status",
        "list_food_catalog",
        "find_ingredient_substitution",
        "optimize_daily_menu",
    }
    assert expected.issubset(set(tools.keys()))


def test_mcp_tool_schemas_are_valid_json_objects():
    """Memastikan setiap tool FastMCP menghasilkan JSON schema parameter yang valid."""
    tools = _get_registered_tools()
    for name, tool in tools.items():
        schema = tool.parameters
        assert isinstance(schema, dict), f"Schema {name} harus berupa dict"
        assert schema.get("type") == "object"
        # Pastikan seluruh schema dapat diserialisasi ke JSON tanpa error
        serialized = json.dumps(schema)
        assert len(serialized) > 0


def test_mcp_registered_tool_fn_round_trip():
    """Menguji eksekusi fungsi terdaftar pada FastMCP serta serialisasi output JSON."""
    tools = _get_registered_tools()
    inv_payload = tools["check_inventory_stock"].fn(item_name="Daging Ayam")
    sub_payload = tools["find_ingredient_substitution"].fn(
        source_ingredient="Daging Sapi",
        target_node="Target Gizi Seimbang",
    )

    assert inv_payload["status"] == "ok"
    assert inv_payload["data"]["items"][0]["item_name"] == "Daging Ayam"

    assert sub_payload["status"] == "ok"
    assert sub_payload["data"]["optimal_path"][0] == "Daging Sapi"
    assert sub_payload["data"]["optimal_path"][-1] == "Target Gizi Seimbang"
    assert json.dumps(sub_payload)


# ---------------------------------------------------------------------------
# 2. Operational Database Tools Tests
# ---------------------------------------------------------------------------


def test_check_inventory_stock_all_and_expiring_filter():
    res_all = check_inventory_stock()
    assert res_all["status"] == "ok"
    assert res_all["data"]["total_matched"] >= 5

    res_exp = check_inventory_stock(include_expiring_only=True, expiry_threshold_days=2)
    assert res_exp["status"] == "ok"
    assert res_exp["data"]["total_matched"] >= 1
    for item in res_exp["data"]["items"]:
        assert item["stock_kg"] > 0
        assert item["expiry_days_remaining"] <= 2


def test_check_inventory_stock_not_found_returns_structured_error():
    res = check_inventory_stock(item_name="Daging Ayam Kampung")
    assert res["status"] == "error"
    assert res["error_code"] == "INVENTORY_ITEM_NOT_FOUND"
    assert res["error_category"] == "recoverable"
    assert "did_you_mean" in res["details"]
    assert "Daging Ayam" in res["details"]["did_you_mean"]


def test_calculate_operational_discount_tiers_and_cap():
    res = calculate_operational_discount(
        subtotal_idr=1_000_000,
        volume_kg=60.0,
        is_expiring_priority=True,
        client_tier="enterprise",
    )
    assert res["status"] == "ok"
    # 10% enterprise + 10% volume >= 50kg + 10% zero-waste = 30%
    assert res["data"]["total_discount_pct"] == 30.0
    assert res["data"]["discount_amount_idr"] == 300_000.0
    assert res["data"]["final_total_idr"] == 700_000.0


def test_check_transaction_status_success_and_missing():
    ok_res = check_transaction_status("trx-nx-20261110-001")
    assert ok_res["status"] == "ok"
    assert ok_res["data"]["transaction"]["status"] == "DIPROSES"

    bad_fmt = check_transaction_status("TRX-TIDAK-ADA")
    assert bad_fmt["status"] == "error"
    assert bad_fmt["error_code"] == "INVALID_ARGUMENTS"
    assert bad_fmt["error_category"] == "recoverable"

    err_res = check_transaction_status("TRX-NX-20991231-999")
    assert err_res["status"] == "error"
    assert err_res["error_code"] == "TRANSACTION_NOT_FOUND"
    assert err_res["error_category"] == "terminal"
    assert len(err_res["details"]["did_you_mean"]) <= 3


def test_list_food_catalog():
    res = list_food_catalog()
    assert res["status"] == "ok"
    names = {entry["name"] for entry in res["data"]["catalog"]}
    assert "Daging Sapi" in names
    assert "Tempe" in names


# ---------------------------------------------------------------------------
# 3. Solver Integration Tests (T01 A* & T02 CSP)
# ---------------------------------------------------------------------------


def test_find_ingredient_substitution_success_and_unknown_ingredient():
    res = find_ingredient_substitution(source_ingredient="Daging Sapi")
    assert res["status"] == "ok"
    assert res["data"]["optimal_path"][-1] == "Target Gizi Seimbang"
    assert res["data"]["total_cost"] > 0

    err = find_ingredient_substitution(source_ingredient="Kaviar")
    assert err["status"] == "error"
    assert err["error_code"] == "INVALID_INGREDIENT_OR_NODE"


def test_optimize_daily_menu_respects_allergens_calories_and_expiring():
    res = optimize_daily_menu(
        meal_slots=["Makan_Pagi", "Makan_Siang", "Makan_Malam"],
        cal_min=1000.0,
        cal_max=1600.0,
        user_allergens=["Telur", "Ikan"],
        prioritize_expiring=True,
    )
    assert res["status"] == "ok"
    plan = res["data"]["menu_plan"]
    assert len(plan) == 3

    recipe_names = [slot["recipe_name"] for slot in plan.values()]
    assert len(set(recipe_names)) == 3  # Variasi menu tanpa duplikasi
    for slot in plan.values():
        assert "Telur" not in slot["allergens"]
        assert "Ikan" not in slot["allergens"]

    total_cal = res["data"]["total_calories"]
    assert 1000.0 <= total_cal <= 1600.0


def test_optimize_daily_menu_overconstrained_returns_structured_error():
    res = optimize_daily_menu(
        cal_min=5000.0,
        cal_max=6000.0,
        prioritize_expiring=False,
    )
    assert res["status"] == "error"
    assert res["error_code"] == "NO_FEASIBLE_MENU"


# ---------------------------------------------------------------------------
# 4. Strict Validation & Error Handling Tests
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("fn", "kwargs"),
    [
        (check_inventory_stock, {"expiry_threshold_days": -1}),
        (calculate_operational_discount, {"subtotal_idr": -5000, "volume_kg": 10}),
        (calculate_operational_discount, {"subtotal_idr": 10000, "volume_kg": 0}),
        (calculate_operational_discount, {"subtotal_idr": 10000, "volume_kg": 5, "client_tier": "vip"}),
        (check_transaction_status, {"transaction_id": "  "}),
        (find_ingredient_substitution, {"source_ingredient": "   "}),
        (optimize_daily_menu, {"meal_slots": ["Makan_Pagi", "Makan_Pagi"]}),
        (optimize_daily_menu, {"meal_slots": ["  "]}),
        (optimize_daily_menu, {"cal_min": 2500.0, "cal_max": 1500.0}),
    ],
)
def test_strict_validation_errors_never_crash(fn, kwargs):
    res = fn(**kwargs)
    assert res["status"] == "error"
    assert res["error_code"] == "INVALID_ARGUMENTS"


def test_fastmcp_client_protocol_interoperability():
    """Menguji interoperabilitas penuh protokol MCP (list_tools & call_tool) via fastmcp.Client."""

    async def _run_client_roundtrip():
        async with Client(mcp) as client:
            tools = await client.list_tools()
            tool_names = {tool.name for tool in tools}
            assert {
                "check_inventory_stock",
                "calculate_operational_discount",
                "check_transaction_status",
                "list_food_catalog",
                "find_ingredient_substitution",
                "optimize_daily_menu",
            }.issubset(tool_names)

            inv_result = await client.call_tool("check_inventory_stock", {"item_name": "Daging Ayam"})
            inv_payload = json.loads(inv_result.content[0].text)
            assert inv_payload["status"] == "ok"
            assert inv_payload["data"]["items"][0]["item_name"] == "Daging Ayam"

            sub_result = await client.call_tool(
                "find_ingredient_substitution",
                {"source_ingredient": "Daging Sapi"},
            )
            sub_payload = json.loads(sub_result.content[0].text)
            assert sub_payload["status"] == "ok"
            assert sub_payload["data"]["optimal_path"][-1] == "Target Gizi Seimbang"

    asyncio.run(_run_client_roundtrip())
