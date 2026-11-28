import sqlite3
import hashlib
import hmac
import json
import os
import re
from datetime import datetime
from getpass import getpass

from dotenv import load_dotenv

# Read .env into os.environ (if the file exists). Real environment variables win over .env,
# so on a server you can set CARD_TOKEN_SECRET directly and skip the file.
load_dotenv()

DB_NAME = "pos_database.db"

# Simulated processor: these test cards are always declined, like Stripe's test numbers.
# Every other card that passes validation is approved.
DECLINED_TEST_CARDS = {"4000000000000002"}


# --- Payment errors ---
# Two exception types so the API can map them to different HTTP status codes.
class InvalidCardError(ValueError):
    """Card number is malformed (customer typo). Message is safe to show the user."""


class CardDeclinedError(Exception):
    """Card is well-formed but the (simulated) processor declined it."""


def get_db_connection():
    return sqlite3.connect(DB_NAME)


def setup_database():
    """Creates the database schema for the POS system."""
    conn = get_db_connection()
    cursor = conn.cursor()

    # card_token  = HMAC-SHA256 of the card number (cannot be reversed without the secret key)
    # card_last4  = last 4 digits, for receipts and "which card was this?" lookups
    # The full card number is never stored anywhere.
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
            in_stock INTEGER
        )
    ''')

    _migrate_transactions_table(cursor)

    conn.commit()
    conn.close()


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
                    INSERT INTO menu (category, name, price, description, in_stock)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(name) DO UPDATE SET
                        price=excluded.price,
                        description=excluded.description,
                        in_stock=excluded.in_stock
                ''', (
                    item.get("category", "General"),
                    item.get("name"),
                    item.get("price"),
                    item.get("description", ""),
                    1 if item.get("in_stock", True) else 0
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


def process_payment(card_number, amount):
    """Simulated card charge. Returns {"card_token", "card_last4"} on approval.

    The raw card number only lives inside this function call. It is never written to
    the database, a file, or a log.
    """
    digits = normalize_card_number(card_number)
    if digits in DECLINED_TEST_CARDS:
        raise CardDeclinedError("Card was declined.")
    return {"card_token": tokenize_card(digits), "card_last4": digits[-4:]}


# --- Orders ---

def find_menu_item(item_name):
    """Case-insensitive lookup. Returns a dict with the name as stored in the menu, or None."""
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT name, category, price, in_stock FROM menu WHERE LOWER(name) = LOWER(?)",
        (item_name,),
    )
    row = cursor.fetchone()
    conn.close()
    if row is None:
        return None
    return {"name": row[0], "category": row[1], "price": row[2], "in_stock": bool(row[3])}


def record_transaction(item_name, category, amount, card_token, card_last4):
    """Inserts one sale. Shared by the terminal and the web API so both write the same way."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO transactions (timestamp, item_name, category, amount, card_token, card_last4)
        VALUES (?, ?, ?, ?, ?, ?)
    ''', (timestamp, item_name, category, amount, card_token, card_last4))
    conn.commit()
    transaction_id = cursor.lastrowid
    conn.close()
    return transaction_id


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

    print(f"Found: {item['name']} - ${item['price']:.2f}")
    # getpass hides the typed number so it doesn't sit on screen or in terminal scrollback.
    card_number = getpass("Enter Credit Card Number (hidden): ").strip()

    try:
        payment = process_payment(card_number, item["price"])
    except InvalidCardError as e:
        print(f"❌ {e}")
        return
    except CardDeclinedError as e:
        print(f"❌ Payment failed: {e}")
        return

    record_transaction(item["name"], item["category"], item["price"],
                       payment["card_token"], payment["card_last4"])

    print(f"\n✅ SUCCESS: Order placed for [{item['name']}] (${item['price']:.2f}) "
          f"on card ending {payment['card_last4']}!")


def generate_financial_summary():
    """Calculates overall sales analytics from SQLite records."""
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT COUNT(*), SUM(amount), AVG(amount) FROM transactions")
    total_orders, total_revenue, avg_ticket = cursor.fetchone()

    print("\n" + "="*50)
    print("      DAILY FINANCIAL & SALES SUMMARY      ")
    print("="*50)
    print(f"Total Transactions Processed : {total_orders if total_orders else 0}")
    print(f"Total Gross Revenue          : ${total_revenue:.2f}" if total_revenue else "Total Gross Revenue          : $0.00")
    print(f"Average Order Value (AOV)    : ${avg_ticket:.2f}" if avg_ticket else "Average Order Value (AOV)    : $0.00")

    cursor.execute('''
        SELECT category, COUNT(*), SUM(amount)
        FROM transactions
        GROUP BY category
        ORDER BY SUM(amount) DESC
    ''')
    categories = cursor.fetchall()

    if categories:
        print("\n--- Sales Breakdown by Category ---")
        for cat, count, rev in categories:
            print(f" * {cat:<25}: {count} orders | Total: ${rev:.2f}")
    print("="*50 + "\n")
    conn.close()


# --- END OF DAY ARCHIVE & RESET FUNCTION ---
def close_out_day():
    """Archives today's transactions into a dated JSON file and resets live sales to $0.00."""
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT id, timestamp, item_name, category, amount, card_token, card_last4 FROM transactions")
    rows = cursor.fetchall()

    if not rows:
        print("\n⚠️ No active transactions to close out today!")
        conn.close()
        return

    # Build list of transaction dictionaries
    daily_data = []
    total_sales = 0.0
    for r in rows:
        total_sales += r[4]
        daily_data.append({
            "transaction_id": r[0],
            "timestamp": r[1],
            "item_name": r[2],
            "category": r[3],
            "amount": r[4],
            "card_token": r[5],
            "card_last4": r[6]
        })

    today_date = datetime.now().strftime("%Y-%m-%d")
    archive_filename = f"daily_ledger_{today_date}.json"

    # Save the dated JSON archive file
    # NOTE: mode "w" overwrites an earlier close-out from the same day. Fixed in Phase 4.
    with open(archive_filename, "w") as f:
        json.dump({
            "date": today_date,
            "total_transactions": len(daily_data),
            "gross_revenue": round(total_sales, 2),
            "transactions": daily_data
        }, f, indent=2)

    # Clear live transactions in database for tomorrow
    cursor.execute("DELETE FROM transactions;")
    conn.commit()
    conn.close()

    print("\n" + "🌟"*25)
    print(f"✅ END OF DAY CLOSEOUT COMPLETE!")
    print(f"📁 Archived {len(daily_data)} sales to: '{archive_filename}'")
    print(f"💰 Total Archived Revenue: ${total_sales:.2f}")
    print(f"🔄 Live POS Ledger has been reset to $0.00 for tomorrow!")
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
        print("3. View Daily Financial Summary")
        print("4. Close Out Day (Archive & Reset Ledger)")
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
