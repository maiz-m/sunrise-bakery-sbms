"""Customer and special orders (FR-05, TC-03, audit of cancellations)."""
from datetime import date, datetime, time, timedelta
from itertools import count

import pytest

import db
from production import save_recipe
from auth import PermissionDenied, login, register_customer
from customer import my_orders
from db import ValidationError
from orders import (add_customer, change_status, confirm_preparation, create_order, get_order,
                    order_items)
from products import list_categories, next_product_code, save_product

TOMORROW_10 = datetime.combine(date.today() + timedelta(days=1), time(10, 0))
_n = count(1)


@pytest.fixture
def product(users):
    """A fresh product costing 25.00 with 10 in stock."""
    bread = next(c["category_id"] for c in list_categories() if c["name"] == "Bread")
    pid = save_product(users["manager"], None, next_product_code(bread), f"Order Loaf {next(_n)}", bread, "", "25.00")
    with db.transaction() as cur:
        cur.execute("UPDATE products SET stock_qty = 10 WHERE product_id = %s", (pid,))
    flour = db.query_one("SELECT ingredient_id FROM ingredients LIMIT 1")["ingredient_id"]
    save_recipe(users["manager"], pid, "1", [(flour, "0.1")])  # orders need a recipe
    return pid


@pytest.fixture
def customer_id(users):
    return add_customer(users["cashier"], f"Walk In {next(_n)}", "+960 7123456")


def stock(pid):
    return db.query_one("SELECT stock_qty FROM products WHERE product_id = %s", (pid,))["stock_qty"]


def move_to(users, order_id, *statuses):
    for s in statuses:
        change_status(users["cashier"], order_id, s)


def test_order_has_unique_ref_total_and_items(users, product, customer_id):
    order_id, ref = create_order(users["cashier"], customer_id, TOMORROW_10, [(product, "2"), (product, "1")])
    order = get_order(order_id)
    assert ref == order["order_ref"] == f"ORD{order_id:05d}"
    assert order["status"] == "Received"
    assert order["total_cost"] == 75  # 3 x 25.00, same product lines merged
    assert [(i["quantity"], i["unit_price"]) for i in order_items(order_id)] == [(3, 25)]


def test_special_order_details_saved_and_required(users, product, customer_id):
    special = {"size": "8 inch", "flavour": "Chocolate", "design_notes": "Blue roses", "instructions": "Happy 30th"}
    order_id, _ = create_order(users["cashier"], customer_id, TOMORROW_10, [(product, "1")], special)
    order = get_order(order_id)
    assert order["is_special"] and (order["cake_size"], order["flavour"]) == ("8 inch", "Chocolate")
    with pytest.raises(ValidationError, match="size and flavour"):
        create_order(users["cashier"], customer_id, TOMORROW_10, [(product, "1")], {"size": "8 inch", "flavour": ""})


@pytest.mark.parametrize("when,items,message", [
    (datetime.now() - timedelta(hours=1), "ok", "future"),
    (datetime.combine(date.today() + timedelta(days=1), time(23, 0)), "ok", "between"),
    (TOMORROW_10, "none", "at least one"),
    (TOMORROW_10, "zero", "more than zero"),
])
def test_incomplete_or_impossible_orders_rejected(users, product, customer_id, when, items, message):
    lines = {"ok": [(product, "1")], "none": [], "zero": [(product, "0")]}[items]
    with pytest.raises(ValidationError, match=message):
        create_order(users["cashier"], customer_id, when, lines)


def test_tc03_ready_for_collection_blocked_until_prepared(users, product, customer_id):
    order_id, _ = create_order(users["cashier"], customer_id, TOMORROW_10, [(product, "4")])
    move_to(users, order_id, "Confirmed", "In Preparation")
    with pytest.raises(ValidationError, match="until staff have confirmed"):
        change_status(users["cashier"], order_id, "Ready for Collection")
    assert get_order(order_id)["status"] == "In Preparation"

    confirm_preparation(users["cashier"], order_id)
    assert stock(product) == 6  # 4 set aside for the order
    move_to(users, order_id, "Ready for Collection", "Collected")
    assert get_order(order_id)["status"] == "Collected"
    assert stock(product) == 6  # collecting does not take stock twice


