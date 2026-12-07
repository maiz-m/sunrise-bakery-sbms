"""Production planning, recipes and batch recording (FR-03, FR-04, TC-01)."""
from datetime import date
from decimal import ROUND_UP, Decimal, InvalidOperation
from tkinter import messagebox, ttk

from auth import can, require
from db import ValidationError, parse_number, query, query_one, show_qty, transaction
from ui import PAD, date_picker, fill_table, form_window, labelled, make_table, run_action, selected_id

STATUSES = ["Planned", "Completed", "Cancelled"]


# ---------- business rules ----------

def active_recipe(product_id):
    return query_one("SELECT * FROM recipes WHERE product_id = %s AND is_active ORDER BY recipe_id DESC LIMIT 1",
                     (product_id,))


def recipe_lines(recipe_id):
    return query("SELECT ri.ingredient_id, i.name, i.unit, ri.quantity FROM recipe_ingredients ri "
                 "JOIN ingredients i USING (ingredient_id) WHERE ri.recipe_id = %s ORDER BY i.name", (recipe_id,))


def usable_stock(cur=None):
    """Stock per ingredient that can be used today: batches not yet expired. Expired stock never counts."""
    sql = ("SELECT ingredient_id, SUM(qty_remaining) AS qty FROM ingredient_batches "
           "WHERE qty_remaining > 0 AND expiry_date >= CURDATE() GROUP BY ingredient_id")
    if cur:
        cur.execute(sql)
        rows = cur.fetchall()
    else:
        rows = query(sql)
    return {r["ingredient_id"]: r["qty"] for r in rows}


def requirements(recipe_id, planned_qty, usage=None):
    """Ingredients needed for planned_qty from a recipe, with usable stock and any shortfall.

    usage = {ingredient_id: qty_text} replaces the recipe estimate with what staff actually used.
    """
    recipe = query_one("SELECT standard_yield FROM recipes WHERE recipe_id = %s", (recipe_id,))
    stock = usable_stock()
    rows = []
    for line in recipe_lines(recipe_id):
        estimate = (line["quantity"] * planned_qty / recipe["standard_yield"]).quantize(Decimal("0.001"), ROUND_UP)
        needed = estimate
        if usage and usage.get(line["ingredient_id"]) is not None:
            needed = parse_number(usage[line["ingredient_id"]], f"{line['name']} used", allow_zero=True)
        available = stock.get(line["ingredient_id"], Decimal(0))
        shortfall = max(needed - available, Decimal(0))
        rows.append({**line, "estimate": estimate, "needed": needed, "available": available, "shortfall": shortfall,
                     "status": f"Short by {shortfall} {line['unit']}" if shortfall else "OK"})
    return rows


def estimate_for_product(product_id, planned_text):
    planned = parse_number(planned_text, "Planned quantity", whole=True)
    recipe = active_recipe(product_id)
    if not recipe:
        raise ValidationError("This product has no recipe yet. Add one in the Recipes tab first.")
    return requirements(recipe["recipe_id"], planned)


def shortage_message(rows):
    return "\n".join(f"- {r['name']}: need {show_qty(r['needed'])} {r['unit']}, only {show_qty(r['available'])} usable"
                     for r in rows if r["shortfall"])


def production_staff():
    return query("SELECT user_id, full_name FROM users WHERE is_active AND role IN ('production','manager') "
                 "ORDER BY full_name")


def plannable_products():
    return query("SELECT p.product_id, p.product_code, p.name FROM products p WHERE p.is_active AND EXISTS "
                 "(SELECT 1 FROM recipes r WHERE r.product_id = p.product_id AND r.is_active) ORDER BY p.product_code")


def plan_batch(user, product_id, production_date, planned_text, staff_id, notes=""):
    """Add a batch to the plan. Returns (production_id, requirement rows) so the screen can warn about shortages.

    Planning is allowed even when stock is short (stock may arrive before the day); finalising is not.
    """
    require(user, "plan_production")
    if not product_id:
        raise ValidationError("Please choose a product.")
    if not staff_id:
        raise ValidationError("Please choose the responsible staff member.")
    if production_date < date.today():
        raise ValidationError("You cannot plan production for a date that has already passed.")
    planned = parse_number(planned_text, "Planned quantity", whole=True)
    product = query_one("SELECT is_active FROM products WHERE product_id = %s", (product_id,))
    if not product or not product["is_active"]:
        raise ValidationError("Only active products can be planned.")
    recipe = active_recipe(product_id)
    if not recipe:
        raise ValidationError("This product has no recipe yet. Add one in the Recipes tab first.")
    if not query_one("SELECT 1 FROM users WHERE user_id = %s AND is_active AND role IN ('production','manager')",
                     (staff_id,)):
        raise ValidationError("The responsible person must be an active production staff member or manager.")
    with transaction() as cur:
        cur.execute("INSERT INTO production_batches (product_id, recipe_id, production_date, planned_qty, staff_id, "
                    "notes, created_by) VALUES (%s,%s,%s,%s,%s,%s,%s)",
                    (product_id, recipe["recipe_id"], production_date, planned, staff_id, notes.strip()[:255],
                     user["user_id"]))
        production_id = cur.lastrowid
    return production_id, requirements(recipe["recipe_id"], planned)


