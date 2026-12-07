"""Ingredients, suppliers, deliveries, batches, stock adjustments and stock warnings (FR-02)."""
import re
import tkinter as tk
from datetime import date, timedelta
from tkinter import messagebox, ttk

from auth import can, require
from db import ValidationError, audit, get_setting, next_code, parse_number, query, query_one, show_qty, transaction
from ui import PAD, date_picker, fill_table, form_window, labelled, make_table, run_action, selected_id

CODE_RE = re.compile(r"^[A-Z0-9-]{2,20}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
UNITS = ["kg", "g", "l", "ml", "pcs"]


# ---------- business rules ----------

def near_expiry_days():
    return int(get_setting("near_expiry_days", "3"))


def next_ingredient_code():
    return next_code("ingredients", "ingredient_code", "ING")


def batch_status(qty_remaining, expiry_date, today=None):
    today = today or date.today()
    if qty_remaining == 0:
        return "Used up"
    if expiry_date < today:
        return "Expired"
    if expiry_date <= today + timedelta(days=near_expiry_days()):
        return "Near expiry"
    return "OK"


def list_suppliers(include_inactive=True):
    rows = query("SELECT * FROM suppliers" + ("" if include_inactive else " WHERE is_active") + " ORDER BY name")
    for r in rows:
        r["status"] = "Active" if r["is_active"] else "Inactive"
    return rows


def save_supplier(user, supplier_id, name, contact, phone, email, address, is_active=True):
    require(user, "manage_suppliers")
    name, email = name.strip(), email.strip().lower()
    if not name:
        raise ValidationError("Please enter the supplier name.")
    if email and not EMAIL_RE.match(email):
        raise ValidationError("Please enter a valid email address, or leave it blank.")
    values = (name, contact.strip(), phone.strip(), email, address.strip(), is_active)
    with transaction() as cur:
        cur.execute("SELECT supplier_id FROM suppliers WHERE name = %s", (name,))
        clash = cur.fetchone()
        if clash and clash["supplier_id"] != supplier_id:
            raise ValidationError(f"A supplier called {name} already exists.")
        if supplier_id is None:
            cur.execute("INSERT INTO suppliers (name, contact_person, phone, email, address, is_active) "
                        "VALUES (%s,%s,%s,%s,%s,%s)", values)
            return cur.lastrowid
        cur.execute("UPDATE suppliers SET name=%s, contact_person=%s, phone=%s, email=%s, address=%s, is_active=%s "
                    "WHERE supplier_id=%s", values + (supplier_id,))
        return supplier_id


def list_ingredients(text=""):
    like = f"%{text.strip()}%"
    rows = query(
        "SELECT i.*, COALESCE(s.name, '') AS supplier, COALESCE((SELECT SUM(b.qty_remaining) FROM ingredient_batches "
        "b WHERE b.ingredient_id = i.ingredient_id AND b.expiry_date >= CURDATE()), 0) AS usable_qty FROM ingredients i "
        "LEFT JOIN suppliers s ON s.supplier_id = i.supplier_id "
        "WHERE i.name LIKE %s OR i.ingredient_code LIKE %s ORDER BY i.ingredient_code", (like, like))
    for r in rows:
        # expired stock cannot be used, so it must not hide that an ingredient needs reordering
        r["status"] = "Low stock - reorder" if r["usable_qty"] <= r["reorder_level"] else "OK"
    return rows


def save_ingredient(user, ingredient_id, code, name, unit, reorder_text, supplier_id):
    """Stock quantity is never typed in here: it only changes through deliveries, production and adjustments."""
    require(user, "manage_ingredients")
    code, name = code.strip().upper(), name.strip()
    if not CODE_RE.match(code):
        raise ValidationError("Ingredient code must be 2-20 capital letters, numbers or dashes (e.g. ING012).")
    if not name:
        raise ValidationError("Please enter the ingredient name.")
    if unit not in UNITS:
        raise ValidationError("Please choose a unit of measurement.")
    reorder = parse_number(reorder_text, "Reorder level", allow_zero=True)
    with transaction() as cur:
        cur.execute("SELECT ingredient_id FROM ingredients WHERE ingredient_code = %s", (code,))
        clash = cur.fetchone()
        if clash and clash["ingredient_id"] != ingredient_id:
            raise ValidationError(f"Ingredient code {code} is already used.")
        if ingredient_id is None:
            cur.execute("INSERT INTO ingredients (ingredient_code, name, unit, reorder_level, supplier_id) "
                        "VALUES (%s,%s,%s,%s,%s)", (code, name, unit, reorder, supplier_id))
            return cur.lastrowid
        cur.execute("UPDATE ingredients SET ingredient_code=%s, name=%s, unit=%s, reorder_level=%s, supplier_id=%s "
                    "WHERE ingredient_id=%s", (code, name, unit, reorder, supplier_id, ingredient_id))
        return ingredient_id


def record_delivery(user, supplier_id, delivery_date, reference, items):
    """Receive a delivery. items = [{ingredient_id, batch_number, qty, expiry_date}]. Returns delivery_id.

    Every line becomes a batch, raises the ingredient's stock and writes a stock movement,
    all in one transaction.
    """
    require(user, "receive_delivery")
    reference = reference.strip()
    if not supplier_id:
        raise ValidationError("Please choose the supplier.")
    if not query_one("SELECT 1 FROM suppliers WHERE supplier_id = %s AND is_active", (supplier_id,)):
        raise ValidationError("This supplier is inactive. Reactivate it before recording a delivery.")
    if not reference:
        raise ValidationError("Please enter the delivery note or invoice reference.")
    if delivery_date > date.today():
        raise ValidationError("The delivery date cannot be in the future.")
    if not items:
        raise ValidationError("Please add at least one ingredient to the delivery.")
    lines = []
    for item in items:
        batch_number = item["batch_number"].strip()
        if not item.get("ingredient_id") or not batch_number:
            raise ValidationError("Every delivery line needs an ingredient and a batch number.")
        if item["expiry_date"] <= delivery_date:
            raise ValidationError(f"Batch {batch_number}: the expiry date must be after the delivery date.")
        if item["expiry_date"] < date.today():
            raise ValidationError(f"Batch {batch_number} has already expired, so it cannot be added to stock.")
        lines.append((item["ingredient_id"], batch_number, parse_number(item["qty"], "Quantity"), item["expiry_date"]))

    with transaction() as cur:
        cur.execute("INSERT INTO ingredient_deliveries (supplier_id, delivery_date, reference, received_by) "
                    "VALUES (%s,%s,%s,%s)", (supplier_id, delivery_date, reference, user["user_id"]))
        delivery_id = cur.lastrowid
        for ingredient_id, batch_number, qty, expiry in lines:
            cur.execute("SELECT 1 FROM ingredient_batches WHERE ingredient_id=%s AND batch_number=%s",
                        (ingredient_id, batch_number))
            if cur.fetchone():
                raise ValidationError(f"Batch {batch_number} has already been received for this ingredient.")
            cur.execute("INSERT INTO ingredient_batches (ingredient_id, delivery_id, batch_number, qty_received, "
                        "qty_remaining, expiry_date) VALUES (%s,%s,%s,%s,%s,%s)",
                        (ingredient_id, delivery_id, batch_number, qty, qty, expiry))
            batch_id = cur.lastrowid
            cur.execute("UPDATE ingredients SET current_qty = current_qty + %s WHERE ingredient_id = %s",
                        (qty, ingredient_id))
            cur.execute("INSERT INTO stock_movements (ingredient_id, ingredient_batch_id, movement_type, quantity, "
                        "reason, user_id) VALUES (%s,%s,'delivery',%s,%s,%s)",
                        (ingredient_id, batch_id, qty, f"Delivery {reference}", user["user_id"]))
        return delivery_id


def adjust_stock(user, batch_id, change_text, reason):
    """Authorised correction of one batch (+ found, - spoiled/miscounted). Audited with user and time."""
    require(user, "adjust_stock")
    change = parse_number(change_text, "Adjustment", allow_negative=True)
    reason = reason.strip()
    if not reason:
        raise ValidationError("Please give a reason for the stock adjustment.")
    with transaction() as cur:
        cur.execute("SELECT b.*, i.name FROM ingredient_batches b JOIN ingredients i USING (ingredient_id) "
                    "WHERE b.batch_id = %s FOR UPDATE", (batch_id,))
        batch = cur.fetchone()
        if not batch:
            raise ValidationError("This batch no longer exists.")
        new_qty = batch["qty_remaining"] + change
        if new_qty < 0:
            raise ValidationError(f"Batch {batch['batch_number']} only has {show_qty(batch['qty_remaining'])} left.")
        if new_qty > batch["qty_received"]:
            raise ValidationError(f"Batch {batch['batch_number']} cannot hold more than the "
                                  f"{batch['qty_received']} originally received.")
        cur.execute("UPDATE ingredient_batches SET qty_remaining = %s WHERE batch_id = %s", (new_qty, batch_id))
        cur.execute("UPDATE ingredients SET current_qty = current_qty + %s WHERE ingredient_id = %s",
                    (change, batch["ingredient_id"]))
        cur.execute("INSERT INTO stock_movements (ingredient_id, ingredient_batch_id, movement_type, quantity, "
                    "reason, user_id) VALUES (%s,%s,'adjustment',%s,%s,%s)",
                    (batch["ingredient_id"], batch_id, change, reason[:255], user["user_id"]))
        audit(cur, user["user_id"], "stock_adjustment", "ingredient_batches", batch_id,
              f"{batch['name']} {batch['batch_number']}: {change:+} ({reason})")
    return True


def low_stock_warnings():
    """Ingredients whose usable (unexpired) stock has reached or fallen below their reorder level."""
    return query("SELECT * FROM (SELECT i.ingredient_id, i.ingredient_code, i.name, i.unit, i.current_qty, "
                 "i.reorder_level, COALESCE((SELECT SUM(b.qty_remaining) FROM ingredient_batches "
                 "b WHERE b.ingredient_id = i.ingredient_id AND b.expiry_date >= CURDATE()), 0) AS usable_qty FROM ingredients i) t "
                 "WHERE usable_qty <= reorder_level ORDER BY name")


def expiry_warnings():
    """Batches with stock left that are expired or expire within the near-expiry window."""
    rows = query(
        "SELECT b.batch_id, i.name, b.batch_number, b.qty_remaining, i.unit, b.expiry_date "
        "FROM ingredient_batches b JOIN ingredients i USING (ingredient_id) "
        "WHERE b.qty_remaining > 0 AND b.expiry_date <= %s ORDER BY b.expiry_date",
        (date.today() + timedelta(days=near_expiry_days()),))
    for r in rows:
        r["status"] = batch_status(r["qty_remaining"], r["expiry_date"])
    return rows


def list_batches(ingredient_id):
    rows = query("SELECT b.*, COALESCE(d.reference, '') AS delivery FROM ingredient_batches b "
                 "LEFT JOIN ingredient_deliveries d USING (delivery_id) WHERE b.ingredient_id = %s "
                 "ORDER BY b.expiry_date", (ingredient_id,))
    for r in rows:
        r["status"] = batch_status(r["qty_remaining"], r["expiry_date"])
    return rows


def list_deliveries(limit=100):
    return query("SELECT d.delivery_id, d.delivery_date, d.reference, s.name AS supplier, u.full_name AS received_by, "
                 "COUNT(b.batch_id) AS batch_count FROM ingredient_deliveries d JOIN suppliers s USING (supplier_id) "
                 "JOIN users u ON u.user_id = d.received_by LEFT JOIN ingredient_batches b USING (delivery_id) "
                 "GROUP BY d.delivery_id ORDER BY d.delivery_date DESC, d.delivery_id DESC LIMIT %s", (limit,))


def list_movements(ingredient_id=None, limit=300):
    sql = ("SELECT m.movement_id, m.created_at, i.name AS ingredient, COALESCE(b.batch_number, '') AS batch, "
           "m.movement_type, m.quantity, m.reason, u.full_name AS user FROM stock_movements m "
           "JOIN ingredients i ON i.ingredient_id = m.ingredient_id "
           "LEFT JOIN ingredient_batches b ON b.batch_id = m.ingredient_batch_id "
           "JOIN users u ON u.user_id = m.user_id")
    params = []
    if ingredient_id:
        sql += " WHERE m.ingredient_id = %s"
        params.append(ingredient_id)
    return query(sql + " ORDER BY m.movement_id DESC LIMIT %s", params + [limit])


# ---------- screen ----------

def status_tag(row):
    return {"Expired": "danger", "Near expiry": "warning", "Low stock - reorder": "warning",
            "Used up": "muted", "Inactive": "muted"}.get(row.get("status"))


class InventoryTab(ttk.Frame):
    def __init__(self, parent, user):
        super().__init__(parent, padding=8)
        self.user = user
        self.banner = ttk.Label(self, foreground="#a94442", font=("Helvetica", 11, "bold"))
        self.banner.pack(fill="x")
        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True, pady=(6, 0))
        self.sections = [IngredientsSection(tabs, self), WarningsSection(tabs, self), DeliveriesSection(tabs, self),
                         SuppliersSection(tabs, self), HistorySection(tabs, self)]
        for section in self.sections:
            tabs.add(section, text=section.title)
        self.refresh_all()

    def refresh_all(self):
        low = run_action(low_stock_warnings)
        expiring = run_action(expiry_warnings)
        if low is not None and expiring is not None:
            expired = sum(1 for r in expiring if r["status"] == "Expired")
            parts = []
            if low:
                parts.append(f"{len(low)} ingredient(s) at or below reorder level")
            if expired:
                parts.append(f"{expired} expired batch(es)")
            if len(expiring) - expired:
                parts.append(f"{len(expiring) - expired} batch(es) near expiry")
            self.banner.config(text=("Warning: " + ", ".join(parts) + " - see the Warnings tab.") if parts else "")
        for section in self.sections:
            section.refresh()


