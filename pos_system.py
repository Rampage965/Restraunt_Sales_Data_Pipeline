"""Database logic, simulated card payments and the terminal POS.

This is the core of the app. Everything that reads or writes the SQLite database for
orders goes through here, and it is the only place a full card number ever exists (for
the length of one function call).

What it does:

* Creates and migrates the schema (:func:`setup_database`): ``menu``, ``orders``,
  ``order_items`` and the legacy ``transactions`` table.
* Loads ``menu.json`` into the ``menu`` table (:func:`load_menu_from_json`).
* Validates, tokenizes and "charges" cards (:func:`process_payment`). Payments are
  simulated; real payments stay on the restaurant's card terminal.
* Prices and saves orders (:func:`checkout`), always in integer cents.
* Runs a small menu-driven POS in the terminal (``python pos_system.py``).

Importing the module loads ``.env`` from the project folder and resolves
:data:`DB_NAME` from the ``DATABASE`` variable.

Example:
    >>> import pos_system as pos
    >>> pos.to_cents(8.99)
    899
    >>> pos.luhn_check("4242424242424242")
    True
"""
import sqlite3
import hashlib
import hmac
import json
import os
import re
from datetime import datetime, timedelta
from getpass import getpass

from dotenv import load_dotenv

#: Absolute path of the project folder (where this file lives).
#:
#: :meta hide-value:
BASE_DIR = os.path.dirname(os.path.abspath(__file__))

# Read .env into os.environ (if the file exists). Real environment variables win over .env,
# so on a server you can set CARD_TOKEN_SECRET directly and skip the file.
# The path is explicit because a WSGI server's working directory isn't the project folder.
load_dotenv(os.path.join(BASE_DIR, ".env"))

#: SQLite file. Set DATABASE in .env so the real sales DB stays separate from the demo DB.
#: A relative path is relative to the project folder, not the current directory.
#: Tests and the seed script reassign it to point at another file.
#:
#: :meta hide-value:
DB_NAME = os.path.join(BASE_DIR, os.environ.get("DATABASE", "").strip() or "pos_database.db")


def demo_mode():
    """Report whether the app is running as the public demo copy.

    Demo mode turns on the ordering page and checkout API and allows the seed script.
    It is off by default, so a real deployment can't accidentally expose the demo
    ordering page or accept seed data.

    Returns:
        bool: True only when the ``DEMO_MODE`` environment variable is exactly ``"1"``.
    """
    return os.environ.get("DEMO_MODE", "").strip() == "1"

#: Test cards the simulated processor always declines, like Stripe's test numbers.
#: Every other card that passes validation is approved.
DECLINED_TEST_CARDS = {"4000000000000002"}


# --- Payment errors ---
# Two exception types so the API can map them to different HTTP status codes.
class InvalidCardError(ValueError):
    """The card number is malformed (for example a typo).

    The message is written for customers and is safe to show them. The API maps it to
    HTTP 400.
    """


class CardDeclinedError(Exception):
    """The card is well-formed but the (simulated) processor declined it.

    The API maps it to HTTP 402 Payment Required. ``4000 0000 0000 0002`` is always
    declined.
    """


class ItemNotFoundError(LookupError):
    """An ordered item is not on the menu. The API maps it to HTTP 404."""


class ItemOutOfStockError(Exception):
    """An ordered item is on the menu but marked out of stock. The API maps it to HTTP 409."""


#: Order sources, stored in orders.source so reports can include/exclude seeded data.
ORDER_SOURCES = ("web_cart", "web_single", "terminal", "seed", "legacy")
#: Largest quantity of one item in one order (enforced in code and by a CHECK constraint).
MAX_QUANTITY = 99


