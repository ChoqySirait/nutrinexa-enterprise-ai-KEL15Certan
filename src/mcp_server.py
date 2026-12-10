"""
NutriNexa Operational MCP Server (FastMCP).

Menyediakan server alat eksternal berbasis standar Model Context Protocol (MCP)
untuk operasi bisnis NutriNexa: pengecekan inventaris FEFO/FIFO, kalkulasi diskon
operasional, pelacakan status transaksi, perutean substitusi bahan pangan (A* Search),
serta optimasi menu harian bebas limbah (CSP Solver).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any, Literal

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
from src.search_solver import (
    DEFAULT_FOOD_CATALOG,
    a_star_search,
    build_food_substitution_graph,
)

logger = logging.getLogger(__name__)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OPERATIONS_DB_PATH = PROJECT_ROOT / "data" / "operational" / "nutrinexa_operations.json"

mcp = FastMCP(
    name="NutriNexa-Operational-MCP",
    instructions=(
        "Server alat operasional NutriNexa untuk cek stok inventaris, "
        "kalkulasi diskon katering/zero-waste, cek status transaksi, "
        "substitusi bahan pangan A*, dan optimasi menu harian CSP."
    ),
)


# ---------------------------------------------------------------------------
# Strict Pydantic Input Schemas (JSON Argument Validation)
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
        description="Jika True, hanya mengembalikan bahan yang mendekati kadaluarsa.",
    )
    expiry_threshold_days: int = Field(
        default=3,
        ge=0,
        le=365,
        description="Batas hari sisa masa simpan untuk kategori mendekati kadaluarsa.",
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
        description="True jika pesanan memprioritaskan bahan mendekati kadaluarsa (zero-waste).",
    )
    client_tier: Literal["standard", "institutional", "enterprise"] = Field(
        default="standard",
        description="Tingkat klien katering: standard, institutional, atau enterprise.",
    )


class TransactionStatusInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    transaction_id: str = Field(
        min_length=3,
        max_length=64,
        description="ID transaksi operasional NutriNexa (contoh: TRX-NX-20261110-001).",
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
    custom_edges: list[tuple[str, str]] | None = Field(
        default=None,
        description="Daftar pasangan edge substitusi kustom [(asal, tujuan), ...] (opsional).",
    )

    @field_validator("custom_edges")
    @classmethod
    def _validate_custom_edges(cls, edges: list[tuple[str, str]] | None) -> list[tuple[str, str]] | None:
        if edges is None:
            return None
        cleaned: list[tuple[str, str]] = []
        for u, v in edges:
            u_clean, v_clean = str(u).strip(), str(v).strip()
            if not u_clean or not v_clean:
                raise ValueError("Setiap edge pada `custom_edges` harus memiliki simpul asal dan tujuan non-kosong.")
            cleaned.append((u_clean, v_clean))
        return cleaned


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
        description="Daftar alergen pengguna yang harus dihindari (misal: ['Telur', 'Ikan']).",
    )
    prioritize_expiring: bool = Field(
        default=True,
        description="Prioritaskan penggunaan bahan mendekati kadaluarsa (zero-waste FEFO).",
    )
    expiring_items: list[str] | None = Field(
        default=None,
        description="Daftar bahan kadaluarsa eksplisit yang wajib terpakai (opsional).",
    )
    custom_inventory: dict[str, float] | None = Field(
        default=None,
        description="Peta stok bahan kustom {nama_bahan: stok_kg} (opsional).",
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
    def _validate_calorie_bounds_and_inventory(self) -> MenuOptimizationInput:
        if self.cal_min > self.cal_max:
            raise ValueError("`cal_min` tidak boleh lebih besar daripada `cal_max`.")
        if self.custom_inventory is not None:
            for item, qty in self.custom_inventory.items():
                if not str(item).strip():
                    raise ValueError("Nama bahan pada `custom_inventory` tidak boleh kosong.")
                if qty < 0:
                    raise ValueError(f"Stok '{item}' pada `custom_inventory` tidak boleh negatif.")
        return self


# ---------------------------------------------------------------------------
# Internal Helpers (Data Loading & Response Envelope)
# ---------------------------------------------------------------------------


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
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "status": "error",
        "tool": tool_name,
        "error_code": error_code,
        "message": message,
        "details": details or {},
    }


def _load_operations_db(db_path: Path | None = None) -> dict[str, Any]:
    target = db_path or DEFAULT_OPERATIONS_DB_PATH
    if not target.exists():
        raise FileNotFoundError(f"Database operasional tidak ditemukan di: {target}")
    with target.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)
    if not isinstance(payload, dict):
        raise TypeError("Format database operasional harus berupa objek JSON.")
    return payload


# ---------------------------------------------------------------------------
# FastMCP Operational Tools
# ---------------------------------------------------------------------------


@mcp.tool
def check_inventory_stock(
    item_name: str | None = None,
    include_expiring_only: bool = False,
    expiry_threshold_days: int = 3,
) -> dict[str, Any]:
    """
    Memeriksa ketersediaan stok bahan baku dapur NutriNexa dan status masa simpan (FEFO).
    """
    tool_name = "check_inventory_stock"
    try:
        params = InventoryQueryInput(
            item_name=item_name,
            include_expiring_only=include_expiring_only,
            expiry_threshold_days=expiry_threshold_days,
        )
        db = _load_operations_db()
        inventory_items: list[dict[str, Any]] = db.get("inventory", [])

        if params.item_name is not None:
            needle = params.item_name.lower()
            matched = [
                item for item in inventory_items if str(item.get("item_name", "")).lower() == needle
            ]
            if not matched:
                return _err(
                    tool_name,
                    "INVENTORY_ITEM_NOT_FOUND",
                    f"Bahan '{params.item_name}' tidak ditemukan dalam inventaris operasional.",
                    {"available_items": [i.get("item_name") for i in inventory_items]},
                )
            results = matched
        else:
            results = list(inventory_items)

        if params.include_expiring_only:
            results = [
                item
                for item in results
                if float(item.get("stock_kg", 0.0)) > 0
                and int(item.get("expiry_days_remaining", 999)) <= params.expiry_threshold_days
            ]

        return _ok(
            tool_name,
            {
                "total_matched": len(results),
                "expiry_threshold_days": params.expiry_threshold_days,
                "items": results,
            },
        )
    except ValidationError as exc:
        return _err(tool_name, "INVALID_ARGUMENTS", "Parameter input tidak valid.", {"errors": exc.errors()})
    except (FileNotFoundError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return _err(tool_name, "OPERATIONS_DB_ERROR", str(exc))
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}")


@mcp.tool
def calculate_operational_discount(
    subtotal_idr: float,
    volume_kg: float,
    is_expiring_priority: bool = False,
    client_tier: Literal["standard", "institutional", "enterprise"] = "standard",
) -> dict[str, Any]:
    """
    Menghitung diskon operasional katering NutriNexa berdasarkan volume pembelian,
    tingkat klien, dan insentif zero-waste untuk bahan mendekati kadaluarsa.
    """
    tool_name = "calculate_operational_discount"
    try:
        params = DiscountCalculationInput(
            subtotal_idr=subtotal_idr,
            volume_kg=volume_kg,
            is_expiring_priority=is_expiring_priority,
            client_tier=client_tier,
        )

        tier_rates = {
            "standard": 0.0,
            "institutional": 5.0,
            "enterprise": 10.0,
        }
        tier_discount_pct = tier_rates[params.client_tier]

        if params.volume_kg >= 50.0:
            volume_discount_pct = 10.0
        elif params.volume_kg >= 15.0:
            volume_discount_pct = 5.0
        else:
            volume_discount_pct = 0.0

        zero_waste_bonus_pct = 10.0 if params.is_expiring_priority else 0.0

        # Batasi total diskon maksimal 35% sesuai kebijakan margin operasional
        total_discount_pct = min(35.0, tier_discount_pct + volume_discount_pct + zero_waste_bonus_pct)
        discount_amount_idr = round(params.subtotal_idr * (total_discount_pct / 100.0), 2)
        final_total_idr = round(params.subtotal_idr - discount_amount_idr, 2)

        return _ok(
            tool_name,
            {
                "subtotal_idr": params.subtotal_idr,
                "volume_kg": params.volume_kg,
                "client_tier": params.client_tier,
                "is_expiring_priority": params.is_expiring_priority,
                "breakdown_pct": {
                    "tier_discount_pct": tier_discount_pct,
                    "volume_discount_pct": volume_discount_pct,
                    "zero_waste_bonus_pct": zero_waste_bonus_pct,
                },
                "total_discount_pct": total_discount_pct,
                "discount_amount_idr": discount_amount_idr,
                "final_total_idr": final_total_idr,
            },
        )
    except ValidationError as exc:
        return _err(tool_name, "INVALID_ARGUMENTS", "Parameter kalkulasi diskon tidak valid.", {"errors": exc.errors()})
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}")


@mcp.tool
def check_transaction_status(transaction_id: str) -> dict[str, Any]:
    """
    Memeriksa status transaksi pengadaan atau pemesanan katering di database operasional NutriNexa.
    """
    tool_name = "check_transaction_status"
    try:
        params = TransactionStatusInput(transaction_id=transaction_id)
        db = _load_operations_db()
        transactions: list[dict[str, Any]] = db.get("transactions", [])

        needle = params.transaction_id.upper()
        matched = next(
            (trx for trx in transactions if str(trx.get("transaction_id", "")).upper() == needle),
            None,
        )
        if matched is None:
            return _err(
                tool_name,
                "TRANSACTION_NOT_FOUND",
                f"Transaksi dengan ID '{params.transaction_id}' tidak ditemukan.",
                {"available_transaction_ids": [t.get("transaction_id") for t in transactions]},
            )

        return _ok(tool_name, {"transaction": matched})
    except ValidationError as exc:
        return _err(tool_name, "INVALID_ARGUMENTS", "ID transaksi tidak valid.", {"errors": exc.errors()})
    except (FileNotFoundError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return _err(tool_name, "OPERATIONS_DB_ERROR", str(exc))
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}")


@mcp.tool
def list_food_catalog() -> dict[str, Any]:
    """
    Menampilkan katalog referensi bahan pangan NutriNexa (kalori, protein, biaya per porsi)
    beserta ketersediaan stok terkini dari inventaris operasional.
    """
    tool_name = "list_food_catalog"
    try:
        db = _load_operations_db()
        stock_map = {
            str(item["item_name"]): float(item["stock_kg"])
            for item in db.get("inventory", [])
            if "item_name" in item and "stock_kg" in item
        }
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
    except (FileNotFoundError, json.JSONDecodeError, TypeError, ValueError) as exc:
        return _err(tool_name, "OPERATIONS_DB_ERROR", str(exc))
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}")


@mcp.tool
def find_ingredient_substitution(
    source_ingredient: str,
    target_node: str = "Target Gizi Seimbang",
    custom_edges: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    """
    Menghitung jalur substitusi bahan pangan paling optimal (biaya & nutrisi)
    menggunakan A* Search dari modul T01 (`src/search_solver.py`).
    """
    tool_name = "find_ingredient_substitution"
    try:
        params = SubstitutionQueryInput(
            source_ingredient=source_ingredient,
            target_node=target_node,
            custom_edges=custom_edges,
        )

        if params.custom_edges is not None:
            edges = params.custom_edges
        else:
            db = _load_operations_db()
            raw_edges = db.get("substitution_edges", [])
            edges = [(str(u), str(v)) for u, v in raw_edges]

        if not edges:
            return _err(
                tool_name,
                "EMPTY_SUBSTITUTION_GRAPH",
                "Graf substitusi tidak memiliki edge untuk ditelusuri.",
            )

        dynamic_graph, dynamic_heuristic = build_food_substitution_graph(
            edges=edges,
            target_node=params.target_node,
            catalog=DEFAULT_FOOD_CATALOG,
        )
        path, total_cost = a_star_search(
            start=params.source_ingredient,
            goal=params.target_node,
            custom_graph=dynamic_graph,
            custom_heuristic=dynamic_heuristic,
        )
        if path is None:
            return _err(
                tool_name,
                "SUBSTITUTION_PATH_NOT_FOUND",
                f"Tidak ditemukan jalur substitusi dari '{params.source_ingredient}' ke '{params.target_node}'.",
            )

        recommended_substitute = path[1] if len(path) > 1 and path[1] != params.target_node else path[0]
        return _ok(
            tool_name,
            {
                "source_ingredient": params.source_ingredient,
                "target_node": params.target_node,
                "recommended_substitute": recommended_substitute,
                "optimal_path": path,
                "total_cost": round(float(total_cost), 2),
            },
        )
    except ValidationError as exc:
        return _err(tool_name, "INVALID_ARGUMENTS", "Parameter substitusi tidak valid.", {"errors": exc.errors()})
    except ValueError as exc:
        return _err(
            tool_name,
            "INVALID_INGREDIENT_OR_NODE",
            str(exc),
            {"supported_catalog_items": list(DEFAULT_FOOD_CATALOG.keys())},
        )
    except (FileNotFoundError, json.JSONDecodeError) as exc:
        return _err(tool_name, "OPERATIONS_DB_ERROR", str(exc))
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}")


@mcp.tool
def optimize_daily_menu(
    meal_slots: list[str] | None = None,
    cal_min: float = 900.0,
    cal_max: float = 2000.0,
    user_allergens: list[str] | None = None,
    prioritize_expiring: bool = True,
    expiring_items: list[str] | None = None,
    custom_inventory: dict[str, float] | None = None,
) -> dict[str, Any]:
    """
    Menyusun rekomendasi menu harian zero-waste menggunakan CSP Solver (AC-3, MRV, LCV)
    dari modul T02 (`src/csp_solver.py`) dengan mematuhi stok, kalori, dan alergen.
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
            custom_inventory=custom_inventory,
        )

        db = _load_operations_db()
        raw_recipes = db.get("recipes", [])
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
            return _err(tool_name, "NO_RECIPES_AVAILABLE", "Tidak ada data resep operasional di database.")

        if params.custom_inventory is not None:
            inventory = dict(params.custom_inventory)
        else:
            inventory = {
                str(item["item_name"]): float(item["stock_kg"])
                for item in db.get("inventory", [])
                if "item_name" in item and "stock_kg" in item
            }

        if params.expiring_items is not None:
            active_expiring = list(params.expiring_items)
        elif params.prioritize_expiring:
            # Pilih bahan paling kritis (<= 1 hari) yang tersedia dan dipakai resep aman alergen
            allergen_set = set(params.user_allergens)
            safe_recipe_ingredients = {
                ing
                for r in recipes
                if not allergen_set.intersection(set(r.allergens))
                for ing in r.ingredients
            }
            active_expiring = [
                str(item["item_name"])
                for item in db.get("inventory", [])
                if int(item.get("expiry_days_remaining", 999)) <= 1
                and inventory.get(str(item.get("item_name", "")), 0.0) > 0
                and str(item.get("item_name", "")) in safe_recipe_ingredients
            ]
        else:
            active_expiring = []

        domains = {slot: list(recipes) for slot in params.meal_slots}
        csp = NutriNexaCSP(
            variables=list(params.meal_slots),
            domains=domains,
            inventory=inventory,
            cal_min=params.cal_min,
            cal_max=params.cal_max,
            user_allergens=list(params.user_allergens),
            expiring_items=active_expiring,
        )

        solution = backtracking_search(csp)
        if solution is None:
            return _err(
                tool_name,
                "NO_FEASIBLE_MENU",
                "Tidak ditemukan kombinasi resep yang memenuhi seluruh batasan stok, kalori, alergen, dan kadaluarsa.",
                {
                    "meal_slots": params.meal_slots,
                    "cal_range": [params.cal_min, params.cal_max],
                    "user_allergens": params.user_allergens,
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
                "solver_metrics": {
                    "pruned_nodes_ac3": csp.pruned_nodes_ac3,
                    "backtrack_count": csp.backtrack_count,
                },
            },
        )
    except ValidationError as exc:
        return _err(tool_name, "INVALID_ARGUMENTS", "Parameter optimasi menu tidak valid.", {"errors": exc.errors()})
    except (FileNotFoundError, json.JSONDecodeError, TypeError, ValueError, KeyError) as exc:
        return _err(tool_name, "OPERATIONS_DB_ERROR", str(exc))
    except Exception as exc:  # pragma: no cover - defensive guard
        logger.exception("Unexpected error in %s", tool_name)
        return _err(tool_name, "INTERNAL_ERROR", f"Kesalahan internal: {exc}")


if __name__ == "__main__":  # pragma: no cover
    mcp.run()
