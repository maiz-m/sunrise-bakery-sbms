"""Manager dashboard and business reports (FR-07)."""
from datetime import date, datetime, timedelta
from decimal import Decimal
from tkinter import ttk

from auth import require
from db import get_setting, query
from ui import PAD, date_picker, fill_table, make_table, run_action

# Every product line that counts as sold: counter sale items plus items of collected orders.
SOLD_LINES = """
    SELECT DATE(s.sale_datetime) AS day, si.product_id, si.quantity, si.quantity * si.unit_price AS amount,
           'counter' AS channel FROM sale_items si JOIN sales s USING (sale_id)
    UNION ALL
    SELECT DATE(o.collection_datetime), oi.product_id, oi.quantity, oi.quantity * oi.unit_price, 'order'
    FROM order_items oi JOIN customer_orders o USING (order_id) WHERE o.status = 'Collected'
"""


# ---------- business rules ----------

def list_categories():
    return query("SELECT category_id, name FROM product_categories ORDER BY name")


def _category(sql, params, category_id, column="p.category_id"):
    if category_id:
        sql += f" AND {column} = %s"
        params.append(category_id)
    return sql


def sales_report(user, date_from, date_to, category_id=None, group="Day"):
    """Revenue per day or month, split into counter sales and collected orders."""
    require(user, "view_reports")
    period = "DATE_FORMAT(x.day, '%%Y-%%m')" if group == "Month" else "x.day"
    params = [date_from, date_to]
    sql = _category(f"SELECT {period} AS period, SUM(x.quantity) AS items, "
                    "SUM(IF(x.channel = 'counter', x.amount, 0)) AS counter_revenue, "
                    "SUM(IF(x.channel = 'order', x.amount, 0)) AS order_revenue, SUM(x.amount) AS total_revenue "
                    f"FROM ({SOLD_LINES}) x JOIN products p USING (product_id) WHERE x.day BETWEEN %s AND %s",
                    params, category_id)
    return query(sql + " GROUP BY period ORDER BY period", params)


def best_sellers(user, date_from, date_to, category_id=None, limit=15):
    require(user, "view_reports")
    params = [date_from, date_to]
    sql = _category("SELECT p.product_id, p.product_code, p.name, c.name AS category, SUM(x.quantity) AS qty_sold, "
                    f"SUM(x.amount) AS revenue FROM ({SOLD_LINES}) x JOIN products p USING (product_id) "
                    "JOIN product_categories c ON c.category_id = p.category_id WHERE x.day BETWEEN %s AND %s",
                    params, category_id)
    rows = query(sql + " GROUP BY p.product_id ORDER BY qty_sold DESC, revenue DESC LIMIT %s", params + [limit])
    for rank, r in enumerate(rows, start=1):
        r["rank"] = rank
    return rows


def pending_orders(user, status=None):
    """Orders not yet collected or cancelled, soonest collection first, with overdue ones flagged."""
    require(user, "view_reports")
    params = []
    sql = ("SELECT o.order_id, o.order_ref, c.full_name AS customer, c.phone, o.collection_datetime, o.total_cost, "
           "o.status, IF(o.is_special, 'Special', 'Standard') AS type, IF(o.preparation_confirmed, 'Yes', 'No') AS prepared "
           "FROM customer_orders o JOIN customers c USING (customer_id) "
           "WHERE o.status NOT IN ('Collected', 'Cancelled')")
    if status:
        sql += " AND o.status = %s"
        params.append(status)
    rows = query(sql + " ORDER BY o.collection_datetime", params)
    now = datetime.now()
    for r in rows:
        due = r["collection_datetime"]
        r["due"] = "Overdue" if due < now else "Today" if due.date() == now.date() else "Upcoming"
    return rows


def ingredient_stock(user, status=None):
    """Every ingredient with total stock, usable (unexpired) stock and reorder status."""
    require(user, "view_reports")
    rows = query("SELECT i.ingredient_id, i.ingredient_code, i.name, i.unit, i.current_qty, i.reorder_level, "
                 "COALESCE(s.name, '') AS supplier, COALESCE((SELECT SUM(b.qty_remaining) FROM ingredient_batches b "
                 "WHERE b.ingredient_id = i.ingredient_id AND b.expiry_date >= CURDATE()), 0) AS usable_qty "
                 "FROM ingredients i LEFT JOIN suppliers s USING (supplier_id) ORDER BY i.name")
    for r in rows:
        r["status"] = "Low stock" if r["usable_qty"] <= r["reorder_level"] else "OK"  # expired stock can't be used
    return [r for r in rows if not status or r["status"] == status]


