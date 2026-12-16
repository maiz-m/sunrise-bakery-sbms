"""Counter sales: record products sold, total from current prices, update stock (FR-06, TC-05)."""
import os
import subprocess
import sys
import tempfile
import tkinter as tk
from datetime import date
from decimal import Decimal
from tkinter import filedialog, messagebox, ttk

from auth import require
from db import ValidationError, parse_number, query, query_one, transaction
from ui import fill_table, form_window, make_table, photo, run_action, selected_id

PAYMENT_METHODS = ["Cash", "Card", "Other"]  # recorded for reports only, no real payment is processed


# ---------- business rules ----------

def sellable_products(text="", category=None, needs_recipe=False):
    """Active products matching the search. needs_recipe: only ones the bakery can make to order."""
    like = f"%{text.strip()}%"
    sql = ("SELECT p.product_id, p.product_code, p.name, p.price, p.stock_qty, p.image, c.name AS category FROM products p "
           "JOIN product_categories c USING (category_id) "
           "WHERE p.is_active AND (p.name LIKE %s OR p.product_code LIKE %s)")
    if needs_recipe:
        sql += " AND EXISTS (SELECT 1 FROM recipes r WHERE r.product_id = p.product_id AND r.is_active)"
    args = [like, like]
    if category:
        sql += " AND c.name = %s"
        args.append(category)
    return query(sql + " ORDER BY p.product_code", args)


def record_sale(user, items, payment_method):
    """Save a counter sale. items = [(product_id, qty_text)]. Returns (sale_id, total).

    Prices are read from the database at the moment of sale. Stock is checked and reduced in the
    same transaction with the product rows locked, so a sale never takes stock below zero.
    """
    require(user, "record_sale")
    if payment_method not in PAYMENT_METHODS:
        raise ValidationError("Please choose the payment method.")
    if not items:
        raise ValidationError("Please add at least one product to the sale.")
    quantities = {}
    for product_id, qty_text in items:
        quantities[product_id] = quantities.get(product_id, 0) + parse_number(qty_text, "Quantity", whole=True)

    with transaction() as cur:
        cur.execute("SELECT product_id, name, price, stock_qty, is_active FROM products WHERE product_id IN %s "
                    "FOR UPDATE", (tuple(quantities),))
        products = {p["product_id"]: p for p in cur.fetchall()}
        problems = []
        for product_id, qty in quantities.items():
            p = products.get(product_id)
            if not p or not p["is_active"]:
                problems.append("- a product is no longer for sale")
            elif p["stock_qty"] < qty:
                problems.append(f"- {p['name']}: {qty} wanted, only {p['stock_qty']} in stock")
        if problems:
            raise ValidationError("The sale cannot be completed:\n" + "\n".join(problems))

        total = sum(products[pid]["price"] * qty for pid, qty in quantities.items())
        cur.execute("INSERT INTO sales (staff_id, total, payment_method) VALUES (%s,%s,%s)",
                    (user["user_id"], total, payment_method))
        sale_id = cur.lastrowid
        for pid, qty in quantities.items():
            cur.execute("INSERT INTO sale_items (sale_id, product_id, quantity, unit_price) VALUES (%s,%s,%s,%s)",
                        (sale_id, pid, qty, products[pid]["price"]))
            cur.execute("UPDATE products SET stock_qty = stock_qty - %s WHERE product_id = %s", (qty, pid))
            cur.execute("INSERT INTO stock_movements (product_id, movement_type, quantity, reason, user_id) "
                        "VALUES (%s,'sale',%s,%s,%s)", (pid, -qty, f"Counter sale #{sale_id}", user["user_id"]))
    return sale_id, total


def sales_for_day(day):
    return query("SELECT s.sale_id, s.sale_datetime, s.total, s.payment_method, u.full_name AS staff, "
                 "GROUP_CONCAT(CONCAT(si.quantity, ' x ', p.name) SEPARATOR ', ') AS items FROM sales s "
                 "JOIN users u ON u.user_id = s.staff_id JOIN sale_items si USING (sale_id) "
                 "JOIN products p USING (product_id) WHERE DATE(s.sale_datetime) = %s "
                 "GROUP BY s.sale_id ORDER BY s.sale_id DESC", (day,))


RECEIPT_WIDTH = 32


