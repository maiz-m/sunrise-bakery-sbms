-- Sunrise Bakery Management System (SBMS) database schema
-- MySQL 8+ (InnoDB, utf8mb4). Run through seed.py, which creates the database first.

CREATE TABLE customers (
    customer_id   INT AUTO_INCREMENT PRIMARY KEY,
    full_name     VARCHAR(100) NOT NULL,
    phone         VARCHAR(20)  NOT NULL,
    email         VARCHAR(120) UNIQUE,
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE users (
    user_id       INT AUTO_INCREMENT PRIMARY KEY,
    username      VARCHAR(30)  NOT NULL UNIQUE,
    password_hash VARCHAR(100) NOT NULL,
    full_name     VARCHAR(100) NOT NULL,
    role          ENUM('admin','manager','production','sales','inventory','customer') NOT NULL,
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    failed_logins INT NOT NULL DEFAULT 0,   -- wrong passwords in a row
    locked_until  DATETIME,                 -- set after MAX_FAILED_LOGINS, cleared by time or a password reset
    customer_id   INT UNIQUE,
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
    -- a customer login must point at its customer record, staff logins must not
    CHECK ((role = 'customer') = (customer_id IS NOT NULL))
);

CREATE TABLE settings (
    setting_key   VARCHAR(50) PRIMARY KEY,
    setting_value VARCHAR(100) NOT NULL
);

CREATE TABLE product_categories (
    category_id   INT AUTO_INCREMENT PRIMARY KEY,
    name          VARCHAR(50) NOT NULL UNIQUE
);

CREATE TABLE products (
    product_id    INT AUTO_INCREMENT PRIMARY KEY,
    product_code  VARCHAR(20)  NOT NULL UNIQUE,
    name          VARCHAR(100) NOT NULL,
    category_id   INT NOT NULL,
    description   VARCHAR(255) NOT NULL DEFAULT '',
    price         DECIMAL(10,2) NOT NULL CHECK (price >= 0),
    stock_qty     INT NOT NULL DEFAULT 0 CHECK (stock_qty >= 0),
    is_active     BOOLEAN NOT NULL DEFAULT TRUE,
    image         MEDIUMBLOB NULL,  -- product photo, stored as a resized JPEG
    FOREIGN KEY (category_id) REFERENCES product_categories(category_id),
    INDEX idx_products_name (name)
);

CREATE TABLE suppliers (
    supplier_id    INT AUTO_INCREMENT PRIMARY KEY,
    name           VARCHAR(100) NOT NULL UNIQUE,
    contact_person VARCHAR(100) NOT NULL DEFAULT '',
    phone          VARCHAR(20)  NOT NULL DEFAULT '',
    email          VARCHAR(120) NOT NULL DEFAULT '',
    address        VARCHAR(255) NOT NULL DEFAULT '',
    is_active      BOOLEAN NOT NULL DEFAULT TRUE
);

CREATE TABLE ingredients (
    ingredient_id   INT AUTO_INCREMENT PRIMARY KEY,
    ingredient_code VARCHAR(20)  NOT NULL UNIQUE,
    name            VARCHAR(100) NOT NULL,
    unit            ENUM('kg','g','l','ml','pcs') NOT NULL,
    current_qty     DECIMAL(12,3) NOT NULL DEFAULT 0 CHECK (current_qty >= 0),
    reorder_level   DECIMAL(12,3) NOT NULL DEFAULT 0 CHECK (reorder_level >= 0),
    supplier_id     INT,
    FOREIGN KEY (supplier_id) REFERENCES suppliers(supplier_id)
);

CREATE TABLE ingredient_deliveries (
    delivery_id   INT AUTO_INCREMENT PRIMARY KEY,
    supplier_id   INT NOT NULL,
    delivery_date DATE NOT NULL,
    reference     VARCHAR(50) NOT NULL,
    received_by   INT NOT NULL,
    created_at    DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (supplier_id) REFERENCES suppliers(supplier_id),
    FOREIGN KEY (received_by) REFERENCES users(user_id),
    INDEX idx_deliveries_date (delivery_date)
);

CREATE TABLE ingredient_batches (
    batch_id      INT AUTO_INCREMENT PRIMARY KEY,
    ingredient_id INT NOT NULL,
    delivery_id   INT,
    batch_number  VARCHAR(30) NOT NULL,
    qty_received  DECIMAL(12,3) NOT NULL CHECK (qty_received > 0),
    qty_remaining DECIMAL(12,3) NOT NULL CHECK (qty_remaining >= 0),
    expiry_date   DATE NOT NULL,
    FOREIGN KEY (ingredient_id) REFERENCES ingredients(ingredient_id),
    FOREIGN KEY (delivery_id) REFERENCES ingredient_deliveries(delivery_id),
    UNIQUE (ingredient_id, batch_number),
    CHECK (qty_remaining <= qty_received),
    INDEX idx_batches_expiry (expiry_date)
);

CREATE TABLE recipes (
    recipe_id      INT AUTO_INCREMENT PRIMARY KEY,
    product_id     INT NOT NULL,
    standard_yield INT NOT NULL CHECK (standard_yield > 0),
    is_active      BOOLEAN NOT NULL DEFAULT TRUE,
    created_at     DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);

CREATE TABLE recipe_ingredients (
    recipe_id     INT NOT NULL,
    ingredient_id INT NOT NULL,
    quantity      DECIMAL(12,3) NOT NULL CHECK (quantity > 0),
    PRIMARY KEY (recipe_id, ingredient_id),
    FOREIGN KEY (recipe_id) REFERENCES recipes(recipe_id),
    FOREIGN KEY (ingredient_id) REFERENCES ingredients(ingredient_id)
);

CREATE TABLE production_batches (
    production_id   INT AUTO_INCREMENT PRIMARY KEY,
    product_id      INT NOT NULL,
    recipe_id       INT NOT NULL,
    production_date DATE NOT NULL,
    planned_qty     INT NOT NULL CHECK (planned_qty > 0),
    actual_qty      INT CHECK (actual_qty >= 0),
    waste_qty       INT NOT NULL DEFAULT 0 CHECK (waste_qty >= 0),
    staff_id        INT NOT NULL,
    status          ENUM('Planned','Completed','Cancelled') NOT NULL DEFAULT 'Planned',
    notes           VARCHAR(255) NOT NULL DEFAULT '',
    created_by      INT NOT NULL,
    created_at      DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    completed_at    DATETIME,
    FOREIGN KEY (product_id) REFERENCES products(product_id),
    FOREIGN KEY (recipe_id) REFERENCES recipes(recipe_id),
    FOREIGN KEY (staff_id) REFERENCES users(user_id),
    FOREIGN KEY (created_by) REFERENCES users(user_id),
    CHECK (actual_qty IS NULL OR waste_qty <= actual_qty),
    INDEX idx_production_date (production_date)
);

CREATE TABLE production_ingredient_usage (
    usage_id            INT AUTO_INCREMENT PRIMARY KEY,
    production_id       INT NOT NULL,
    ingredient_id       INT NOT NULL,
    ingredient_batch_id INT NOT NULL,
    quantity_used       DECIMAL(12,3) NOT NULL CHECK (quantity_used > 0),
    FOREIGN KEY (production_id) REFERENCES production_batches(production_id),
    FOREIGN KEY (ingredient_id) REFERENCES ingredients(ingredient_id),
    FOREIGN KEY (ingredient_batch_id) REFERENCES ingredient_batches(batch_id)
);

CREATE TABLE customer_orders (
    order_id              INT AUTO_INCREMENT PRIMARY KEY,
    order_ref             VARCHAR(20) NOT NULL UNIQUE,
    customer_id           INT NOT NULL,
    order_date            DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    collection_datetime   DATETIME NOT NULL,
    total_cost            DECIMAL(10,2) NOT NULL CHECK (total_cost >= 0),
    status                ENUM('Received','Confirmed','In Preparation','Ready for Collection','Collected','Cancelled')
                          NOT NULL DEFAULT 'Received',
    is_special            BOOLEAN NOT NULL DEFAULT FALSE,
    cake_size             VARCHAR(30)  NOT NULL DEFAULT '',
    flavour               VARCHAR(50)  NOT NULL DEFAULT '',
    design_notes          VARCHAR(255) NOT NULL DEFAULT '',
    instructions          VARCHAR(255) NOT NULL DEFAULT '',
    preparation_confirmed BOOLEAN NOT NULL DEFAULT FALSE,
    created_by            INT,
    FOREIGN KEY (customer_id) REFERENCES customers(customer_id),
    FOREIGN KEY (created_by) REFERENCES users(user_id),
    INDEX idx_orders_status (status),
    INDEX idx_orders_collection (collection_datetime)
);

CREATE TABLE order_items (
    order_item_id INT AUTO_INCREMENT PRIMARY KEY,
    order_id      INT NOT NULL,
    product_id    INT NOT NULL,
    quantity      INT NOT NULL CHECK (quantity > 0),
    unit_price    DECIMAL(10,2) NOT NULL CHECK (unit_price >= 0),
    FOREIGN KEY (order_id) REFERENCES customer_orders(order_id),
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);

CREATE TABLE sales (
    sale_id        INT AUTO_INCREMENT PRIMARY KEY,
    sale_datetime  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    staff_id       INT NOT NULL,
    total          DECIMAL(10,2) NOT NULL CHECK (total >= 0),
    payment_method ENUM('Cash','Card','Other') NOT NULL,
    FOREIGN KEY (staff_id) REFERENCES users(user_id),
    INDEX idx_sales_datetime (sale_datetime)
);

CREATE TABLE sale_items (
    sale_item_id INT AUTO_INCREMENT PRIMARY KEY,
    sale_id      INT NOT NULL,
    product_id   INT NOT NULL,
    quantity     INT NOT NULL CHECK (quantity > 0),
    unit_price   DECIMAL(10,2) NOT NULL CHECK (unit_price >= 0),
    FOREIGN KEY (sale_id) REFERENCES sales(sale_id),
    FOREIGN KEY (product_id) REFERENCES products(product_id)
);

-- every stock change for ingredients and products; quantity is + for in, - for out
CREATE TABLE stock_movements (
    movement_id         INT AUTO_INCREMENT PRIMARY KEY,
    ingredient_id       INT,
    product_id          INT,
    ingredient_batch_id INT,
    movement_type       ENUM('delivery','production_use','production_output','sale','order_collection','waste','adjustment') NOT NULL,
    quantity            DECIMAL(12,3) NOT NULL,
    reason              VARCHAR(255) NOT NULL DEFAULT '',
    user_id             INT NOT NULL,
    created_at          DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (ingredient_id) REFERENCES ingredients(ingredient_id),
    FOREIGN KEY (product_id) REFERENCES products(product_id),
    FOREIGN KEY (ingredient_batch_id) REFERENCES ingredient_batches(batch_id),
    FOREIGN KEY (user_id) REFERENCES users(user_id),
    CHECK ((ingredient_id IS NULL) <> (product_id IS NULL)),
    INDEX idx_movements_created (created_at)
);

-- price changes, stock adjustments, order cancellations and account changes
CREATE TABLE audit_log (
    audit_id    INT AUTO_INCREMENT PRIMARY KEY,
    user_id     INT NOT NULL,
    action      VARCHAR(50) NOT NULL,
    table_name  VARCHAR(50) NOT NULL,
    record_id   INT NOT NULL,
    details     VARCHAR(255) NOT NULL DEFAULT '',
    created_at  DATETIME NOT NULL DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(user_id),
    INDEX idx_audit_created (created_at)
);