def expiring_ingredients(user):
    require(user, "view_reports")
    days = int(get_setting("near_expiry_days", "3"))
    rows = query("SELECT b.batch_id, i.name, b.batch_number, b.qty_remaining, i.unit, b.expiry_date, "
                 "DATEDIFF(b.expiry_date, CURDATE()) AS days_left FROM ingredient_batches b "
                 "JOIN ingredients i USING (ingredient_id) WHERE b.qty_remaining > 0 "
                 "AND b.expiry_date <= CURDATE() + INTERVAL %s DAY ORDER BY b.expiry_date", (days,))
    for r in rows:
        r["status"] = "Expired" if r["days_left"] < 0 else "Near expiry"
    return rows


def production_report(user, date_from, date_to, category_id=None, status="Completed"):
    """Planned against actual output and waste per product."""
    require(user, "view_reports")
    params = [date_from, date_to]
    sql = ("SELECT p.product_id, p.product_code, p.name, COUNT(*) AS batches, SUM(b.planned_qty) AS planned, "
           "COALESCE(SUM(b.actual_qty), 0) AS actual, SUM(IF(b.status = 'Completed', b.waste_qty, 0)) AS waste "
           "FROM production_batches b JOIN products p USING (product_id) WHERE b.production_date BETWEEN %s AND %s")
    sql = _category(sql, params, category_id)
    if status:
        sql += " AND b.status = %s"
        params.append(status)
    rows = query(sql + " GROUP BY p.product_id ORDER BY p.product_code", params)
    for r in rows:
        r["variance"] = r["actual"] - r["planned"]
        r["achieved"] = f"{r['actual'] * 100 / r['planned']:.0f}%" if r["planned"] else "-"
    return rows


def wastage_report(user, date_from, date_to, category_id=None):
    """Wasted or damaged production per product, with its value at today's price."""
    require(user, "view_reports")
    params = [date_from, date_to]
    sql = _category("SELECT p.product_id, p.product_code, p.name, c.name AS category, SUM(b.actual_qty) AS produced, "
                    "SUM(b.waste_qty) AS wasted, SUM(b.waste_qty) * p.price AS value_lost "
                    "FROM production_batches b JOIN products p USING (product_id) "
                    "JOIN product_categories c ON c.category_id = p.category_id "
                    "WHERE b.status = 'Completed' AND b.production_date BETWEEN %s AND %s", params, category_id)
    rows = query(sql + " GROUP BY p.product_id HAVING wasted > 0 ORDER BY value_lost DESC", params)
    for r in rows:
        r["waste_pct"] = f"{r['wasted'] * 100 / r['produced']:.1f}%" if r["produced"] else "-"
    return rows


def supplier_deliveries(user, date_from, date_to):
    require(user, "view_reports")
    return query("SELECT d.delivery_id, d.delivery_date, s.name AS supplier, d.reference, u.full_name AS received_by, "
                 "GROUP_CONCAT(CONCAT(i.name, ' ', CAST(b.qty_received AS DOUBLE), ' ', i.unit) ORDER BY i.name SEPARATOR ', ') "
                 "AS items FROM ingredient_deliveries d JOIN suppliers s USING (supplier_id) "
                 "JOIN users u ON u.user_id = d.received_by LEFT JOIN ingredient_batches b USING (delivery_id) "
                 "LEFT JOIN ingredients i ON i.ingredient_id = b.ingredient_id "
                 "WHERE d.delivery_date BETWEEN %s AND %s GROUP BY d.delivery_id "
                 "ORDER BY d.delivery_date DESC, d.delivery_id DESC", (date_from, date_to))


