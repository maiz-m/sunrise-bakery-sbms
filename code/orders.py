"""Customer and special orders with their status lifecycle (FR-05, TC-03)."""
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from tkinter import messagebox, ttk
from uuid import uuid4

from auth import EMAIL_RE, PHONE_RE, can, require
from db import ValidationError, audit, parse_number, query, query_one, transaction
from ui import PAD, date_picker, fill_table, form_window, labelled, make_table, run_action, selected_id

STATUSES = ["Received", "Confirmed", "In Preparation", "Ready for Collection", "Collected", "Cancelled"]
# which status each status may move to; Ready for Collection also needs preparation confirmed
NEXT_STATUS = {
    "Received": ["Confirmed", "Cancelled"],
    "Confirmed": ["In Preparation", "Cancelled"],
    "In Preparation": ["Ready for Collection", "Cancelled"],
    "Ready for Collection": ["Collected", "Cancelled"],
    "Collected": [],
    "Cancelled": [],
}
CAKE_SIZES = ["6 inch", "8 inch", "10 inch", "12 inch", "2 tier", "3 tier"]
OPEN_HOUR, CLOSE_HOUR = 7, 21  # collection times the bakery accepts


# ---------- business rules ----------

def list_customers():
    return query("SELECT customer_id, full_name, phone, COALESCE(email, '') AS email FROM customers ORDER BY full_name")


def add_customer(user, full_name, phone, email=""):
    """Staff register a walk-in or phone customer (no login). Returns customer_id."""
    require(user, "manage_orders")
    full_name, phone, email = full_name.strip(), phone.strip(), email.strip().lower()
    if not full_name:
        raise ValidationError("Please enter the customer's name.")
    if not PHONE_RE.match(phone):
        raise ValidationError("Please enter a valid phone number.")
    if email and not EMAIL_RE.match(email):
        raise ValidationError("Please enter a valid email address, or leave it blank.")
    with transaction() as cur:
        if email:
            cur.execute("SELECT 1 FROM customers WHERE email = %s", (email,))
            if cur.fetchone():
                raise ValidationError("A customer with that email already exists.")
        cur.execute("INSERT INTO customers (full_name, phone, email) VALUES (%s,%s,%s)", (full_name, phone, email or None))
        return cur.lastrowid


def orderable_products():
    # only products the bakery can make: an order is baked for its collection day, which needs a recipe
    return query("SELECT product_id, product_code, name, price, stock_qty FROM products p WHERE is_active "
                 "AND EXISTS (SELECT 1 FROM recipes r WHERE r.product_id = p.product_id AND r.is_active) "
                 "ORDER BY product_code")


def create_order(user, customer_id, collection_at, items, special=None):
    """Create an order. items = [(product_id, qty_text)]. special = {size, flavour, design_notes, instructions}.

    Customers can only order for themselves. Prices come from the database, never from the screen.
    Returns (order_id, order_ref).
    """
    if user["role"] == "customer":
        require(user, "customer_portal")
        customer_id = user["customer_id"]
    else:
        require(user, "manage_orders")
    if not customer_id:
        raise ValidationError("Please choose the customer.")
    if collection_at <= datetime.now():
        raise ValidationError("The collection date and time must be in the future.")
    if not OPEN_HOUR <= collection_at.hour < CLOSE_HOUR:
        raise ValidationError(f"Collection must be between {OPEN_HOUR}:00 and {CLOSE_HOUR}:00.")
    if not items:
        raise ValidationError("Please add at least one product to the order.")
    quantities = {}
    for product_id, qty_text in items:
        quantities[product_id] = quantities.get(product_id, 0) + parse_number(qty_text, "Quantity", whole=True)

    special = {k: (v or "").strip() for k, v in (special or {}).items()}
    if special:
        if not special.get("size") or not special.get("flavour"):
            raise ValidationError("A special order needs at least the cake size and flavour.")
        if any(len(v) > 255 for v in special.values()):
            raise ValidationError("Special order details must be 255 characters or fewer each.")

    with transaction() as cur:
        cur.execute("SELECT product_id, name, price, is_active, EXISTS (SELECT 1 FROM recipes r WHERE "
                    "r.product_id = p.product_id AND r.is_active) AS has_recipe FROM products p WHERE product_id IN %s",
                    (tuple(quantities),))
        products = {p["product_id"]: p for p in cur.fetchall()}
        for product_id in quantities:
            if product_id not in products or not products[product_id]["is_active"]:
                raise ValidationError("One of the products is no longer available.")
            if not products[product_id]["has_recipe"]:
                raise ValidationError(f"{products[product_id]['name']} cannot be ordered yet because it has no recipe.")
        total = sum(products[pid]["price"] * qty for pid, qty in quantities.items())
        # the reference comes from the new row's own id, so two orders saved at the same moment never clash
        cur.execute(
            "INSERT INTO customer_orders (order_ref, customer_id, collection_datetime, total_cost, is_special, "
            "cake_size, flavour, design_notes, instructions, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
            (uuid4().hex[:20], customer_id, collection_at, total, bool(special), special.get("size", ""),
             special.get("flavour", ""), special.get("design_notes", ""), special.get("instructions", ""),
             user["user_id"]))
        order_id = cur.lastrowid
        order_ref = f"ORD{order_id:05d}"
        cur.execute("UPDATE customer_orders SET order_ref = %s WHERE order_id = %s", (order_ref, order_id))
        cur.executemany("INSERT INTO order_items (order_id, product_id, quantity, unit_price) VALUES (%s,%s,%s,%s)",
                        [(order_id, pid, qty, products[pid]["price"]) for pid, qty in quantities.items()])
    return order_id, order_ref


