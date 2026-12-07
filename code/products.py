"""Product catalogue: list, search, add, update and deactivate products (FR-01)."""
import re
import tkinter as tk
from io import BytesIO
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from PIL import Image, ImageOps, UnidentifiedImageError

from auth import can, require
from db import ValidationError, audit, next_code, parse_number, query, query_one, transaction
from ui import PAD, fill_table, form_window, labelled, make_table, photo, run_action, selected_id

CODE_RE = re.compile(r"^[A-Z0-9-]{2,20}$")
LOW_STOCK = 5  # finished products at or below this count show as "Low"
MAX_PICTURE_MB = 20
PICTURE_SIZE = 600  # longest side in pixels once resized, keeps the database small


# ---------- business rules ----------

def list_categories():
    return query("SELECT category_id, name FROM product_categories ORDER BY name")


def next_product_code(category_id):
    """Next code in the category's own series (Bread BR001, BR002 ...), from the prefix its products already use."""
    rows = query("SELECT p.product_code, c.name FROM product_categories c "
                 "LEFT JOIN products p ON p.category_id = c.category_id WHERE c.category_id = %s", (category_id,))
    if not rows:
        raise ValidationError("Please choose a category.")
    prefixes = [re.match(r"[A-Z]*", r["product_code"]).group() for r in rows if r["product_code"]]
    prefix = max(set(prefixes), key=prefixes.count) if any(prefixes) else rows[0]["name"][:2].upper()
    return next_code("products", "product_code", prefix)


def availability(stock_qty, is_active):
    if not is_active:
        return "Inactive"
    if stock_qty == 0:
        return "Out of stock"
    return f"Low ({stock_qty})" if stock_qty <= LOW_STOCK else f"In stock ({stock_qty})"


def search_products(text="", category_id=None, include_inactive=False):
    sql = ("SELECT p.product_id, p.product_code, p.name, c.name AS category, p.description, p.price, "
           "p.stock_qty, p.is_active FROM products p JOIN product_categories c ON c.category_id = p.category_id "
           "WHERE (p.name LIKE %s OR p.product_code LIKE %s)")
    like = f"%{text.strip()}%"
    params = [like, like]
    if category_id:
        sql += " AND p.category_id = %s"
        params.append(category_id)
    if not include_inactive:
        sql += " AND p.is_active"
    rows = query(sql + " ORDER BY p.product_code", params)
    for r in rows:
        r["availability"] = availability(r["stock_qty"], r["is_active"])
        r["status"] = "Active" if r["is_active"] else "Inactive"
    return rows


def prepare_picture(path):
    """Read a photo file and return it as resized JPEG bytes ready to store."""
    try:
        if Path(path).stat().st_size > MAX_PICTURE_MB * 1024 * 1024:
            raise ValidationError(f"The picture must be smaller than {MAX_PICTURE_MB} MB.")
        with Image.open(path) as img:
            img = ImageOps.exif_transpose(img)  # phone photos store their rotation separately
            if img.mode in ("RGBA", "LA", "P"):  # put transparent pictures on white, not black
                img = img.convert("RGBA")
                flat = Image.new("RGB", img.size, "white")
                flat.paste(img, mask=img.getchannel("A"))
                img = flat
            img = img.convert("RGB")
            img.thumbnail((PICTURE_SIZE, PICTURE_SIZE))
    except (UnidentifiedImageError, OSError):
        raise ValidationError("That file cannot be opened as a picture. Please choose a JPEG or PNG photo.")
    out = BytesIO()
    img.save(out, "JPEG", quality=85)
    return out.getvalue()


def product_picture(product_id):
    row = query_one("SELECT image FROM products WHERE product_id = %s", (product_id,))
    return row["image"] if row else None