def get_batch(production_id):
    return query_one("SELECT b.*, p.name AS product, p.product_code FROM production_batches b "
                     "JOIN products p USING (product_id) WHERE b.production_id = %s", (production_id,))


def complete_batch(user, production_id, actual_text, waste_text, usage=None, notes=""):
    """Finalise a planned batch: use ingredients (earliest expiry first), add saleable output to product stock.

    Refuses to finalise if any ingredient lacks usable stock (TC-01). The stock check runs inside
    the same transaction as the update, with the batches locked, so two people cannot use the same stock.
    """
    require(user, "record_production")
    actual = parse_number(actual_text, "Actual quantity produced", whole=True, allow_zero=True)
    waste = parse_number(waste_text, "Wasted / damaged quantity", whole=True, allow_zero=True)
    if waste > actual:
        raise ValidationError("Wasted quantity cannot be more than the quantity produced.")

    with transaction() as cur:
        cur.execute("SELECT * FROM production_batches WHERE production_id = %s FOR UPDATE", (production_id,))
        batch = cur.fetchone()
        if not batch:
            raise ValidationError("This production batch no longer exists.")
        if batch["status"] != "Planned":
            raise ValidationError(f"This batch is already {batch['status'].lower()}.")

        # lock every usable ingredient batch, earliest expiry first, before checking quantities
        lines = requirements(batch["recipe_id"], batch["planned_qty"], usage)
        stock_batches = {}
        for line in lines:
            cur.execute("SELECT batch_id, qty_remaining FROM ingredient_batches WHERE ingredient_id = %s "
                        "AND qty_remaining > 0 AND expiry_date >= CURDATE() ORDER BY expiry_date, batch_id FOR UPDATE",
                        (line["ingredient_id"],))
            stock_batches[line["ingredient_id"]] = cur.fetchall()
            line["available"] = sum((b["qty_remaining"] for b in stock_batches[line["ingredient_id"]]), Decimal(0))
            line["shortfall"] = max(line["needed"] - line["available"], Decimal(0))
        if any(line["shortfall"] for line in lines):
            raise ValidationError("This batch cannot be finalised because there is not enough usable stock:\n"
                                  + shortage_message(lines))

        for line in lines:
            remaining = line["needed"]
            for stock in stock_batches[line["ingredient_id"]]:
                if remaining <= 0:
                    break
                take = min(remaining, stock["qty_remaining"])
                remaining -= take
                cur.execute("UPDATE ingredient_batches SET qty_remaining = qty_remaining - %s WHERE batch_id = %s",
                            (take, stock["batch_id"]))
                cur.execute("INSERT INTO production_ingredient_usage (production_id, ingredient_id, ingredient_batch_id,"
                            " quantity_used) VALUES (%s,%s,%s,%s)",
                            (production_id, line["ingredient_id"], stock["batch_id"], take))
                cur.execute("INSERT INTO stock_movements (ingredient_id, ingredient_batch_id, movement_type, quantity, "
                            "reason, user_id) VALUES (%s,%s,'production_use',%s,%s,%s)",
                            (line["ingredient_id"], stock["batch_id"], -take, f"Production batch #{production_id}",
                             user["user_id"]))
            if line["needed"]:
                cur.execute("UPDATE ingredients SET current_qty = current_qty - %s WHERE ingredient_id = %s",
                            (line["needed"], line["ingredient_id"]))

        cur.execute("UPDATE products SET stock_qty = stock_qty + %s WHERE product_id = %s",
                    (actual - waste, batch["product_id"]))
        for kind, qty in (("production_output", actual), ("waste", -waste)):
            if qty:
                cur.execute("INSERT INTO stock_movements (product_id, movement_type, quantity, reason, user_id) "
                            "VALUES (%s,%s,%s,%s,%s)",
                            (batch["product_id"], kind, qty, f"Production batch #{production_id}", user["user_id"]))
        note = " | ".join(n for n in (batch["notes"], notes.strip()) if n)[:255]
        cur.execute("UPDATE production_batches SET actual_qty=%s, waste_qty=%s, status='Completed', "
                    "completed_at=NOW(), notes=%s WHERE production_id=%s", (actual, waste, note, production_id))
    return True