def get_order(order_id):
    return query_one("SELECT o.*, c.full_name AS customer, c.phone FROM customer_orders o "
                     "JOIN customers c USING (customer_id) WHERE o.order_id = %s", (order_id,))


def order_items(order_id):
    return query("SELECT i.order_item_id, p.product_code, p.name, i.quantity, i.unit_price, "
                 "i.quantity * i.unit_price AS line_total FROM order_items i JOIN products p USING (product_id) "
                 "WHERE i.order_id = %s", (order_id,))


def list_orders(status=None, text="", customer_id=None):
    sql = ("SELECT o.order_id, o.order_ref, c.full_name AS customer, c.phone, o.order_date, o.collection_datetime, "
           "o.total_cost, o.status, o.is_special, o.preparation_confirmed FROM customer_orders o "
           "JOIN customers c USING (customer_id) WHERE (o.order_ref LIKE %s OR c.full_name LIKE %s)")
    like = f"%{text.strip()}%"
    params = [like, like]
    if status == "Open":
        sql += " AND o.status NOT IN ('Collected','Cancelled')"
    elif status:
        sql += " AND o.status = %s"
        params.append(status)
    if customer_id:
        sql += " AND o.customer_id = %s"
        params.append(customer_id)
    rows = query(sql + " ORDER BY o.collection_datetime", params)
    for r in rows:
        r["type"] = "Special" if r["is_special"] else "Standard"
        r["prepared"] = "Yes" if r["preparation_confirmed"] else "No"
    return rows


def confirm_preparation(user, order_id):
    """Staff confirm the products are ready: they are taken out of product stock and set aside for this order."""
    require(user, "manage_orders")
    with transaction() as cur:
        cur.execute("SELECT * FROM customer_orders WHERE order_id = %s FOR UPDATE", (order_id,))
        order = cur.fetchone()
        if not order:
            raise ValidationError("This order no longer exists.")
        if order["status"] != "In Preparation":
            raise ValidationError("Preparation can only be confirmed while the order is In Preparation.")
        if order["preparation_confirmed"]:
            raise ValidationError("Preparation has already been confirmed for this order.")
        cur.execute("SELECT i.product_id, i.quantity, p.name, p.stock_qty FROM order_items i "
                    "JOIN products p USING (product_id) WHERE i.order_id = %s FOR UPDATE", (order_id,))
        items = cur.fetchall()
        short = [f"- {i['name']}: need {i['quantity']}, only {i['stock_qty']} in stock" for i in items
                 if i["stock_qty"] < i["quantity"]]
        if short:
            raise ValidationError("The products for this order have not all been made yet:\n" + "\n".join(short))
        for i in items:
            cur.execute("UPDATE products SET stock_qty = stock_qty - %s WHERE product_id = %s",
                        (i["quantity"], i["product_id"]))
            cur.execute("INSERT INTO stock_movements (product_id, movement_type, quantity, reason, user_id) "
                        "VALUES (%s,'order_collection',%s,%s,%s)",
                        (i["product_id"], -i["quantity"], f"Set aside for order {order['order_ref']}", user["user_id"]))
        cur.execute("UPDATE customer_orders SET preparation_confirmed = TRUE WHERE order_id = %s", (order_id,))
    return True


