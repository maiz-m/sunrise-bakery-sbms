"""Shared test setup: every run uses a fresh 'sbms_test' database with the demo data."""
import os
import sys
from pathlib import Path

os.environ["SBMS_DB_NAME"] = "sbms_test"  # never touch the real 'sbms' database
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest

import db
import seed


@pytest.fixture(scope="session", autouse=True)
def test_database():
    seed.reset_database()
    seed.seed_demo_data()


@pytest.fixture
def users():
    """Demo users by username, as login() would return them."""
    rows = db.query("SELECT user_id, username, full_name, role, is_active, customer_id FROM users")
    return {r["username"]: r for r in rows}
