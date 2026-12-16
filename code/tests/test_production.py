"""Production planning and batch recording (FR-03, FR-04, TC-01)."""
from datetime import date, timedelta
from decimal import Decimal
from itertools import count

import pytest

import db
from auth import PermissionDenied
from db import ValidationError
from inventory import record_delivery, save_ingredient
from production import (active_recipe, batch_usage, cancel_batch, complete_batch, estimate_for_product, get_batch,
                        plan_batch, save_recipe)
from products import list_categories, next_product_code, save_product

TODAY = date.today()
_n = count(1)


@pytest.fixture
def kit(users):
    """A fresh product whose recipe makes 2 items from 1 kg of flour-like A and 4 pcs of egg-like B.

    A has an early batch (3 kg), a later batch (10 kg) and an EXPIRED batch (5 kg) that must never be used.
    B has 20 pcs.
    """
    n = next(_n)
    store, manager = users["store"], users["manager"]
    a = save_ingredient(store, None, f"PA{n:03d}", f"Prod A {n}", "kg", "1", None)
    b = save_ingredient(store, None, f"PB{n:03d}", f"Prod B {n}", "pcs", "1", None)
    supplier = db.query_one("SELECT supplier_id FROM suppliers WHERE is_active LIMIT 1")["supplier_id"]
    record_delivery(store, supplier, TODAY - timedelta(days=10), f"OLD{n}", [
        {"ingredient_id": a, "batch_number": "OLD", "qty": "5", "expiry_date": TODAY + timedelta(days=1)}])
    with db.transaction() as cur:  # the OLD batch has since expired
        cur.execute("UPDATE ingredient_batches SET expiry_date = %s WHERE ingredient_id = %s AND batch_number = 'OLD'",
                    (TODAY - timedelta(days=2), a))
    record_delivery(store, supplier, TODAY, f"NEW{n}", [
        {"ingredient_id": a, "batch_number": "EARLY", "qty": "3", "expiry_date": TODAY + timedelta(days=5)},
        {"ingredient_id": a, "batch_number": "LATE", "qty": "10", "expiry_date": TODAY + timedelta(days=40)},
        {"ingredient_id": b, "batch_number": "B1", "qty": "20", "expiry_date": TODAY + timedelta(days=20)}])
    cakes = next(c["category_id"] for c in list_categories() if c["name"] == "Cakes")
    product = save_product(manager, None, next_product_code(cakes), f"Test Cake {n}", cakes, "", "100")
    save_recipe(manager, product, "2", [(a, "1"), (b, "4")])
    return {"a": a, "b": b, "product": product, "baker": users["baker"]["user_id"]}


def stock(table, key, value, column):
    return db.query_one(f"SELECT {column} AS v FROM {table} WHERE {key} = %s", (value,))["v"]


def test_estimate_scales_recipe_and_ignores_expired_stock(kit):
    rows = {r["ingredient_id"]: r for r in estimate_for_product(kit["product"], "4")}
    assert rows[kit["a"]]["needed"] == Decimal("2.000") and rows[kit["b"]]["needed"] == 8
    assert rows[kit["a"]]["available"] == 13  # 3 + 10, the expired 5 kg does not count
    assert all(r["status"] == "OK" for r in rows.values())


def test_tc01_insufficient_stock_blocks_finalising(users, kit):
    """TC-01: 12 items need 24 pcs of B but only 20 exist: plan with a warning, refuse to finalise."""
    production_id, rows = plan_batch(users["manager"], kit["product"], TODAY, "12", kit["baker"])
    short = [r for r in rows if r["shortfall"]]
    assert [r["ingredient_id"] for r in short] == [kit["b"]] and short[0]["shortfall"] == 4

    with pytest.raises(ValidationError, match="cannot be finalised"):
        complete_batch(users["baker"], production_id, "12", "0")
    assert get_batch(production_id)["status"] == "Planned"
    assert stock("ingredients", "ingredient_id", kit["b"], "current_qty") == 20  # nothing was used
    assert stock("products", "product_id", kit["product"], "stock_qty") == 0
    assert not batch_usage(production_id)


def test_completion_uses_earliest_expiry_first_and_adds_output(users, kit):
    production_id, _ = plan_batch(users["manager"], kit["product"], TODAY, "7", kit["baker"])
    complete_batch(users["baker"], production_id, "7", "1", notes="One cracked")

    used = {u["batch_number"]: u["quantity_used"] for u in batch_usage(production_id) if u["unit"] == "kg"}
    assert used == {"EARLY": 3, "LATE": Decimal("0.5")}  # 3.5 kg: early batch emptied first, expired one untouched
    old = db.query_one("SELECT qty_remaining FROM ingredient_batches WHERE ingredient_id=%s AND batch_number='OLD'",
                       (kit["a"],))
    assert old["qty_remaining"] == 5  # expired batch never used
    assert stock("ingredients", "ingredient_id", kit["a"], "current_qty") == Decimal("14.5")  # 18 - 3.5
    assert stock("ingredients", "ingredient_id", kit["b"], "current_qty") == 6  # 20 - 14
    assert stock("products", "product_id", kit["product"], "stock_qty") == 6  # 7 made, 1 wasted

    batch = get_batch(production_id)
    assert (batch["status"], batch["actual_qty"], batch["waste_qty"]) == ("Completed", 7, 1)
    kinds = {m["movement_type"] for m in db.query(
        "SELECT movement_type FROM stock_movements WHERE reason = %s", (f"Production batch #{production_id}",))}
    assert kinds == {"production_use", "production_output", "waste"}


