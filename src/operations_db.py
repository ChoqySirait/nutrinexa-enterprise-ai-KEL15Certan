"""
NutriNexa Operational SQLite Database Layer (Milestone T04).

Mengelola penyimpanan operasional berbasis SQLite (`sqlite3` stdlib) secara deterministik
dari berkas seed `data/operational/nutrinexa_operations.json`, dengan koneksi read-only
(`file:...?mode=ro`, `uri=True`) serta query berparameter penuh untuk seluruh tool MCP.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OPERATIONS_JSON_PATH = PROJECT_ROOT / "data" / "operational" / "nutrinexa_operations.json"
DEFAULT_OPERATIONS_SQLITE_PATH = PROJECT_ROOT / "data" / "operational" / "nutrinexa_ops.db"


class OperationsDBUnavailableError(FileNotFoundError):
    """Dilemparkan ketika berkas database SQLite operasional belum tersedia."""


_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS inventory (
    item_name TEXT PRIMARY KEY,
    category TEXT NOT NULL,
    stock_kg REAL NOT NULL,
    unit_cost_idr REAL NOT NULL,
    expiry_days_remaining INTEGER NOT NULL,
    storage_type TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    status TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS recipes (
    name TEXT PRIMARY KEY,
    calories REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS recipe_ingredients (
    recipe_name TEXT NOT NULL,
    item_name TEXT NOT NULL,
    qty_kg REAL NOT NULL,
    PRIMARY KEY (recipe_name, item_name),
    FOREIGN KEY (recipe_name) REFERENCES recipes(name) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS recipe_allergens (
    recipe_name TEXT NOT NULL,
    allergen TEXT NOT NULL,
    PRIMARY KEY (recipe_name, allergen),
    FOREIGN KEY (recipe_name) REFERENCES recipes(name) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS substitution_edges (
    source_node TEXT NOT NULL,
    target_node TEXT NOT NULL,
    PRIMARY KEY (source_node, target_node)
);

CREATE TABLE IF NOT EXISTS transactions (
    transaction_id TEXT PRIMARY KEY,
    client_name TEXT NOT NULL,
    client_tier TEXT NOT NULL,
    is_expiring_priority INTEGER NOT NULL,
    order_date TEXT NOT NULL,
    status TEXT NOT NULL,
    subtotal_idr REAL NOT NULL,
    discount_pct REAL NOT NULL,
    total_idr REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS transaction_items (
    transaction_id TEXT NOT NULL,
    item_name TEXT NOT NULL,
    qty_kg REAL NOT NULL,
    PRIMARY KEY (transaction_id, item_name),
    FOREIGN KEY (transaction_id) REFERENCES transactions(transaction_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS business_policies (
    policy_key TEXT PRIMARY KEY,
    value REAL NOT NULL,
    unit TEXT NOT NULL,
    description TEXT NOT NULL,
    source_ref TEXT NOT NULL
);
"""


