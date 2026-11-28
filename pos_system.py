import sqlite3
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timedelta
from getpass import getpass

from dotenv import load_dotenv

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Read .env into os.environ (if the file exists). Real environment variables win over .env,
# so on a server you can set CARD_TOKEN_SECRET directly and skip the file.
# The path is explicit because a WSGI server's working directory isn't the project folder.
load_dotenv(os.path.join(BASE_DIR, ".env"))

# SQLite file. Set DATABASE in .env so the real sales DB stays separate from the demo DB.
# A relative path is relative to the project folder, not the current directory.
DB_NAME = os.path.join(BASE_DIR, os.environ.get("DATABASE", "").strip() or "pos_database.db")


def demo_mode():
    """True only when DEMO_MODE=1. Off by default, so a real deployment can't
    accidentally expose the demo ordering page or accept seed data."""
    return os.environ.get("DEMO_MODE", "").strip() == "1"

# Simulated processor: these test cards are always declined, like Stripe's test numbers.
# Every other card that passes validation is approved.
DECLINED_TEST_CARDS = {"4000000000000002"}


# --- Payment errors ---
# Two exception types so the API can map them to different HTTP status codes.
class InvalidCardError(ValueError):
    """Card number is malformed (customer typo). Message is safe to show the user."""


class CardDeclinedError(Exception):
    """Card is well-formed but the (simulated) processor declined it."""


class ItemNotFoundError(LookupError):
    """Ordered item isn't on the menu."""


class ItemOutOfStockError(Exception):
    """Ordered item is on the menu but out of stock."""


# Order sources, stored in orders.source so reports can include/exclude seeded data.
ORDER_SOURCES = ("web_cart", "web_single", "terminal", "seed", "legacy")
MAX_QUANTITY = 99


def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    # SQLite ignores REFERENCES / ON DELETE CASCADE unless this is turned on per connection.
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def to_cents(price):
    """Dollars (float from menu) -> integer cents. round() avoids 8.99*100 = 898.9999."""
    return int(round(price * 100))


def setup_database():
    """Creates the database schema for the POS system."""
    conn = get_db_connection()
    cursor = conn.cursor()

    # LEGACY: one row per single-item sale, used before Phase 2. Nothing writes here any
    # more; rows are copied into orders/order_items once by _migrate_legacy_transactions.
    # Kept (not dropped) so no old data is ever lost.
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            item_name TEXT,
            category TEXT,
            amount REAL,
            card_token TEXT,
            card_last4 TEXT
        )
    ''')

    cursor.execute('''
        CREATE TABLE IF NOT EXISTS menu (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT,
            name TEXT UNIQUE,
            price REAL,
            description TEXT,
            in_stock INTEGER,
            cost REAL
        )
    ''')
    # Databases created before Phase 3 lack the cost column (food cost per item, for margins).
    if "cost" not in {row[1] for row in cursor.execute("PRAGMA table_info(menu)")}:
        cursor.execute("ALTER TABLE menu ADD COLUMN cost REAL")

    # One row per checkout. Money is integer cents so sums never drift.
    # card_token = HMAC-SHA256 of the card number (irreversible without the secret key),
    # card_last4 = last 4 digits for receipts. The full card number is never stored.
    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS orders (
            id           INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at   TEXT    NOT NULL,
            source       TEXT    NOT NULL CHECK (source IN {ORDER_SOURCES}),
            total_cents  INTEGER NOT NULL CHECK (total_cents >= 0),
            card_token   TEXT,
            card_last4   TEXT
        )
    ''')
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_orders_created_at ON orders(created_at)")

    # One row per distinct menu item in an order. Name, category and price are copied
    # at sale time so later menu edits don't rewrite sales history.
    cursor.execute(f'''
        CREATE TABLE IF NOT EXISTS order_items (
            id               INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id         INTEGER NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            menu_item_id     INTEGER REFERENCES menu(id),
            item_name        TEXT    NOT NULL,
            category         TEXT    NOT NULL,
            unit_price_cents INTEGER NOT NULL CHECK (unit_price_cents >= 0),
            quantity         INTEGER NOT NULL CHECK (quantity BETWEEN 1 AND {MAX_QUANTITY}),
            UNIQUE (order_id, menu_item_id)
        )
    ''')
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_order_items_order_id ON order_items(order_id)")

    _migrate_transactions_table(cursor)
    _migrate_legacy_transactions(cursor)
    _fix_category_typo(cursor)

    conn.commit()
    conn.close()


