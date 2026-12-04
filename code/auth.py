"""Login, password hashing, customer sign-up and role-based permissions."""
import re

import bcrypt

from db import ValidationError, audit, query_one, transaction

# What each role is allowed to do. Modules call require(user, action) before
# any restricted change, so a hidden button is never the only protection.
ROLE_PERMISSIONS = {
    "admin": {
        "manage_users", "manage_settings", "view_audit_log", "view_reports",
        "view_products", "manage_products", "change_price",
        "view_inventory", "manage_suppliers", "manage_ingredients", "receive_delivery", "adjust_stock",
        "view_production", "plan_production", "record_production",
        "manage_orders", "cancel_order", "record_sale",
    },
    "manager": {
        "view_reports",
        "view_products", "manage_products", "change_price",
        "view_inventory", "manage_suppliers", "manage_ingredients", "receive_delivery", "adjust_stock",
        "view_production", "plan_production", "record_production",
        "manage_orders", "cancel_order",
    },
    "production": {"view_products", "view_inventory", "view_production", "record_production"},
    "sales": {"view_products", "manage_orders", "record_sale"},
    "inventory": {
        "view_products", "view_inventory", "manage_suppliers", "manage_ingredients",
        "receive_delivery", "adjust_stock",
    },
    "customer": {"customer_portal"},
}

ROLE_NAMES = {
    "admin": "Administrator",
    "manager": "Bakery Manager",
    "production": "Production Staff",
    "sales": "Sales Staff",
    "inventory": "Inventory Staff",
    "customer": "Customer",
}


class PermissionDenied(Exception):
    pass


def can(user, action):
    return action in ROLE_PERMISSIONS.get(user["role"], set())


def require(user, action):
    # read the account again, so deactivating someone or changing their role takes effect at once,
    # not only after they log out
    account = query_one("SELECT role, is_active FROM users WHERE user_id = %s", (user["user_id"],))
    if not account or not account["is_active"]:
        raise PermissionDenied("Your account has been deactivated. Please log out and contact the administrator.")
    if not can(account, action):
        raise PermissionDenied(
            f"{ROLE_NAMES.get(account['role'], account['role'])} accounts are not allowed to do this."
        )


def hash_password(password):
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


MAX_PASSWORD_BYTES = 72  # bcrypt only reads this much and refuses longer input


def check_password(password, password_hash):
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        return False  # could never have been saved, so it cannot match
    return bcrypt.checkpw(password.encode(), password_hash.encode())


MAX_FAILED_LOGINS = 5
LOCK_MINUTES = 15
LOGIN_FAILED = (f"Incorrect username or password. After {MAX_FAILED_LOGINS} wrong passwords in a row "
                f"an account is locked for {LOCK_MINUTES} minutes.")


def login(username, password):
    """Return the user as a dict, or raise ValidationError with one generic message.

    Five wrong passwords in a row lock the account for 15 minutes, and the lock is audited.
    """
    row = query_one(
        "SELECT user_id, username, password_hash, full_name, role, is_active, customer_id, failed_logins, "
        "CEIL(TIMESTAMPDIFF(SECOND, NOW(), locked_until) / 60) AS minutes_left "
        "FROM users WHERE username = %s",
        (username.strip(),),
    )
    # one message for an unknown user, a wrong password and a locked account, so usernames can't be guessed;
    # the lock is checked before the password, so guessing stops while it lasts
    if row and row["minutes_left"] and row["minutes_left"] > 0:
        raise ValidationError(LOGIN_FAILED)
    if not row or not check_password(password, row["password_hash"]):
        if row:
            record_failed_login(row["user_id"])
        raise ValidationError(LOGIN_FAILED)
    if not row["is_active"]:
        raise ValidationError("This account has been deactivated. Please contact the administrator.")
    if row["failed_logins"]:
        with transaction() as cur:
            cur.execute("UPDATE users SET failed_logins = 0 WHERE user_id = %s", (row["user_id"],))
    for key in ("password_hash", "failed_logins", "minutes_left"):
        del row[key]
    return row


def record_failed_login(user_id):
    with transaction() as cur:
        cur.execute("SELECT username, failed_logins FROM users WHERE user_id = %s FOR UPDATE", (user_id,))
        account = cur.fetchone()
        if account["failed_logins"] + 1 < MAX_FAILED_LOGINS:
            cur.execute("UPDATE users SET failed_logins = failed_logins + 1 WHERE user_id = %s", (user_id,))
            return
        cur.execute("UPDATE users SET failed_logins = 0, locked_until = NOW() + INTERVAL %s MINUTE "
                    "WHERE user_id = %s", (LOCK_MINUTES, user_id))
        audit(cur, user_id, "account_locked", "users", user_id,
              f"{account['username']}: {MAX_FAILED_LOGINS} wrong passwords, locked for {LOCK_MINUTES} minutes")


USERNAME_RE = re.compile(r"^[A-Za-z0-9_.]{3,30}$")
EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^\+?[0-9 ]{7,20}$")


def validate_new_login(username, password):
    if not USERNAME_RE.match(username):
        raise ValidationError("Username must be 3-30 letters, numbers, dots or underscores.")
    if len(password) < 8 or password.isalpha() or password.isdigit():
        raise ValidationError("Password must be at least 8 characters and mix letters with numbers or symbols.")
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        raise ValidationError("Password is too long. Please use at most 72 characters.")


def register_customer(full_name, phone, email, username, password):
    """Create a customer record and its login together. Returns the new user_id."""
    full_name, phone, email, username = full_name.strip(), phone.strip(), email.strip().lower(), username.strip()
    if not full_name:
        raise ValidationError("Please enter your full name.")
    if not PHONE_RE.match(phone):
        raise ValidationError("Please enter a valid phone number.")
    if email and not EMAIL_RE.match(email):
        raise ValidationError("Please enter a valid email address, or leave it blank.")
    validate_new_login(username, password)

    with transaction() as cur:
        cur.execute("SELECT 1 FROM users WHERE username = %s", (username,))
        if cur.fetchone():
            raise ValidationError("That username is already taken.")
        if email:
            cur.execute("SELECT 1 FROM customers WHERE email = %s", (email,))
            if cur.fetchone():
                raise ValidationError("An account with that email already exists.")
        cur.execute(
            "INSERT INTO customers (full_name, phone, email) VALUES (%s, %s, %s)",
            (full_name, phone, email or None),
        )
        customer_id = cur.lastrowid
        cur.execute(
            "INSERT INTO users (username, password_hash, full_name, role, customer_id) "
            "VALUES (%s, %s, %s, 'customer', %s)",
            (username, hash_password(password), full_name, customer_id),
        )
        return cur.lastrowid
