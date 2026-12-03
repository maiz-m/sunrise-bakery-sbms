"""Create the SBMS database from schema.sql and load demo data.

Usage:  python seed.py          (asks before wiping an existing database)
        python seed.py --yes    (no prompt)
"""
import random
import sys
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from pathlib import Path

import db
from auth import hash_password

SCHEMA = Path(__file__).with_name("schema.sql")
PHOTOS = Path(__file__).with_name("photos")  # demo product photos, named by product code (BR001.jpg ...)

# Demo logins, one per role (all share DEMO_PASSWORD). Shown in README.md.
DEMO_PASSWORD = "Bakery2026!"
DEMO_USERS = [
    ("admin", "Aisha Admin", "admin"),
    ("manager", "Mohamed Manager", "manager"),
    ("baker", "Ali Baker", "production"),
    ("cashier", "Sara Cashier", "sales"),
    ("store", "Hassan Store", "inventory"),
]

CATEGORIES = ["Bread", "Cakes", "Pastries", "Biscuits"]

# code, name, category, description, price, stock
PRODUCTS = [
    ("BR001", "White Sandwich Loaf", "Bread", "Soft white loaf, 800 g", 25.00, 20),
    ("BR002", "Wholemeal Loaf", "Bread", "Wholemeal flour loaf, 800 g", 30.00, 12),
    ("BR003", "Dinner Rolls (6)", "Bread", "Pack of six soft rolls", 18.00, 15),
    ("CK001", "Chocolate Fudge Cake", "Cakes", "8 inch chocolate cake", 220.00, 3),
    ("CK002", "Vanilla Sponge Cake", "Cakes", "8 inch vanilla sponge", 180.00, 4),
    ("CK100", "Custom Celebration Cake", "Cakes", "Made to order, price per cake", 350.00, 0),
    ("PS001", "Butter Croissant", "Pastries", "Classic all-butter croissant", 15.00, 24),
    ("PS002", "Chocolate Danish", "Pastries", "Danish pastry with chocolate", 18.00, 18),
    ("BS001", "Chocolate Chip Cookies (10)", "Biscuits", "Pack of ten cookies", 35.00, 10),
    ("BS002", "Butter Shortbread (8)", "Biscuits", "Pack of eight shortbread fingers", 40.00, 8),
]

SUPPLIERS = [
    ("Island Flour Mills", "Ibrahim Rasheed", "+960 7771001", "orders@islandflour.example", "Male"),
    ("Fresh Dairy Co", "Mariyam Shifa", "+960 7771002", "sales@freshdairy.example", "Hulhumale"),
    ("Sweet Supplies", "Ahmed Nashid", "+960 7771003", "hello@sweetsupplies.example", "Male"),
]

# code, name, unit, reorder level, supplier, batches [(qty, days until expiry)]
# Yeast is under its reorder level, Cream is near expiry and one Milk batch has expired,
# so every warning shows up in the demo.
INGREDIENTS = [
    ("ING001", "Plain Flour", "kg", 20, "Island Flour Mills", [(50, 120)]),
    ("ING002", "Wholemeal Flour", "kg", 10, "Island Flour Mills", [(25, 90)]),
    ("ING003", "Sugar", "kg", 10, "Sweet Supplies", [(30, 365)]),
    ("ING004", "Butter", "kg", 5, "Fresh Dairy Co", [(12, 30)]),
    ("ING005", "Eggs", "pcs", 60, "Fresh Dairy Co", [(180, 14)]),
    ("ING006", "Milk", "l", 10, "Fresh Dairy Co", [(4, -2), (20, 6)]),
    ("ING007", "Yeast", "kg", 1, "Island Flour Mills", [(0.6, 60)]),
    ("ING008", "Salt", "kg", 1, "Island Flour Mills", [(5, 400)]),
    ("ING009", "Cocoa Powder", "kg", 2, "Sweet Supplies", [(6, 200)]),
    ("ING010", "Chocolate Chips", "kg", 2, "Sweet Supplies", [(8, 150)]),
    ("ING011", "Fresh Cream", "l", 3, "Fresh Dairy Co", [(6, 2)]),
]

