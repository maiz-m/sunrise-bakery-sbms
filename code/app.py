"""Sunrise Bakery Management System - start here: python app.py"""
import importlib
import math
import tkinter as tk
from tkinter import messagebox, ttk

import pymysql

from auth import ROLE_NAMES, can, login, register_customer
from db import ValidationError
from ui import BRAND, BRAND_LIGHT, PAD, form_window, labelled, run_action, setup_style

# (tab title, module, class, permission needed to see the tab)
TABS = [
    ("Dashboard", "reports", "DashboardTab", "view_reports"),
    ("Products", "products", "ProductsTab", "view_products"),
    ("Inventory", "inventory", "InventoryTab", "view_inventory"),
    ("Production", "production", "ProductionTab", "view_production"),
    ("Orders", "orders", "OrdersTab", "manage_orders"),
    ("Counter Sales", "sales", "SalesTab", "record_sale"),
    ("Shop", "customer", "CustomerTab", "customer_portal"),
    ("Admin", "admin", "AdminTab", "manage_users"),
]


def draw_logo(parent, size=120):
    """A simple sunrise: half sun with rays over a horizon line."""
    canvas = tk.Canvas(parent, width=size, height=size * 0.6, bg=BRAND, highlightthickness=0)
    cx, cy, r = size / 2, size * 0.5, size * 0.22
    for angle in range(0, 181, 30):  # rays
        rad = math.radians(angle)
        canvas.create_line(cx + math.cos(rad) * r * 1.35, cy - math.sin(rad) * r * 1.35,
                           cx + math.cos(rad) * r * 1.8, cy - math.sin(rad) * r * 1.8,
                           fill=BRAND_LIGHT, width=3, capstyle="round")
    canvas.create_arc(cx - r, cy - r, cx + r, cy + r, start=0, extent=180, fill=BRAND_LIGHT, outline="")
    canvas.create_line(size * 0.1, cy, size * 0.9, cy, fill=BRAND_LIGHT, width=3, capstyle="round")
    return canvas