def _migrate_legacy_transactions(cursor):
    """Copies old `transactions` rows into orders/order_items (one order per row), once.

    Runs only while no 'legacy' orders exist yet, so restarting the server never
    duplicates them. Nothing writes to `transactions` any more, so nothing is missed.
    """
    already_done = cursor.execute(
        "SELECT 1 FROM orders WHERE source = 'legacy' LIMIT 1").fetchone()
    if already_done:
        return

    rows = cursor.execute('''
        SELECT t.timestamp, t.item_name, t.category, t.amount, t.card_token, t.card_last4, m.id
        FROM transactions t
        LEFT JOIN menu m ON m.name = t.item_name   -- NULL if the item was since removed
        ORDER BY t.id
    ''').fetchall()

    for timestamp, name, category, amount, token, last4, menu_id in rows:
        cents = to_cents(amount or 0)
        cursor.execute('''
            INSERT INTO orders (created_at, source, total_cents, card_token, card_last4)
            VALUES (?, 'legacy', ?, ?, ?)
        ''', (timestamp, cents, token, last4))
        cursor.execute('''
            INSERT INTO order_items
                (order_id, menu_item_id, item_name, category, unit_price_cents, quantity)
            VALUES (?, ?, ?, ?, ?, 1)
        ''', (cursor.lastrowid, menu_id, name, category or "General", cents))


def _fix_category_typo(cursor):
    """Renames the misspelled "Briyani" category in stored rows. Safe to run every startup:
    once fixed, the WHERE clauses match nothing. order_items keeps its own copy of the
    category (sales history), so it's fixed there too or reports would show two categories."""
    old, new = "Signature Specials (Briyani)", "Signature Specials (Biryani)"
    cursor.execute("UPDATE menu SET category = ? WHERE category = ?", (new, old))
    cursor.execute("UPDATE order_items SET category = ? WHERE category = ?", (new, old))


def _migrate_transactions_table(cursor):
    """Upgrades a database created by the old version of this file.

    CREATE TABLE IF NOT EXISTS does nothing when the table already exists, so an old
    database would keep the old columns. This checks what columns exist and fixes them.
    """
    columns = {row[1] for row in cursor.execute("PRAGMA table_info(transactions)")}

    if "hashed_card_token" in columns and "card_token" not in columns:
        cursor.execute("ALTER TABLE transactions RENAME COLUMN hashed_card_token TO card_token")
        # Old tokens were plain SHA-256 with no key. Card numbers are predictable enough
        # (known bank prefix + check digit) that those hashes can be brute-forced back to
        # the card number, so they are erased. The sales data in each row is kept.
        cursor.execute("UPDATE transactions SET card_token = NULL")

    if "card_last4" not in columns:
        cursor.execute("ALTER TABLE transactions ADD COLUMN card_last4 TEXT")


def load_menu_from_json(json_file="menu.json"):
    """Reads menu.json and populates/updates the menu SQL table."""
    conn = get_db_connection()
    cursor = conn.cursor()

    try:
        with open(json_file, "r") as file:
            menu_items = json.load(file)

            for item in menu_items:
                cursor.execute('''
                    INSERT INTO menu (category, name, price, description, in_stock, cost)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET
                        category=excluded.category,
                        price=excluded.price,
                        description=excluded.description,
                        in_stock=excluded.in_stock,
                        -- Costs live in the DB (edited on the Food costs page). menu.json's
                        -- cost is only the starting value: it fills in a NEW item or one
                        -- with no cost yet, and never overwrites a cost already in the DB.
                        cost=COALESCE(menu.cost, excluded.cost)
                ''', (
                    item.get("category", "General"),
                    item.get("name"),
                    item.get("price"),
                    item.get("description", ""),
                    1 if item.get("in_stock", True) else 0,
                    item.get("cost"),  # starting cost only; None if missing (margin unknown, not 100%)
                ))

            conn.commit()
    except FileNotFoundError:
        print(f"❌ Error: Could not find '{json_file}'.")
    finally:
        conn.close()


# --- Card handling ---

def get_card_secret():
    """Returns the HMAC key from the environment, or stops the app with a clear message."""
    secret = os.environ.get("CARD_TOKEN_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError(
            "CARD_TOKEN_SECRET is missing or shorter than 32 characters.\n"
            "Copy .env.example to .env and set it. Generate one with:\n"
            '  python -c "import secrets; print(secrets.token_hex(32))"'
        )
    return secret