class IngredientsSection(ttk.Frame):
    title = "Ingredients"
    COLUMNS = [("ingredient_code", "Code", 70), ("name", "Ingredient", 170), ("unit", "Unit", 50),
               ("current_qty", "In stock", 80), ("usable_qty", "Usable", 80), ("reorder_level", "Reorder at", 80), ("supplier", "Supplier", 150),
               ("status", "Status", 140)]

    def __init__(self, parent, tab):
        super().__init__(parent, padding=6)
        self.tab, self.user = tab, tab.user
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="Search").pack(side="left")
        self.search = ttk.Entry(bar, width=24)
        self.search.pack(side="left", **PAD)
        self.search.bind("<KeyRelease>", lambda e: self.refresh())
        ttk.Button(bar, text="Batches / Adjust stock", command=self.open_batches).pack(side="right", **PAD)
        if can(self.user, "manage_ingredients"):
            ttk.Button(bar, text="Edit", command=self.edit).pack(side="right", **PAD)
            ttk.Button(bar, text="Add ingredient", command=lambda: self.open_form(None)).pack(side="right", **PAD)
        frame, self.table = make_table(self, self.COLUMNS, height=16)
        frame.pack(fill="both", expand=True, pady=(8, 0))
        self.table.bind("<Double-1>", lambda e: self.open_batches())

    def refresh(self):
        rows = run_action(list_ingredients, self.search.get())
        if rows is not None:
            self.rows = {r["ingredient_id"]: r for r in rows}
            fill_table(self.table, rows, "ingredient_id", tag_for=status_tag)

    def selected(self):
        iid = selected_id(self.table)
        if iid is None:
            messagebox.showinfo("Ingredients", "Please select an ingredient first.")
        return self.rows.get(iid)

    def edit(self):
        row = self.selected()
        if row:
            self.open_form(row)

    def open_form(self, ingredient):
        suppliers = {s["name"]: s["supplier_id"] for s in list_suppliers(include_inactive=False)}
        win, body = form_window(self, "Edit ingredient" if ingredient else "Add ingredient")
        code = labelled(body, "Ingredient code", ttk.Entry(body, width=28), 0)
        name = labelled(body, "Name", ttk.Entry(body, width=28), 1)
        unit = labelled(body, "Unit", ttk.Combobox(body, values=UNITS, state="readonly"), 2)
        reorder = labelled(body, "Reorder level", ttk.Entry(body, width=28), 3)
        supplier = labelled(body, "Supplier", ttk.Combobox(body, values=["(none)"] + list(suppliers), state="readonly"), 4)
        supplier.set("(none)")
        if ingredient:
            code.insert(0, ingredient["ingredient_code"])
            name.insert(0, ingredient["name"])
            unit.set(ingredient["unit"])
            reorder.insert(0, str(ingredient["reorder_level"]))
            supplier.set(ingredient["supplier"] or "(none)")
        else:
            code.insert(0, next_ingredient_code())

        def save():
            if run_action(save_ingredient, self.user, ingredient["ingredient_id"] if ingredient else None, code.get(),
                          name.get(), unit.get(), reorder.get(), suppliers.get(supplier.get()),
                          success="Ingredient saved."):
                win.destroy()
                self.tab.refresh_all()

        ttk.Button(body, text="Save", style="Accent.TButton", command=save).grid(
            row=5, column=0, columnspan=2, sticky="we", pady=(10, 0))

    def open_batches(self):
        ingredient = self.selected()
        if not ingredient:
            return
        win, body = form_window(self, f"Batches - {ingredient['name']} ({ingredient['unit']})")
        cols = [("batch_number", "Batch", 110), ("delivery", "Delivery", 100), ("qty_received", "Received", 80),
                ("qty_remaining", "Remaining", 80), ("expiry_date", "Expiry", 90), ("status", "Status", 90)]
        frame, table = make_table(body, cols, height=8)
        frame.grid(row=0, column=0, columnspan=2, sticky="nsew")

        def reload():
            fill_table(table, list_batches(ingredient["ingredient_id"]), "batch_id", tag_for=status_tag)
        reload()

        if not can(self.user, "adjust_stock"):
            return
        ttk.Label(body, text="Adjust selected batch (use - to remove, e.g. -2)", style="Heading.TLabel").grid(
            row=1, column=0, columnspan=2, sticky="w", pady=(10, 0))
        change = labelled(body, "Change", ttk.Entry(body, width=20), 2)
        reason = labelled(body, "Reason", ttk.Entry(body, width=40), 3)

        def save():
            batch_id = selected_id(table)
            if batch_id is None:
                messagebox.showinfo("Adjust stock", "Please select a batch first.", parent=win)
                return
            if run_action(adjust_stock, self.user, batch_id, change.get(), reason.get(), success="Stock adjusted."):
                change.delete(0, "end")
                reason.delete(0, "end")
                reload()
                self.tab.refresh_all()

        ttk.Button(body, text="Save adjustment", style="Accent.TButton", command=save).grid(
            row=4, column=0, columnspan=2, sticky="we", pady=(8, 0))