def change_status(user, order_id, new_status):
    """Move an order to its next status, enforcing the lifecycle and business rules."""
    require(user, "cancel_order" if new_status == "Cancelled" else "manage_orders")
    with transaction() as cur:
        cur.execute("SELECT * FROM customer_orders WHERE order_id = %s FOR UPDATE", (order_id,))
        order = cur.fetchone()
        if not order:
            raise ValidationError("This order no longer exists.")
        if new_status not in NEXT_STATUS[order["status"]]:
            raise ValidationError(f"An order that is {order['status']} cannot be changed to {new_status}.")
        if new_status == "Ready for Collection" and not order["preparation_confirmed"]:
            raise ValidationError("This order cannot be marked Ready for Collection until staff have confirmed "
                                  "that the products have been prepared.")
        if new_status == "Cancelled":
            if order["preparation_confirmed"]:  # products were set aside: put them back on sale
                cur.execute("SELECT product_id, quantity FROM order_items WHERE order_id = %s", (order_id,))
                for i in cur.fetchall():
                    cur.execute("UPDATE products SET stock_qty = stock_qty + %s WHERE product_id = %s",
                                (i["quantity"], i["product_id"]))
                    cur.execute("INSERT INTO stock_movements (product_id, movement_type, quantity, reason, user_id) "
                                "VALUES (%s,'adjustment',%s,%s,%s)",
                                (i["product_id"], i["quantity"], f"Returned from cancelled order {order['order_ref']}",
                                 user["user_id"]))
            audit(cur, user["user_id"], "order_cancelled", "customer_orders", order_id,
                  f"{order['order_ref']} cancelled while {order['status']}")
        cur.execute("UPDATE customer_orders SET status = %s WHERE order_id = %s", (new_status, order_id))
    return True


# ---------- screens ----------

ORDER_COLUMNS = [("order_ref", "Reference", 90), ("customer", "Customer", 150), ("collection_datetime", "Collection", 140),
                 ("total_cost", "Total", 80), ("type", "Type", 70), ("prepared", "Prepared", 70),
                 ("status", "Status", 140)]


def status_tag(row):
    return {"Cancelled": "muted", "Collected": "muted", "Ready for Collection": "warning"}.get(row["status"])


def show_order_details(parent, order_id):
    order = get_order(order_id)
    win, body = form_window(parent, f"Order {order['order_ref']}")
    info = [("Customer", f"{order['customer']} ({order['phone']})"), ("Ordered", order["order_date"]),
            ("Collection", order["collection_datetime"]), ("Status", order["status"]),
            ("Products prepared", "Yes" if order["preparation_confirmed"] else "No"),
            ("Total", order["total_cost"])]
    if order["is_special"]:
        info += [("Cake size", order["cake_size"]), ("Flavour", order["flavour"]),
                 ("Design notes", order["design_notes"] or "-"), ("Instructions", order["instructions"] or "-")]
    for row, (label, value) in enumerate(info):
        ttk.Label(body, text=label, font=("Helvetica", 11, "bold")).grid(row=row, column=0, sticky="nw", **PAD)
        ttk.Label(body, text=str(value), wraplength=380).grid(row=row, column=1, sticky="w", **PAD)
    frame, table = make_table(body, [("product_code", "Code", 70), ("name", "Product", 180), ("quantity", "Qty", 50),
                                     ("unit_price", "Price", 70), ("line_total", "Line total", 80)], height=5)
    frame.grid(row=len(info), column=0, columnspan=2, sticky="we", pady=(8, 0))
    fill_table(table, order_items(order_id), "order_item_id")