def cancel_batch(user, production_id):
    require(user, "plan_production")
    with transaction() as cur:
        cur.execute("UPDATE production_batches SET status='Cancelled' WHERE production_id=%s AND status='Planned'",
                    (production_id,))
        if cur.rowcount == 0:
            raise ValidationError("Only planned batches can be cancelled.")
    return True


def list_production(production_date=None, status=None):
    sql = ("SELECT b.production_id, b.production_date, p.product_code, p.name AS product, b.planned_qty, "
           "b.actual_qty, b.waste_qty, u.full_name AS staff, b.status, b.notes FROM production_batches b "
           "JOIN products p USING (product_id) JOIN users u ON u.user_id = b.staff_id WHERE 1=1")
    params = []
    if production_date:
        sql += " AND b.production_date = %s"
        params.append(production_date)
    if status:
        sql += " AND b.status = %s"
        params.append(status)
    rows = query(sql + " ORDER BY b.production_date, b.production_id", params)
    for r in rows:
        if r["status"] != "Completed":
            r["waste_qty"] = None
    return rows


def batch_usage(production_id):
    return query("SELECT u.usage_id, i.name AS ingredient, b.batch_number, u.quantity_used, i.unit "
                 "FROM production_ingredient_usage u JOIN ingredients i USING (ingredient_id) "
                 "JOIN ingredient_batches b ON b.batch_id = u.ingredient_batch_id "
                 "WHERE u.production_id = %s ORDER BY i.name", (production_id,))


def save_recipe(user, product_id, yield_text, lines):
    """Save a new recipe version (old versions are kept for past batches). lines = [(ingredient_id, qty_text)]."""
    require(user, "plan_production")
    if not product_id:
        raise ValidationError("Please choose a product.")
    standard_yield = parse_number(yield_text, "Standard yield", whole=True)
    if not lines:
        raise ValidationError("A recipe needs at least one ingredient.")
    ids = [ingredient_id for ingredient_id, _ in lines]
    if len(ids) != len(set(ids)):
        raise ValidationError("Each ingredient can only appear once in a recipe.")
    parsed = [(ingredient_id, parse_number(qty, "Ingredient quantity")) for ingredient_id, qty in lines]
    with transaction() as cur:
        cur.execute("UPDATE recipes SET is_active = FALSE WHERE product_id = %s", (product_id,))
        cur.execute("INSERT INTO recipes (product_id, standard_yield) VALUES (%s,%s)", (product_id, standard_yield))
        recipe_id = cur.lastrowid
        cur.executemany("INSERT INTO recipe_ingredients (recipe_id, ingredient_id, quantity) VALUES (%s,%s,%s)",
                        [(recipe_id, ingredient_id, qty) for ingredient_id, qty in parsed])
    return recipe_id


# ---------- screen ----------

def requirement_tag(row):
    return "danger" if row["shortfall"] else None


class ProductionTab(ttk.Frame):
    def __init__(self, parent, user):
        super().__init__(parent, padding=8)
        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True)
        self.plan = PlanSection(tabs, user)
        self.recipes = RecipesSection(tabs, user, on_change=self.plan.reload_choices)
        tabs.add(self.plan, text="Production plan")
        tabs.add(self.recipes, text="Recipes")


