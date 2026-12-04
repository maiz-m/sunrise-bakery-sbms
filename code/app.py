"""Sunrise Bakery Management System - start here: python app.py"""
import importlib
import sys
import tkinter as tk
from tkinter import messagebox, ttk

if tk.TkVersion < 8.6:  # Apple's built-in Python ships Tk 8.5, which opens blank black windows on current macOS
    sys.exit(f"This Python ({sys.executable}) has Tk {tk.TkVersion}, which cannot draw the app's windows.\n"
             "Install Python from python.org or Homebrew and use it instead (see README, Setup).")

import pymysql

from auth import ROLE_NAMES, can, login, register_customer
from db import ValidationError
from ui import PAD, db_error_message, form_window, labelled, run_action, setup_style

# (tab title, module, class, permission needed to see the tab)
TABS = [
    ("Counter Sales", "sales", "SalesTab", "record_sale"),
    ("Orders", "orders", "OrdersTab", "manage_orders"),
    ("Dashboard", "reports", "DashboardTab", "view_reports"),
    ("Products", "products", "ProductsTab", "view_products"),
    ("Inventory", "inventory", "InventoryTab", "view_inventory"),
    ("Production", "production", "ProductionTab", "view_production"),
    ("Shop", "customer", "CustomerTab", "customer_portal"),
    ("My orders", "customer", "MyOrdersTab", "customer_portal"),
    ("Admin", "admin", "AdminTab", "manage_users"),
]


class LoginFrame(ttk.Frame):
    def __init__(self, app):
        super().__init__(app, style="Form.TFrame")
        self.app = app

        form = ttk.Frame(self, style="Form.TFrame")
        form.place(relx=0.5, rely=0.5, anchor="center")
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
        except pymysql.err.OperationalError as e:
            self.error.config(text=db_error_message(e))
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
