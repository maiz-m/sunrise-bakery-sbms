"""Ingredient stock, deliveries, adjustments and warnings (FR-02, TC-02, TC-04, TC-06)."""
from datetime import date, timedelta
from itertools import count

import pytest

import db
from auth import PermissionDenied
from db import ValidationError
from inventory import (adjust_stock, list_ingredients, batch_status, expiry_warnings, list_batches, list_deliveries, low_stock_warnings, next_ingredient_code,
                       record_delivery, save_ingredient, save_supplier)

TODAY = date.today()
_codes = count(100)


@pytest.fixture
def supplier_id(users):
    return db.query_one("SELECT supplier_id FROM suppliers WHERE name = 'Island Flour Mills'")["supplier_id"]


def new_ingredient(users, code=None, reorder="5"):
    code = code or f"TMP{next(_codes)}"
    return save_ingredient(users["store"], None, code, f"Test {code}", "kg", reorder, None)


def qty(ingredient_id):
    return db.query_one("SELECT current_qty FROM ingredients WHERE ingredient_id=%s", (ingredient_id,))["current_qty"]


def deliver(users, supplier_id, ingredient_id, batch, amount, expiry_days=30, ref="T-1"):
    return record_delivery(users["store"], supplier_id, TODAY, ref, [
        {"ingredient_id": ingredient_id, "batch_number": batch, "qty": amount,
         "expiry_date": TODAY + timedelta(days=expiry_days)}])


def test_delivery_creates_batch_updates_stock_and_history(users, supplier_id):
    ing = new_ingredient(users, "TST01")
    deliver(users, supplier_id, ing, "B-100", "12.5")
    assert qty(ing) == 12.5
    batch = list_batches(ing)[0]
    assert (batch["batch_number"], batch["qty_remaining"]) == ("B-100", 12.5)
    move = db.query_one("SELECT * FROM stock_movements WHERE ingredient_id=%s", (ing,))
    assert move["movement_type"] == "delivery" and move["user_id"] == users["store"]["user_id"]


@pytest.mark.parametrize("delivery_date,expiry_days,message", [
    (TODAY + timedelta(days=1), 30, "future"),
    (TODAY, 0, "after the delivery date"),
    (TODAY, -5, "after the delivery date"),
    (TODAY - timedelta(days=10), -2, "already expired"),  # entered late, but the batch is already off
])
def test_impossible_delivery_dates_rejected(users, supplier_id, delivery_date, expiry_days, message):
    ing = new_ingredient(users)
    with pytest.raises(ValidationError, match=message):
        record_delivery(users["store"], supplier_id, delivery_date, "T-2", [
            {"ingredient_id": ing, "batch_number": "B1", "qty": "5",
             "expiry_date": TODAY + timedelta(days=expiry_days)}])


def test_duplicate_batch_rolls_back_whole_delivery(users, supplier_id):
    ing = new_ingredient(users, "TST03")
    deliver(users, supplier_id, ing, "B-1", "4")
    deliveries_before = db.query_one("SELECT COUNT(*) n FROM ingredient_deliveries")["n"]
    with pytest.raises(ValidationError, match="already been received"):
        record_delivery(users["store"], supplier_id, TODAY, "T-3", [
            {"ingredient_id": ing, "batch_number": "B-2", "qty": "3", "expiry_date": TODAY + timedelta(days=9)},
            {"ingredient_id": ing, "batch_number": "B-1", "qty": "3", "expiry_date": TODAY + timedelta(days=9)}])
    assert qty(ing) == 4  # the first, valid line was rolled back too
    assert db.query_one("SELECT COUNT(*) n FROM ingredient_deliveries")["n"] == deliveries_before


@pytest.mark.parametrize("amount", ["0", "-3", "lots"])
def test_invalid_delivery_quantity_rejected(users, supplier_id, amount):
    ing = new_ingredient(users)
    with pytest.raises(ValidationError):
        deliver(users, supplier_id, ing, "B-1", amount)


def test_tc02_warning_when_stock_reaches_reorder_level(users, supplier_id):
    ing = new_ingredient(users, "TST04", reorder="5")
    deliver(users, supplier_id, ing, "B-1", "8")
    assert ing not in {r["ingredient_id"] for r in low_stock_warnings()}
    batch = list_batches(ing)[0]
    adjust_stock(users["store"], batch["batch_id"], "-3", "Spilled bag")  # now exactly at reorder level
    assert ing in {r["ingredient_id"] for r in low_stock_warnings()}


def test_seeded_yeast_is_below_reorder_level():
    assert "Yeast" in {r["name"] for r in low_stock_warnings()}


