"""Customer portal: order from the same photo grid as the counter, and follow own order status."""
import tkinter as tk
from datetime import date, datetime, time, timedelta
from tkinter import messagebox, ttk

from orders import CAKE_SIZES, CLOSE_HOUR, OPEN_HOUR, create_order, list_orders, show_order_details, status_tag
from sales import ACCENT, BORDER, CARD, MUTED, TEXT, SalesTab, clickable, flat_button
from ui import PAD, date_picker, fill_table, form_window, labelled, make_table, run_action, selected_id


def my_orders(user):
    """A customer only ever sees their own orders, newest collection first."""
    return list_orders(customer_id=user["customer_id"])[::-1]


class CustomerTab(SalesTab):
    """Counter Sales layout (categories, product photos, basket), but the basket becomes an order to collect."""
    TITLE = "Shop"
    LIMIT_TO_STOCK = False  # orders are baked for the collection day, so today's shelf stock is no limit

    def build_order_panel(self, body):
        self.special = None
        panel = tk.Frame(body, bg=CARD, width=330, highlightthickness=1, highlightbackground=BORDER)
        panel.pack(side="right", fill="y")
        panel.pack_propagate(False)
        tk.Label(panel, text="🧺  Your order", bg=CARD, fg=TEXT, font=("Helvetica", 15, "bold"),
                 anchor="w", padx=18).pack(fill="x", pady=(18, 0))
        tk.Label(panel, text=f"Welcome, {self.user['full_name']}", bg=CARD, fg=MUTED, anchor="w",
                 padx=18).pack(fill="x", pady=(2, 10))

        bottom = tk.Frame(panel, bg=CARD)
        bottom.pack(side="bottom", fill="x", padx=18, pady=18)
        self.lines = tk.Frame(panel, bg=CARD)
        self.lines.pack(fill="both", expand=True, padx=18)

        tk.Frame(bottom, bg=BORDER, height=1).pack(fill="x", pady=(0, 10))
        self.count_label = self.summary_row(bottom, "Items", "0")
        self.total_label = self.summary_row(bottom, "Total", "0.00", big=True)

        tk.Label(bottom, text="Collection date and time", bg=CARD, fg=MUTED, anchor="w").pack(fill="x", pady=(12, 4))
        when = tk.Frame(bottom, bg=CARD)
        when.pack(fill="x")
        self.collect_day = date_picker(when, date.today() + timedelta(days=1))
        self.collect_day.pack(side="left")
        self.collect_time = ttk.Combobox(when, state="readonly", width=6,
                                         values=[f"{h:02d}:{m:02d}" for h in range(OPEN_HOUR, CLOSE_HOUR) for m in (0, 30)])
        self.collect_time.set("10:00")
        self.collect_time.pack(side="right")

        self.special_label = tk.Label(bottom, bg=CARD, fg=TEXT, anchor="w", justify="left", wraplength=290)
        self.special_label.pack(fill="x", pady=(12, 0))
        links = tk.Frame(bottom, bg=CARD)
        links.pack(fill="x", pady=(2, 10))
        for text, command, side in (("Custom cake details…", self.edit_special, "left"), ("Clear order", self.clear, "right")):
            link = tk.Label(links, text=text, bg=CARD, fg=ACCENT, font=("Helvetica", 11, "bold"))
            link.pack(side=side)
            clickable(link, command)
        flat_button(bottom, "Place order", self.place).pack(fill="x")
        self.show_special()
        self.show_cart()

    def clear(self):
        self.special = None
        self.show_special()
        super().clear()

    def show_special(self):
        s = self.special
        self.special_label.configure(text=f"Custom cake: {s['size']}, {s['flavour']}" if s else "")

    def edit_special(self):
        """Size, flavour and design for a custom cake - this makes the order a special order."""
        win, body = form_window(self, "Custom cake details")
        old = self.special or {}
        size = labelled(body, "Size", ttk.Combobox(body, values=CAKE_SIZES, state="readonly"), 0)
        size.set(old.get("size", ""))
        fields = {"size": size}
        for row, (key, label, width) in enumerate((("flavour", "Flavour", 30), ("design_notes", "Design notes", 40),
                                                   ("instructions", "Instructions", 40)), start=1):
            fields[key] = labelled(body, label, ttk.Entry(body, width=width), row)
            fields[key].insert(0, old.get(key, ""))

        def save():
            if not size.get() or not fields["flavour"].get().strip():
                messagebox.showwarning("Custom cake", "Please choose the size and enter the flavour.", parent=win)
                return
            self.special = {key: widget.get() for key, widget in fields.items()}
            win.destroy()
            self.show_special()

        def remove():
            self.special = None
            win.destroy()
            self.show_special()

        buttons = ttk.Frame(body)
        buttons.grid(row=4, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(buttons, text="No custom cake", command=remove).pack(side="left", **PAD)
        ttk.Button(buttons, text="Save details", style="Accent.TButton", command=save).pack(side="left", **PAD)

    def place(self):
        hour, minute = map(int, self.collect_time.get().split(":"))
        collection_at = datetime.combine(self.collect_day.get_date(), time(hour, minute))
        result = run_action(create_order, self.user, None, collection_at,
                            [(pid, line["qty"]) for pid, line in self.cart.items()], self.special)
        if result:
            messagebox.showinfo("Order placed", f"Order {result[1]} has been placed. You can follow it under My orders.")
            self.clear()


class MyOrdersTab(ttk.Frame):
    """The customer's own orders and their status, reloaded every time the tab is opened."""

    def __init__(self, parent, user):
        super().__init__(parent, padding=8)
        self.user = user
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="My orders", style="Heading.TLabel").pack(side="left")
        ttk.Button(bar, text="View details", command=self.details).pack(side="right", **PAD)
        frame, self.orders = make_table(self, [("order_ref", "Reference", 90), ("order_date", "Ordered", 140),
                                               ("collection_datetime", "Collection", 140), ("type", "Type", 70),
                                               ("total_cost", "Total", 80), ("status", "Status", 150)], height=18)
        frame.pack(fill="both", expand=True, pady=(6, 0))
        self.orders.bind("<Double-1>", lambda e: self.details())
        self.bind("<Map>", lambda e: self.load_orders())  # a new order placed in the Shop shows straight away

    def load_orders(self):
        rows = run_action(my_orders, self.user)
        if rows is not None:
            fill_table(self.orders, rows, "order_id", tag_for=status_tag)

    def details(self):
        order_id = selected_id(self.orders)
        if order_id is None:
            messagebox.showinfo("My orders", "Please select an order first.")
            return
        show_order_details(self, order_id)