class LoginFrame(ttk.Frame):
    def __init__(self, app):
        super().__init__(app, style="Form.TFrame")
        self.app = app

        brand = ttk.Frame(self, style="Brand.TFrame", width=420)
        brand.pack(side="left", fill="y")
        brand.pack_propagate(False)
        story = ttk.Frame(brand, style="Brand.TFrame")
        story.place(relx=0.5, rely=0.45, anchor="center")
        draw_logo(story).pack(pady=(0, 18))
        ttk.Label(story, text="Sunrise Bakery", style="BrandTitle.TLabel").pack()
        ttk.Label(story, text="Bakery Management System", style="BrandText.TLabel").pack(pady=(4, 0))

        form = ttk.Frame(self, style="Form.TFrame")
        form.place(relx=0.62, rely=0.5, anchor="center")
        ttk.Label(form, text="Welcome back", style="FormTitle.TLabel").pack(anchor="w")
        ttk.Label(form, text="Sign in to your account", style="FormMuted.TLabel").pack(anchor="w", pady=(2, 22))

        ttk.Label(form, text="Username", style="Form.TLabel").pack(anchor="w")
        self.username = ttk.Entry(form, width=34)
        self.username.pack(fill="x", pady=(4, 14))
        ttk.Label(form, text="Password", style="Form.TLabel").pack(anchor="w")
        self.password = ttk.Entry(form, width=34, show="•")
        self.password.pack(fill="x", pady=(4, 6))
        self.show = tk.BooleanVar(value=False)
        ttk.Checkbutton(form, text="Show password", variable=self.show, style="Form.TCheckbutton",
                        command=lambda: self.password.config(show="" if self.show.get() else "•")).pack(anchor="w")

        self.error = ttk.Label(form, style="Error.TLabel", wraplength=300)
        self.error.pack(anchor="w", pady=(10, 0))
        ttk.Button(form, text="Sign in", style="Accent.TButton", command=self.do_login).pack(fill="x", pady=(8, 18))

        signup = ttk.Frame(form, style="Form.TFrame")
        signup.pack(anchor="w")
        ttk.Label(signup, text="New customer?", style="FormMuted.TLabel").pack(side="left")
        ttk.Button(signup, text="Create an account", style="Link.TButton", cursor="hand2",
                   command=self.open_signup).pack(side="left", padx=(6, 0))
        ttk.Label(form, text="Forgot your password? Staff and customers can ask the administrator to reset it.",
                  style="FormMuted.TLabel", wraplength=300).pack(anchor="w", pady=(10, 0))

        self.username.focus_set()
        self.username.bind("<Return>", lambda e: self.password.focus_set())
        self.password.bind("<Return>", lambda e: self.do_login())

    def do_login(self):
        if not self.username.get().strip() or not self.password.get():
            self.error.config(text="Please enter your username and password.")
            return
        try:
            user = login(self.username.get(), self.password.get())
        except ValidationError as e:
            self.error.config(text=str(e))
            self.password.delete(0, "end")
            self.password.focus_set()
        except pymysql.err.OperationalError:
            self.error.config(text="Cannot reach the database. Please check that MySQL is running.")
        else:
            self.app.show_main(user)

    def open_signup(self):
        win, body = form_window(self, "Create customer account")
        fields = {}
        for row, (key, label, show) in enumerate([
            ("full_name", "Full name", ""), ("phone", "Phone", ""), ("email", "Email (optional)", ""),
            ("username", "Username", ""), ("password", "Password", "*"), ("confirm", "Confirm password", "*"),
        ]):
            fields[key] = labelled(body, label, ttk.Entry(body, width=30, show=show), row)

        def submit():
            v = {k: e.get() for k, e in fields.items()}
            if v["password"] != v["confirm"]:
                messagebox.showwarning("Cannot complete", "The two passwords do not match.", parent=win)
                return
            if run_action(register_customer, v["full_name"], v["phone"], v["email"], v["username"], v["password"],
                          success="Account created. You can now log in."):
                win.destroy()
                self.username.delete(0, "end")
                self.username.insert(0, v["username"].strip())
                self.password.focus_set()

        ttk.Button(body, text="Create account", style="Accent.TButton", command=submit).grid(
            row=6, column=0, columnspan=2, sticky="we", pady=(10, 0))


class MainFrame(ttk.Frame):
    def __init__(self, app, user):
        super().__init__(app)
        header = ttk.Frame(self, padding=(12, 8))
        header.pack(fill="x")
        ttk.Label(header, text="Sunrise Bakery", style="Heading.TLabel").pack(side="left")
        ttk.Button(header, text="Log out", command=app.show_login).pack(side="right")
        ttk.Label(header, text=f"{user['full_name']}  ({ROLE_NAMES[user['role']]})", style="Muted.TLabel").pack(
            side="right", **PAD)

        notebook = ttk.Notebook(self)
        notebook.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        for title, module_name, class_name, permission in TABS:
            if not can(user, permission):
                continue
            try:
                module = importlib.import_module(module_name)
            except ModuleNotFoundError as e:
                if e.name != module_name:
                    raise  # a real missing import inside the module, don't hide it
                continue  # that part of the system is not installed in this copy
            notebook.add(getattr(module, class_name)(notebook, user), text=title)
        if not notebook.tabs():
            ttk.Label(self, text="No screens are available for your role yet.").pack(pady=40)


class SBMSApp(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Sunrise Bakery Management System")
        self.geometry("1150x720")
        self.minsize(900, 600)
        setup_style(self)
        self.current = None
        self.show_login()

    def _swap(self, frame):
        if self.current:
            self.current.destroy()
        self.current = frame
        frame.pack(fill="both", expand=True)

    def show_login(self):
        self._swap(LoginFrame(self))

    def show_main(self, user):
        self._swap(MainFrame(self, user))


if __name__ == "__main__":
    SBMSApp().mainloop()
