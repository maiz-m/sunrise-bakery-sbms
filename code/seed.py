"""Create the SBMS database from schema.sql and load demo data.

Usage:  python seed.py          (asks before wiping an existing database)
        python seed.py --yes    (no prompt)
"""
import sys
from datetime import date, timedelta
from pathlib import Path

import db
from auth import hash_password

SCHEMA = Path(__file__).with_name("schema.sql")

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
                "INSERT INTO products (product_code, name, category_id, description, price, stock_qty) "
                "VALUES (%s, %s, %s, %s, %s, %s)",
                (code, name, categories[category], description, price, stock),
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

        for code, (yield_qty, items) in RECIPES.items():
            cur.execute(
                "INSERT INTO recipes (product_id, standard_yield) VALUES (%s, %s)", (products[code], yield_qty)
            )
            recipe_id = cur.lastrowid
            for ing_code, qty in items:
                cur.execute(
                    "INSERT INTO recipe_ingredients (recipe_id, ingredient_id, quantity) VALUES (%s, %s, %s)",
                    (recipe_id, ingredients[ing_code], qty),
                )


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