class PlanSection(ttk.Frame):
    COLUMNS = [("product_code", "Code", 70), ("product", "Product", 190), ("planned_qty", "Planned", 70),
               ("actual_qty", "Actual", 70), ("waste_qty", "Waste", 60), ("staff", "Responsible", 140),
               ("status", "Status", 90), ("notes", "Notes", 200)]
    REQ_COLUMNS = [("name", "Ingredient", 170), ("needed", "Needed", 80), ("available", "Usable stock", 100),
                   ("unit", "Unit", 50), ("status", "Status", 160)]

    def __init__(self, parent, user):
        super().__init__(parent, padding=6)
        self.user = user
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="Date").pack(side="left")
        self.day = date_picker(bar)
        self.day.pack(side="left", **PAD)
        self.day.bind("<<DateEntrySelected>>", lambda e: self.refresh())
        ttk.Label(bar, text="Status").pack(side="left")
        self.status = ttk.Combobox(bar, values=["All"] + STATUSES, state="readonly", width=11)
        self.status.set("All")
        self.status.pack(side="left", **PAD)
        self.status.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Button(bar, text="View ingredient usage", command=self.show_usage).pack(side="right", **PAD)
        if can(user, "plan_production"):
            ttk.Button(bar, text="Cancel batch", command=self.cancel).pack(side="right", **PAD)
        if can(user, "record_production"):
            ttk.Button(bar, text="Record completion", style="Accent.TButton", command=self.open_completion).pack(
                side="right", **PAD)

        if can(user, "plan_production"):
            self.build_plan_form()
        ttk.Label(self, text="Batches for the selected date", style="Heading.TLabel").pack(anchor="w", pady=(8, 0))
        frame, self.table = make_table(self, self.COLUMNS, height=10)
        frame.pack(fill="both", expand=True, pady=(4, 0))
        self.table.bind("<Double-1>", lambda e: self.open_completion() if can(user, "record_production") else None)
        self.refresh()

    def build_plan_form(self):
        form = ttk.LabelFrame(self, text="Add to the plan for the selected date", padding=8)
        form.pack(fill="x", pady=(8, 0))
        self.product = ttk.Combobox(form, state="readonly", width=26)
        self.qty = ttk.Entry(form, width=8)
        self.staff = ttk.Combobox(form, state="readonly", width=15)
        for col, (text, widget) in enumerate([("Product", self.product), ("Target qty", self.qty),
                                              ("Responsible", self.staff)]):
            ttk.Label(form, text=text).grid(row=0, column=col * 2, sticky="w", **PAD)
            widget.grid(row=0, column=col * 2 + 1, sticky="w", **PAD)
        ttk.Button(form, text="Check ingredients", command=self.check).grid(row=0, column=6, **PAD)
        ttk.Button(form, text="Add to plan", style="Accent.TButton", command=self.add).grid(row=0, column=7, **PAD)
        frame, self.req_table = make_table(form, self.REQ_COLUMNS, height=5)
        frame.grid(row=1, column=0, columnspan=8, sticky="we", pady=(6, 0))
        self.req_note = ttk.Label(form, foreground="#a94442")
        self.req_note.grid(row=2, column=0, columnspan=8, sticky="w")
        self.reload_choices()

    def reload_choices(self):
        if not hasattr(self, "product"):
            return
        self.products = {f"{p['product_code']} - {p['name']}": p["product_id"] for p in plannable_products()}
        self.staff_ids = {s["full_name"]: s["user_id"] for s in production_staff()}
        self.product["values"] = list(self.products)
        self.staff["values"] = list(self.staff_ids)

    def check(self):
        if not self.product.get():
            messagebox.showinfo("Check ingredients", "Please choose a product first.")
            return
        rows = run_action(estimate_for_product, self.products[self.product.get()], self.qty.get())
        if rows is not None:
            self.show_requirements(rows)

    def show_requirements(self, rows):
        fill_table(self.req_table, rows, "ingredient_id", tag_for=requirement_tag)
        short = [r for r in rows if r["shortfall"]]
        self.req_note.config(text=f"Warning: not enough usable stock for {len(short)} ingredient(s). The batch can be "
                                  "planned, but it cannot be finalised until stock is received." if short else "")

    def add(self):
        result = run_action(plan_batch, self.user, self.products.get(self.product.get()), self.day.get_date(),
                            self.qty.get(), self.staff_ids.get(self.staff.get()))
        if result:
            production_id, rows = result
            self.show_requirements(rows)
            short = [r for r in rows if r["shortfall"]]
            if short:
                messagebox.showwarning("Added with a stock warning",
                                       "The batch was added to the plan, but stock is insufficient:\n"
                                       + shortage_message(short))
            else:
                messagebox.showinfo("Done", "Batch added to the plan.")
            self.qty.delete(0, "end")
            self.refresh()

    def refresh(self):
        rows = run_action(list_production, self.day.get_date(),
                          None if self.status.get() == "All" else self.status.get())
        if rows is not None:
            fill_table(self.table, rows, "production_id",
                       tag_for=lambda r: "muted" if r["status"] == "Cancelled" else None)

    def selected_batch(self):
        pid = selected_id(self.table)
        if pid is None:
            messagebox.showinfo("Production", "Please select a batch first.")
            return None
        return get_batch(pid)

    def cancel(self):
        batch = self.selected_batch()
        if batch and messagebox.askyesno("Cancel batch", f"Cancel the planned batch of {batch['product']}?"):
            if run_action(cancel_batch, self.user, batch["production_id"], success="Batch cancelled."):
                self.refresh()

    def show_usage(self):
        batch = self.selected_batch()
        if not batch:
            return
        win, body = form_window(self, f"Ingredients used - {batch['product']} (batch #{batch['production_id']})")
        frame, table = make_table(body, [("ingredient", "Ingredient", 170), ("batch_number", "Ingredient batch", 120),
                                         ("quantity_used", "Used", 80), ("unit", "Unit", 50)], height=8)
        frame.grid(row=0, column=0, sticky="nsew")
        rows = batch_usage(batch["production_id"])
        fill_table(table, rows, "usage_id")
        if not rows:
            ttk.Label(body, text="Nothing has been used yet - the batch is not completed.").grid(row=1, column=0, **PAD)

    def open_completion(self):
        batch = self.selected_batch()
        if not batch:
            return
        if batch["status"] != "Planned":
            messagebox.showinfo("Record completion", f"This batch is already {batch['status'].lower()}.")
            return
        win, body = form_window(self, f"Record completion - {batch['product']}")
        ttk.Label(body, text=f"Planned: {batch['planned_qty']} on {batch['production_date']}",
                  style="Heading.TLabel").grid(row=0, column=0, columnspan=5, sticky="w")
        ttk.Label(body, text="Ingredient usage (pre-filled from the recipe - change it if you used a different "
                             "amount)", style="Muted.TLabel").grid(row=1, column=0, columnspan=5, sticky="w", **PAD)
        for col, heading in enumerate(["Ingredient", "Recipe estimate", "Usable stock", "Used", "Status"]):
            ttk.Label(body, text=heading, font=("Helvetica", 11, "bold")).grid(row=2, column=col, sticky="w", **PAD)
        usage_entries = {}
        warning = ttk.Label(body, foreground="#a94442")
        lines = requirements(batch["recipe_id"], batch["planned_qty"])
        for row, line in enumerate(lines, start=3):
            ttk.Label(body, text=f"{line['name']} ({line['unit']})").grid(row=row, column=0, sticky="w", **PAD)
            ttk.Label(body, text=show_qty(line["estimate"])).grid(row=row, column=1, sticky="w", **PAD)
            ttk.Label(body, text=show_qty(line["available"])).grid(row=row, column=2, sticky="w", **PAD)
            entry = ttk.Entry(body, width=10)
            entry.insert(0, show_qty(line["estimate"]))
            entry.grid(row=row, column=3, sticky="w", **PAD)
            usage_entries[line["ingredient_id"]] = entry
            status = ttk.Label(body)
            status.grid(row=row, column=4, sticky="w", **PAD)

            def show_status(event=None, entry=entry, status=status, line=line):
                """Re-check as staff type, so a used amount above usable stock is flagged before Finalise."""
                try:
                    short = Decimal(entry.get().strip()) - line["available"]
                except (InvalidOperation, ValueError):
                    status.config(text="Enter a number", foreground="#a94442")
                    return
                status.config(text=f"Short by {show_qty(short)} {line['unit']}" if short > 0 else "OK",
                              foreground="#a94442" if short > 0 else "#2e7d32")
            entry.bind("<KeyRelease>", show_status)
            entry.bind("<FocusOut>", show_status)
            show_status()
        row = len(lines) + 3
        if any(line["shortfall"] for line in lines):
            warning.config(text="Warning: stock is insufficient. This batch cannot be finalised until more stock is "
                                "received or the usage is corrected.")
        warning.grid(row=row, column=0, columnspan=5, sticky="w", **PAD)
        actual = labelled(body, "Actual quantity produced", ttk.Entry(body, width=10), row + 1)
        actual.insert(0, str(batch["planned_qty"]))
        waste = labelled(body, "Wasted / damaged", ttk.Entry(body, width=10), row + 2)
        waste.insert(0, "0")
        notes = labelled(body, "Notes", ttk.Entry(body, width=40), row + 3)

        def finalise():
            usage = {iid: e.get() for iid, e in usage_entries.items()}
            if run_action(complete_batch, self.user, batch["production_id"], actual.get(), waste.get(), usage,
                          notes.get(), success="Batch completed. Ingredient and product stock updated."):
                win.destroy()
                self.refresh()

        ttk.Button(body, text="Finalise batch", style="Accent.TButton", command=finalise).grid(
            row=row + 4, column=0, columnspan=5, sticky="we", pady=(10, 0))