def save_product(user, product_id, code, name, category_id, description, price_text, picture=None):
    """Add a product (product_id=None) or update one. Returns the product_id.

    picture: JPEG bytes from prepare_picture(), None to leave the picture as it is, or b"" to remove it.
    """
    require(user, "manage_products")
    code, name, description = code.strip().upper(), name.strip(), description.strip()
    if not CODE_RE.match(code):
        raise ValidationError("Product code must be 2-20 capital letters, numbers or dashes (e.g. BR004).")
    if not name:
        raise ValidationError("Please enter a product name.")
    if not category_id:
        raise ValidationError("Please choose a category.")
    if len(description) > 255:
        raise ValidationError("Description must be 255 characters or fewer.")
    price = parse_number(price_text, "Price", allow_zero=True, places=2)

    with transaction() as cur:
        cur.execute("SELECT product_id FROM products WHERE product_code = %s", (code,))
        clash = cur.fetchone()
        if clash and clash["product_id"] != product_id:
            raise ValidationError(f"Product code {code} is already used by another product.")
        if product_id is None:
            require(user, "change_price")
            cur.execute(
                "INSERT INTO products (product_code, name, category_id, description, price, image) "
                "VALUES (%s,%s,%s,%s,%s,%s)",
                (code, name, category_id, description, price, picture or None),
            )
            return cur.lastrowid

        cur.execute("SELECT price FROM products WHERE product_id = %s FOR UPDATE", (product_id,))
        old = cur.fetchone()
        if not old:
            raise ValidationError("This product no longer exists.")
        if old["price"] != price:
            require(user, "change_price")
            audit(cur, user["user_id"], "price_change", "products", product_id, f"{code}: {old['price']} -> {price}")
        cur.execute(
            "UPDATE products SET product_code=%s, name=%s, category_id=%s, description=%s, price=%s "
            "WHERE product_id=%s",
            (code, name, category_id, description, price, product_id),
        )
        if picture is not None:
            cur.execute("UPDATE products SET image = %s WHERE product_id = %s", (picture or None, product_id))
        return product_id


def set_product_active(user, product_id, active):
    require(user, "manage_products")
    with transaction() as cur:
        cur.execute("UPDATE products SET is_active = %s WHERE product_id = %s", (active, product_id))
    return True


# ---------- screen ----------

COLUMNS = [("product_code", "Code", 70), ("name", "Name", 200), ("category", "Category", 90),
           ("description", "Description", 240), ("price", "Price", 70), ("availability", "Availability", 110),
           ("status", "Status", 70)]