def test_status_cannot_skip_steps(users, product, customer_id):
    order_id, _ = create_order(users["cashier"], customer_id, TOMORROW_10, [(product, "1")])
    with pytest.raises(ValidationError, match="cannot be changed"):
        change_status(users["cashier"], order_id, "Collected")


def test_preparation_needs_enough_product_stock(users, product, customer_id):
    order_id, _ = create_order(users["cashier"], customer_id, TOMORROW_10, [(product, "11")])
    move_to(users, order_id, "Confirmed", "In Preparation")
    with pytest.raises(ValidationError, match="not all been made"):
        confirm_preparation(users["cashier"], order_id)
    assert stock(product) == 10 and not get_order(order_id)["preparation_confirmed"]


def test_only_authorised_users_cancel_and_it_is_audited(users, product, customer_id):
    order_id, _ = create_order(users["cashier"], customer_id, TOMORROW_10, [(product, "3")])
    move_to(users, order_id, "Confirmed", "In Preparation")
    confirm_preparation(users["cashier"], order_id)
    with pytest.raises(PermissionDenied):
        change_status(users["cashier"], order_id, "Cancelled")  # sales staff cannot cancel orders
    change_status(users["manager"], order_id, "Cancelled")
    assert stock(product) == 10  # the 3 set-aside items went back on sale
    entry = db.query_one("SELECT * FROM audit_log WHERE action='order_cancelled' AND record_id=%s", (order_id,))
    assert entry["user_id"] == users["manager"]["user_id"]
    with pytest.raises(ValidationError, match="cannot be changed"):
        change_status(users["manager"], order_id, "Confirmed")


def test_customer_orders_only_for_themselves_and_sees_only_own(users, product, customer_id):
    register_customer("Order Tester", "+960 7999999", "", "ordertester", "cake1234")
    me = login("ordertester", "cake1234")
    order_id, _ = create_order(me, customer_id, TOMORROW_10, [(product, "1")])  # tries someone else's id
    assert get_order(order_id)["customer_id"] == me["customer_id"]
    create_order(users["cashier"], customer_id, TOMORROW_10, [(product, "1")])  # another customer's order
    assert {o["order_id"] for o in my_orders(me)} == {order_id}
    with pytest.raises(PermissionDenied):
        change_status(me, order_id, "Confirmed")


def test_staff_without_order_rights_cannot_create(users, product, customer_id):
    with pytest.raises(PermissionDenied):
        create_order(users["baker"], customer_id, TOMORROW_10, [(product, "1")])


def test_add_customer_validation(users):
    with pytest.raises(ValidationError, match="name"):
        add_customer(users["cashier"], " ", "+960 7123456")
    with pytest.raises(ValidationError, match="phone"):
        add_customer(users["cashier"], "Ali", "12")


def test_orders_saved_at_the_same_moment_get_different_references(users, product, customer_id):
    import threading
    refs, errors = [], []

    def place():
        try:
            refs.append(create_order(users["cashier"], customer_id, TOMORROW_10, [(product, "1")])[1])
        except Exception as e:  # noqa: BLE001 - any error fails the test below
            errors.append(e)
    threads = [threading.Thread(target=place) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(set(refs)) == 5


def test_product_without_recipe_cannot_be_ordered(users):
    """Found in manual testing: a new product with no recipe showed in the Shop as made to order."""
    from orders import orderable_products
    from products import list_categories, next_product_code, save_product
    from sales import sellable_products
    bread = next(c["category_id"] for c in list_categories() if c["name"] == "Bread")
    pid = save_product(users["manager"], None, next_product_code(bread), "No Recipe Bun", bread, "", "7.50")
    assert pid not in {p["product_id"] for p in orderable_products()}
    assert pid not in {p["product_id"] for p in sellable_products(needs_recipe=True)}
    assert pid in {p["product_id"] for p in sellable_products()}  # the counter may still sell any stock
    with pytest.raises(ValidationError, match="no recipe"):
        create_order(users["aminath"], None, datetime.combine(date.today() + timedelta(days=2), time(10)), [(pid, "1")])
