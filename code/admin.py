"""Administration: user accounts and roles, system settings and the audit log."""
import tkinter as tk
from datetime import date, timedelta
from tkinter import messagebox, ttk

from auth import ROLE_NAMES, hash_password, require, validate_new_login
from db import ValidationError, audit, get_setting, parse_number, query, query_one, transaction
from ui import PAD, date_picker, fill_table, form_window, labelled, make_table, run_action, selected_id

STAFF_ROLES = ["admin", "manager", "production", "sales", "inventory"]  # customers sign themselves up


# ---------- business rules ----------

def list_users(user):
    require(user, "manage_users")
    rows = query("SELECT user_id, username, full_name, role, is_active, created_at, "
                 "IF(locked_until > NOW(), locked_until, NULL) AS locked_until FROM users ORDER BY role, username")
    for r in rows:
        r["role_name"] = ROLE_NAMES[r["role"]]
        r["status"] = "Active" if r["is_active"] else "Deactivated"
        if r["locked_until"]:  # a password reset unlocks it straight away
            r["status"] = f"Locked until {r['locked_until']:%H:%M}"
    return rows


def create_user(admin, username, full_name, role, password):
    """Create a staff account. Returns the new user_id."""
    require(admin, "manage_users")
    username, full_name = username.strip(), full_name.strip()
    if role not in STAFF_ROLES:
        raise ValidationError("Please choose a staff role.")
    if not full_name:
        raise ValidationError("Please enter the person's full name.")
    validate_new_login(username, password)
    with transaction() as cur:
        cur.execute("SELECT 1 FROM users WHERE username = %s", (username,))
        if cur.fetchone():
            raise ValidationError("That username is already taken.")
        cur.execute("INSERT INTO users (username, password_hash, full_name, role) VALUES (%s,%s,%s,%s)",
                    (username, hash_password(password), full_name, role))
        user_id = cur.lastrowid
        audit(cur, admin["user_id"], "user_created", "users", user_id, f"{username} as {ROLE_NAMES[role]}")
    return user_id


def update_user(admin, user_id, full_name, role, is_active):
    """Change name, role or active status. Admins cannot lock themselves out."""
    require(admin, "manage_users")
    full_name = full_name.strip()
    if not full_name:
        raise ValidationError("Please enter the person's full name.")
    with transaction() as cur:
        cur.execute("SELECT * FROM users WHERE user_id = %s FOR UPDATE", (user_id,))
        target = cur.fetchone()
        if not target:
            raise ValidationError("This account no longer exists.")
        if target["role"] == "customer" and role != "customer":
            raise ValidationError("Customer accounts cannot be given a staff role. Create a staff account instead.")
        if target["role"] != "customer" and role not in STAFF_ROLES:
            raise ValidationError("Please choose a staff role.")
        if user_id == admin["user_id"] and (role != "admin" or not is_active):
            raise ValidationError("You cannot remove your own administrator access or deactivate your own account.")
        changes = [f"{label}: {old} -> {new}" for label, old, new in (
            ("name", target["full_name"], full_name), ("role", target["role"], role),
            ("active", bool(target["is_active"]), bool(is_active))) if old != new]
        if not changes:
            return True
        cur.execute("UPDATE users SET full_name = %s, role = %s, is_active = %s WHERE user_id = %s",
                    (full_name, role, is_active, user_id))
        audit(cur, admin["user_id"], "user_updated", "users", user_id, f"{target['username']}: " + "; ".join(changes))
    return True


def reset_password(admin, user_id, new_password):
    require(admin, "manage_users")
    target = query_one("SELECT username FROM users WHERE user_id = %s", (user_id,))
    if not target:
        raise ValidationError("This account no longer exists.")
    validate_new_login(target["username"], new_password)
    with transaction() as cur:
        cur.execute("UPDATE users SET password_hash = %s, failed_logins = 0, locked_until = NULL WHERE user_id = %s",
                    (hash_password(new_password), user_id))  # a reset also unlocks the account
        audit(cur, admin["user_id"], "password_reset", "users", user_id, target["username"])  # never the password
    return True


