"""Counter sales (FR-06, TC-05)."""
from datetime import date
from itertools import count

import pytest

import db
from auth import PermissionDenied
from db import ValidationError
from products import list_categories, next_product_code, save_product, set_product_active
import sales
from sales import receipt_text, record_sale, sales_for_day, sellable_products

_n = count(1)


def make_product(users, price, stock):
    pastries = next(c["category_id"] for c in list_categories() if c["name"] == "Pastries")
    pid = save_product(users["manager"], None, next_product_code(pastries), f"Sale Item {next(_n)}", pastries, "", price)
    with db.transaction() as cur:
        cur.execute("UPDATE products SET stock_qty = %s WHERE product_id = %s", (stock, pid))
    return pid


def stock(pid):
    return db.query_one("SELECT stock_qty FROM products WHERE product_id = %s", (pid,))["stock_qty"]


def test_tc05_sale_saved_with_staff_and_stock_reduced(users):
    a, b = make_product(users, "15.00", 10), make_product(users, "4.50", 5)
    sale_id, total = record_sale(users["cashier"], [(a, "2"), (b, "3")], "Card")
    assert total == 43.50  # 2 x 15.00 + 3 x 4.50
    sale = db.query_one("SELECT * FROM sales WHERE sale_id = %s", (sale_id,))
    assert (sale["staff_id"], sale["payment_method"], sale["total"]) == (users["cashier"]["user_id"], "Card", 43.5)
    assert sale["sale_datetime"].date() == date.today()
    assert (stock(a), stock(b)) == (8, 2)
    moves = db.query("SELECT quantity FROM stock_movements WHERE reason = %s ORDER BY product_id",
                     (f"Counter sale #{sale_id}",))
    assert [m["quantity"] for m in moves] == [-2, -3]
    assert sale_id in {s["sale_id"] for s in sales_for_day(date.today())}


def test_total_uses_current_price_not_old_one(users):
    pid = make_product(users, "10.00", 5)
    pastries = next(c["category_id"] for c in list_categories() if c["name"] == "Pastries")
    code = db.query_one("SELECT product_code, name FROM products WHERE product_id=%s", (pid,))
    save_product(users["manager"], pid, code["product_code"], code["name"], pastries, "", "12.00")
    _, total = record_sale(users["cashier"], [(pid, "1")], "Cash")
    assert total == 12


def test_not_enough_stock_blocks_whole_sale(users):
    a, b = make_product(users, "5", 10), make_product(users, "5", 1)
    with pytest.raises(ValidationError, match="only 1 in stock"):
        record_sale(users["cashier"], [(a, "2"), (b, "2")], "Cash")
    assert (stock(a), stock(b)) == (10, 1)  # nothing sold, not even the line that was fine


def test_inactive_product_cannot_be_sold(users):
    pid = make_product(users, "5", 3)
    set_product_active(users["manager"], pid, False)
    with pytest.raises(ValidationError, match="no longer for sale"):
        record_sale(users["cashier"], [(pid, "1")], "Cash")


@pytest.mark.parametrize("items,payment,message", [
    ("none", "Cash", "at least one"), ("zero", "Cash", "more than zero"), ("half", "Cash", "whole number"),
    ("one", "Bitcoin", "payment method"),
])
def test_sale_validation(users, items, payment, message):
    pid = make_product(users, "5", 3)
    lines = {"none": [], "zero": [(pid, "0")], "half": [(pid, "1.5")], "one": [(pid, "1")]}[items]
    with pytest.raises(ValidationError, match=message):
        record_sale(users["cashier"], lines, payment)


def test_only_sales_roles_record_sales(users):
    pid = make_product(users, "5", 3)
    for name in ("baker", "store", "aminath"):
        with pytest.raises(PermissionDenied):
            record_sale(users[name], [(pid, "1")], "Cash")


def test_receipt_matches_saved_sale(users):
    a = make_product(users, "2.50", 10)
    sale_id, _ = record_sale(users["cashier"], [(a, "3")], "Cash")
    text = receipt_text(sale_id)
    assert f"Receipt #{sale_id}" in text
    assert "7.50" in text and "@ 2.50 each" in text and "Paid by" in text
    assert all(len(line) <= 32 for line in text.splitlines())


def test_receipt_for_missing_sale():
    with pytest.raises(ValidationError, match="no longer exists"):
        receipt_text(999999)


def test_sellable_products_filter_by_category(users):
    make_product(users, "1.00", 1)
    rows = sellable_products("", "Pastries")
    assert rows and all(r["category"] == "Pastries" for r in rows)


def test_print_receipt_without_printer_program_gives_message(monkeypatch):
    def no_lpr(*args, **kwargs):
        raise FileNotFoundError("lpr")
    monkeypatch.setattr(sales.sys, "platform", "darwin")
    monkeypatch.setattr(sales.subprocess, "run", no_lpr)
    with pytest.raises(ValidationError, match="No printer"):
        sales.print_receipt("test")