def test_tc06_expired_and_near_expiry_batches_flagged(users, supplier_id):
    ing = new_ingredient(users, "TST05")
    deliver(users, supplier_id, ing, "NEAR", "2", expiry_days=1)
    deliver(users, supplier_id, ing, "LATER", "2", expiry_days=60, ref="T-5b")
    flagged = {r["batch_number"]: r["status"] for r in expiry_warnings()}
    assert flagged["NEAR"] == "Near expiry"
    assert "LATER" not in flagged
    assert flagged["ING006-B1"] == "Expired"  # seeded milk batch that expired 2 days ago


def test_batch_status_labels():
    assert batch_status(1, TODAY - timedelta(days=1)) == "Expired"
    assert batch_status(1, TODAY) == "Near expiry"
    assert batch_status(1, TODAY + timedelta(days=90)) == "OK"
    assert batch_status(0, TODAY - timedelta(days=1)) == "Used up"


def test_adjustment_is_audited_and_cannot_go_negative(users, supplier_id):
    ing = new_ingredient(users, "TST06")
    deliver(users, supplier_id, ing, "B-1", "5")
    batch_id = list_batches(ing)[0]["batch_id"]
    with pytest.raises(ValidationError, match="only has"):
        adjust_stock(users["store"], batch_id, "-6", "Count error")
    with pytest.raises(ValidationError, match="reason"):
        adjust_stock(users["store"], batch_id, "-1", "  ")
    adjust_stock(users["store"], batch_id, "-1.5", "Damaged in storage")
    assert qty(ing) == 3.5
    entry = db.query_one("SELECT * FROM audit_log WHERE action='stock_adjustment' AND record_id=%s", (batch_id,))
    assert entry["user_id"] == users["store"]["user_id"] and "Damaged in storage" in entry["details"]


def test_tc04_sales_staff_cannot_adjust_or_receive(users, supplier_id):
    batch_id = db.query_one("SELECT batch_id FROM ingredient_batches LIMIT 1")["batch_id"]
    with pytest.raises(PermissionDenied):
        adjust_stock(users["cashier"], batch_id, "-1", "Trying")
    with pytest.raises(PermissionDenied):
        deliver({"cashier": users["cashier"], "store": users["cashier"]}, supplier_id, 1, "X", "1")


def test_supplier_validation(users):
    with pytest.raises(ValidationError, match="name"):
        save_supplier(users["manager"], None, " ", "", "", "", "")
    with pytest.raises(ValidationError, match="email"):
        save_supplier(users["manager"], None, "New Co", "", "", "not-an-email", "")
    with pytest.raises(ValidationError, match="already exists"):
        save_supplier(users["manager"], None, "Fresh Dairy Co", "", "", "", "")


def test_delivery_history_lists_batch_count(users, supplier_id):
    ing = new_ingredient(users)
    delivery_id = deliver(users, supplier_id, ing, "HIST-1", "1", ref="HIST")
    row = next(r for r in list_deliveries() if r["delivery_id"] == delivery_id)
    assert row["batch_count"] == 1 and row["received_by"] == users["store"]["full_name"]


def test_next_ingredient_code_counts_up(users):
    code = next_ingredient_code()
    assert code.startswith("ING") and int(code[3:]) >= 12  # seeded ING001-ING011
    save_ingredient(users["store"], None, code, "Vanilla Essence", "ml", "100", None)
    assert next_ingredient_code() == f"ING{int(code[3:]) + 1:03d}"


def test_delivery_from_inactive_supplier_refused(users):
    sid = save_supplier(users["manager"], None, "Closed Supplier", "", "", "", "", False)
    with pytest.raises(ValidationError, match="inactive"):
        deliver(users, sid, new_ingredient(users), "CLOSED-1", "1", ref="CLOSED")


def test_expired_stock_does_not_hide_that_an_ingredient_needs_reordering(users, supplier_id):
    """Found in manual testing: Milk showed OK although part of its stock had expired."""
    ing = new_ingredient(users, "TST09", reorder="5")
    deliver(users, supplier_id, ing, "B-1", "8")
    with db.transaction() as cur:  # the whole batch has since expired
        cur.execute("UPDATE ingredient_batches SET expiry_date = CURDATE() - INTERVAL 1 DAY WHERE ingredient_id = %s",
                    (ing,))
    assert ing in {r["ingredient_id"] for r in low_stock_warnings()}
    row = next(r for r in list_ingredients("TST09") if r["ingredient_id"] == ing)
    assert (row["current_qty"], row["usable_qty"], row["status"]) == (8, 0, "Low stock - reorder")


def test_quantities_are_shown_without_trailing_zeros():
    from decimal import Decimal
    from db import show_qty
    assert [show_qty(Decimal(v)) for v in ("180.000", "0.250", "10.500", "0.000")] == ["180", "0.25", "10.5", "0"]
