"""Product catalogue rules (FR-01, data validation, price-change audit)."""
import pytest

import db
from auth import PermissionDenied
from db import ValidationError
from products import (availability, list_categories, next_product_code, prepare_picture, product_picture,
                      save_product, search_products, set_product_active)


@pytest.fixture
def bread_id():
    return next(c["category_id"] for c in list_categories() if c["name"] == "Bread")


def test_add_product_and_find_it_by_search(users, bread_id):
    save_product(users["manager"], None, "br900", "Seeded Rye", bread_id, "Rye loaf", "32.50")
    rows = search_products("rye")
    assert [r["product_code"] for r in rows] == ["BR900"]  # code is stored in capitals
    assert rows[0]["availability"] == "Out of stock"


def test_duplicate_product_code_rejected(users, bread_id):
    with pytest.raises(ValidationError, match="already used"):
        save_product(users["manager"], None, "BR001", "Copy", bread_id, "", "10")


@pytest.mark.parametrize("price,message", [("-1", "negative"), ("abc", "number"), ("1.234", "decimal places")])
def test_invalid_price_rejected(users, bread_id, price, message):
    with pytest.raises(ValidationError, match=message):
        save_product(users["manager"], None, "BR901", "Bad Price", bread_id, "", price)


def test_missing_fields_rejected(users, bread_id):
    with pytest.raises(ValidationError, match="name"):
        save_product(users["manager"], None, "BR902", "  ", bread_id, "", "10")
    with pytest.raises(ValidationError, match="category"):
        save_product(users["manager"], None, "BR902", "Bun", None, "", "10")


def test_price_change_is_audited_with_user(users, bread_id):
    pid = save_product(users["manager"], None, "BR903", "Bagel", bread_id, "", "12.00")
    save_product(users["manager"], pid, "BR903", "Bagel", bread_id, "", "13.50")
    entry = db.query_one("SELECT * FROM audit_log WHERE action='price_change' AND record_id=%s", (pid,))
    assert entry["user_id"] == users["manager"]["user_id"]
    assert "12.00 -> 13.50" in entry["details"]


def test_unauthorised_staff_cannot_change_products(users, bread_id):
    for name in ("cashier", "baker", "store"):
        with pytest.raises(PermissionDenied):
            save_product(users[name], None, "BR904", "Nope", bread_id, "", "5")


def test_deactivated_product_hidden_from_default_search(users, bread_id):
    pid = save_product(users["manager"], None, "BR905", "Old Loaf", bread_id, "", "9")
    set_product_active(users["manager"], pid, False)
    assert not search_products("Old Loaf")
    assert search_products("Old Loaf", include_inactive=True)[0]["status"] == "Inactive"


def test_availability_labels():
    assert availability(0, True) == "Out of stock"
    assert availability(3, True) == "Low (3)"
    assert availability(20, True) == "In stock (20)"
    assert availability(20, False) == "Inactive"


def test_next_product_code_follows_category_series(users):
    categories = {c["name"]: c["category_id"] for c in list_categories()}
    assert next_product_code(categories["Pastries"]) == "PS003"  # seeded PS001, PS002
    code = next_product_code(categories["Biscuits"])
    save_product(users["manager"], None, code, "Oat Biscuits", categories["Biscuits"], "", "20")
    assert next_product_code(categories["Biscuits"]) == f"BS{int(code[2:]) + 1:03d}"


def test_picture_is_resized_to_jpeg(tmp_path):
    from io import BytesIO
    from PIL import Image
    path = tmp_path / "cake.png"
    Image.new("RGBA", (1600, 1200), (200, 120, 60, 0)).save(path)  # large and fully transparent
    data = prepare_picture(path)
    with Image.open(BytesIO(data)) as img:
        assert img.format == "JPEG" and max(img.size) == 600
        assert img.getpixel((0, 0)) == (255, 255, 255)  # transparency becomes white, not black


def test_non_picture_file_is_refused(tmp_path):
    path = tmp_path / "notes.txt"
    path.write_text("not a photo")
    with pytest.raises(ValidationError, match="cannot be opened as a picture"):
        prepare_picture(path)


def test_picture_kept_replaced_and_removed(users, bread_id, tmp_path):
    from PIL import Image
    path = tmp_path / "loaf.jpg"
    Image.new("RGB", (100, 80), "brown").save(path)
    pic = prepare_picture(path)
    code = next_product_code(bread_id)
    pid = save_product(users["manager"], None, code, "Picture Loaf", bread_id, "", "5.00", pic)
    assert product_picture(pid) == pic
    save_product(users["manager"], pid, code, "Picture Loaf", bread_id, "renamed", "5.00")  # None keeps it
    assert product_picture(pid) == pic
    save_product(users["manager"], pid, code, "Picture Loaf", bread_id, "", "5.00", b"")
    assert product_picture(pid) is None


def test_seed_loads_demo_photo_by_code(tmp_path, monkeypatch):
    import seed
    from PIL import Image
    Image.new("RGB", (900, 700), "tan").save(tmp_path / "BR001.png")
    monkeypatch.setattr(seed, "PHOTOS", tmp_path)
    assert seed.demo_photo("BR001")[:2] == b"\xff\xd8"  # stored as JPEG
    assert seed.demo_photo("XX999") is None
