"""Login, password storage, customer sign-up and role permissions (NFR Security, FR-08)."""
import pytest

import db
from auth import PermissionDenied, can, login, register_customer, require
from db import ValidationError
from seed import DEMO_PASSWORD


def test_passwords_are_stored_as_bcrypt_hashes():
    row = db.query_one("SELECT password_hash FROM users WHERE username = 'admin'")
    assert row["password_hash"] != DEMO_PASSWORD
    assert row["password_hash"].startswith("$2b$")


def test_login_success_returns_user_without_hash():
    user = login("manager", DEMO_PASSWORD)
    assert user["role"] == "manager"
    assert "password_hash" not in user


@pytest.mark.parametrize("username,password", [("manager", "wrong-pass1"), ("nobody", DEMO_PASSWORD)])
def test_login_failure_gives_same_generic_message(username, password):
    with pytest.raises(ValidationError, match="Incorrect username or password"):
        login(username, password)


def test_deactivated_account_cannot_log_in():
    register_customer("Temp User", "+960 7000000", "", "tempuser", "secret123")
    with db.transaction() as cur:
        cur.execute("UPDATE users SET is_active = FALSE WHERE username = 'tempuser'")
    with pytest.raises(ValidationError, match="deactivated"):
        login("tempuser", "secret123")


def test_tc04_unauthorised_user_cannot_adjust_stock(users):
    """TC-04: sales and production staff are denied stock adjustment; inventory staff are allowed."""
    for name in ("cashier", "baker", "aminath"):
        with pytest.raises(PermissionDenied):
            require(users[name], "adjust_stock")
    require(users["store"], "adjust_stock")


@pytest.mark.parametrize("action", ["change_price", "cancel_order", "view_reports"])
def test_restricted_actions_limited_to_managers_and_admins(users, action):
    allowed = {name for name, u in users.items() if can(u, action)}
    assert allowed == {"admin", "manager"}


def test_customer_can_register_and_log_in():
    register_customer("Fathimath Nisha", "+960 7911111", "nisha@example.com", "nisha", "cake1234")
    user = login("nisha", "cake1234")
    assert user["role"] == "customer" and user["customer_id"]


@pytest.mark.parametrize(
    "fields,message",
    [
        (("", "+960 7911112", "", "newcust1", "cake1234"), "full name"),
        (("A Person", "abc", "", "newcust1", "cake1234"), "phone"),
        (("A Person", "+960 7911112", "bad-email", "newcust1", "cake1234"), "email"),
        (("A Person", "+960 7911112", "", "x", "cake1234"), "Username"),
        (("A Person", "+960 7911112", "", "newcust1", "short"), "Password"),
        (("A Person", "+960 7911112", "", "newcust1", "lettersonly"), "Password"),
        (("A Person", "+960 7911112", "", "admin", "cake1234"), "already taken"),
    ],
)
def test_customer_registration_validation(fields, message):
    with pytest.raises(ValidationError, match=message):
        register_customer(*fields)


def test_failed_transaction_leaves_no_partial_changes():
    """NFR Reliability: an error inside transaction() rolls back everything already written."""
    before = db.query_one("SELECT COUNT(*) n FROM customers")["n"]
    with pytest.raises(RuntimeError):
        with db.transaction() as cur:
            cur.execute("INSERT INTO customers (full_name, phone) VALUES ('Ghost', '+960 7000001')")
            raise RuntimeError("simulated failure")
    assert db.query_one("SELECT COUNT(*) n FROM customers")["n"] == before


def test_password_longer_than_bcrypt_limit_is_refused_not_a_crash():
    with pytest.raises(ValidationError, match="too long"):
        register_customer("Long Pw", "7771234", "", "longpw1", "Aa1!" * 25)
    with pytest.raises(ValidationError, match="Incorrect"):
        login("admin", "Z" * 100)


def test_deactivation_and_role_change_apply_to_a_session_already_logged_in(users):
    import admin
    uid = admin.create_user(users["admin"], "liveuser1", "Live User", "manager", "Strong#Pass1")
    session = login("liveuser1", "Strong#Pass1")
    require(session, "change_price")
    admin.update_user(users["admin"], uid, "Live User", "sales", True)
    with pytest.raises(PermissionDenied, match="Sales Staff"):
        require(session, "change_price")
    admin.update_user(users["admin"], uid, "Live User", "sales", False)
    with pytest.raises(PermissionDenied, match="deactivated"):
        require(session, "record_sale")


def test_database_errors_become_plain_messages():
    import pymysql
    from ui import db_error_message
    too_long = pymysql.err.DataError(1406, "Data too long for column 'full_name' at row 1")
    too_big = pymysql.err.DataError(1264, "Out of range value for column 'price' at row 1")
    no_db = pymysql.err.OperationalError(1049, "Unknown database 'sbms'")
    no_server = pymysql.err.OperationalError(2003, "Can't connect to MySQL server")
    assert db_error_message(too_long) == "The full name is too long. Please shorten it."
    assert db_error_message(too_big) == "The price is too large."
    assert "seed.py" in db_error_message(no_db)
    assert "Cannot reach" in db_error_message(no_server)


def test_five_wrong_passwords_lock_the_account_for_15_minutes_and_are_audited():
    register_customer("Lock Test", "+960 7922222", "", "locktest", "cake1234")
    for _ in range(4):
        with pytest.raises(ValidationError, match="Incorrect"):
            login("locktest", "wrong-pass1")
    assert login("locktest", "cake1234")  # 4 wrong then right: not locked, and the count starts again
    for _ in range(5):
        with pytest.raises(ValidationError, match="Incorrect"):
            login("locktest", "wrong-pass1")
    with pytest.raises(ValidationError, match="Incorrect username or password"):
        login("locktest", "cake1234")  # even the right password is refused while locked...
    with pytest.raises(ValidationError) as unknown:
        login("no_such_user", "cake1234")  # ...with the same message an unknown username gets
    with pytest.raises(ValidationError) as locked:
        login("locktest", "cake1234")
    assert str(unknown.value) == str(locked.value)
    assert db.query_one("SELECT locked_until FROM users WHERE username = 'locktest'")["locked_until"]
    entry = db.query_one("SELECT a.details FROM audit_log a JOIN users u ON u.user_id = a.record_id "
                         "WHERE a.action = 'account_locked' AND u.username = 'locktest'")
    assert "5 wrong passwords" in entry["details"]

    with db.transaction() as cur:  # 15 minutes later
        cur.execute("UPDATE users SET locked_until = NOW() - INTERVAL 1 SECOND WHERE username = 'locktest'")
    assert login("locktest", "cake1234")