def get_readonly_connection(db_path: Path | None = None) -> sqlite3.Connection:
    """Membuka koneksi SQLite dalam mode read-only (`mode=ro`) dengan parameter URI."""
    target = Path(db_path or DEFAULT_OPERATIONS_SQLITE_PATH)
    if not target.exists():
        raise OperationsDBUnavailableError(
            f"Database operasional SQLite tidak ditemukan di: {target}. "
            "Jalankan `uv run python scripts/seed_operations_db.py` terlebih dahulu."
        )
    uri = f"{target.resolve().as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def compute_discount_breakdown(
    *,
    subtotal_idr: float,
    volume_kg: float,
    is_expiring_priority: bool,
    client_tier: str,
    policies: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Menghitung rincian diskon operasional secara tunggal berdasarkan tabel `business_policies`."""

    def _pol(key: str, fallback: float) -> float:
        entry = policies.get(key)
        return float(entry["value"]) if entry is not None else fallback

    tier_key = f"discount_tier_{client_tier}_pct"
    tier_discount_pct = _pol(tier_key, 0.0)

    vol_t2_min = _pol("discount_volume_tier2_min_kg", 50.0)
    vol_t2_pct = _pol("discount_volume_tier2_pct", 10.0)
    vol_t1_min = _pol("discount_volume_tier1_min_kg", 15.0)
    vol_t1_pct = _pol("discount_volume_tier1_pct", 5.0)

    if volume_kg >= vol_t2_min:
        volume_discount_pct = vol_t2_pct
    elif volume_kg >= vol_t1_min:
        volume_discount_pct = vol_t1_pct
    else:
        volume_discount_pct = 0.0

    zw_bonus_pct = _pol("discount_zero_waste_bonus_pct", 10.0) if is_expiring_priority else 0.0
    max_cap_pct = _pol("discount_max_cap_pct", 35.0)

    total_discount_pct = min(max_cap_pct, tier_discount_pct + volume_discount_pct + zw_bonus_pct)
    discount_amount_idr = round(subtotal_idr * (total_discount_pct / 100.0), 2)
    final_total_idr = round(subtotal_idr - discount_amount_idr, 2)

    return {
        "tier_discount_pct": tier_discount_pct,
        "volume_discount_pct": volume_discount_pct,
        "zero_waste_bonus_pct": zw_bonus_pct,
        "total_discount_pct": total_discount_pct,
        "discount_amount_idr": discount_amount_idr,
        "final_total_idr": final_total_idr,
    }


def seed_operations_database(
    json_path: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, int]:
    """
    Membangun ulang database SQLite operasional secara deterministik dari berkas JSON seed.
    Menjamin seluruh data transaksi konsisten terhadap aturan `business_policies`.
    """
    src_json = Path(json_path or DEFAULT_OPERATIONS_JSON_PATH)
    dst_db = Path(db_path or DEFAULT_OPERATIONS_SQLITE_PATH)
    if not src_json.exists():
        raise FileNotFoundError(f"Berkas seed JSON tidak ditemukan di: {src_json}")

    with src_json.open("r", encoding="utf-8") as fh:
        payload = json.load(fh)
    if not isinstance(payload, dict):
        raise TypeError("Format seed JSON operasional harus berupa objek JSON.")

    dst_db.parent.mkdir(parents=True, exist_ok=True)
    if dst_db.exists():
        dst_db.unlink()

    conn = sqlite3.connect(dst_db)
    try:
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.executescript(_SCHEMA_SQL)

        policies_list = payload.get("business_policies", [])
        policies_map: dict[str, dict[str, Any]] = {}
        for pol in policies_list:
            key = str(pol["policy_key"])
            policies_map[key] = dict(pol)
            conn.execute(
                """
                INSERT INTO business_policies (policy_key, value, unit, description, source_ref)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    key,
                    float(pol["value"]),
                    str(pol["unit"]),
                    str(pol["description"]),
                    str(pol["source_ref"]),
                ),
            )

        inventory_list = payload.get("inventory", [])
        for item in inventory_list:
            conn.execute(
                """
                INSERT INTO inventory (
                    item_name, category, stock_kg, unit_cost_idr,
                    expiry_days_remaining, storage_type, batch_id, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(item["item_name"]),
                    str(item["category"]),
                    float(item["stock_kg"]),
                    float(item["unit_cost_idr"]),
                    int(item["expiry_days_remaining"]),
                    str(item["storage_type"]),
                    str(item["batch_id"]),
                    str(item["status"]),
                ),
            )

        recipes_list = payload.get("recipes", [])
        for rec in recipes_list:
            r_name = str(rec["name"])
            conn.execute(
                "INSERT INTO recipes (name, calories) VALUES (?, ?)",
                (r_name, float(rec["calories"])),
            )
            for ing_name, qty in rec.get("ingredients", {}).items():
                conn.execute(
                    "INSERT INTO recipe_ingredients (recipe_name, item_name, qty_kg) VALUES (?, ?, ?)",
                    (r_name, str(ing_name), float(qty)),
                )
            for allergen in rec.get("allergens", []):
                conn.execute(
                    "INSERT INTO recipe_allergens (recipe_name, allergen) VALUES (?, ?)",
                    (r_name, str(allergen)),
                )

        edges_list = payload.get("substitution_edges", [])
        for u, v in edges_list:
            conn.execute(
                "INSERT INTO substitution_edges (source_node, target_node) VALUES (?, ?)",
                (str(u), str(v)),
            )

        transactions_list = payload.get("transactions", [])
        for trx in transactions_list:
            trx_id = str(trx["transaction_id"]).upper()
            items = trx.get("items", [])
            volume_kg = sum(float(it["qty_kg"]) for it in items)
            subtotal_idr = float(trx["subtotal_idr"])
            client_tier = str(trx.get("client_tier", "standard"))
            is_exp_prio = bool(trx.get("is_expiring_priority", False))

            computed = compute_discount_breakdown(
                subtotal_idr=subtotal_idr,
                volume_kg=volume_kg,
                is_expiring_priority=is_exp_prio,
                client_tier=client_tier,
                policies=policies_map,
            )

            conn.execute(
                """
                INSERT INTO transactions (
                    transaction_id, client_name, client_tier, is_expiring_priority,
                    order_date, status, subtotal_idr, discount_pct, total_idr
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    trx_id,
                    str(trx["client_name"]),
                    client_tier,
                    1 if is_exp_prio else 0,
                    str(trx["order_date"]),
                    str(trx["status"]),
                    subtotal_idr,
                    float(computed["total_discount_pct"]),
                    float(computed["final_total_idr"]),
                ),
            )
            for it in items:
                conn.execute(
                    "INSERT INTO transaction_items (transaction_id, item_name, qty_kg) VALUES (?, ?, ?)",
                    (trx_id, str(it["item_name"]), float(it["qty_kg"])),
                )

        conn.commit()
        return {
            "business_policies": len(policies_list),
            "inventory": len(inventory_list),
            "recipes": len(recipes_list),
            "substitution_edges": len(edges_list),
            "transactions": len(transactions_list),
        }
    finally:
        conn.close()