class RecipesSection(ttk.Frame):
    def __init__(self, parent, user, on_change):
        super().__init__(parent, padding=6)
        self.user, self.on_change = user, on_change
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="Product").pack(side="left")
        self.product = ttk.Combobox(bar, state="readonly", width=34)
        self.product.pack(side="left", **PAD)
        self.product.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        if can(user, "plan_production"):
            ttk.Button(bar, text="Edit recipe", command=self.open_editor).pack(side="right", **PAD)
        self.info = ttk.Label(self, style="Heading.TLabel")
        self.info.pack(anchor="w", pady=(8, 0))
        frame, self.table = make_table(self, [("name", "Ingredient", 200), ("quantity", "Quantity", 100),
                                              ("unit", "Unit", 60)], height=12)
        frame.pack(fill="both", expand=True, pady=(4, 0))
        self.products = {f"{p['product_code']} - {p['name']}": p["product_id"]
                         for p in query("SELECT product_id, product_code, name FROM products WHERE is_active "
                                        "ORDER BY product_code")}
        self.product["values"] = list(self.products)

    def refresh(self):
        recipe = active_recipe(self.products[self.product.get()]) if self.product.get() else None
        if recipe:
            self.info.config(text=f"Makes {recipe['standard_yield']} - ingredients for one standard batch:")
            fill_table(self.table, recipe_lines(recipe["recipe_id"]), "ingredient_id")
        else:
            self.info.config(text="No recipe yet." if self.product.get() else "Choose a product to see its recipe.")
            fill_table(self.table, [], "ingredient_id")

    def open_editor(self):
        if not self.product.get():
            messagebox.showinfo("Edit recipe", "Please choose a product first.")
            return
        product_id = self.products[self.product.get()]
        recipe = active_recipe(product_id)
        lines = [{"ingredient_id": l["ingredient_id"], "name": f"{l['name']} ({l['unit']})", "quantity": l["quantity"]}
                 for l in recipe_lines(recipe["recipe_id"])] if recipe else []
        ingredients = {f"{i['name']} ({i['unit']})": i["ingredient_id"]
                       for i in query("SELECT ingredient_id, name, unit FROM ingredients ORDER BY name")}

        win, body = form_window(self, f"Recipe - {self.product.get()}")
        yield_entry = labelled(body, "Standard yield (items)", ttk.Entry(body, width=10), 0)
        yield_entry.insert(0, str(recipe["standard_yield"]) if recipe else "")
        frame, table = make_table(body, [("name", "Ingredient", 200), ("quantity", "Quantity", 90)], height=7)
        frame.grid(row=1, column=0, columnspan=2, sticky="we", pady=(6, 0))
        ingredient = labelled(body, "Ingredient", ttk.Combobox(body, values=list(ingredients), state="readonly"), 2)
        qty = labelled(body, "Quantity", ttk.Entry(body, width=10), 3)

        def show():
            fill_table(table, lines, "ingredient_id")

        def add_line():
            if not ingredient.get() or not qty.get().strip():
                messagebox.showwarning("Cannot add", "Choose an ingredient and enter a quantity.", parent=win)
                return
            iid = ingredients[ingredient.get()]
            lines[:] = [l for l in lines if l["ingredient_id"] != iid]  # re-adding replaces the quantity
            lines.append({"ingredient_id": iid, "name": ingredient.get(), "quantity": qty.get().strip()})
            qty.delete(0, "end")
            show()

        def remove_line():
            iid = selected_id(table)
            lines[:] = [l for l in lines if l["ingredient_id"] != iid]
            show()

        def save():
            if run_action(save_recipe, self.user, product_id, yield_entry.get(),
                          [(l["ingredient_id"], l["quantity"]) for l in lines], success="Recipe saved."):
                win.destroy()
                self.refresh()
                self.on_change()

        buttons = ttk.Frame(body)
        buttons.grid(row=4, column=0, columnspan=2, sticky="we", pady=(8, 0))
        ttk.Button(buttons, text="Add / update line", command=add_line).pack(side="left", **PAD)
        ttk.Button(buttons, text="Remove line", command=remove_line).pack(side="left", **PAD)
        ttk.Button(buttons, text="Save recipe", style="Accent.TButton", command=save).pack(side="right", **PAD)
        show()