def receipt_text(sale_id):
    """Plain-text receipt for a saved sale, read back from the database so a reprint matches the record."""
    sale = query_one("SELECT s.sale_id, s.sale_datetime, s.total, s.payment_method, u.full_name AS staff "
                     "FROM sales s JOIN users u ON u.user_id = s.staff_id WHERE s.sale_id = %s", (sale_id,))
    if not sale:
        raise ValidationError("That sale no longer exists.")
    items = query("SELECT si.quantity, si.unit_price, p.name FROM sale_items si JOIN products p USING (product_id) "
                  "WHERE si.sale_id = %s ORDER BY p.name", (sale_id,))
    line = "-" * RECEIPT_WIDTH

    def row(left, right):
        return f"{left[:RECEIPT_WIDTH - len(right) - 1]:<{RECEIPT_WIDTH - len(right)}}{right}"

    out = ["SUNRISE BAKERY".center(RECEIPT_WIDTH), f"Receipt #{sale['sale_id']}".center(RECEIPT_WIDTH),
           sale["sale_datetime"].strftime("%d %b %Y  %H:%M").center(RECEIPT_WIDTH), line]
    for i in items:
        out.append(row(f"{i['quantity']} x {i['name']}", f"{i['quantity'] * i['unit_price']:.2f}"))
        if i["quantity"] > 1:
            out.append(f"    @ {i['unit_price']:.2f} each")
    out += [line, row("TOTAL", f"{sale['total']:.2f}"), row("Paid by", sale["payment_method"]),
            row("Served by", sale["staff"]), line, "Thank you for your visit!".center(RECEIPT_WIDTH)]
    return "\n".join(out) + "\n"


def print_receipt(text):
    """Send the receipt to the computer's default printer."""
    try:
        if sys.platform == "win32":
            path = os.path.join(tempfile.gettempdir(), "sbms_receipt.txt")
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
            os.startfile(path, "print")
            return
        printed = subprocess.run(["lpr"], input=text, text=True, capture_output=True).returncode == 0
    except OSError:  # no lpr command, or Windows has no program set up to print text files
        printed = False
    if not printed:
        raise ValidationError("No printer is set up on this computer. Use Save to keep the receipt as a file.")


# ---------- screen ----------

# colours for the point-of-sale screen: charcoal side bar, light canvas, olive accent
BG, CARD, SIDE, SIDE_TEXT = "#F4F3EF", "#FFFFFF", "#2E2E2C", "#D8D6D0"
ACCENT, ACCENT_DARK, TEXT, MUTED, BORDER, SOLD_OUT = "#5F7A45", "#4B6236", "#2B2622", "#7A716A", "#E2DED6", "#B3261E"
NO_PICTURE = "#EDEBE4"  # tile shown until someone adds the product's picture
PICTURE_H = 120


def clickable(widget, command):
    """Make a plain tk widget (and its children) act like a button. tk.Button ignores colours on macOS."""
    for w in [widget, *widget.winfo_children()]:
        w.bind("<Button-1>", lambda e: command())
        w.configure(cursor="hand2")


def flat_button(parent, text, command, bg=ACCENT, fg="white", hover=ACCENT_DARK, **kw):
    b = tk.Label(parent, text=text, bg=bg, fg=fg, font=("Helvetica", 13, "bold"), pady=12, **kw)
    clickable(b, command)
    b.bind("<Enter>", lambda e: b.configure(bg=hover))
    b.bind("<Leave>", lambda e: b.configure(bg=bg))
    return b


def receipt_window(parent, sale_id):
    text = run_action(receipt_text, sale_id)
    if text is None:
        return
    win, body = form_window(parent, f"Receipt #{sale_id}")
    box = tk.Text(body, font=("Courier", 12), width=RECEIPT_WIDTH + 2, height=text.count("\n") + 1,
                  relief="flat", bg="white", fg="black", padx=10, pady=10)
    box.insert("1.0", text)
    box.configure(state="disabled")
    box.grid(row=0, column=0, columnspan=3, pady=(0, 10))

    def save():
        path = filedialog.asksaveasfilename(parent=win, defaultextension=".txt", initialfile=f"receipt_{sale_id}.txt")
        if path:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)

    ttk.Button(body, text="Print", style="Accent.TButton",
               command=lambda: run_action(print_receipt, text)).grid(row=1, column=0, sticky="ew", padx=2)
    ttk.Button(body, text="Save…", command=save).grid(row=1, column=1, sticky="ew", padx=2)
    ttk.Button(body, text="Close", command=win.destroy).grid(row=1, column=2, sticky="ew", padx=2)


