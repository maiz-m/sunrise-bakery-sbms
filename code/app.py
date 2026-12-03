"""Sunrise Bakery Management System - start here: python app.py"""
import importlib
import tkinter as tk
from tkinter import messagebox, ttk

from auth import ROLE_NAMES, can, login, register_customer
from ui import PAD, form_window, labelled, run_action, setup_style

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


class LoginFrame(ttk.Frame):
    def __init__(self, app):
        super().__init__(app, padding=40)
        self.app = app
        ttk.Label(self, text="Sunrise Bakery", style="Title.TLabel").grid(row=0, column=0, columnspan=2, pady=(0, 4))
        ttk.Label(self, text="Bakery Management System - please sign in", style="Muted.TLabel").grid(
            row=1, column=0, columnspan=2, pady=(0, 16))
        self.username = labelled(self, "Username", ttk.Entry(self, width=28), 2)
        self.password = labelled(self, "Password", ttk.Entry(self, width=28, show="*"), 3)
        ttk.Button(self, text="Log in", style="Accent.TButton", command=self.do_login).grid(
            row=4, column=0, columnspan=2, sticky="we", pady=(12, 4))
        ttk.Button(self, text="New customer? Create an account", command=self.open_signup).grid(
            row=5, column=0, columnspan=2, sticky="we")
        self.username.focus_set()
        self.password.bind("<Return>", lambda e: self.do_login())

    def do_login(self):
        user = run_action(login, self.username.get(), self.password.get())
        if user:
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