def get_db_connection():
    """Open a connection to the SQLite database at :data:`DB_NAME`.

    Foreign keys are switched on for the connection, because SQLite ignores
    ``REFERENCES`` and ``ON DELETE CASCADE`` unless asked per connection. The caller must
    close the connection.

    Returns:
        sqlite3.Connection: A new connection.

    Example:
        .. code-block:: python

            conn = get_db_connection()
            try:
                n = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
            finally:
                conn.close()
    """
    conn = sqlite3.connect(DB_NAME)
    # SQLite ignores REFERENCES / ON DELETE CASCADE unless this is turned on per connection.
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def to_cents(price):
    """Convert a dollar amount to integer cents.

    Rounds before converting, because ``8.99 * 100`` is ``898.9999...`` in floating point
    and plain ``int()`` would give 898.

    Args:
        price (float): Dollars, for example a menu price.

    Returns:
        int: The amount in cents.

    Example:
        >>> to_cents(8.99)
        899
        >>> to_cents(0.1 + 0.2)
        30
    """
    return int(round(price * 100))


def setup_database():
    """Create the schema if needed and run every migration.

    Safe to call on every startup: tables are created with ``IF NOT EXISTS`` and each
    migration checks whether it is still needed. Creates ``transactions`` (legacy),
    ``menu``, ``orders`` and ``order_items`` plus their indexes, then runs
    :func:`_migrate_transactions_table`, :func:`_migrate_legacy_transactions` and
    :func:`_fix_category_typo`. See :doc:`/data-model` for every column.
    """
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
    """Copy old ``transactions`` rows into ``orders``/``order_items``, once.

    Each legacy row becomes one order (source ``'legacy'``) with one line. Runs only while
    no legacy orders exist yet, so restarting the server never duplicates them. Nothing
    writes to ``transactions`` any more, so nothing is missed.

    Args:
        cursor (sqlite3.Cursor): Cursor inside the caller's transaction; the caller commits.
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
    """Rename the misspelled "Briyani" category to "Biryani" in stored rows.

    Safe to run every startup: once fixed, the ``WHERE`` clauses match nothing.
    ``order_items`` keeps its own copy of the category (sales history), so it is fixed
    there too, or reports would show two categories.

    Args:
        cursor (sqlite3.Cursor): Cursor inside the caller's transaction; the caller commits.
    """
    old, new = "Signature Specials (Briyani)", "Signature Specials (Biryani)"
    cursor.execute("UPDATE menu SET category = ? WHERE category = ?", (new, old))
    cursor.execute("UPDATE order_items SET category = ? WHERE category = ?", (new, old))


def _migrate_transactions_table(cursor):
    """Upgrade a ``transactions`` table created by the original version of the app.

    ``CREATE TABLE IF NOT EXISTS`` does nothing when the table already exists, so an old
    database would keep its old columns. This renames ``hashed_card_token`` to
    ``card_token`` (erasing the old unkeyed SHA-256 hashes, which could be brute-forced
    back to card numbers) and adds ``card_last4``.

    Args:
        cursor (sqlite3.Cursor): Cursor inside the caller's transaction; the caller commits.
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
    """Insert or update every item from ``menu.json`` in the ``menu`` table.

    Matching is by item name. Category, price, description and stock always follow the
    file. The ``cost`` in the file is only a starting value: it fills in a new item or one
    with no cost yet, and never overwrites a cost already in the database (costs are
    edited on the Food costs page). Called on every server start.

    Args:
        json_file (str): Path to the menu file. Defaults to ``"menu.json"`` in the current
            directory; the server passes an absolute path.

    Note:
        A missing file prints an error and leaves the table unchanged instead of raising.
    """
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
    """Return the secret key used to tokenize card numbers.

    Returns:
        str: The ``CARD_TOKEN_SECRET`` environment variable.

    Raises:
        RuntimeError: If the secret is missing or shorter than 32 characters. The server
            calls this at startup so a bad config fails immediately, not on the first order.
    """
    secret = os.environ.get("CARD_TOKEN_SECRET", "")
    if len(secret) < 32:
        raise RuntimeError(
            "CARD_TOKEN_SECRET is missing or shorter than 32 characters.\n"
            "Copy .env.example to .env and set it. Generate one with:\n"
            '  python -c "import secrets; print(secrets.token_hex(32))"'
        )
    return secret