def fetch_policies(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """Mengambil seluruh aturan kebijakan bisnis dari tabel `business_policies`."""
    rows = conn.execute(
        "SELECT policy_key, value, unit, description, source_ref FROM business_policies ORDER BY policy_key"
    ).fetchall()
    return {
        str(row["policy_key"]): {
            "policy_key": str(row["policy_key"]),
            "value": float(row["value"]),
            "unit": str(row["unit"]),
            "description": str(row["description"]),
            "source_ref": str(row["source_ref"]),
        }
        for row in rows
    }


def fetch_inventory(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Mengambil seluruh baris inventaris bahan baku dari tabel `inventory`."""
    rows = conn.execute(
        """
        SELECT item_name, category, stock_kg, unit_cost_idr,
               expiry_days_remaining, storage_type, batch_id, status
        FROM inventory
        ORDER BY expiry_days_remaining ASC, item_name ASC
        """
    ).fetchall()
    return [dict(row) for row in rows]


def fetch_recipes(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Mengambil seluruh resep beserta bahan dan alergennya."""
    recipe_rows = conn.execute("SELECT name, calories FROM recipes ORDER BY name ASC").fetchall()
    ing_rows = conn.execute("SELECT recipe_name, item_name, qty_kg FROM recipe_ingredients").fetchall()
    alg_rows = conn.execute("SELECT recipe_name, allergen FROM recipe_allergens").fetchall()

    ing_map: dict[str, dict[str, float]] = {}
    for row in ing_rows:
        ing_map.setdefault(str(row["recipe_name"]), {})[str(row["item_name"])] = float(row["qty_kg"])

    alg_map: dict[str, list[str]] = {}
    for row in alg_rows:
        alg_map.setdefault(str(row["recipe_name"]), []).append(str(row["allergen"]))

    return [
        {
            "name": str(row["name"]),
            "calories": float(row["calories"]),
            "ingredients": ing_map.get(str(row["name"]), {}),
            "allergens": sorted(alg_map.get(str(row["name"]), [])),
        }
        for row in recipe_rows
    ]


def fetch_substitution_edges(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Mengambil seluruh pasangan edge substitusi dari tabel `substitution_edges`."""
    rows = conn.execute("SELECT source_node, target_node FROM substitution_edges").fetchall()
    return [(str(row["source_node"]), str(row["target_node"])) for row in rows]


def fetch_transaction_by_id(conn: sqlite3.Connection, transaction_id: str) -> dict[str, Any] | None:
    """Mengambil satu transaksi beserta item-itemnya menggunakan query berparameter."""
    row = conn.execute(
        """
        SELECT transaction_id, client_name, client_tier, is_expiring_priority,
               order_date, status, subtotal_idr, discount_pct, total_idr
        FROM transactions
        WHERE UPPER(transaction_id) = UPPER(?)
        """,
        (transaction_id,),
    ).fetchone()
    if row is None:
        return None

    item_rows = conn.execute(
        "SELECT item_name, qty_kg FROM transaction_items WHERE transaction_id = ? ORDER BY item_name ASC",
        (str(row["transaction_id"]),),
    ).fetchall()
    result = dict(row)
    result["is_expiring_priority"] = bool(result["is_expiring_priority"])
    result["items"] = [{"item_name": str(it["item_name"]), "qty_kg": float(it["qty_kg"])} for it in item_rows]
    return result


def fetch_transaction_ids(conn: sqlite3.Connection) -> list[str]:
    """Mengambil daftar ID transaksi untuk keperluan pencocokan `did_you_mean` internal."""
    rows = conn.execute("SELECT transaction_id FROM transactions ORDER BY transaction_id ASC").fetchall()
    return [str(row["transaction_id"]) for row in rows]
