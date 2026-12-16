"""User accounts, settings and audit log (Administrator role, NFR Security and Auditability)."""
from datetime import date

import pytest

import db
from admin import audit_entries, create_user, list_users, reset_password, save_settings, update_user
from auth import PermissionDenied, login
from db import ValidationError
from inventory import near_expiry_days

TODAY = date.today()


def test_admin_creates_staff_account_that_can_log_in(users):
    user_id = create_user(users["admin"], "newbaker", "New Baker", "production", "flour2026")
    assert login("newbaker", "flour2026")["role"] == "production"
    entry = db.query_one("SELECT * FROM audit_log WHERE action='user_created' AND record_id=%s", (user_id,))
    assert entry["user_id"] == users["admin"]["user_id"]


@pytest.mark.parametrize("username,name,role,password,message", [
    ("admin", "Dup", "sales", "abc12345", "already taken"),
    ("x", "Short", "sales", "abc12345", "Username"),
    ("weakpw", "Weak", "sales", "short", "Password"),
    ("nocust", "Cust", "customer", "abc12345", "staff role"),
    ("noname", " ", "sales", "abc12345", "full name"),
])
def test_create_user_validation(users, username, name, role, password, message):
    with pytest.raises(ValidationError, match=message):
        create_user(users["admin"], username, name, role, password)


def test_deactivated_user_cannot_log_in_and_change_is_audited(users):
    user_id = create_user(users["admin"], "leaver", "Leaving Staff", "sales", "bye12345")
    update_user(users["admin"], user_id, "Leaving Staff", "sales", False)
    with pytest.raises(ValidationError, match="deactivated"):
        login("leaver", "bye12345")
    entry = db.query_one("SELECT details FROM audit_log WHERE action='user_updated' AND record_id=%s", (user_id,))
    assert "active: True -> False" in entry["details"]


def test_admin_cannot_lock_themselves_out(users):
    me = users["admin"]
    with pytest.raises(ValidationError, match="your own"):
        update_user(me, me["user_id"], me["full_name"], "admin", False)
    with pytest.raises(ValidationError, match="your own"):
        update_user(me, me["user_id"], me["full_name"], "manager", True)


def test_customer_account_cannot_become_staff(users):
    with pytest.raises(ValidationError, match="staff role"):
        update_user(users["admin"], users["aminath"]["user_id"], "Aminath Riza", "manager", True)


def test_password_reset_works_and_is_audited_without_the_password(users):
    user_id = create_user(users["admin"], "forgetful", "Forgetful Staff", "inventory", "first1234")
    reset_password(users["admin"], user_id, "second1234")
    assert login("forgetful", "second1234")
    entry = db.query_one("SELECT details FROM audit_log WHERE action='password_reset' AND record_id=%s", (user_id,))
    assert "second1234" not in entry["details"]


def test_password_reset_unlocks_a_locked_account(users):
    user_id = create_user(users["admin"], "lockedout", "Locked Staff", "sales", "first1234")
    for _ in range(5):
        with pytest.raises(ValidationError):
            login("lockedout", "wrong-pass1")
    with pytest.raises(ValidationError):
        login("lockedout", "first1234")  # locked, so even the right password is refused
    reset_password(users["admin"], user_id, "second1234")
    assert login("lockedout", "second1234")


def test_near_expiry_setting_is_validated_and_used(users):
    for bad in ("0", "61", "abc"):
        with pytest.raises(ValidationError):
            save_settings(users["admin"], bad)
    save_settings(users["admin"], "7")
    assert near_expiry_days() == 7
    save_settings(users["admin"], "3")  # put the demo value back for other tests
    assert any(e["action"] == "setting_changed" for e in audit_entries(users["admin"], TODAY, TODAY))


def test_audit_log_filters_by_action(users):
    rows = audit_entries(users["admin"], TODAY, TODAY, "user_created")
    assert rows and all(r["action"] == "user_created" for r in rows)


@pytest.mark.parametrize("name", ["manager", "cashier", "baker", "store", "aminath"])
def test_only_admins_manage_accounts(users, name):
    with pytest.raises(PermissionDenied):
        list_users(users[name])
    with pytest.raises(PermissionDenied):
        create_user(users[name], "sneaky", "Sneaky", "admin", "abc12345")
    with pytest.raises(PermissionDenied):
        audit_entries(users[name], TODAY, TODAY)


def test_audit_log_dates_must_be_in_order(users):
    with pytest.raises(ValidationError, match="on or before"):
        audit_entries(users["admin"], TODAY, date(2000, 1, 1))


def test_audit_log_is_newest_first_by_time(users):
    """Found in manual testing: backdated demo entries came out of date order."""
    rows = audit_entries(users["admin"], date(2000, 1, 1), TODAY)
    times = [r["created_at"] for r in rows]
    assert times == sorted(times, reverse=True)


def test_admin_sees_which_accounts_are_locked(users):
    user_id = create_user(users["admin"], "lockseen", "Lock Seen", "sales", "first1234")
    for _ in range(5):
        with pytest.raises(ValidationError):
            login("lockseen", "wrong-pass1")
    status = next(u for u in list_users(users["admin"]) if u["user_id"] == user_id)["status"]
    assert status.startswith("Locked until")
    reset_password(users["admin"], user_id, "second1234")
    assert next(u for u in list_users(users["admin"]) if u["user_id"] == user_id)["status"] == "Active"
