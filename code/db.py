"""Database access shared by every SBMS module."""
import os
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation

import pymysql
from pymysql.cursors import DictCursor

# Connection details come from environment variables so each team member can
# point at their own MySQL server without editing code.
DB_CONFIG = {
    "host": os.environ.get("SBMS_DB_HOST", "localhost"),
    "port": int(os.environ.get("SBMS_DB_PORT", "3306")),
    "user": os.environ.get("SBMS_DB_USER", "root"),
    "password": os.environ.get("SBMS_DB_PASSWORD", ""),
}


def db_name():
    return os.environ.get("SBMS_DB_NAME", "sbms")


class ValidationError(Exception):
    """Bad user input or a broken business rule. The message is shown to the user."""


def parse_number(text, field, *, whole=False, allow_zero=False, allow_negative=False, places=3):
    """Turn form text into a Decimal (or int if whole=True), or raise ValidationError naming the field."""
    try:
        value = Decimal(str(text).strip())
    except InvalidOperation:
        raise ValidationError(f"{field} must be a number.") from None
    if not value.is_finite():
        raise ValidationError(f"{field} must be a number.")
    if whole and value != value.to_integral_value():
        raise ValidationError(f"{field} must be a whole number.")
    if value.as_tuple().exponent < -places:
        raise ValidationError(f"{field} can have at most {places} decimal places.")
    if value < 0 and not allow_negative:
        raise ValidationError(f"{field} cannot be negative.")
    if value == 0 and not allow_zero:
        raise ValidationError(f"{field} must be more than zero.")
    if abs(value) >= 10**9:
        raise ValidationError(f"{field} is too large.")
    return int(value) if whole else value


def connect(database=True):
    """Open a connection. database=False connects to the server only (used to create the DB)."""
    return pymysql.connect(
        **DB_CONFIG,
        database=db_name() if database else None,
        cursorclass=DictCursor,
        autocommit=False,
        charset="utf8mb4",
    )


@contextmanager
def transaction():
    """Yield a cursor; commit if the block finishes, roll back everything if it raises.

    Stock and order updates always go through this so a failure never leaves a
    half-finished change in the database.
    """
    conn = connect()
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def query(sql, params=None):
    """Run a read-only query and return all rows as dicts."""
    with transaction() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def query_one(sql, params=None):
    rows = query(sql, params)
    return rows[0] if rows else None


def show_qty(value):
    """A stock quantity for people to read: 180.000 -> 180, 0.250 -> 0.25."""
    return format(Decimal(value).normalize(), "f")


def audit(cur, user_id, action, table_name, record_id, details=""):
    """Record an important change with the responsible user (timestamp is set by MySQL)."""
    cur.execute(
        "INSERT INTO audit_log (user_id, action, table_name, record_id, details) "
        "VALUES (%s, %s, %s, %s, %s)",
        (user_id, action, table_name, record_id, details[:255]),
    )


def next_code(table, column, prefix, digits=3):
    """Next free code after the highest existing one with this prefix, e.g. ING011 -> ING012.

    table and column are fixed names from our own code, never user input.
    """
    rows = query(f"SELECT {column} AS code FROM {table} WHERE {column} LIKE %s", (prefix + "%",))
    numbers = [int(r["code"][len(prefix):]) for r in rows if r["code"][len(prefix):].isdigit()]
    return f"{prefix}{max(numbers, default=0) + 1:0{digits}d}"


def get_setting(key, default):
    row = query_one("SELECT setting_value FROM settings WHERE setting_key = %s", (key,))
    return row["setting_value"] if row else default