class WarningsSection(ttk.Frame):
    title = "Warnings"

    def __init__(self, parent, tab):
        super().__init__(parent, padding=6)
        ttk.Label(self, text="At or below reorder level", style="Heading.TLabel").pack(anchor="w")
        frame, self.low = make_table(self, [("ingredient_code", "Code", 70), ("name", "Ingredient", 200),
                                            ("current_qty", "In stock", 90), ("reorder_level", "Reorder at", 90),
                                            ("unit", "Unit", 60)], height=6)
        frame.pack(fill="both", expand=True, pady=(4, 10))
        ttk.Label(self, text="Expired or near expiry", style="Heading.TLabel").pack(anchor="w")
        frame, self.expiry = make_table(self, [("name", "Ingredient", 200), ("batch_number", "Batch", 110),
                                               ("qty_remaining", "Remaining", 90), ("unit", "Unit", 60),
                                               ("expiry_date", "Expiry", 100), ("status", "Status", 100)], height=6)
        frame.pack(fill="both", expand=True, pady=(4, 0))

    def refresh(self):
        low, expiring = run_action(low_stock_warnings), run_action(expiry_warnings)
        if low is not None:
            fill_table(self.low, low, "ingredient_id", tag_for=lambda r: "warning")
        if expiring is not None:
            fill_table(self.expiry, expiring, "batch_id", tag_for=status_tag)