def save_settings(admin, near_expiry_text):
    require(admin, "manage_settings")
    days = parse_number(near_expiry_text, "Near-expiry warning days", whole=True)
    if days > 60:
        raise ValidationError("Near-expiry warning days must be between 1 and 60.")
    old = get_setting("near_expiry_days", "3")
    with transaction() as cur:
        cur.execute("INSERT INTO settings VALUES ('near_expiry_days', %s) ON DUPLICATE KEY UPDATE setting_value = %s",
                    (str(days), str(days)))
        if old != str(days):
            audit(cur, admin["user_id"], "setting_changed", "settings", 0, f"near_expiry_days: {old} -> {days}")
    return True


def audit_entries(user, date_from, date_to, action=None):
    require(user, "view_audit_log")
    if date_from > date_to:
        raise ValidationError("The 'From' date must be on or before the 'To' date.")
    params = [date_from, date_to]
    sql = ("SELECT a.audit_id, a.created_at, u.full_name AS user, a.action, a.table_name, a.record_id, a.details "
           "FROM audit_log a JOIN users u USING (user_id) WHERE DATE(a.created_at) BETWEEN %s AND %s")
    if action:
        sql += " AND a.action = %s"
        params.append(action)
    return query(sql + " ORDER BY a.created_at DESC, a.audit_id DESC", params)


def audit_actions():
    return [r["action"] for r in query("SELECT DISTINCT action FROM audit_log ORDER BY action")]


# ---------- screen ----------

class AdminTab(ttk.Frame):
    def __init__(self, parent, user):
        super().__init__(parent, padding=8)
        tabs = ttk.Notebook(self)
        tabs.pack(fill="both", expand=True)
        tabs.add(UsersSection(tabs, user), text="User accounts")
        tabs.add(SettingsSection(tabs, user), text="Settings")
        tabs.add(AuditSection(tabs, user), text="Audit log")


class UsersSection(ttk.Frame):
    COLUMNS = [("username", "Username", 120), ("full_name", "Full name", 180), ("role_name", "Role", 130),
               ("status", "Status", 100), ("created_at", "Created", 150)]

    def __init__(self, parent, user):
        super().__init__(parent, padding=6)
        self.user = user
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Button(bar, text="Reset password", command=self.reset).pack(side="right", **PAD)
        ttk.Button(bar, text="Edit", command=self.edit).pack(side="right", **PAD)
        ttk.Button(bar, text="Add staff account", command=self.add).pack(side="right", **PAD)
        frame, self.table = make_table(self, self.COLUMNS, height=18)
        frame.pack(fill="both", expand=True, pady=(6, 0))
        self.table.bind("<Double-1>", lambda e: self.edit())
        self.refresh()

    def refresh(self):
        rows = run_action(list_users, self.user)
        if rows is not None:
            self.rows = {r["user_id"]: r for r in rows}
            fill_table(self.table, rows, "user_id", tag_for=lambda r: None if r["is_active"] else "muted")

    def selected(self):
        uid = selected_id(self.table)
        if uid is None:
            messagebox.showinfo("User accounts", "Please select an account first.")
        return self.rows.get(uid)

    def add(self):
        win, body = form_window(self, "Add staff account")
        roles = {ROLE_NAMES[r]: r for r in STAFF_ROLES}
        username = labelled(body, "Username", ttk.Entry(body, width=28), 0)
        full_name = labelled(body, "Full name", ttk.Entry(body, width=28), 1)
        role = labelled(body, "Role", ttk.Combobox(body, values=list(roles), state="readonly"), 2)
        password = labelled(body, "Temporary password", ttk.Entry(body, width=28, show="*"), 3)

        def save():
            if run_action(create_user, self.user, username.get(), full_name.get(), roles.get(role.get()), password.get(),
                          success="Account created. Give the person their temporary password in private."):
                win.destroy()
                self.refresh()

        ttk.Button(body, text="Create account", style="Accent.TButton", command=save).grid(
            row=4, column=0, columnspan=2, sticky="we", pady=(10, 0))

    def edit(self):
        target = self.selected()
        if not target:
            return
        win, body = form_window(self, f"Edit account - {target['username']}")
        full_name = labelled(body, "Full name", ttk.Entry(body, width=28), 0)
        full_name.insert(0, target["full_name"])
        choices = ["customer"] if target["role"] == "customer" else STAFF_ROLES
        roles = {ROLE_NAMES[r]: r for r in choices}
        role = labelled(body, "Role", ttk.Combobox(body, values=list(roles), state="readonly"), 1)
        role.set(ROLE_NAMES[target["role"]])
        active = tk.BooleanVar(value=bool(target["is_active"]))
        ttk.Checkbutton(body, text="Account active (can log in)", variable=active).grid(row=2, column=1, sticky="w", **PAD)

        def save():
            if run_action(update_user, self.user, target["user_id"], full_name.get(), roles[role.get()], active.get(),
                          success="Account updated."):
                win.destroy()
                self.refresh()

        ttk.Button(body, text="Save", style="Accent.TButton", command=save).grid(
            row=3, column=0, columnspan=2, sticky="we", pady=(10, 0))

    def reset(self):
        target = self.selected()
        if not target:
            return
        win, body = form_window(self, f"Reset password - {target['username']}")
        password = labelled(body, "New password", ttk.Entry(body, width=28, show="*"), 0)
        confirm = labelled(body, "Confirm password", ttk.Entry(body, width=28, show="*"), 1)

        def save():
            if password.get() != confirm.get():
                messagebox.showwarning("Cannot complete", "The two passwords do not match.", parent=win)
                return
            if run_action(reset_password, self.user, target["user_id"], password.get(), success="Password reset."):
                win.destroy()

        ttk.Button(body, text="Reset password", style="Accent.TButton", command=save).grid(
            row=2, column=0, columnspan=2, sticky="we", pady=(10, 0))