class OrderForm:
    """New order dialog, shared by staff (any customer) and the customer portal (own account only)."""

    def __init__(self, parent, user, on_saved):
        self.user, self.on_saved, self.lines = user, on_saved, []
        self.win, body = form_window(parent, "New order")
        self.products = {f"{p['product_code']} - {p['name']} ({p['price']})": p for p in orderable_products()}
        row = 0
        if user["role"] != "customer":
            self.customer = labelled(body, "Customer", ttk.Combobox(body, state="readonly", width=36), row)
            ttk.Button(body, text="New customer", command=self.new_customer).grid(row=row, column=2, **PAD)
            self.load_customers()
            row += 1
        self.collect_day = labelled(body, "Collection date", date_picker(body, date.today() + timedelta(days=1)), row)
        self.collect_time = labelled(body, "Collection time", ttk.Combobox(
            body, state="readonly", width=8,
            values=[f"{h:02d}:{m:02d}" for h in range(OPEN_HOUR, CLOSE_HOUR) for m in (0, 30)]), row + 1)
        self.collect_time.set("10:00")
        self.product = labelled(body, "Product", ttk.Combobox(body, values=list(self.products), state="readonly",
                                                              width=36), row + 2)
        self.qty = labelled(body, "Quantity", ttk.Entry(body, width=8), row + 3)
        ttk.Button(body, text="Add", command=self.add_line).grid(row=row + 3, column=2, **PAD)
        frame, self.table = make_table(body, [("name", "Product", 230), ("qty", "Qty", 50), ("price", "Price", 70),
                                              ("line_total", "Line total", 80)], height=5)
        frame.grid(row=row + 4, column=0, columnspan=3, sticky="we", pady=(6, 0))
        self.total = ttk.Label(body, text="Total: 0.00", style="Heading.TLabel")
        self.total.grid(row=row + 5, column=0, sticky="w", **PAD)
        ttk.Button(body, text="Remove line", command=self.remove_line).grid(row=row + 5, column=2, **PAD)

        special = ttk.LabelFrame(body, text="Special order (custom cake)", padding=6)
        special.grid(row=row + 6, column=0, columnspan=3, sticky="we", pady=(8, 0))
        self.is_special = ttk.Checkbutton(special, text="This is a special order")
        self.is_special.state(["!alternate"])
        self.is_special.grid(row=0, column=0, columnspan=2, sticky="w")
        self.size = labelled(special, "Size", ttk.Combobox(special, values=CAKE_SIZES, state="readonly"), 1)
        self.flavour = labelled(special, "Flavour", ttk.Entry(special, width=30), 2)
        self.design = labelled(special, "Design notes", ttk.Entry(special, width=40), 3)
        self.instructions = labelled(special, "Instructions", ttk.Entry(special, width=40), 4)
        ttk.Button(body, text="Place order", style="Accent.TButton", command=self.save).grid(
            row=row + 7, column=0, columnspan=3, sticky="we", pady=(10, 0))

    def load_customers(self, select=None):
        self.customers = {f"{c['full_name']} - {c['phone']}": c["customer_id"] for c in list_customers()}
        self.customer["values"] = list(self.customers)
        if select:
            self.customer.set(next(k for k, v in self.customers.items() if v == select))

    def new_customer(self):
        win, body = form_window(self.win, "New customer")
        name = labelled(body, "Full name", ttk.Entry(body, width=30), 0)
        phone = labelled(body, "Phone", ttk.Entry(body, width=30), 1)
        email = labelled(body, "Email (optional)", ttk.Entry(body, width=30), 2)

        def save():
            customer_id = run_action(add_customer, self.user, name.get(), phone.get(), email.get())
            if customer_id:
                win.destroy()
                self.load_customers(select=customer_id)

        ttk.Button(body, text="Save customer", style="Accent.TButton", command=save).grid(
            row=3, column=0, columnspan=2, sticky="we", pady=(8, 0))

    def add_line(self):
        product = self.products.get(self.product.get())
        if not product:
            messagebox.showwarning("Cannot add", "Please choose a product.", parent=self.win)
            return
        qty = run_action(parse_number, self.qty.get(), "Quantity", whole=True)
        if qty is None:
            return
        self.lines.append({"n": len(self.lines), "product_id": product["product_id"], "name": product["name"],
                           "qty": qty, "price": product["price"], "line_total": product["price"] * qty})
        self.qty.delete(0, "end")
        self.show_lines()

    def remove_line(self):
        n = selected_id(self.table)
        self.lines = [l for l in self.lines if l["n"] != n]
        self.show_lines()

    def show_lines(self):
        fill_table(self.table, self.lines, "n")
        self.total.config(text=f"Total: {sum((l['line_total'] for l in self.lines), Decimal(0)):.2f}")

    def save(self):
        hour, minute = map(int, self.collect_time.get().split(":"))
        collection_at = datetime.combine(self.collect_day.get_date(), time(hour, minute))
        special = None
        if self.is_special.instate(["selected"]):
            special = {"size": self.size.get(), "flavour": self.flavour.get(), "design_notes": self.design.get(),
                       "instructions": self.instructions.get()}
        customer_id = self.customers.get(self.customer.get()) if hasattr(self, "customer") else None
        result = run_action(create_order, self.user, customer_id, collection_at,
                            [(l["product_id"], l["qty"]) for l in self.lines], special)
        if result:
            messagebox.showinfo("Order placed", f"Order {result[1]} has been placed.")
            self.win.destroy()
            self.on_saved()