# product code -> (standard yield, [(ingredient code, quantity for that yield)])
RECIPES = {
    "BR001": (10, [("ING001", 5), ("ING007", 0.1), ("ING008", 0.1), ("ING006", 2)]),
    "BR002": (10, [("ING002", 5), ("ING007", 0.1), ("ING008", 0.1)]),
    "BR003": (10, [("ING001", 3), ("ING007", 0.05), ("ING004", 0.3), ("ING006", 1)]),
    "CK001": (2, [("ING001", 0.6), ("ING003", 0.6), ("ING004", 0.4), ("ING005", 8), ("ING009", 0.2), ("ING011", 0.5)]),
    "CK002": (2, [("ING001", 0.6), ("ING003", 0.5), ("ING004", 0.4), ("ING005", 8), ("ING006", 0.3)]),
    "CK100": (1, [("ING001", 0.5), ("ING003", 0.4), ("ING004", 0.3), ("ING005", 6), ("ING011", 0.5)]),
    "PS001": (24, [("ING001", 2), ("ING004", 1.2), ("ING007", 0.04), ("ING006", 0.5)]),
    "PS002": (18, [("ING001", 1.5), ("ING004", 0.9), ("ING010", 0.5), ("ING005", 4)]),
    "BS001": (5, [("ING001", 1), ("ING003", 0.5), ("ING004", 0.5), ("ING010", 0.6), ("ING005", 4)]),
    "BS002": (5, [("ING001", 1.2), ("ING003", 0.4), ("ING004", 0.8)]),
}

DEMO_CUSTOMERS = [
    # name, phone, email, username (None = walk-in customer without a login)
    ("Aminath Riza", "+960 7900001", "aminath@example.com", "aminath"),
    ("Hussain Fazeel", "+960 7900002", None, None),
]

SETTINGS = {"near_expiry_days": "3"}


def database_exists(name):
    conn = db.connect(database=False)
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW DATABASES LIKE %s", (name,))
            return cur.fetchone() is not None
    finally:
        conn.close()


def schema_statements():
    lines = [l for l in SCHEMA.read_text().splitlines() if not l.strip().startswith("--")]
    return [s.strip() for s in "\n".join(lines).split(";") if s.strip()]