def normalize_card_number(card_number):
    """Strips spaces/dashes and checks format. Returns the digits only."""
    if not isinstance(card_number, str):
        raise InvalidCardError("Card number must be text.")
    digits = re.sub(r"[ -]", "", card_number)
    if not digits.isdigit():
        raise InvalidCardError("Card number can only contain digits, spaces, or dashes.")
    # Real card numbers are 13-19 digits (Visa 13/16/19, Amex 15, most others 16).
    if not 13 <= len(digits) <= 19:
        raise InvalidCardError("Card number must be 13 to 19 digits.")
    if not luhn_check(digits):
        raise InvalidCardError("Card number is invalid. Check for typos.")
    return digits


def luhn_check(digits):
    """Luhn checksum: the last digit of every real card number is a check digit.

    From the right, double every second digit (subtract 9 if that goes over 9), then add
    everything up. Valid numbers total a multiple of 10. Catches most single-digit typos.
    """
    total = 0
    for position, char in enumerate(reversed(digits)):
        d = int(char)
        if position % 2 == 1:
            d *= 2
            if d > 9:
                d -= 9
        total += d
    return total % 10 == 0


def tokenize_card(digits):
    """HMAC-SHA256 of the card number using the secret key.

    Same card -> same token, so you can still spot repeat customers. But without the
    key, nobody can go from the token back to the card number, even by trying every
    possible card. Plain SHA-256 had no key, so anyone could try them all.
    """
    key = get_card_secret().encode()
    return hmac.new(key, digits.encode(), hashlib.sha256).hexdigest()


def process_payment(card_number, amount_cents):
    """Simulated card charge for amount_cents. Returns {"card_token", "card_last4"} on approval.

    The raw card number only lives inside this function call. It is never written to
    the database, a file, or a log.
    """
    digits = normalize_card_number(card_number)
    if digits in DECLINED_TEST_CARDS:
        raise CardDeclinedError("Card was declined.")
    return {"card_token": tokenize_card(digits), "card_last4": digits[-4:]}


# --- Orders ---

def find_menu_item(item_name, cursor=None):
    """Case-insensitive lookup. Returns a dict with the name as stored in the menu, or None."""
    own_conn = cursor is None
    if own_conn:
        conn = get_db_connection()
        cursor = conn.cursor()
    cursor.execute(
        "SELECT id, name, category, price, in_stock FROM menu WHERE LOWER(name) = LOWER(?)",
        (item_name,),
    )
    row = cursor.fetchone()
    if own_conn:
        conn.close()
    if row is None:
        return None
    return {"id": row[0], "name": row[1], "category": row[2], "price": row[3],
            "price_cents": to_cents(row[3]), "in_stock": bool(row[4])}


def price_order(requested_items):
    """Turns [(item_name, quantity), ...] into priced order lines.

    Prices always come from the database, never from the caller. The same item listed
    twice is merged into one line with the quantities added. Raises ItemNotFoundError /
    ItemOutOfStockError / ValueError (quantity) naming the item at fault.
    Returns (lines, total_cents).
    """
    lines = {}  # menu_item_id -> line dict; dicts keep insertion order
    conn = get_db_connection()
    try:
        cursor = conn.cursor()
        for item_name, quantity in requested_items:
            item = find_menu_item(item_name, cursor)
            if item is None:
                raise ItemNotFoundError(f"'{item_name}' is not on the menu.")
            if not item["in_stock"]:
                raise ItemOutOfStockError(f"'{item['name']}' is out of stock.")
            line = lines.setdefault(item["id"], {
                "menu_item_id": item["id"], "item_name": item["name"],
                "category": item["category"], "unit_price_cents": item["price_cents"],
                "quantity": 0,
            })
            line["quantity"] += quantity
            if line["quantity"] > MAX_QUANTITY:
                raise ValueError(f"Quantity for '{item['name']}' can't be more than {MAX_QUANTITY}.")
    finally:
        conn.close()

    lines = list(lines.values())
    total_cents = sum(l["unit_price_cents"] * l["quantity"] for l in lines)
    return lines, total_cents