def normalize_card_number(card_number):
    """Validate a card number and return its digits only.

    Spaces and dashes are allowed and removed. The result must be 13 to 19 digits and pass
    the :term:`Luhn check`.

    Args:
        card_number (str): The number as typed.

    Returns:
        str: Digits only.

    Raises:
        InvalidCardError: If the input isn't a string, has other characters, has the wrong
            length or fails the Luhn check.

    Example:
        >>> normalize_card_number("4242 4242-4242 4242")
        '4242424242424242'
    """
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
    """Check the Luhn checksum of a string of digits.

    The last digit of every real card number is a check digit. From the right, double
    every second digit (subtract 9 if that goes over 9), then add everything up. Valid
    numbers total a multiple of 10. Catches every single-digit typo and most swaps of
    neighbouring digits. See :term:`Luhn check`.

    Args:
        digits (str): Digits only (no spaces).

    Returns:
        bool: True if the checksum is valid.

    Example:
        >>> luhn_check("4242424242424242")
        True
        >>> luhn_check("4242424242424241")
        False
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
    """Turn a card number into an irreversible token (:term:`HMAC`-SHA256).

    The same card always gives the same token, so repeat customers and card bursts can
    still be spotted. Without the secret key nobody can go from a token back to the card
    number, even by trying every possible card. A plain SHA-256 hash had no key, so anyone
    could try them all.

    Args:
        digits (str): Digits only, already validated.

    Returns:
        str: 64 hexadecimal characters.

    Raises:
        RuntimeError: If ``CARD_TOKEN_SECRET`` is not set (see :func:`get_card_secret`).
    """
    key = get_card_secret().encode()
    return hmac.new(key, digits.encode(), hashlib.sha256).hexdigest()


def process_payment(card_number, amount_cents):
    """Simulate charging a card.

    The raw card number only lives inside this function call. It is never written to the
    database, a file or a log.

    Args:
        card_number (str): The number as typed.
        amount_cents (int): Amount to charge. Unused by the simulator, kept so the
            signature matches a real processor.

    Returns:
        dict: ``{"card_token": str, "card_last4": str}`` on approval.

    Raises:
        InvalidCardError: If the number is malformed.
        CardDeclinedError: If it is a declined test card (``4000 0000 0000 0002``).
    """
    digits = normalize_card_number(card_number)
    if digits in DECLINED_TEST_CARDS:
        raise CardDeclinedError("Card was declined.")
    return {"card_token": tokenize_card(digits), "card_last4": digits[-4:]}


# --- Orders ---

def find_menu_item(item_name, cursor=None):
    """Look up a menu item by name, ignoring case.

    Args:
        item_name (str): Name to look for.
        cursor (sqlite3.Cursor, optional): Reuse the caller's cursor. When omitted, the
            function opens and closes its own connection.

    Returns:
        dict or None: ``id``, ``name`` (as stored in the menu), ``category``, ``price``
        (dollars), ``price_cents`` and ``in_stock`` (bool); ``None`` if not on the menu.
    """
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
    """Turn requested items into priced order lines.

    Prices always come from the database, never from the caller, so a client can't send
    its own price. The same item listed twice is merged into one line with the
    quantities added.

    Args:
        requested_items (list[tuple[str, int]]): ``(item_name, quantity)`` pairs.

    Returns:
        tuple[list[dict], int]: The lines (``menu_item_id``, ``item_name``, ``category``,
        ``unit_price_cents``, ``quantity``) and the order total in cents.

    Raises:
        ItemNotFoundError: An item isn't on the menu.
        ItemOutOfStockError: An item is out of stock.
        ValueError: A merged quantity is over :data:`MAX_QUANTITY`.

    Example:
        .. code-block:: python

            lines, total = price_order([("Garlic Naan", 2), ("garlic naan", 1)])
            # one line: Garlic Naan x 3; total = 3 x its price in cents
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
    """Write one order and its lines using the caller's cursor.

    The caller commits. Taking a cursor lets :func:`checkout` wrap the insert in one
    transaction and lets the seed script insert thousands of orders with a single commit.

    Args:
        cursor (sqlite3.Cursor): Cursor inside the caller's transaction.
        lines (list[dict]): Lines from :func:`price_order`.
        total_cents (int): Order total.
        source (str): One of :data:`ORDER_SOURCES`.
        card_token (str or None): HMAC token of the card.
        card_last4 (str or None): Last 4 digits of the card.
        created_at (str, optional): ``"YYYY-MM-DD HH:MM:SS"``. Defaults to now (local time).

    Returns:
        int: The new order's id.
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
    """Price, charge and save an order. Shared by the web API and the terminal.

    Steps: :func:`price_order` → :func:`process_payment` (once, for the whole total) →
    :func:`insert_order` inside one SQLite transaction, so a failure can never leave half
    an order. See :doc:`/tutorial/life-of-an-order`.

    Args:
        requested_items (list[tuple[str, int]]): ``(item_name, quantity)`` pairs.
        card_number (str): Card number as typed.
        source (str): One of :data:`ORDER_SOURCES`, for example ``"web_cart"``.

    Returns:
        dict: ``order_id``, ``total_cents``, ``card_last4`` and ``lines``.

    Raises:
        ItemNotFoundError: An item isn't on the menu.
        ItemOutOfStockError: An item is out of stock.
        ValueError: A quantity is over the limit.
        InvalidCardError: The card number is malformed.
        CardDeclinedError: The card was declined.

    Example:
        .. code-block:: python

            result = checkout([("Masala Dosa", 1)], "4242 4242 4242 4242", "web_cart")
            result["card_last4"]   # '4242'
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
    """Print the in-stock menu, grouped by category (terminal POS)."""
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
    """Take one order interactively in the terminal (terminal POS).

    Asks for an item, a quantity and a card number (hidden with ``getpass``), then calls
    :func:`checkout` with source ``"terminal"`` and prints the result or the error.
    """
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
    """Return the start and end timestamps of one calendar day.

    Querying ``created_at >= start AND created_at < end`` (rather than applying a function
    to ``created_at``) lets SQLite use the index.

    Args:
        day (str): ``"YYYY-MM-DD"``.

    Returns:
        tuple[str, str]: Midnight of ``day`` and midnight of the next day.

    Example:
        >>> _day_bounds("2026-11-28")
        ('2026-11-28 00:00:00', '2026-11-29 00:00:00')
    """
    start = datetime.strptime(day, "%Y-%m-%d")
    end = start + timedelta(days=1)
    return start.strftime("%Y-%m-%d %H:%M:%S"), end.strftime("%Y-%m-%d %H:%M:%S")


def generate_financial_summary(day=None):
    """Print one day's orders, revenue, average order value and category breakdown.

    Args:
        day (str, optional): ``"YYYY-MM-DD"``. Defaults to today.
    """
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
    """Archive one day's orders to ``daily_ledger_YYYY-MM-DD.json``.

    Orders are not deleted: they stay in the database as history for analytics. Running
    it twice on the same day rewrites the file with the full day so far. The file holds
    card tokens and last 4 digits only, never full numbers; it is gitignored.

    Args:
        day (str, optional): ``"YYYY-MM-DD"``. Defaults to today.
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
    """Run the interactive terminal POS (``python pos_system.py``).

    Checks the card secret, sets up the database, loads ``menu.json`` and shows a menu:
    view menu, place order, today's summary, close out day, exit.
    """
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
