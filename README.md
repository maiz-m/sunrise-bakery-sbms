# Sunrise Bakery Management System (SBMS)

UFCF7S-30-2 Systems Development Group Project. A desktop system for Sunrise Bakery to manage products,
ingredients and suppliers, production batches, customer and special orders, counter sales and reports.

Built with Python 3, Tkinter and MySQL (PyMySQL driver). Passwords are hashed with bcrypt.

## Team

| Member | ID | Responsible for |
|---|---|---|
| Ahmed Maaiz Mohamed (team leader / Scrum Master) | 25046923 | Database setup, login and roles, manager dashboard and reports, admin |
| Ahmed Zahil Zahir | 25046936 | Product catalogue, ingredients and suppliers, production planning and batches |
| Ibrahim Nasih | 25050144 | Customer and special orders, counter sales, customer portal, testing |

## Setup

1. Install Python 3.9+ with Tk 8.6 or newer (the python.org installer or Homebrew) and MySQL 8+, and start MySQL.
   On a Mac, do not use the `python3` that comes with Xcode: its Tk 8.5 shows a blank black window.
2. Create a virtual environment and install the packages:

   ```bash
   cd code
   python3 -m venv .venv
   source .venv/bin/activate
   pip install -r requirements.txt
   ```

3. If your MySQL login is not `root` with no password, set it first:

   ```bash
   export SBMS_DB_USER=root SBMS_DB_PASSWORD=yourpassword
   ```

4. Create the database with demo data, then start the app:

   ```bash
   python seed.py
   python app.py
   ```

## Demo accounts

Every demo account uses the password `Bakery2026!`.

| Username | Role |
|---|---|
| admin | Administrator |
| manager | Bakery Manager |
| baker | Production Staff |
| cashier | Sales Staff |
| store | Inventory Staff |
| aminath | Customer |

Customers can also create their own account from the login screen.

## Tests

```bash
cd code
python -m pytest
```

The tests build their own `sbms_test` database, so they never change the main `sbms` data.

## Code layout

| File | Purpose |
|---|---|
| `schema.sql` | All tables with primary keys, foreign keys, unique and check constraints |
| `seed.py` | Builds the database and loads demo data |
| `db.py` | Database connection, transactions and the audit log |
| `auth.py` | Login, password hashing, customer sign-up and role permissions |
| `ui.py` | Shared Tkinter helpers (tables, forms, date pickers, error messages) |
| `app.py` | Login screen and main window; shows only the tabs a role may use |
| `products.py`, `inventory.py`, `production.py` | Product catalogue, stock and suppliers, production |
| `orders.py`, `sales.py`, `customer.py` | Customer orders, counter sales, customer portal |
| `reports.py`, `admin.py` | Manager dashboard and reports, user accounts and settings |
| `tests/` | Automated tests for the business rules |