class OrdersTab(ttk.Frame):
    def __init__(self, parent, user):
        super().__init__(parent, padding=8)
        self.user = user
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="Search").pack(side="left")
        self.search = ttk.Entry(bar, width=20)
        self.search.pack(side="left", **PAD)
        self.search.bind("<KeyRelease>", lambda e: self.refresh())
        ttk.Label(bar, text="Status").pack(side="left")
        self.status = ttk.Combobox(bar, values=["Open", "All"] + STATUSES, state="readonly", width=18)
        self.status.set("Open")
        self.status.pack(side="left", **PAD)
        self.status.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Button(bar, text="New order", style="Accent.TButton",
                   command=lambda: OrderForm(self, user, self.refresh)).pack(side="right", **PAD)

        actions = ttk.Frame(self)
        actions.pack(fill="x", pady=(6, 0))
        ttk.Button(actions, text="Details", command=self.details).pack(side="left", **PAD)
        ttk.Button(actions, text="Next status", command=self.next_status).pack(side="left", **PAD)
        ttk.Button(actions, text="Confirm products prepared", command=self.prepared).pack(side="left", **PAD)
        if can(user, "cancel_order"):
            ttk.Button(actions, text="Cancel order", command=self.cancel).pack(side="left", **PAD)
        frame, self.table = make_table(self, ORDER_COLUMNS, height=18)
        frame.pack(fill="both", expand=True, pady=(6, 0))
        self.table.bind("<Double-1>", lambda e: self.details())
        self.refresh()

    def refresh(self):
        status = None if self.status.get() == "All" else self.status.get()
        rows = run_action(list_orders, status, self.search.get())
        if rows is not None:
            self.rows = {r["order_id"]: r for r in rows}
            fill_table(self.table, rows, "order_id", tag_for=status_tag)

    def selected(self):
        oid = selected_id(self.table)
        if oid is None:
            messagebox.showinfo("Orders", "Please select an order first.")
        return self.rows.get(oid)

    def details(self):
        order = self.selected()
        if order:
            show_order_details(self, order["order_id"])

    def next_status(self):
        order = self.selected()
        if not order:
            return
        options = [s for s in NEXT_STATUS[order["status"]] if s != "Cancelled"]
        if not options:
            messagebox.showinfo("Next status", f"This order is {order['status']} and cannot move on.")
            return
        new = options[0]
        if messagebox.askyesno("Next status", f"Change {order['order_ref']} from {order['status']} to {new}?"):
            if run_action(change_status, self.user, order["order_id"], new, success=f"Order is now {new}."):
                self.refresh()

    def prepared(self):
        order = self.selected()
        if order and run_action(confirm_preparation, self.user, order["order_id"],
                                success="Preparation confirmed. The products are set aside for this order."):
            self.refresh()

    def cancel(self):
        order = self.selected()
        if order and messagebox.askyesno("Cancel order", f"Cancel order {order['order_ref']}? This cannot be undone."):
            if run_action(change_status, self.user, order["order_id"], "Cancelled", success="Order cancelled."):
                self.refresh()