def test_staff_can_record_different_actual_usage(users, kit):
    production_id, _ = plan_batch(users["manager"], kit["product"], TODAY, "2", kit["baker"])
    complete_batch(users["baker"], production_id, "2", "0", usage={kit["a"]: "1.25", kit["b"]: "4"})
    assert stock("ingredients", "ingredient_id", kit["a"], "current_qty") == Decimal("16.75")  # 18 - 1.25


@pytest.mark.parametrize("actual,waste,message", [("5", "6", "cannot be more"), ("-1", "0", "negative"),
                                                  ("2.5", "0", "whole number")])
def test_invalid_output_rejected(users, kit, actual, waste, message):
    production_id, _ = plan_batch(users["manager"], kit["product"], TODAY, "2", kit["baker"])
    with pytest.raises(ValidationError, match=message):
        complete_batch(users["baker"], production_id, actual, waste)


def test_batch_cannot_be_completed_twice_or_cancelled_after(users, kit):
    production_id, _ = plan_batch(users["manager"], kit["product"], TODAY, "2", kit["baker"])
    complete_batch(users["baker"], production_id, "2", "0")
    with pytest.raises(ValidationError, match="already completed"):
        complete_batch(users["baker"], production_id, "2", "0")
    with pytest.raises(ValidationError, match="Only planned"):
        cancel_batch(users["manager"], production_id)


def test_cancelled_batch_cannot_be_completed(users, kit):
    production_id, _ = plan_batch(users["manager"], kit["product"], TODAY, "2", kit["baker"])
    cancel_batch(users["manager"], production_id)
    with pytest.raises(ValidationError, match="already cancelled"):
        complete_batch(users["baker"], production_id, "2", "0")


def test_plan_validation(users, kit):
    with pytest.raises(ValidationError, match="already passed"):
        plan_batch(users["manager"], kit["product"], TODAY - timedelta(days=1), "2", kit["baker"])
    with pytest.raises(ValidationError, match="more than zero"):
        plan_batch(users["manager"], kit["product"], TODAY, "0", kit["baker"])
    with pytest.raises(ValidationError, match="production staff"):
        plan_batch(users["manager"], kit["product"], TODAY, "2", users["cashier"]["user_id"])
    no_recipe = db.query_one("SELECT product_id FROM products WHERE product_code = 'BR900'")
    if no_recipe:  # created by the product tests
        with pytest.raises(ValidationError, match="no recipe"):
            plan_batch(users["manager"], no_recipe["product_id"], TODAY, "2", kit["baker"])


def test_permissions(users, kit):
    with pytest.raises(PermissionDenied):
        plan_batch(users["baker"], kit["product"], TODAY, "2", kit["baker"])  # bakers record, managers plan
    production_id, _ = plan_batch(users["manager"], kit["product"], TODAY, "2", kit["baker"])
    with pytest.raises(PermissionDenied):
        complete_batch(users["cashier"], production_id, "2", "0")
    complete_batch(users["baker"], production_id, "2", "0")


def test_new_recipe_version_keeps_old_batches_linked(users, kit):
    old_recipe = active_recipe(kit["product"])["recipe_id"]
    production_id, _ = plan_batch(users["manager"], kit["product"], TODAY, "2", kit["baker"])
    new_recipe = save_recipe(users["manager"], kit["product"], "4", [(kit["a"], "1")])
    assert active_recipe(kit["product"])["recipe_id"] == new_recipe != old_recipe
    assert get_batch(production_id)["recipe_id"] == old_recipe


def test_recipe_validation(users, kit):
    with pytest.raises(ValidationError, match="at least one"):
        save_recipe(users["manager"], kit["product"], "2", [])
    with pytest.raises(ValidationError, match="only appear once"):
        save_recipe(users["manager"], kit["product"], "2", [(kit["a"], "1"), (kit["a"], "2")])
    with pytest.raises(ValidationError, match="more than zero"):
        save_recipe(users["manager"], kit["product"], "0", [(kit["a"], "1")])
    with pytest.raises(PermissionDenied):
        save_recipe(users["baker"], kit["product"], "2", [(kit["a"], "1")])