class ProductsTab(ttk.Frame):
    def __init__(self, parent, user):
        super().__init__(parent, padding=8)
        self.user = user
        self.categories = {c["name"]: c["category_id"] for c in list_categories()}

        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Label(bar, text="Search").pack(side="left")
        self.search = ttk.Entry(bar, width=24)
        self.search.pack(side="left", **PAD)
        self.search.bind("<KeyRelease>", lambda e: self.refresh())
        ttk.Label(bar, text="Category").pack(side="left")
        self.category = ttk.Combobox(bar, values=["All"] + list(self.categories), state="readonly", width=12)
        self.category.set("All")
        self.category.pack(side="left", **PAD)
        self.category.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        self.show_inactive = tk.BooleanVar(value=False)
        ttk.Checkbutton(bar, text="Show inactive", variable=self.show_inactive, command=self.refresh).pack(side="left")

        if can(user, "manage_products"):
            ttk.Button(bar, text="Activate / Deactivate", command=self.toggle_active).pack(side="right", **PAD)
            ttk.Button(bar, text="Edit", command=self.edit).pack(side="right", **PAD)
            ttk.Button(bar, text="Add product", command=lambda: self.open_form(None)).pack(side="right", **PAD)

        frame, self.table = make_table(self, COLUMNS, height=18)
        frame.pack(fill="both", expand=True, pady=(8, 0))
        if can(user, "manage_products"):
            self.table.bind("<Double-1>", lambda e: self.edit())
        self.refresh()

    def refresh(self):
        rows = run_action(search_products, self.search.get(), self.categories.get(self.category.get()),
                          self.show_inactive.get())
        if rows is not None:
            self.rows = {r["product_id"]: r for r in rows}
            fill_table(self.table, rows, "product_id",
                       tag_for=lambda r: "muted" if not r["is_active"] else ("warning" if r["stock_qty"] <= LOW_STOCK else None))

    def edit(self):
        pid = selected_id(self.table)
        if pid is None:
            messagebox.showinfo("Edit product", "Please select a product first.")
            return
        self.open_form(self.rows[pid])

    def toggle_active(self):
        pid = selected_id(self.table)
        if pid is None:
            messagebox.showinfo("Activate / Deactivate", "Please select a product first.")
            return
        product = self.rows[pid]
        if run_action(set_product_active, self.user, pid, not product["is_active"],
                      success=f"{product['name']} is now {'inactive' if product['is_active'] else 'active'}."):
            self.refresh()

    def open_form(self, product):
        win, body = form_window(self, "Edit product" if product else "Add product")
        code = labelled(body, "Product code", ttk.Entry(body, width=30), 0)
        name = labelled(body, "Name", ttk.Entry(body, width=30), 1)
        category = labelled(body, "Category", ttk.Combobox(body, values=list(self.categories), state="readonly"), 2)
        description = labelled(body, "Description", ttk.Entry(body, width=30), 3)
        price = labelled(body, "Selling price", ttk.Entry(body, width=30), 4)
        if product:
            code.insert(0, product["product_code"])
            name.insert(0, product["name"])
            category.set(product["category"])
            description.insert(0, product["description"])
            price.insert(0, str(product["price"]))
        else:
            def fill_code(event):  # new product: suggest the next code in the chosen category
                code.delete(0, "end")
                code.insert(0, run_action(next_product_code, self.categories[category.get()]) or "")
            category.bind("<<ComboboxSelected>>", fill_code)
        if not can(self.user, "change_price"):
            price.state(["disabled"])

        # picture: None = unchanged, b"" = removed, bytes = newly chosen
        chosen = {"picture": None, "shown": product_picture(product["product_id"]) if product else None}
        ttk.Label(body, text="Picture").grid(row=5, column=0, sticky="nw", **PAD)
        box = ttk.Frame(body)
        box.grid(row=5, column=1, sticky="w", **PAD)
        preview = tk.Label(box, width=22, height=7, text="No picture", relief="groove")
        preview.grid(row=0, column=0, rowspan=2)

        def show(data):
            chosen["shown"] = data
            if data:
                preview.image = photo(data, 180, 120)
                preview.configure(image=preview.image, width=180, height=120, text="")
            else:
                preview.image = None
                preview.configure(image="", width=22, height=7, text="No picture")

        def choose():
            path = filedialog.askopenfilename(parent=win, title="Choose a product picture", filetypes=[
                ("Pictures", "*.jpg *.jpeg *.png *.gif *.webp *.heic *.bmp"), ("All files", "*.*")])
            if path:
                data = run_action(prepare_picture, path)
                if data:
                    chosen["picture"] = data
                    show(data)

        def remove():
            chosen["picture"] = b""
            show(None)

        ttk.Button(box, text="Choose…", command=choose).grid(row=0, column=1, sticky="we", padx=(8, 0))
        ttk.Button(box, text="Remove", command=remove).grid(row=1, column=1, sticky="we", padx=(8, 0))
        show(chosen["shown"])

        def save():
            if run_action(save_product, self.user, product["product_id"] if product else None, code.get(), name.get(),
                          self.categories.get(category.get()), description.get(), price.get(), chosen["picture"],
                          success="Product saved.") is not None:
                win.destroy()
                self.refresh()

        ttk.Button(body, text="Save", style="Accent.TButton", command=save).grid(
            row=6, column=0, columnspan=2, sticky="we", pady=(10, 0))