def dashboard(user):
    """Headline figures for today."""
    require(user, "view_reports")
    today = date.today()
    month_start = today.replace(day=1)
    sold = {r["period"]: r["total_revenue"] for r in sales_report(user, month_start, today)}
    batches = query("SELECT status, COUNT(*) AS n FROM production_batches WHERE production_date = CURDATE() "
                    "AND status <> 'Cancelled' GROUP BY status")
    done = sum(b["n"] for b in batches if b["status"] == "Completed")
    open_orders = pending_orders(user)
    return {
        "Sales today": f"{sold.get(today, Decimal(0)):.2f}",
        "Counter sales today": str(query("SELECT COUNT(*) AS n FROM sales WHERE DATE(sale_datetime) = CURDATE()")[0]["n"]),
        "Sales this month": f"{sum(sold.values(), Decimal(0)):.2f}",
        "Open orders": str(len(open_orders)),
        "Orders due today / overdue": str(sum(1 for o in open_orders if o["due"] != "Upcoming")),
        "Production today": f"{done} of {sum(b['n'] for b in batches)} batches done",
        "Low-stock ingredients": str(len(ingredient_stock(user, "Low stock"))),
        "Expired / near-expiry batches": str(len(expiring_ingredients(user))),
    }


# ---------- screen ----------

class ReportView(ttk.Frame):
    """One report: optional filters across the top, a results table and a one-line summary."""

    def __init__(self, parent, user, fetch, columns, id_key, dates=False, category=False, statuses=None,
                 group=False, default_days=30, summary=None, tag_for=None):
        super().__init__(parent, padding=6)
        self.user, self.fetch, self.id_key, self.summary_fn, self.tag_for = user, fetch, id_key, summary, tag_for
        self.filters = {}
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        if dates:
            ttk.Label(bar, text="From").pack(side="left")
            self.filters["date_from"] = date_picker(bar, date.today() - timedelta(days=default_days))
            self.filters["date_from"].pack(side="left", **PAD)
            ttk.Label(bar, text="To").pack(side="left")
            self.filters["date_to"] = date_picker(bar)
            self.filters["date_to"].pack(side="left", **PAD)
        if category:
            self.categories = {"All": None} | {c["name"]: c["category_id"] for c in list_categories()}
            ttk.Label(bar, text="Category").pack(side="left")
            self.filters["category_id"] = self._combo(bar, list(self.categories))
        if statuses:
            ttk.Label(bar, text="Status").pack(side="left")
            self.filters["status"] = self._combo(bar, statuses)
        if group:
            ttk.Label(bar, text="Group by").pack(side="left")
            self.filters["group"] = self._combo(bar, ["Day", "Month"])
        ttk.Button(bar, text="Run report", command=self.refresh).pack(side="left", **PAD)
        frame, self.table = make_table(self, columns, height=14)
        frame.pack(fill="both", expand=True, pady=(6, 0))
        self.summary = ttk.Label(self, style="Heading.TLabel")
        self.summary.pack(anchor="e", pady=(4, 0))

    def _combo(self, bar, values):
        box = ttk.Combobox(bar, values=values, state="readonly", width=max(len(v) for v in values) + 2)
        box.set(values[0])
        box.pack(side="left", **PAD)
        return box

    def values(self):
        out = {}
        for key, widget in self.filters.items():
            if key.startswith("date"):
                out[key] = widget.get_date()
            elif key == "category_id":
                out[key] = self.categories[widget.get()]
            elif key == "status":
                out[key] = None if widget.get() == "All" else widget.get()
            else:
                out[key] = widget.get()
        return out

    def refresh(self):
        args = self.values()
        if "date_from" in args and args["date_from"] > args["date_to"]:
            self.summary.config(text="The 'From' date must be on or before the 'To' date.")
            return
        rows = run_action(self.fetch, self.user, **args)
        if rows is not None:
            fill_table(self.table, rows, self.id_key, tag_for=self.tag_for)
            self.summary.config(text=self.summary_fn(rows) if self.summary_fn else f"{len(rows)} row(s)")


def status_tag(row):
    """Colour a report row: red for expired/overdue, amber for low stock, near expiry or due today."""
    label = row.get("due") or row.get("status")
    return {"Expired": "danger", "Overdue": "danger", "Near expiry": "warning", "Low stock": "warning",
            "Today": "warning"}.get(label)


def money_total(key, label="Total"):
    return lambda rows: f"{label}: {sum((r[key] for r in rows), Decimal(0)):.2f}   ({len(rows)} row(s))"


