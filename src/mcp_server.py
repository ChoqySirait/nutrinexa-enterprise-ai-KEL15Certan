"""
NutriNexa Operational MCP Server (FastMCP).

Menyediakan server alat eksternal berbasis standar Model Context Protocol (MCP)
untuk operasi bisnis NutriNexa: pengecekan inventaris FEFO/FIFO, kalkulasi diskon
operasional, pelacakan status transaksi, perutean substitusi bahan pangan (A* Search),
serta optimasi menu harian bebas limbah (CSP Solver) dari database SQLite read-only.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from difflib import get_close_matches
from pathlib import Path
from typing import Annotated, Any, Literal

from fastmcp import FastMCP
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    ValidationError,
    field_validator,
    model_validator,
)

from src.csp_solver import NutriNexaCSP, Recipe, backtracking_search
from src.operations_db import (
    DEFAULT_OPERATIONS_SQLITE_PATH,
    OperationsDBUnavailableError,
    compute_discount_breakdown,
    fetch_inventory,
    fetch_policies,
    fetch_recipes,
    fetch_substitution_edges,
    fetch_transaction_by_id,
    fetch_transaction_ids,
    get_readonly_connection,
)
from src.search_solver import (
    DEFAULT_FOOD_CATALOG,
    a_star_search,
    build_food_substitution_graph,
)

logger = logging.getLogger(__name__)

DEFAULT_OPERATIONS_DB_PATH = DEFAULT_OPERATIONS_SQLITE_PATH
TRANSACTION_ID_REGEX = r"^TRX-NX-\d{8}-\d{3}$"
_TRANSACTION_ID_PATTERN = re.compile(TRANSACTION_ID_REGEX, re.IGNORECASE)

mcp = FastMCP(
    name="NutriNexa-Operational-MCP",
    instructions=(
        "Server alat operasional NutriNexa (read-only) untuk cek stok inventaris, "
        "kalkulasi diskon katering/zero-waste, cek status transaksi, "
        "substitusi bahan pangan A*, dan optimasi menu harian CSP."
    ),
)


# ---------------------------------------------------------------------------
# Strict Pydantic Input Schemas (Satu Sumber Validasi & JSON Schema)
# ---------------------------------------------------------------------------


class InventoryQueryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    item_name: str | None = Field(
        default=None,
        min_length=1,
        max_length=100,
        description="Nama bahan pangan yang ingin dicek (opsional; kosongkan untuk semua stok).",
    )
    include_expiring_only: bool = Field(
        default=False,
        description="Jika True, hanya mengembalikan bahan yang mendekati kedaluwarsa.",
    )
    expiry_threshold_days: int | None = Field(
        default=None,
        ge=0,
        le=365,
        description="Batas hari sisa masa simpan (opsional; default mengikuti kebijakan `expiry_warning_days`).",
    )


class DiscountCalculationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    subtotal_idr: float = Field(
        gt=0,
        le=1_000_000_000,
        description="Total nilai pesanan sebelum diskon dalam Rupiah (IDR).",
    )
    volume_kg: float = Field(
        gt=0,
        le=100_000,
        description="Total berat bahan pangan pesanan dalam kilogram (kg).",
    )
    is_expiring_priority: bool = Field(
        default=False,
        description="True jika pesanan memprioritaskan bahan mendekati kedaluwarsa (zero-waste).",
    )
    client_tier: Literal["standard", "institutional", "enterprise"] = Field(
        default="standard",
        description="Tingkat klien katering: standard, institutional, atau enterprise.",
    )


class TransactionStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    transaction_id: str = Field(
        min_length=19,
        max_length=19,
        pattern=r"^[Tt][Rr][Xx]-[Nn][Xx]-\d{8}-\d{3}$",
        description="ID transaksi operasional NutriNexa berformat TRX-NX-YYYYMMDD-NNN (contoh: TRX-NX-20261110-001).",
    )


class SubstitutionQueryInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    source_ingredient: str = Field(
        min_length=1,
        max_length=100,
        description="Nama bahan asal yang stoknya habis atau ingin disubstitusi.",
    )
    target_node: str = Field(
        default="Target Gizi Seimbang",
        min_length=1,
        max_length=100,
        description="Simpul tujuan dalam katalog pangan NutriNexa.",
    )


class MenuOptimizationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    meal_slots: list[str] = Field(
        default_factory=lambda: ["Makan_Pagi", "Makan_Siang", "Makan_Malam"],
        min_length=1,
        max_length=6,
        description="Daftar slot waktu makan yang akan dialokasikan.",
    )
    cal_min: float = Field(
        default=900.0,
        ge=0,
        le=10_000,
        description="Batas kalori minimum total seluruh slot makan (kcal).",
    )
    cal_max: float = Field(
        default=2000.0,
        gt=0,
        le=15_000,
        description="Batas kalori maksimum total seluruh slot makan (kcal).",
    )
    user_allergens: list[str] = Field(
        default_factory=list,
        max_length=20,
        description="Daftar alergen pengguna yang harus dihindari (misal: ['Telur', 'Ikan']).",
    )
    prioritize_expiring: bool = Field(
        default=True,
        description="Prioritaskan penggunaan bahan mendekati kedaluwarsa (zero-waste FEFO).",
    )
    expiring_items: list[str] | None = Field(
        default=None,
        max_length=20,
        description="Daftar bahan kedaluwarsa eksplisit yang wajib terpakai (opsional).",
    )

    @field_validator("meal_slots")
    @classmethod
    def _validate_meal_slots(cls, slots: list[str]) -> list[str]:
        cleaned = [str(s).strip() for s in slots]
        if any(not s for s in cleaned):
            raise ValueError("Setiap nama slot pada `meal_slots` tidak boleh kosong.")
        if len(set(cleaned)) != len(cleaned):
            raise ValueError("Daftar `meal_slots` tidak boleh mengandung nama slot duplikat.")
        return cleaned

    @model_validator(mode="after")
    def _validate_calorie_bounds(self) -> MenuOptimizationInput:
        if self.cal_min > self.cal_max:
            raise ValueError("`cal_min` tidak boleh lebih besar daripada `cal_max`.")
        return self


# ---------------------------------------------------------------------------
# Internal Helpers (Normalization, Did-You-Mean, & Response Envelope)
# ---------------------------------------------------------------------------


def _normalize_name(text: str) -> str:
    return " ".join(str(text).strip().split()).lower()


def _suggest_matches(needle: str, candidates: list[str], limit: int = 3) -> list[str]:
    norm_to_orig = {_normalize_name(c): c for c in candidates if str(c).strip()}
    norm_needle = _normalize_name(needle)
    close_norm = get_close_matches(norm_needle, list(norm_to_orig.keys()), n=limit, cutoff=0.4)
    if not close_norm:
        close_norm = [k for k in norm_to_orig if norm_needle and norm_needle in k][:limit]
    return [norm_to_orig[k] for k in close_norm]


def _ok(tool_name: str, data: dict[str, Any]) -> dict[str, Any]:
    return {
        "status": "ok",
        "tool": tool_name,
        "data": data,
    }


def _err(
    tool_name: str,
    error_code: str,
    message: str,
    *,
    error_category: Literal["recoverable", "terminal"] = "terminal",
    hint: str = "",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "status": "error",
        "tool": tool_name,
        "error_code": error_code,
        "error_category": error_category,
        "message": message,
        "hint": hint,
        "details": details or {},
    }


def _policy_summary(policies: dict[str, dict[str, Any]], keys: list[str]) -> list[dict[str, Any]]:
    applied = []
    for key in keys:
        if key in policies:
            p = policies[key]
            applied.append(
                {
                    "policy_key": p["policy_key"],
                    "value": p["value"],
                    "unit": p["unit"],
                    "source_ref": p["source_ref"],
                }
            )
    return applied


# ---------------------------------------------------------------------------
# Internal Core Functions (Testable Directly Without Exposing Unsafe MCP Args)
# ---------------------------------------------------------------------------


def _find_substitution_core(
    *,
    source_ingredient: str,
    target_node: str = "Target Gizi Seimbang",
    edges: list[tuple[str, str]] | None = None,
    inventory_rows: list[dict[str, Any]] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    tool_name = "find_ingredient_substitution"

    if edges is None or inventory_rows is None:
        conn = get_readonly_connection(db_path)
        try:
            if edges is None:
                edges = fetch_substitution_edges(conn)
            if inventory_rows is None:
                inventory_rows = fetch_inventory(conn)
        finally:
            conn.close()

    if not edges:
        return _err(
            tool_name,
            "EMPTY_SUBSTITUTION_GRAPH",
            "Graf substitusi tidak memiliki edge untuk ditelusuri.",
            error_category="terminal",
            hint="Pastikan tabel `substitution_edges` di database operasional sudah terisi.",
        )

    # Normalisasi nama bahan terhadap simpul katalog pangan
    valid_nodes = list(DEFAULT_FOOD_CATALOG.keys())
    norm_map = {_normalize_name(k): k for k in valid_nodes}
    src_canonical = norm_map.get(_normalize_name(source_ingredient))
    tgt_canonical = norm_map.get(_normalize_name(target_node))

    if src_canonical is None:
        suggestions = _suggest_matches(source_ingredient, [k for k in valid_nodes if k != "Target Gizi Seimbang"])
        return _err(
            tool_name,
            "INVALID_INGREDIENT_OR_NODE",
            f"Bahan '{source_ingredient}' tidak terdaftar pada katalog substitusi pangan.",
            error_category="recoverable",
            hint=(
                f"Perbaiki `source_ingredient` menggunakan saran terdekat ({suggestions}) "
                "atau panggil `list_food_catalog` untuk melihat daftar bahan valid."
            ),
            details={"did_you_mean": suggestions},
        )

    if tgt_canonical is None:
        suggestions = _suggest_matches(target_node, valid_nodes)
        return _err(
            tool_name,
            "INVALID_INGREDIENT_OR_NODE",
            f"Simpul tujuan '{target_node}' tidak terdaftar pada katalog substitusi pangan.",
            error_category="recoverable",
            hint=f"Perbaiki `target_node` menggunakan salah satu simpul valid (saran: {suggestions}).",
            details={"did_you_mean": suggestions},
        )

    dynamic_graph, dynamic_heuristic = build_food_substitution_graph(
        edges=edges,
        target_node=tgt_canonical,
        catalog=DEFAULT_FOOD_CATALOG,
    )
    path, total_cost = a_star_search(
        start=src_canonical,
        goal=tgt_canonical,
        custom_graph=dynamic_graph,
        custom_heuristic=dynamic_heuristic,
    )
    if path is None:
        return _err(
            tool_name,
            "SUBSTITUTION_PATH_NOT_FOUND",
            f"Tidak ditemukan jalur substitusi dari '{src_canonical}' ke '{tgt_canonical}'.",
            error_category="terminal",
            hint="Laporkan kepada pengguna bahwa tidak ada jalur substitusi yang menghubungkan kedua bahan tersebut.",
        )

    inv_by_norm = {_normalize_name(item["item_name"]): item for item in inventory_rows}
    path_stock_status: list[dict[str, Any]] = []
    for node in path:
        if node == "Target Gizi Seimbang":
            path_stock_status.append({"node": node, "is_target": True, "in_stock": True})
            continue
        inv_entry = inv_by_norm.get(_normalize_name(node))
        if inv_entry is None:
            path_stock_status.append(
                {
                    "node": node,
                    "is_target": False,
                    "in_stock": False,
                    "stock_kg": 0.0,
                    "expiry_days_remaining": 0,
                    "status": "tidak_terdaftar",
                }
            )
        else:
            stock_kg = float(inv_entry["stock_kg"])
            expiry_days = int(inv_entry["expiry_days_remaining"])
            is_avail = stock_kg > 0 and expiry_days > 0
            path_stock_status.append(
                {
                    "node": node,
                    "is_target": False,
                    "in_stock": is_avail,
                    "stock_kg": stock_kg,
                    "expiry_days_remaining": expiry_days,
                    "status": str(inv_entry["status"]),
                }
            )

    recommended_substitute = path[1] if len(path) > 1 and path[1] != tgt_canonical else path[0]
    rec_status = next((s for s in path_stock_status if s["node"] == recommended_substitute), None)
    rec_available = bool(rec_status and rec_status.get("in_stock"))

    available_alternative: str | None = None
    stock_warning: str | None = None
    if not rec_available:
        stock_warning = (
            f"Pengganti terdekat '{recommended_substitute}' saat ini tidak tersedia "
            "(stok 0 atau sudah kedaluwarsa)."
        )
        # Cari alternatif yang benar-benar tersedia pada jalur A* terlebih dahulu, lalu tetangga graf
        for entry in path_stock_status[1:]:
            if not entry.get("is_target") and entry.get("in_stock"):
                available_alternative = str(entry["node"])
                break
        if available_alternative is None:
            for u, v in edges:
                if _normalize_name(u) == _normalize_name(src_canonical) and v != tgt_canonical:
                    cand = inv_by_norm.get(_normalize_name(v))
                    if cand and float(cand["stock_kg"]) > 0 and int(cand["expiry_days_remaining"]) > 0:
                        available_alternative = str(cand["item_name"])
                        break

    data: dict[str, Any] = {
        "source_ingredient": src_canonical,
        "target_node": tgt_canonical,
        "recommended_substitute": recommended_substitute,
        "recommended_substitute_available": rec_available,
        "optimal_path": path,
        "total_cost": round(float(total_cost), 2),
        "path_stock_status": path_stock_status,
    }
    if stock_warning:
        data["stock_warning"] = stock_warning
    if available_alternative:
        data["available_alternative"] = available_alternative

    return _ok(tool_name, data)


def _optimize_menu_core(
    *,
    meal_slots: list[str],
    cal_min: float,
    cal_max: float,
    user_allergens: list[str],
    prioritize_expiring: bool,
    expiring_items: list[str] | None,
    custom_inventory: dict[str, float] | None = None,
    db_path: Path | None = None,
) -> dict[str, Any]:
    tool_name = "optimize_daily_menu"

    conn = get_readonly_connection(db_path)
    try:
        raw_recipes = fetch_recipes(conn)
        inventory_rows = fetch_inventory(conn)
        policies = fetch_policies(conn)
    finally:
        conn.close()

    recipes = [
        Recipe(
            name=str(r["name"]),
            calories=float(r["calories"]),
            ingredients={str(k): float(v) for k, v in r.get("ingredients", {}).items()},
            allergens=[str(a) for a in r.get("allergens", [])],
        )
        for r in raw_recipes
    ]
    if not recipes:
        return _err(
            tool_name,
            "NO_RECIPES_AVAILABLE",
            "Tidak ada data resep operasional di database.",
            error_category="terminal",
            hint="Laporkan bahwa tabel resep di database operasional masih kosong.",
        )

    if custom_inventory is not None:
        inventory = {str(k): float(v) for k, v in custom_inventory.items()}
    else:
        inventory = {str(item["item_name"]): float(item["stock_kg"]) for item in inventory_rows}

    critical_days = int(policies.get("expiry_critical_days", {}).get("value", 1.0))

    if expiring_items is not None:
        active_expiring = list(expiring_items)
    elif prioritize_expiring:
        allergen_set = {a.lower() for a in user_allergens}
        safe_recipe_ingredients = {
            ing
            for r in recipes
            if not allergen_set.intersection({a.lower() for a in r.allergens})
            for ing in r.ingredients
        }
        active_expiring = [
            str(item["item_name"])
            for item in inventory_rows
            if int(item["expiry_days_remaining"]) <= critical_days
            and inventory.get(str(item["item_name"]), 0.0) > 0
            and str(item["item_name"]) in safe_recipe_ingredients
        ]
    else:
        active_expiring = []

    domains = {slot: list(recipes) for slot in meal_slots}
    csp = NutriNexaCSP(
        variables=list(meal_slots),
        domains=domains,
        inventory=inventory,
        cal_min=cal_min,
        cal_max=cal_max,
        user_allergens=list(user_allergens),
        expiring_items=active_expiring,
    )

    solution = backtracking_search(csp)
    if solution is None:
        return _err(
            tool_name,
            "NO_FEASIBLE_MENU",
            "Tidak ditemukan kombinasi resep yang memenuhi seluruh batasan stok, kalori, alergen, dan kedaluwarsa.",
            error_category="recoverable",
            hint=(
                "Longgarkan rentang kalori (`cal_min`/`cal_max`), kurangi jumlah slot, "
                "atau setel `prioritize_expiring=False` jika bertabrakan dengan alergen."
            ),
            details={
                "meal_slots": meal_slots,
                "cal_range": [cal_min, cal_max],
                "user_allergens": user_allergens,
                "expiring_items_enforced": active_expiring,
                "pruned_nodes_ac3": csp.pruned_nodes_ac3,
                "backtrack_count": csp.backtrack_count,
            },
        )

    menu_plan = {
        slot: {
            "recipe_name": recipe.name,
            "calories": recipe.calories,
            "ingredients_kg": recipe.ingredients,
            "allergens": recipe.allergens,
        }
        for slot, recipe in solution.items()
    }
    total_calories = sum(recipe.calories for recipe in solution.values())

    return _ok(
        tool_name,
        {
            "menu_plan": menu_plan,
            "total_calories": total_calories,
            "expiring_items_prioritized": active_expiring,
            "policy_applied": _policy_summary(policies, ["expiry_critical_days"]),
            "solver_metrics": {
                "pruned_nodes_ac3": csp.pruned_nodes_ac3,
                "backtrack_count": csp.backtrack_count,
            },
        },
    )


# ---------------------------------------------------------------------------
# FastMCP Operational Tools (Read-Only, Annotated JSON Schemas)
# ---------------------------------------------------------------------------


@mcp.tool(annotations={"readOnlyHint": True})
def check_inventory_stock(
    item_name: Annotated[
        str | None,
        Field(
            min_length=1,
            max_length=100,
            description="Nama bahan pangan yang ingin dicek (opsional; kosongkan untuk semua stok).",
        ),
    ] = None,
    include_expiring_only: Annotated[
        bool,
        Field(description="Jika True, hanya mengembalikan bahan yang mendekati kedaluwarsa."),
    ] = False,
    expiry_threshold_days: Annotated[
        int | None,
        Field(
            ge=0,
            le=365,
            description="Batas hari sisa masa simpan (opsional; default mengikuti kebijakan `expiry_warning_days`).",
        ),
    ] = None,
) -> dict[str, Any]:
    """
    Memeriksa ketersediaan stok bahan baku dapur NutriNexa dan status masa simpan (FEFO) dari SQLite.
    """
    tool_name = "check_inventory_stock"
    try:
        params = InventoryQueryInput(
            item_name=item_name,
            include_expiring_only=include_expiring_only,
            expiry_threshold_days=expiry_threshold_days,
        )
        conn = get_readonly_connection()
        try:
            inventory_items = fetch_inventory(conn)
            policies = fetch_policies(conn)
        finally:
            conn.close()

        default_warn_days = int(policies.get("expiry_warning_days", {}).get("value", 3.0))
        effective_threshold = (
            params.expiry_threshold_days if params.expiry_threshold_days is not None else default_warn_days
        )

        if params.item_name is not None:
            needle = _normalize_name(params.item_name)
            matched = [item for item in inventory_items if _normalize_name(item["item_name"]) == needle]
            if not matched:
                suggestions = _suggest_matches(
                    params.item_name,
                    [str(i["item_name"]) for i in inventory_items],
                )
                return _err(
                    tool_name,
                    "INVENTORY_ITEM_NOT_FOUND",
                    f"Bahan '{params.item_name}' tidak ditemukan dalam inventaris operasional.",
                    error_category="recoverable",
                    hint=(
                        f"Periksa saran nama terdekat pada `details.did_you_mean` ({suggestions}) "
                        "atau panggil `check_inventory_stock()` tanpa `item_name`."
                    ),
                    details={"did_you_mean": suggestions},
                )
            results = matched
        else:
            results = list(inventory_items)

        if params.include_expiring_only:
            results = [
                item
                for item in results
                if float(item["stock_kg"]) > 0 and int(item["expiry_days_remaining"]) <= effective_threshold
            ]

        return _ok(
            tool_name,
            {
                "total_matched": len(results),
                "expiry_threshold_days": effective_threshold,
                "policy_applied": _policy_summary(policies, ["expiry_warning_days"]),
                "items": results,
            },
        )
    except ValidationError as exc:
        return _err(
            tool_name,
            "INVALID_ARGUMENTS",
            "Parameter input tidak valid.",
            error_category="recoverable",
            hint="Periksa tipe dan rentang nilai parameter sesuai `details.errors`.",
            details={"errors": exc.errors(include_url=False, include_context=False, include_input=False)},
        )
    except OperationsDBUnavailableError as exc:
        return _err(
            tool_name,
            "OPERATIONS_DB_UNAVAILABLE",
            str(exc),
            error_category="terminal",
            hint="Jalankan `uv run python scripts/seed_operations_db.py` untuk membuat database operasional.",
        )
    except (sqlite3.Error, TypeError, ValueError) as exc:
        return _err(
            tool_name,
            "OPERATIONS_DB_ERROR",
            str(exc),
            error_category="terminal",
            hint="Terjadi kesalahan pembacaan database operasional SQLite.",
        )
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}", error_category="terminal")


@mcp.tool(annotations={"readOnlyHint": True})
def calculate_operational_discount(
    subtotal_idr: Annotated[
        float,
        Field(gt=0, le=1_000_000_000, description="Total nilai pesanan sebelum diskon dalam Rupiah (IDR)."),
    ],
    volume_kg: Annotated[
        float,
        Field(gt=0, le=100_000, description="Total berat bahan pangan pesanan dalam kilogram (kg)."),
    ],
    is_expiring_priority: Annotated[
        bool,
        Field(description="True jika pesanan memprioritaskan bahan mendekati kedaluwarsa (zero-waste)."),
    ] = False,
    client_tier: Annotated[
        Literal["standard", "institutional", "enterprise"],
        Field(description="Tingkat klien katering: standard, institutional, atau enterprise."),
    ] = "standard",
) -> dict[str, Any]:
    """
    Menghitung diskon operasional katering NutriNexa berdasarkan tabel `business_policies` di SQLite.
    """
    tool_name = "calculate_operational_discount"
    try:
        params = DiscountCalculationInput(
            subtotal_idr=subtotal_idr,
            volume_kg=volume_kg,
            is_expiring_priority=is_expiring_priority,
            client_tier=client_tier,
        )
        conn = get_readonly_connection()
        try:
            policies = fetch_policies(conn)
        finally:
            conn.close()

        computed = compute_discount_breakdown(
            subtotal_idr=params.subtotal_idr,
            volume_kg=params.volume_kg,
            is_expiring_priority=params.is_expiring_priority,
            client_tier=params.client_tier,
            policies=policies,
        )

        policy_keys = [
            f"discount_tier_{params.client_tier}_pct",
            "discount_volume_tier1_min_kg",
            "discount_volume_tier1_pct",
            "discount_volume_tier2_min_kg",
            "discount_volume_tier2_pct",
            "discount_zero_waste_bonus_pct",
            "discount_max_cap_pct",
        ]
        return _ok(
            tool_name,
            {
                "subtotal_idr": params.subtotal_idr,
                "volume_kg": params.volume_kg,
                "client_tier": params.client_tier,
                "is_expiring_priority": params.is_expiring_priority,
                "breakdown_pct": {
                    "tier_discount_pct": computed["tier_discount_pct"],
                    "volume_discount_pct": computed["volume_discount_pct"],
                    "zero_waste_bonus_pct": computed["zero_waste_bonus_pct"],
                },
                "total_discount_pct": computed["total_discount_pct"],
                "discount_amount_idr": computed["discount_amount_idr"],
                "final_total_idr": computed["final_total_idr"],
                "policy_applied": _policy_summary(policies, policy_keys),
            },
        )
    except ValidationError as exc:
        return _err(
            tool_name,
            "INVALID_ARGUMENTS",
            "Parameter kalkulasi diskon tidak valid.",
            error_category="recoverable",
            hint="Pastikan subtotal > 0, volume > 0, dan client_tier valid.",
            details={"errors": exc.errors(include_url=False, include_context=False, include_input=False)},
        )
    except OperationsDBUnavailableError as exc:
        return _err(
            tool_name,
            "OPERATIONS_DB_UNAVAILABLE",
            str(exc),
            error_category="terminal",
            hint="Jalankan `uv run python scripts/seed_operations_db.py` untuk membuat database operasional.",
        )
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}", error_category="terminal")


@mcp.tool(annotations={"readOnlyHint": True})
def check_transaction_status(
    transaction_id: Annotated[
        str,
        Field(
            min_length=19,
            max_length=19,
            pattern=r"^[Tt][Rr][Xx]-[Nn][Xx]-\d{8}-\d{3}$",
            description="ID transaksi operasional NutriNexa berformat TRX-NX-YYYYMMDD-NNN (contoh: TRX-NX-20261110-001).",
        ),
    ],
) -> dict[str, Any]:
    """
    Memeriksa status transaksi pengadaan atau pemesanan katering di database SQLite NutriNexa.
    """
    tool_name = "check_transaction_status"
    try:
        cleaned_id = str(transaction_id).strip().upper()
        if not _TRANSACTION_ID_PATTERN.match(cleaned_id):
            return _err(
                tool_name,
                "INVALID_ARGUMENTS",
                f"Format ID transaksi '{transaction_id}' tidak valid.",
                error_category="recoverable",
                hint="Gunakan format TRX-NX-YYYYMMDD-NNN (contoh: TRX-NX-20261110-001).",
            )

        params = TransactionStatusInput(transaction_id=cleaned_id)
        conn = get_readonly_connection()
        try:
            matched = fetch_transaction_by_id(conn, params.transaction_id)
            if matched is None:
                all_ids = fetch_transaction_ids(conn)
                suggestions = get_close_matches(params.transaction_id, all_ids, n=3, cutoff=0.4)
                return _err(
                    tool_name,
                    "TRANSACTION_NOT_FOUND",
                    f"Transaksi dengan ID '{params.transaction_id}' tidak terdaftar di database.",
                    error_category="terminal",
                    hint=(
                        "Transaksi tidak ditemukan di database. Laporkan secara jujur kepada pengguna "
                        "bahwa ID tersebut tidak terdaftar (jangan mengulang panggilan yang sama)."
                    ),
                    details={"did_you_mean": suggestions},
                )
        finally:
            conn.close()

        return _ok(tool_name, {"transaction": matched})
    except ValidationError as exc:
        return _err(
            tool_name,
            "INVALID_ARGUMENTS",
            "ID transaksi tidak valid.",
            error_category="recoverable",
            hint="Gunakan format TRX-NX-YYYYMMDD-NNN (contoh: TRX-NX-20261110-001).",
            details={"errors": exc.errors(include_url=False, include_context=False, include_input=False)},
        )
    except OperationsDBUnavailableError as exc:
        return _err(
            tool_name,
            "OPERATIONS_DB_UNAVAILABLE",
            str(exc),
            error_category="terminal",
            hint="Jalankan `uv run python scripts/seed_operations_db.py` untuk membuat database operasional.",
        )
    except (sqlite3.Error, TypeError, ValueError) as exc:
        return _err(tool_name, "OPERATIONS_DB_ERROR", str(exc), error_category="terminal")
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}", error_category="terminal")


@mcp.tool(annotations={"readOnlyHint": True})
def list_food_catalog() -> dict[str, Any]:
    """
    Menampilkan katalog referensi bahan pangan NutriNexa (kalori, protein, biaya per porsi)
    beserta ketersediaan stok terkini dari database SQLite operasional.
    """
    tool_name = "list_food_catalog"
    try:
        conn = get_readonly_connection()
        try:
            inventory_rows = fetch_inventory(conn)
        finally:
            conn.close()

        stock_map = {str(item["item_name"]): float(item["stock_kg"]) for item in inventory_rows}
        catalog_entries = []
        for name, metrics in DEFAULT_FOOD_CATALOG.items():
            catalog_entries.append(
                {
                    "name": name,
                    "kalori_per_100g": metrics["kalori"],
                    "protein_per_100g": metrics["protein"],
                    "estimasi_biaya": metrics["biaya"],
                    "stock_kg": stock_map.get(name),
                }
            )
        return _ok(tool_name, {"total_items": len(catalog_entries), "catalog": catalog_entries})
    except OperationsDBUnavailableError as exc:
        return _err(
            tool_name,
            "OPERATIONS_DB_UNAVAILABLE",
            str(exc),
            error_category="terminal",
            hint="Jalankan `uv run python scripts/seed_operations_db.py` untuk membuat database operasional.",
        )
    except (sqlite3.Error, TypeError, ValueError) as exc:
        return _err(tool_name, "OPERATIONS_DB_ERROR", str(exc), error_category="terminal")
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}", error_category="terminal")


@mcp.tool(annotations={"readOnlyHint": True})
def find_ingredient_substitution(
    source_ingredient: Annotated[
        str,
        Field(min_length=1, max_length=100, description="Nama bahan asal yang stoknya habis atau ingin disubstitusi."),
    ],
    target_node: Annotated[
        str,
        Field(min_length=1, max_length=100, description="Simpul tujuan dalam katalog pangan NutriNexa."),
    ] = "Target Gizi Seimbang",
) -> dict[str, Any]:
    """
    Menghitung jalur substitusi bahan pangan paling optimal (biaya & nutrisi)
    menggunakan A* Search dari modul T01 (`src/search_solver.py`) dengan status stok riil SQLite.
    """
    tool_name = "find_ingredient_substitution"
    try:
        params = SubstitutionQueryInput(
            source_ingredient=source_ingredient,
            target_node=target_node,
        )
        return _find_substitution_core(
            source_ingredient=params.source_ingredient,
            target_node=params.target_node,
        )
    except ValidationError as exc:
        return _err(
            tool_name,
            "INVALID_ARGUMENTS",
            "Parameter substitusi tidak valid.",
            error_category="recoverable",
            hint="Pastikan `source_ingredient` dan `target_node` berupa string non-kosong.",
            details={"errors": exc.errors(include_url=False, include_context=False, include_input=False)},
        )
    except OperationsDBUnavailableError as exc:
        return _err(
            tool_name,
            "OPERATIONS_DB_UNAVAILABLE",
            str(exc),
            error_category="terminal",
            hint="Jalankan `uv run python scripts/seed_operations_db.py` untuk membuat database operasional.",
        )
    except (sqlite3.Error, ValueError) as exc:
        return _err(tool_name, "OPERATIONS_DB_ERROR", str(exc), error_category="terminal")
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}", error_category="terminal")


@mcp.tool(annotations={"readOnlyHint": True})
def optimize_daily_menu(
    meal_slots: Annotated[
        list[str] | None,
        Field(
            min_length=1,
            max_length=6,
            description="Daftar slot waktu makan yang akan dialokasikan (default: Makan_Pagi, Makan_Siang, Makan_Malam).",
        ),
    ] = None,
    cal_min: Annotated[
        float,
        Field(ge=0, le=10_000, description="Batas kalori minimum total seluruh slot makan (kcal)."),
    ] = 900.0,
    cal_max: Annotated[
        float,
        Field(gt=0, le=15_000, description="Batas kalori maksimum total seluruh slot makan (kcal)."),
    ] = 2000.0,
    user_allergens: Annotated[
        list[str] | None,
        Field(max_length=20, description="Daftar alergen pengguna yang harus dihindari (misal: ['Telur', 'Ikan'])."),
    ] = None,
    prioritize_expiring: Annotated[
        bool,
        Field(description="Prioritaskan penggunaan bahan mendekati kedaluwarsa (zero-waste FEFO)."),
    ] = True,
    expiring_items: Annotated[
        list[str] | None,
        Field(max_length=20, description="Daftar bahan kedaluwarsa eksplisit yang wajib terpakai (opsional)."),
    ] = None,
) -> dict[str, Any]:
    """
    Menyusun rekomendasi menu harian zero-waste menggunakan CSP Solver (AC-3, MRV, LCV)
    dari modul T02 (`src/csp_solver.py`) dengan mematuhi stok SQLite, kalori, dan alergen.
    """
    tool_name = "optimize_daily_menu"
    try:
        params = MenuOptimizationInput(
            meal_slots=meal_slots if meal_slots is not None else ["Makan_Pagi", "Makan_Siang", "Makan_Malam"],
            cal_min=cal_min,
            cal_max=cal_max,
            user_allergens=user_allergens if user_allergens is not None else [],
            prioritize_expiring=prioritize_expiring,
            expiring_items=expiring_items,
        )
        return _optimize_menu_core(
            meal_slots=params.meal_slots,
            cal_min=params.cal_min,
            cal_max=params.cal_max,
            user_allergens=params.user_allergens,
            prioritize_expiring=params.prioritize_expiring,
            expiring_items=params.expiring_items,
        )
    except ValidationError as exc:
        return _err(
            tool_name,
            "INVALID_ARGUMENTS",
            "Parameter optimasi menu tidak valid.",
            error_category="recoverable",
            hint="Periksa batas kalori (`cal_min <= cal_max`) dan keunikan nama `meal_slots`.",
            details={"errors": exc.errors(include_url=False, include_context=False, include_input=False)},
        )
    except OperationsDBUnavailableError as exc:
        return _err(
            tool_name,
            "OPERATIONS_DB_UNAVAILABLE",
            str(exc),
            error_category="terminal",
            hint="Jalankan `uv run python scripts/seed_operations_db.py` untuk membuat database operasional.",
        )
    except (sqlite3.Error, TypeError, ValueError, KeyError) as exc:
        return _err(tool_name, "OPERATIONS_DB_ERROR", str(exc), error_category="terminal")
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}", error_category="terminal")


if __name__ == "__main__":  # pragma: no cover
    mcp.run()