def insert_order(cursor, lines, total_cents, source, card_token, card_last4, created_at=None):
    """Writes one order and its lines using the caller's cursor; the caller commits.

    Taking a cursor lets checkout wrap it in one transaction and lets the seed script
    insert thousands of orders with a single commit. Returns the new order id.
    """
    if created_at is None:
        created_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    cursor.execute('''
        INSERT INTO orders (created_at, source, total_cents, card_token, card_last4)
        VALUES (?, ?, ?, ?, ?)
    ''', (created_at, source, total_cents, card_token, card_last4))
    order_id = cursor.lastrowid
    cursor.executemany('''
        INSERT INTO order_items
            (order_id, menu_item_id, item_name, category, unit_price_cents, quantity)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', [(order_id, l["menu_item_id"], l["item_name"], l["category"],
           l["unit_price_cents"], l["quantity"]) for l in lines])
    return order_id


def checkout(requested_items, card_number, source):
    """Price -> charge -> save. Shared by /api/checkout, /api/order and the terminal.

    The card is charged once for the whole total. The order and all its lines are
    saved in one SQLite transaction, so a failure can never leave half an order.
    """
    lines, total_cents = price_order(requested_items)
    payment = process_payment(card_number, total_cents)

    conn = get_db_connection()
    try:
        with conn:  # commits on success, rolls back on any exception
            order_id = insert_order(conn.cursor(), lines, total_cents, source,
                                    payment["card_token"], payment["card_last4"])
    finally:
        conn.close()

    return {"order_id": order_id, "total_cents": total_cents,
            "card_last4": payment["card_last4"], "lines": lines}


def display_menu():
    """Displays all available menu items categorized neatly."""
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT category, name, price FROM menu WHERE in_stock = 1 ORDER BY category")
    items = cursor.fetchall()
    conn.close()

    if not items:
        print("\n⚠️ No in-stock menu items found!")
        return

    print("\n" + "="*50)
    print("             RESTAURANT MENU             ")
    print("="*50)

    current_cat = ""
    for cat, name, price in items:
        if cat != current_cat:
            print(f"\n--- {cat.upper()} ---")
            current_cat = cat
        print(f"  • {name:<35} ${price:.2f}")
    print("="*50 + "\n")


def process_live_order():
    """Allows user to search/input an order manually in terminal."""
    display_menu()

    item_name = input("Enter the exact item name to order: ").strip()
    item = find_menu_item(item_name)

    if item is None:
        print(f"❌ Order Failed: '{item_name}' was not found on the menu.")
        return

    if not item["in_stock"]:
        print(f"⚠️ Order Failed: '{item['name']}' is currently OUT OF STOCK.")
        return

    quantity_text = input(f"Quantity (1-{MAX_QUANTITY}, Enter for 1): ").strip() or "1"
    if not quantity_text.isdigit() or not 1 <= int(quantity_text) <= MAX_QUANTITY:
        print(f"❌ Quantity must be a whole number from 1 to {MAX_QUANTITY}.")
        return
    quantity = int(quantity_text)

    print(f"Found: {item['name']} - ${item['price']:.2f} x {quantity}")
    # getpass hides the typed number so it doesn't sit on screen or in terminal scrollback.
    card_number = getpass("Enter Credit Card Number (hidden): ").strip()

    try:
        result = checkout([(item["name"], quantity)], card_number, "terminal")
    except (InvalidCardError, ItemNotFoundError, ItemOutOfStockError, ValueError) as e:
        print(f"❌ {e}")
        return
    except CardDeclinedError as e:
        print(f"❌ Payment failed: {e}")
        return

    print(f"\n✅ SUCCESS: Order #{result['order_id']} placed for {quantity} x [{item['name']}] "
          f"(${result['total_cents'] / 100:.2f}) on card ending {result['card_last4']}!")


def _day_bounds(day):
    """'2026-11-28' -> ('2026-11-28 00:00:00', '2026-11-29 00:00:00').

    A range on created_at (rather than a function on it) lets SQLite use the index.
    """
    start = datetime.strptime(day, "%Y-%m-%d")
    end = start + timedelta(days=1)
    return start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")


def generate_financial_summary(day=None):
    """Sales analytics for one day (default: today), read from orders/order_items."""
    day = day or datetime.now().strftime("%Y-%m-%d")
    start, end = _day_bounds(day)
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute('''
        SELECT COUNT(*), COALESCE(SUM(total_cents), 0), COALESCE(AVG(total_cents), 0)
        FROM orders WHERE created_at >= ? AND created_at < ?
    ''', (start, end))
    total_orders, revenue_cents, avg_cents = cursor.fetchone()

    print("\n" + "="*50)
    print(f"   DAILY FINANCIAL & SALES SUMMARY  ({day})")
    print("="*50)
    print(f"Total Orders Processed       : {total_orders}")
    print(f"Total Gross Revenue          : ${revenue_cents / 100:.2f}")
    print(f"Average Order Value (AOV)    : ${avg_cents / 100:.2f}")

    cursor.execute('''
        SELECT oi.category, SUM(oi.quantity), SUM(oi.unit_price_cents * oi.quantity)
        FROM order_items oi JOIN orders o ON o.id = oi.order_id
        WHERE o.created_at >= ? AND o.created_at < ?
        GROUP BY oi.category
        ORDER BY 3 DESC
    ''', (start, end))
    categories = cursor.fetchall()

    if categories:
        print("\n--- Sales Breakdown by Category ---")
        for cat, qty, rev_cents in categories:
            print(f" * {cat:<25}: {qty} items | Total: ${rev_cents / 100:.2f}")
    print("="*50 + "\n")
    conn.close()


# --- END OF DAY ARCHIVE ---
def close_out_day(day=None):
    """Writes one day's orders (default: today) to a dated JSON file.

    Orders are NOT deleted: they stay in the database as history for analytics.
    Running it twice on the same day rewrites the file with the full day so far.
    Phase 4 replaces this with a proper ETL close-out.
    """
    day = day or datetime.now().strftime("%Y-%m-%d")
    start, end = _day_bounds(day)
    conn = get_db_connection()
    cursor = conn.cursor()

    orders = cursor.execute('''
        SELECT id, created_at, source, total_cents, card_token, card_last4
        FROM orders WHERE created_at >= ? AND created_at < ? ORDER BY created_at, id
    ''', (start, end)).fetchall()

    if not orders:
        print(f"\n⚠️ No orders to close out for {day}!")
        conn.close()
        return

    items_by_order = {}
    for order_id, name, category, unit_cents, qty in cursor.execute('''
        SELECT oi.order_id, oi.item_name, oi.category, oi.unit_price_cents, oi.quantity
        FROM order_items oi JOIN orders o ON o.id = oi.order_id
        WHERE o.created_at >= ? AND o.created_at < ? ORDER BY oi.id
    ''', (start, end)):
        items_by_order.setdefault(order_id, []).append({
            "item_name": name, "category": category,
            "unit_price": unit_cents / 100, "quantity": qty,
        })
    conn.close()

    daily_data = [{
        "order_id": o[0], "created_at": o[1], "source": o[2], "total": o[3] / 100,
        "card_token": o[4], "card_last4": o[5], "items": items_by_order.get(o[0], []),
    } for o in orders]
    total_cents = sum(o[3] for o in orders)

    archive_filename = f"daily_ledger_{day}.json"
    with open(archive_filename, "w") as f:
        json.dump({
            "date": day,
            "total_orders": len(daily_data),
            "gross_revenue": total_cents / 100,
            "orders": daily_data
        }, f, indent=2)

    print("\n" + "🌟"*25)
    print(f"✅ END OF DAY CLOSEOUT COMPLETE!")
    print(f"📁 Archived {len(daily_data)} orders to: '{archive_filename}'")
    print(f"💰 Total Archived Revenue: ${total_cents / 100:.2f}")
    print("🌟"*25 + "\n")


# --- INTERACTIVE TERMINAL LOOP ---
def main():
    get_card_secret()  # fail at startup, not halfway through the first order
    setup_database()
    load_menu_from_json("menu.json")

    while True:
        print("\n===== RESTAURANT POS TERMINAL =====")
        print("1. View Menu")
        print("2. Place New Order")
        print("3. View Today's Financial Summary")
        print("4. Close Out Day (Archive Today's Orders)")
        print("5. Exit Terminal")

        choice = input("Select an option (1-5): ").strip()

        if choice == "1":
            display_menu()
        elif choice == "2":
            process_live_order()
        elif choice == "3":
            generate_financial_summary()
        elif choice == "4":
            close_out_day()
        elif choice == "5":
            print("\nShutting down POS Terminal. Have a great day!")
            break
        else:
            print("❌ Invalid selection. Please enter a number between 1 and 5.")


if __name__ == "__main__":
    main()