class DeliveriesSection(ttk.Frame):
    title = "Deliveries"

    def __init__(self, parent, tab):
        super().__init__(parent, padding=6)
        self.tab, self.user = tab, tab.user
        self.lines = []
        if can(self.user, "receive_delivery"):
            self.build_form()
        ttk.Label(self, text="Recent deliveries", style="Heading.TLabel").pack(anchor="w", pady=(10, 0))
        frame, self.history = make_table(self, [("delivery_date", "Date", 90), ("reference", "Reference", 120),
                                                ("supplier", "Supplier", 180), ("batch_count", "Batches", 70),
                                                ("received_by", "Received by", 150)], height=7)
        frame.pack(fill="both", expand=True, pady=(4, 0))

    def build_form(self):
        form = ttk.LabelFrame(self, text="Record a delivery", padding=8)
        form.pack(fill="x")
        self.supplier = ttk.Combobox(form, state="readonly", width=21)
        self.delivery_date = date_picker(form)
        self.reference = ttk.Entry(form, width=12)
        for col, (text, widget) in enumerate([("Supplier", self.supplier), ("Date", self.delivery_date),
                                              ("Reference", self.reference)]):
            ttk.Label(form, text=text).grid(row=0, column=col * 2, sticky="w", **PAD)
            widget.grid(row=0, column=col * 2 + 1, sticky="w", **PAD)

        self.ingredient = ttk.Combobox(form, state="readonly", width=21)
        self.batch = ttk.Entry(form, width=14)
        self.qty = ttk.Entry(form, width=10)
        self.expiry = date_picker(form, date.today() + timedelta(days=30))
        for col, (text, widget) in enumerate([("Ingredient", self.ingredient), ("Batch no.", self.batch),
                                              ("Quantity", self.qty), ("Expiry", self.expiry)]):
            ttk.Label(form, text=text).grid(row=1, column=col * 2, sticky="w", **PAD)
            widget.grid(row=1, column=col * 2 + 1, sticky="w", **PAD)
        ttk.Button(form, text="Add line", command=self.add_line).grid(row=1, column=8, **PAD)

        frame, self.line_table = make_table(form, [("ingredient", "Ingredient", 200), ("batch_number", "Batch", 120),
                                                   ("qty", "Quantity", 90), ("expiry_date", "Expiry", 100)], height=4)
        frame.grid(row=2, column=0, columnspan=9, sticky="we", pady=(6, 0))
        buttons = ttk.Frame(form)
        buttons.grid(row=3, column=0, columnspan=9, sticky="e", pady=(6, 0))
        ttk.Button(buttons, text="Remove line", command=self.remove_line).pack(side="left", **PAD)
        ttk.Button(buttons, text="Save delivery", style="Accent.TButton", command=self.save).pack(side="left", **PAD)

    def refresh(self):
        if hasattr(self, "supplier"):
            self.suppliers = {s["name"]: s["supplier_id"] for s in list_suppliers(include_inactive=False)}
            self.ingredients = {f"{i['name']} ({i['unit']})": i["ingredient_id"] for i in list_ingredients()}
            self.supplier["values"] = list(self.suppliers)
            self.ingredient["values"] = list(self.ingredients)
        rows = run_action(list_deliveries)
        if rows is not None:
            fill_table(self.history, rows, "delivery_id")

    def add_line(self):
        if not self.ingredient.get() or not self.batch.get().strip() or not self.qty.get().strip():
            messagebox.showwarning("Cannot add", "Choose an ingredient and enter a batch number and quantity.")
            return
        self.lines.append({"ingredient": self.ingredient.get(), "ingredient_id": self.ingredients[self.ingredient.get()],
                           "batch_number": self.batch.get(), "qty": self.qty.get(),
                           "expiry_date": self.expiry.get_date()})
        self.batch.delete(0, "end")
        self.qty.delete(0, "end")
        self.show_lines()

    def remove_line(self):
        sel = self.line_table.selection()
        if sel:
            del self.lines[int(sel[0])]
            self.show_lines()

    def show_lines(self):
        fill_table(self.line_table, [dict(line, n=n) for n, line in enumerate(self.lines)], "n")

    def save(self):
        if run_action(record_delivery, self.user, self.suppliers.get(self.supplier.get()),
                      self.delivery_date.get_date(), self.reference.get(), self.lines,
                      success="Delivery recorded and stock updated."):
            self.lines = []
            self.show_lines()
            self.reference.delete(0, "end")
            self.tab.refresh_all()