def reset_database():
    """Drop and recreate the database named by SBMS_DB_NAME, then build all tables."""
    name = db.db_name()
    conn = db.connect(database=False)
    try:
        with conn.cursor() as cur:
            cur.execute(f"DROP DATABASE IF EXISTS `{name}`")
            cur.execute(f"CREATE DATABASE `{name}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
            cur.execute(f"USE `{name}`")
            for statement in schema_statements():
                cur.execute(statement)
        conn.commit()
    finally:
        conn.close()


def demo_photo(code):
    """Resized JPEG bytes for a demo product, or None if there is no photo for it."""
    path = next(PHOTOS.glob(f"{code}.*"), None) if PHOTOS.is_dir() else None
    if path is None:
        return None
    from products import prepare_picture  # same resizing as pictures added in the app
    return prepare_picture(path)


def seed_demo_data():
    today = date.today()
    pw_hash = hash_password(DEMO_PASSWORD)  # hashed once, bcrypt is deliberately slow
    with db.transaction() as cur:
        for key, value in SETTINGS.items():
            cur.execute("INSERT INTO settings VALUES (%s, %s)", (key, value))

        users = {}
        for username, full_name, role in DEMO_USERS:
            cur.execute(
                "INSERT INTO users (username, password_hash, full_name, role) VALUES (%s, %s, %s, %s)",
                (username, pw_hash, full_name, role),
            )
            users[username] = cur.lastrowid

        for full_name, phone, email, username in DEMO_CUSTOMERS:
            cur.execute("INSERT INTO customers (full_name, phone, email) VALUES (%s, %s, %s)", (full_name, phone, email))
            if username:
                cur.execute(
                    "INSERT INTO users (username, password_hash, full_name, role, customer_id) "
                    "VALUES (%s, %s, %s, 'customer', %s)",
                    (username, pw_hash, full_name, cur.lastrowid),
                )

        categories = {}
        for name in CATEGORIES:
            cur.execute("INSERT INTO product_categories (name) VALUES (%s)", (name,))
            categories[name] = cur.lastrowid

        products = {}
        for code, name, category, description, price, stock in PRODUCTS:
            cur.execute(
                "INSERT INTO products (product_code, name, category_id, description, price, stock_qty, image) "
                "VALUES (%s, %s, %s, %s, %s, %s, %s)",
                (code, name, categories[category], description, price, stock, demo_photo(code)),
            )
            products[code] = cur.lastrowid

        suppliers = {}
        for name, contact, phone, email, address in SUPPLIERS:
            cur.execute(
                "INSERT INTO suppliers (name, contact_person, phone, email, address) VALUES (%s, %s, %s, %s, %s)",
                (name, contact, phone, email, address),
            )
            suppliers[name] = cur.lastrowid

        # one opening delivery per supplier, received by the store user
        deliveries = {}
        for name, supplier_id in suppliers.items():
            cur.execute(
                "INSERT INTO ingredient_deliveries (supplier_id, delivery_date, reference, received_by) "
                "VALUES (%s, %s, %s, %s)",
                (supplier_id, today - timedelta(days=7), f"OPEN-{supplier_id:03d}", users["store"]),
            )
            deliveries[name] = cur.lastrowid

        ingredients = {}
        for code, name, unit, reorder, supplier, batches in INGREDIENTS:
            cur.execute(
                "INSERT INTO ingredients (ingredient_code, name, unit, current_qty, reorder_level, supplier_id) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (code, name, unit, sum(q for q, _ in batches), reorder, suppliers[supplier]),
            )
            ingredient_id = ingredients[code] = cur.lastrowid
            for n, (qty, days) in enumerate(batches, start=1):
                cur.execute(
                    "INSERT INTO ingredient_batches (ingredient_id, delivery_id, batch_number, qty_received, "
                    "qty_remaining, expiry_date) VALUES (%s, %s, %s, %s, %s, %s)",
                    (ingredient_id, deliveries[supplier], f"{code}-B{n}", qty, qty, today + timedelta(days=days)),
                )
                cur.execute(
                    "INSERT INTO stock_movements (ingredient_id, ingredient_batch_id, movement_type, quantity, "
                    "reason, user_id) VALUES (%s, %s, 'delivery', %s, 'Opening stock', %s)",
                    (ingredient_id, cur.lastrowid, qty, users["store"]),
                )

        recipes = {}
        for code, (yield_qty, items) in RECIPES.items():
            cur.execute(
                "INSERT INTO recipes (product_id, standard_yield) VALUES (%s, %s)", (products[code], yield_qty)
            )
            recipe_id = recipes[code] = cur.lastrowid
            for ing_code, qty in items:
                cur.execute(
                    "INSERT INTO recipe_ingredients (recipe_id, ingredient_id, quantity) VALUES (%s, %s, %s)",
                    (recipe_id, ingredients[ing_code], qty),
                )

        seed_history(cur, users, products, recipes, suppliers, ingredients)


def seed_history(cur, users, products, recipes, suppliers, ingredients):
    """60 days of past sales, production, orders and deliveries so the reports have something to show.

    The stock levels set above are today's levels, i.e. what is left after this history.
    A fixed random seed keeps the demo data the same every time.
    """
    rng = random.Random(2026)
    today = date.today()
    price = {code: Decimal(str(p)) for code, _, _, _, p, _ in PRODUCTS}
    sellable = [code for code in price if code != "CK100"]

    def at(day, hour, minute=0):
        return datetime.combine(day, time(hour, minute))

    def product_move(code, kind, qty, reason, user, when):
        cur.execute("INSERT INTO stock_movements (product_id, movement_type, quantity, reason, user_id, created_at) "
                    "VALUES (%s,%s,%s,%s,%s,%s)", (products[code], kind, qty, reason, users[user], when))

    for days_ago in range(60, 0, -1):
        day = today - timedelta(days=days_ago)

        # counter sales through the day
        for _ in range(rng.randint(4, 9)):
            when = at(day, rng.randint(8, 19), rng.choice([0, 15, 30, 45]))
            lines = {code: rng.randint(1, 4) for code in rng.sample(sellable, rng.randint(1, 3))}
            total = sum(price[c] * q for c, q in lines.items())
            cur.execute("INSERT INTO sales (sale_datetime, staff_id, total, payment_method) VALUES (%s,%s,%s,%s)",
                        (when, users["cashier"], total, rng.choice(["Cash", "Cash", "Card", "Other"])))
            sale_id = cur.lastrowid
            for code, qty in lines.items():
                cur.execute("INSERT INTO sale_items (sale_id, product_id, quantity, unit_price) VALUES (%s,%s,%s,%s)",
                            (sale_id, products[code], qty, price[code]))
                product_move(code, "sale", -qty, f"Counter sale #{sale_id}", "cashier", when)

        # early-morning production: (product, planned, every n days)
        for code, planned, every in (("BR001", 20, 1), ("PS001", 24, 2), ("CK001", 4, 3), ("BS001", 10, 4)):
            if days_ago % every:
                continue
            actual = planned - rng.randint(0, max(1, planned // 8))  # small shortfalls, scaled to batch size
            waste = rng.randint(0, max(1, actual // 10))
            cur.execute("INSERT INTO production_batches (product_id, recipe_id, production_date, planned_qty, actual_qty, "
                        "waste_qty, staff_id, status, created_by, created_at, completed_at) "
                        "VALUES (%s,%s,%s,%s,%s,%s,%s,'Completed',%s,%s,%s)",
                        (products[code], recipes[code], day, planned, actual, waste, users["baker"], users["manager"],
                         at(day - timedelta(days=1), 16), at(day, 6)))
            reason = f"Production batch #{cur.lastrowid}"
            product_move(code, "production_output", actual, reason, "baker", at(day, 6))
            if waste:
                product_move(code, "waste", -waste, reason, "baker", at(day, 6))

    # today's plan, not baked yet
    for code, planned in (("BR001", 20), ("CK002", 4)):
        cur.execute("INSERT INTO production_batches (product_id, recipe_id, production_date, planned_qty, staff_id, "
                    "created_by) VALUES (%s,%s,%s,%s,%s,%s)",
                    (products[code], recipes[code], today, planned, users["baker"], users["manager"]))

    # customer orders: past ones collected or cancelled, upcoming ones at each open status
    cur.execute("SELECT customer_id FROM customers ORDER BY customer_id")
    customers = [r["customer_id"] for r in cur.fetchall()]
    orders = []
    for n in range(12):
        collect = at(today - timedelta(days=rng.randint(1, 30)), rng.choice([10, 12, 15, 17]))
        orders.append((collect, "Cancelled" if n in (3, 8) else "Collected", n % 4 == 0))
    for days_ahead, status in ((1, "Received"), (1, "Confirmed"), (2, "In Preparation"), (3, "Ready for Collection")):
        orders.append((at(today + timedelta(days=days_ahead), 11), status, status == "Received"))
    orders.sort()
    for n, (collect, status, special) in enumerate(orders, start=1):
        lines = {"CK100": 1} if special else {c: rng.randint(1, 6) for c in rng.sample(sellable, rng.randint(1, 2))}
        ordered = min(collect - timedelta(days=2), datetime.now() - timedelta(hours=1))
        prepared = status in ("Ready for Collection", "Collected")
        cur.execute(
            "INSERT INTO customer_orders (order_ref, customer_id, order_date, collection_datetime, total_cost, status, "
            "is_special, cake_size, flavour, design_notes, instructions, preparation_confirmed, created_by) "
            "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (f"ORD{n:05d}", customers[n % len(customers)], ordered, collect,
             sum(price[c] * q for c, q in lines.items()), status, special,
             "8 inch" if special else "", "Chocolate" if special else "",
             "White icing with gold stars" if special else "", "Write 'Happy Birthday Riza'" if special else "",
             prepared, users["cashier"]))
        order_id = cur.lastrowid
        for code, qty in lines.items():
            cur.execute("INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES (%s,%s,%s,%s)",
                        (order_id, products[code], qty, price[code]))
            if prepared:
                product_move(code, "order_collection", -qty, f"Set aside for order ORD{n:05d}", "cashier",
                             collect - timedelta(hours=2))
        if status == "Cancelled":
            cur.execute("INSERT INTO audit_log (user_id, action, table_name, record_id, details, created_at) "
                        "VALUES (%s,'order_cancelled','customer_orders',%s,%s,%s)",
                        (users["manager"], order_id, f"ORD{n:05d} cancelled while Confirmed", ordered))

    # weekly deliveries from earlier weeks, already used up
    supplier_items = {"Island Flour Mills": ["ING001", "ING002", "ING007"], "Fresh Dairy Co": ["ING004", "ING005", "ING006"],
                      "Sweet Supplies": ["ING003", "ING009", "ING010"]}
    for week in range(7, 1, -1):
        day = today - timedelta(days=7 * week)
        supplier = list(supplier_items)[week % 3]
        cur.execute("INSERT INTO ingredient_deliveries (supplier_id, delivery_date, reference, received_by, created_at) "
                    "VALUES (%s,%s,%s,%s,%s)", (suppliers[supplier], day, f"INV-{day:%m%d}", users["store"], at(day, 9)))
        delivery_id = cur.lastrowid
        for code in supplier_items[supplier]:
            qty = rng.choice([10, 20, 25, 30])
            cur.execute("INSERT INTO ingredient_batches (ingredient_id, delivery_id, batch_number, qty_received, "
                        "qty_remaining, expiry_date) VALUES (%s,%s,%s,%s,0,%s)",
                        (ingredients[code], delivery_id, f"{code}-W{week}", qty, day + timedelta(days=30)))
            cur.execute("INSERT INTO stock_movements (ingredient_id, ingredient_batch_id, movement_type, quantity, "
                        "reason, user_id, created_at) VALUES (%s,%s,'delivery',%s,%s,%s,%s)",
                        (ingredients[code], cur.lastrowid, qty, f"Delivery INV-{day:%m%d}", users["store"], at(day, 9)))

    cur.execute("INSERT INTO audit_log (user_id, action, table_name, record_id, details, created_at) "
                "VALUES (%s,'price_change','products',%s,'PS002: 16.00 -> 18.00',%s)",
                (users["manager"], products["PS002"], at(today - timedelta(days=12), 9, 30)))


def main():
    name = db.db_name()
    if database_exists(name) and "--yes" not in sys.argv:
        answer = input(f"Database '{name}' already exists and ALL its data will be deleted. Type 'yes' to continue: ")
        if answer.strip().lower() != "yes":
            print("Cancelled, nothing was changed.")
            return
    reset_database()
    seed_demo_data()
    print(f"Database '{name}' created with demo data. Demo password for every account: {DEMO_PASSWORD}")


if __name__ == "__main__":
    main()
