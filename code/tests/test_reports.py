"""Manager dashboard and reports (FR-07): figures must match what was recorded."""
from datetime import date, datetime, time, timedelta
from itertools import count

import pytest

import db
from production import save_recipe
from auth import PermissionDenied
from orders import add_customer, change_status, confirm_preparation, create_order
from products import list_categories, next_product_code, save_product
from reports import (best_sellers, dashboard, expiring_ingredients, ingredient_stock, pending_orders,
                     production_report, sales_report, supplier_deliveries, wastage_report)
from sales import record_sale

TODAY = date.today()
MONTH_AGO = TODAY - timedelta(days=30)
_n = count(1)


def new_product(users, category, price, stock=50):
    cat = next(c["category_id"] for c in list_categories() if c["name"] == category)
    pid = save_product(users["manager"], None, next_product_code(cat), f"Report Item {next(_n)}", cat, "", price)
    with db.transaction() as cur:
        cur.execute("UPDATE products SET stock_qty = %s WHERE product_id = %s", (stock, pid))
    flour = db.query_one("SELECT ingredient_id FROM ingredients LIMIT 1")["ingredient_id"]
    save_recipe(users["manager"], pid, "1", [(flour, "0.1")])  # orders need a recipe
    return pid, cat


def today_total(users, **filters):
    rows = {r["period"]: r for r in sales_report(users["manager"], TODAY, TODAY, **filters)}
    return rows.get(TODAY, {"total_revenue": 0, "items": 0})


def test_sales_report_adds_up_new_sales_and_filters_by_category(users):
    before_all = today_total(users)["total_revenue"]
    pid, biscuits = new_product(users, "Biscuits", "7.00")
    bread_id = next(c["category_id"] for c in list_categories() if c["name"] == "Bread")
    before_bread = today_total(users, category_id=bread_id)["total_revenue"]
    record_sale(users["cashier"], [(pid, "3")], "Cash")
    assert today_total(users)["total_revenue"] - before_all == 21
    assert today_total(users, category_id=bread_id)["total_revenue"] == before_bread  # biscuits excluded


def test_monthly_grouping_matches_daily_total(users):
    start = TODAY - timedelta(days=59)
    daily = sum(r["total_revenue"] for r in sales_report(users["manager"], start, TODAY))
    monthly = sum(r["total_revenue"] for r in sales_report(users["manager"], start, TODAY, group="Month"))
    assert daily == monthly > 0  # seeded history exists


def test_collected_orders_count_as_sales_but_open_orders_do_not(users):
    pid, _ = new_product(users, "Cakes", "50.00")
    customer = add_customer(users["cashier"], "Report Customer", "+960 7333333")
    tomorrow = datetime.combine(TODAY + timedelta(days=1), time(10))
    order_id, _ = create_order(users["cashier"], customer, tomorrow, [(pid, "2")])
    assert pid not in {r["product_id"] for r in best_sellers(users["manager"], TODAY, TODAY + timedelta(days=1), limit=500)}
    for status in ("Confirmed", "In Preparation"):
        change_status(users["cashier"], order_id, status)
    confirm_preparation(users["cashier"], order_id)
    for status in ("Ready for Collection", "Collected"):
        change_status(users["cashier"], order_id, status)
    rows = sales_report(users["manager"], TODAY + timedelta(days=1), TODAY + timedelta(days=1))
    assert rows and rows[0]["order_revenue"] >= 100  # counted on its collection date


def test_best_sellers_ranked_by_quantity(users):
    a, _ = new_product(users, "Bread", "1.00")
    b, _ = new_product(users, "Bread", "1.00")
    record_sale(users["cashier"], [(a, "40"), (b, "45")], "Cash")
    top = best_sellers(users["manager"], TODAY, TODAY, limit=500)
    ranks = {r["product_id"]: r["rank"] for r in top}
    assert ranks[b] < ranks[a]


def test_pending_orders_excludes_collected_and_cancelled(users):
    statuses = {r["status"] for r in pending_orders(users["manager"])}
    assert statuses and not statuses & {"Collected", "Cancelled"}
    assert all(r["status"] == "Confirmed" for r in pending_orders(users["manager"], "Confirmed"))


def test_stock_and_expiry_reports(users):
    low = {r["name"] for r in ingredient_stock(users["manager"], "Low stock")}
    assert "Yeast" in low and "Plain Flour" not in low
    milk = next(r for r in ingredient_stock(users["manager"]) if r["name"] == "Milk")
    assert milk["usable_qty"] < milk["current_qty"]  # the expired milk batch is not usable
    flagged = {(r["name"], r["status"]) for r in expiring_ingredients(users["manager"])}
    assert ("Milk", "Expired") in flagged and ("Fresh Cream", "Near expiry") in flagged


def test_production_and_wastage_reports_use_completed_batches(users):
    rows = {r["product_code"]: r for r in production_report(users["manager"], MONTH_AGO, TODAY)}
    bread = rows["BR001"]
    assert bread["variance"] == bread["actual"] - bread["planned"] and bread["actual"] <= bread["planned"]
    waste = {r["product_code"]: r for r in wastage_report(users["manager"], MONTH_AGO, TODAY)}
    assert waste["BR001"]["wasted"] == bread["waste"]
    assert waste["BR001"]["value_lost"] == bread["waste"] * 25  # BR001 sells at 25.00


def test_supplier_deliveries_report(users):
    rows = supplier_deliveries(users["manager"], TODAY - timedelta(days=60), TODAY)
    assert rows and all(r["supplier"] and r["received_by"] for r in rows)


def test_dashboard_figures(users):
    figures = dashboard(users["manager"])
    assert int(figures["Open orders"]) == len(pending_orders(users["manager"]))
    assert int(figures["Low-stock ingredients"]) == len(ingredient_stock(users["manager"], "Low stock"))
    assert "batches done" in figures["Production today"]


@pytest.mark.parametrize("name", ["cashier", "baker", "store", "aminath"])
def test_only_managers_and_admins_see_reports(users, name):
    with pytest.raises(PermissionDenied):
        dashboard(users[name])
    with pytest.raises(PermissionDenied):
        sales_report(users[name], TODAY, TODAY)