class DashboardTab(ttk.Frame):
    def __init__(self, parent, user):
        super().__init__(parent, padding=8)
        self.user = user
        head = ttk.Frame(self)
        head.pack(fill="x")
        ttk.Label(head, text="Today at Sunrise Bakery", style="Heading.TLabel").pack(side="left")
        ttk.Button(head, text="Refresh", command=self.refresh).pack(side="right")
        self.tiles = ttk.Frame(self)
        self.tiles.pack(fill="x", pady=(6, 8))

        reports = ttk.Notebook(self)
        reports.pack(fill="both", expand=True)
        self.views = [
            ("Sales", ReportView(reports, user, sales_report, [
                ("period", "Day / month", 110), ("items", "Items sold", 90), ("counter_revenue", "Counter sales", 110),
                ("order_revenue", "Orders", 100), ("total_revenue", "Total", 110)], "period",
                dates=True, category=True, group=True, summary=money_total("total_revenue", "Revenue"))),
            ("Best sellers", ReportView(reports, user, best_sellers, [
                ("rank", "#", 40), ("product_code", "Code", 70), ("name", "Product", 220), ("category", "Category", 100),
                ("qty_sold", "Qty sold", 90), ("revenue", "Revenue", 100)], "product_id", dates=True, category=True)),
            ("Pending orders", ReportView(reports, user, pending_orders, [
                ("order_ref", "Reference", 90), ("customer", "Customer", 150), ("phone", "Phone", 110),
                ("collection_datetime", "Collection", 140), ("due", "Due", 80), ("type", "Type", 70),
                ("prepared", "Prepared", 70), ("status", "Status", 140), ("total_cost", "Total", 80)], "order_id",
                statuses=["All", "Received", "Confirmed", "In Preparation", "Ready for Collection"],
                summary=money_total("total_cost", "Value"), tag_for=status_tag)),
            ("Ingredient stock", ReportView(reports, user, ingredient_stock, [
                ("ingredient_code", "Code", 70), ("name", "Ingredient", 170), ("unit", "Unit", 50),
                ("current_qty", "In stock", 90), ("usable_qty", "Usable (not expired)", 140),
                ("reorder_level", "Reorder at", 90), ("supplier", "Supplier", 150), ("status", "Status", 90)],
                "ingredient_id", statuses=["All", "Low stock", "OK"], tag_for=status_tag)),
            ("Nearing expiry", ReportView(reports, user, expiring_ingredients, [
                ("name", "Ingredient", 180), ("batch_number", "Batch", 110), ("qty_remaining", "Remaining", 90),
                ("unit", "Unit", 50), ("expiry_date", "Expiry", 100), ("days_left", "Days left", 80),
                ("status", "Status", 100)], "batch_id", tag_for=status_tag)),
            ("Production", ReportView(reports, user, production_report, [
                ("product_code", "Code", 70), ("name", "Product", 200), ("batches", "Batches", 70),
                ("planned", "Planned", 80), ("actual", "Actual", 80), ("variance", "Difference", 90),
                ("achieved", "Achieved", 80), ("waste", "Waste", 70)], "product_id", dates=True, category=True,
                statuses=["Completed", "Planned", "Cancelled", "All"])),
            ("Wastage", ReportView(reports, user, wastage_report, [
                ("product_code", "Code", 70), ("name", "Product", 200), ("category", "Category", 100),
                ("produced", "Produced", 90), ("wasted", "Wasted", 80), ("waste_pct", "Waste %", 80),
                ("value_lost", "Value lost", 100)], "product_id", dates=True, category=True,
                summary=money_total("value_lost", "Value lost"))),
            ("Supplier deliveries", ReportView(reports, user, supplier_deliveries, [
                ("delivery_date", "Date", 90), ("supplier", "Supplier", 160), ("reference", "Reference", 100),
                ("items", "Items", 420), ("received_by", "Received by", 130)], "delivery_id", dates=True,
                default_days=60)),
        ]
        for title, view in self.views:
            reports.add(view, text=title)
        self.refresh()

    def refresh(self):
        figures = run_action(dashboard, self.user)
        if figures is None:
            return
        for widget in self.tiles.winfo_children():
            widget.destroy()
        for n, (label, value) in enumerate(figures.items()):
            tile = ttk.LabelFrame(self.tiles, text=label, padding=(10, 4))
            tile.grid(row=n // 4, column=n % 4, sticky="we", padx=4, pady=4)
            ttk.Label(tile, text=value, style="Title.TLabel").pack(anchor="w")
            self.tiles.columnconfigure(n % 4, weight=1)
        for _, view in self.views:
            view.refresh()