class SuppliersSection(ttk.Frame):
    title = "Suppliers"
    COLUMNS = [("name", "Supplier", 180), ("contact_person", "Contact", 140), ("phone", "Phone", 120),
               ("email", "Email", 200), ("address", "Address", 140), ("status", "Status", 70)]

    def __init__(self, parent, tab):
        super().__init__(parent, padding=6)
        self.tab, self.user = tab, tab.user
        if can(self.user, "manage_suppliers"):
            bar = ttk.Frame(self)
            bar.pack(fill="x")
            ttk.Button(bar, text="Edit", command=self.edit).pack(side="right", **PAD)
            ttk.Button(bar, text="Add supplier", command=lambda: self.open_form(None)).pack(side="right", **PAD)
        frame, self.table = make_table(self, self.COLUMNS, height=16)
        frame.pack(fill="both", expand=True, pady=(8, 0))

    def refresh(self):
        rows = run_action(list_suppliers)
        if rows is not None:
            self.rows = {r["supplier_id"]: r for r in rows}
            fill_table(self.table, rows, "supplier_id", tag_for=status_tag)

    def edit(self):
        sid = selected_id(self.table)
        if sid is None:
            messagebox.showinfo("Suppliers", "Please select a supplier first.")
            return
        self.open_form(self.rows[sid])

    def open_form(self, supplier):
        win, body = form_window(self, "Edit supplier" if supplier else "Add supplier")
        entries = {}
        for row, (key, label) in enumerate([("name", "Name"), ("contact_person", "Contact person"),
                                            ("phone", "Phone"), ("email", "Email"), ("address", "Address")]):
            entries[key] = labelled(body, label, ttk.Entry(body, width=32), row)
            if supplier:
                entries[key].insert(0, supplier[key])
        active = tk.BooleanVar(value=supplier["is_active"] if supplier else True)
        ttk.Checkbutton(body, text="Active supplier", variable=active).grid(row=5, column=1, sticky="w", **PAD)

        def save():
            v = {k: e.get() for k, e in entries.items()}
            if run_action(save_supplier, self.user, supplier["supplier_id"] if supplier else None, v["name"],
                          v["contact_person"], v["phone"], v["email"], v["address"], active.get(),
                          success="Supplier saved."):
                win.destroy()
                self.tab.refresh_all()

        ttk.Button(body, text="Save", style="Accent.TButton", command=save).grid(
            row=6, column=0, columnspan=2, sticky="we", pady=(10, 0))


class HistorySection(ttk.Frame):
    title = "Stock history"
    COLUMNS = [("created_at", "When", 140), ("ingredient", "Ingredient", 150), ("batch", "Batch", 100),
               ("movement_type", "Type", 110), ("quantity", "Change", 80), ("reason", "Reason", 220),
               ("user", "By", 130)]

    def __init__(self, parent, tab):
        super().__init__(parent, padding=6)
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="Ingredient").pack(side="left")
        self.filter = ttk.Combobox(bar, state="readonly", width=28)
        self.filter.pack(side="left", **PAD)
        self.filter.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        frame, self.table = make_table(self, self.COLUMNS, height=16)
        frame.pack(fill="both", expand=True, pady=(8, 0))

    def refresh(self):
        self.ingredients = {"All": None} | {i["name"]: i["ingredient_id"] for i in list_ingredients()}
        self.filter["values"] = list(self.ingredients)
        if not self.filter.get():
            self.filter.set("All")
        rows = run_action(list_movements, self.ingredients.get(self.filter.get()))
        if rows is not None:
            fill_table(self.table, rows, "movement_id")