class SalesTab(ttk.Frame):
    CARD_W = 190
    TITLE = "Counter"
    LIMIT_TO_STOCK = True  # the counter sells what is on the shelf; customer orders (customer.py) are baked to order

    def __init__(self, parent, user):
        super().__init__(parent)
        self.user, self.cart, self.category, self.columns = user, {}, None, 0
        self.payment = tk.StringVar(value="Cash")
        self.print_after = tk.BooleanVar(value=True)
        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True)
        self.build_sidebar(body)
        self.build_order_panel(body)
        self.build_products(body)
        self.load_products()

    # ----- left: categories -----
    def build_sidebar(self, body):
        side = tk.Frame(body, bg=SIDE, width=160)
        side.pack(side="left", fill="y")
        side.pack_propagate(False)
        tk.Label(side, text=self.TITLE, bg=SIDE, fg="white", font=("Helvetica", 15, "bold"),
                 anchor="w", padx=18, pady=18).pack(fill="x")
        from products import list_categories  # same helper the products screen uses
        cats = run_action(list_categories) or []
        self.side_items = {}
        for name in [None] + [c["name"] for c in cats]:
            item = tk.Label(side, text=name or "All products", anchor="w", padx=14, pady=10,
                            font=("Helvetica", 12), bg=SIDE, fg=SIDE_TEXT)
            item.pack(fill="x", padx=8, pady=2)
            clickable(item, lambda n=name: self.pick_category(n))
            self.side_items[name] = item
        self.pick_category(None, load=False)

    def pick_category(self, name, load=True):
        self.category = name
        for n, item in self.side_items.items():
            item.configure(bg=ACCENT if n == name else SIDE, fg="white" if n == name else SIDE_TEXT)
        if load:
            self.load_products()

    # ----- middle: search and product cards -----
    def build_products(self, body):
        mid = tk.Frame(body, bg=BG)
        mid.pack(side="left", fill="both", expand=True, padx=16, pady=16)
        search = tk.Frame(mid, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        search.pack(fill="x")
        tk.Label(search, text="⌕", bg=CARD, fg=MUTED, font=("Helvetica", 16)).pack(side="left", padx=(10, 4))
        self.search = tk.Entry(search, relief="flat", bg=CARD, fg=TEXT, font=("Helvetica", 12),
                               highlightthickness=0, insertbackground=TEXT)
        self.search.pack(side="left", fill="x", expand=True, ipady=8)
        self.search.bind("<KeyRelease>", lambda e: self.load_products())

        holder = tk.Frame(mid, bg=BG)
        holder.pack(fill="both", expand=True, pady=(14, 0))
        self.canvas = tk.Canvas(holder, bg=BG, highlightthickness=0)
        bar = ttk.Scrollbar(holder, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=bar.set)
        bar.pack(side="right", fill="y")
        self.canvas.pack(side="left", fill="both", expand=True)
        self.grid_frame = tk.Frame(self.canvas, bg=BG)
        self.grid_window = self.canvas.create_window(0, 0, window=self.grid_frame, anchor="nw")
        self.grid_frame.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Configure>", self.reflow)
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", self.scroll))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))

    def scroll(self, event):
        self.canvas.yview_scroll(-1 if event.delta > 0 else 1, "units")

    def reflow(self, event=None):
        width = self.canvas.winfo_width()
        self.canvas.itemconfigure(self.grid_window, width=width)
        columns = max(1, width // self.CARD_W)
        if columns != self.columns:
            self.columns = columns
            self.place_cards()

    def load_products(self):
        rows = run_action(sellable_products, self.search.get(), self.category, not self.LIMIT_TO_STOCK)
        if rows is None:
            return
        for child in self.grid_frame.winfo_children():
            child.destroy()
        self.pictures = []
        self.cards = [self.make_card(r) for r in rows]
        if not rows:
            self.cards = [tk.Label(self.grid_frame, text="No products match.", bg=BG, fg=MUTED,
                                   font=("Helvetica", 12), pady=30)]
        self.place_cards()

    def place_cards(self):
        cols = max(1, self.columns)
        for c in range(cols + 1):
            self.grid_frame.columnconfigure(c, weight=1 if c < cols else 0, uniform="card" if c < cols else "")
        for i, card in enumerate(getattr(self, "cards", [])):
            card.grid(row=i // cols, column=i % cols, sticky="nsew", padx=6, pady=6)

    def make_card(self, p):
        sold_out = self.LIMIT_TO_STOCK and p["stock_qty"] == 0
        if self.LIMIT_TO_STOCK:
            note = "Sold out" if sold_out else f"{p['stock_qty']} left"
        else:
            note = f"{p['stock_qty']} in stock" if p["stock_qty"] else "Made to order"
        card = tk.Frame(self.grid_frame, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        tile = tk.Frame(card, bg=NO_PICTURE, height=PICTURE_H)
        tile.pack(fill="x")
        tile.pack_propagate(False)
        if p["image"]:
            picture = photo(p["image"], self.CARD_W, PICTURE_H)
            self.pictures.append(picture)  # Tk forgets images nobody holds on to
            tk.Label(tile, image=picture, bg=NO_PICTURE).pack(fill="both", expand=True)
        else:
            tk.Label(tile, text="No picture yet", bg=NO_PICTURE, fg=MUTED).pack(expand=True)
        tk.Label(card, text=p["name"], bg=CARD, fg=MUTED if sold_out else TEXT, font=("Helvetica", 12, "bold"),
                 anchor="w", padx=10).pack(fill="x", pady=(8, 0))
        info = tk.Frame(card, bg=CARD)
        info.pack(fill="x", padx=10, pady=(2, 10))
        tk.Label(info, text=f"{p['price']:.2f}", bg=CARD, fg=TEXT, font=("Helvetica", 12)).pack(side="left")
        tk.Label(info, text=note, bg=CARD,
                 fg=SOLD_OUT if sold_out else MUTED, font=("Helvetica", 10)).pack(side="right")
        if not sold_out:
            for w in (card, *card.winfo_children(), *tile.winfo_children(), *info.winfo_children()):
                w.bind("<Button-1>", lambda e, p=p: self.add_item(p))
                w.configure(cursor="hand2")
            card.bind("<Enter>", lambda e: card.configure(highlightbackground=ACCENT))
            card.bind("<Leave>", lambda e: card.configure(highlightbackground=BORDER))
        return card

    # ----- right: current sale -----
    def build_order_panel(self, body):
        panel = tk.Frame(body, bg=CARD, width=330, highlightthickness=1, highlightbackground=BORDER)
        panel.pack(side="right", fill="y")
        panel.pack_propagate(False)
        tk.Label(panel, text="🧾  Current sale", bg=CARD, fg=TEXT, font=("Helvetica", 15, "bold"),
                 anchor="w", padx=18).pack(fill="x", pady=(18, 0))
        tk.Label(panel, text=f"Served by {self.user['full_name']}", bg=CARD, fg=MUTED, anchor="w",
                 padx=18).pack(fill="x", pady=(2, 10))

        bottom = tk.Frame(panel, bg=CARD)
        bottom.pack(side="bottom", fill="x", padx=18, pady=18)
        self.lines = tk.Frame(panel, bg=CARD)
        self.lines.pack(fill="both", expand=True, padx=18)

        tk.Frame(bottom, bg=BORDER, height=1).pack(fill="x", pady=(0, 10))
        self.count_label = self.summary_row(bottom, "Items", "0")
        self.total_label = self.summary_row(bottom, "Total", "0.00", big=True)

        tk.Label(bottom, text="Payment", bg=CARD, fg=MUTED, anchor="w").pack(fill="x", pady=(12, 4))
        pay = tk.Frame(bottom, bg=CARD)
        pay.pack(fill="x")
        self.pay_items = {}
        for i, method in enumerate(PAYMENT_METHODS):
            pay.columnconfigure(i, weight=1, uniform="pay")
            item = tk.Label(pay, text=method, pady=7, font=("Helvetica", 11, "bold"), highlightthickness=1)
            item.grid(row=0, column=i, sticky="ew", padx=2)
            clickable(item, lambda m=method: self.pick_payment(m))
            self.pay_items[method] = item
        self.pick_payment("Cash")

        ttk.Checkbutton(bottom, text="Print receipt after sale", variable=self.print_after,
                        style="Form.TCheckbutton").pack(anchor="w", pady=(12, 8))
        flat_button(bottom, "Complete sale", self.complete).pack(fill="x")
        links = tk.Frame(bottom, bg=CARD)
        links.pack(fill="x", pady=(10, 0))
        for text, command, side in (("Clear sale", self.clear, "left"), ("Today's sales", self.show_today, "right")):
            link = tk.Label(links, text=text, bg=CARD, fg=ACCENT, font=("Helvetica", 11, "bold"))
            link.pack(side=side)
            clickable(link, command)
        self.show_cart()

    def summary_row(self, parent, label, value, big=False):
        row = tk.Frame(parent, bg=CARD)
        row.pack(fill="x", pady=2)
        font = ("Helvetica", 16, "bold") if big else ("Helvetica", 11)
        tk.Label(row, text=label, bg=CARD, fg=TEXT if big else MUTED, font=font).pack(side="left")
        value_label = tk.Label(row, text=value, bg=CARD, fg=TEXT, font=font)
        value_label.pack(side="right")
        return value_label

    def pick_payment(self, method):
        self.payment.set(method)
        for m, item in self.pay_items.items():
            on = m == method
            item.configure(bg=ACCENT if on else CARD, fg="white" if on else TEXT,
                           highlightbackground=ACCENT if on else BORDER)

    def add_item(self, p):
        self.cart.setdefault(p["product_id"], {"name": p["name"], "price": p["price"], "qty": 0,
                                                     "stock": p["stock_qty"] if self.LIMIT_TO_STOCK else None})
        self.change_qty(p["product_id"], 1)

    def change_qty(self, pid, step):
        line = self.cart[pid]
        if line["stock"] is not None and line["qty"] + step > line["stock"]:
            messagebox.showinfo("Counter sale", f"Only {line['stock']} {line['name']} in stock.")
            return
        line["qty"] += step
        if line["qty"] <= 0:
            del self.cart[pid]
        self.show_cart()

    def show_cart(self):
        for child in self.lines.winfo_children():
            child.destroy()
        if not self.cart:
            tk.Label(self.lines, text="Tap a product to add it.", bg=CARD, fg=MUTED, pady=30).pack()
        for pid, line in self.cart.items():
            row = tk.Frame(self.lines, bg=CARD)
            row.pack(fill="x", pady=5)
            row.columnconfigure(0, weight=1)
            tk.Label(row, text=line["name"], bg=CARD, fg=TEXT, font=("Helvetica", 12, "bold"), anchor="w",
                     justify="left", wraplength=140).grid(
                row=0, column=0, sticky="w")
            tk.Label(row, text=f"{line['price']:.2f} each", bg=CARD, fg=MUTED, font=("Helvetica", 10),
                     anchor="w").grid(row=1, column=0, sticky="w")
            qty = tk.Frame(row, bg=CARD)
            qty.grid(row=0, column=1, rowspan=2, padx=8)
            for col, (text, step) in enumerate((("−", -1), (None, 0), ("+", 1))):
                if text is None:
                    tk.Label(qty, text=line["qty"], bg=CARD, fg=TEXT, width=3, font=("Helvetica", 12)).grid(
                        row=0, column=col)
                    continue
                b = tk.Label(qty, text=text, bg=BG, fg=TEXT, width=2, font=("Helvetica", 13, "bold"))
                b.grid(row=0, column=col)
                clickable(b, lambda pid=pid, step=step: self.change_qty(pid, step))
            tk.Label(row, text=f"{line['price'] * line['qty']:.2f}", bg=CARD, fg=TEXT, width=7, anchor="e",
                     font=("Helvetica", 12)).grid(row=0, column=2, rowspan=2, sticky="e")
        total = sum((l["price"] * l["qty"] for l in self.cart.values()), Decimal(0))
        self.count_label.configure(text=str(sum(l["qty"] for l in self.cart.values())))
        self.total_label.configure(text=f"{total:.2f}")

    def clear(self):
        self.cart = {}
        self.show_cart()

    def complete(self):
        result = run_action(record_sale, self.user, [(pid, l["qty"]) for pid, l in self.cart.items()],
                            self.payment.get())
        if not result:
            return
        sale_id, total = result
        self.clear()
        self.load_products()
        if self.print_after.get():
            run_action(print_receipt, receipt_text(sale_id))
            receipt_window(self, sale_id)
        else:
            messagebox.showinfo("Sale recorded", f"Sale #{sale_id} saved. Total {total:.2f} ({self.payment.get()}).")

    def show_today(self):
        win, body = form_window(self, "Today's sales")
        frame, table = make_table(body, [("sale_id", "Sale", 50), ("sale_datetime", "Time", 140),
                                         ("items", "Items", 320), ("total", "Total", 70),
                                         ("payment_method", "Payment", 70), ("staff", "Staff", 110)], height=12)
        frame.grid(row=0, column=0, columnspan=2, sticky="nsew")
        fill_table(table, run_action(sales_for_day, date.today()) or [], "sale_id")

        def reprint():
            sale_id = selected_id(table)
            if sale_id is None:
                messagebox.showinfo("Today's sales", "Please select a sale first.", parent=win)
            else:
                receipt_window(win, sale_id)

        table.bind("<Double-1>", lambda e: reprint())
        ttk.Button(body, text="View / print receipt", style="Accent.TButton", command=reprint).grid(
            row=1, column=0, sticky="w", pady=(10, 0))
        ttk.Button(body, text="Close", command=win.destroy).grid(row=1, column=1, sticky="e", pady=(10, 0))