class SettingsSection(ttk.Frame):
    def __init__(self, parent, user):
        super().__init__(parent, padding=12)
        self.user = user
        ttk.Label(self, text="Warn about ingredient batches expiring within this many days:").grid(
            row=0, column=0, sticky="w", **PAD)
        self.days = ttk.Entry(self, width=6)
        self.days.insert(0, get_setting("near_expiry_days", "3"))
        self.days.grid(row=0, column=1, sticky="w", **PAD)
        ttk.Button(self, text="Save settings", style="Accent.TButton", command=self.save).grid(
            row=1, column=0, sticky="w", pady=(10, 0))

    def save(self):
        run_action(save_settings, self.user, self.days.get(), success="Settings saved.")


class AuditSection(ttk.Frame):
    COLUMNS = [("created_at", "When", 150), ("user", "User", 140), ("action", "Action", 130),
               ("table_name", "Record type", 120), ("record_id", "Record", 60), ("details", "Details", 380)]

    def __init__(self, parent, user):
        super().__init__(parent, padding=6)
        self.user = user
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="From").pack(side="left")
        self.date_from = date_picker(bar, date.today() - timedelta(days=30))
        self.date_from.pack(side="left", **PAD)
        ttk.Label(bar, text="To").pack(side="left")
        self.date_to = date_picker(bar)
        self.date_to.pack(side="left", **PAD)
        ttk.Label(bar, text="Action").pack(side="left")
        self.action = ttk.Combobox(bar, values=["All"] + audit_actions(), state="readonly", width=16)
        self.action.set("All")
        self.action.pack(side="left", **PAD)
        ttk.Button(bar, text="Show", command=self.refresh).pack(side="left", **PAD)
        frame, self.table = make_table(self, self.COLUMNS, height=18)
        frame.pack(fill="both", expand=True, pady=(6, 0))
        self.refresh()

    def refresh(self):
        rows = run_action(audit_entries, self.user, self.date_from.get_date(), self.date_to.get_date(),
                          None if self.action.get() == "All" else self.action.get())
        if rows is not None:
            fill_table(self.table, rows, "audit_id")
