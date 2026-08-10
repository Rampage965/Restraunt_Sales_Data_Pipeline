import sqlite3
import hashlib
import json
import os
from datetime import datetime

DB_NAME = "pos_database.db"

def get_db_connection():
    return sqlite3.connect(DB_NAME)

def setup_database():
    """Creates the database schema for the POS system."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp TEXT,
            item_name TEXT,
            category TEXT,
            amount REAL,
            hashed_card_token TEXT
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
    
    conn.commit()
    conn.close()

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

def hash_sensitive_data(card_number):
    """Hashes payment card details using SHA-256 for data privacy."""
    return hashlib.sha256(card_number.encode()).hexdigest()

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
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT category, price, in_stock FROM menu WHERE LOWER(name) = LOWER(?)", (item_name,))
    result = cursor.fetchone()
    conn.close()
    
    if not result:
        print(f"❌ Order Failed: '{item_name}' was not found on the menu.")
        return
        
    category, price, in_stock = result
    
    if not in_stock:
        print(f"⚠️ Order Failed: '{item_name}' is currently OUT OF STOCK.")
        return
        
    print(f"Found: {item_name} - ${price:.2f}")
    card_number = input("Enter 16-digit Credit Card Number: ").strip()
    
    if len(card_number) < 4:
        print("❌ Invalid card number format.")
        return

    hashed_token = hash_sensitive_data(card_number)
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute('''
        INSERT INTO transactions (timestamp, item_name, category, amount, hashed_card_token)
        VALUES (?, ?, ?, ?, ?)
    ''', (timestamp, item_name, category, price, hashed_token))
    
    conn.commit()
    conn.close()
    
    print(f"\n✅ SUCCESS: Order placed for [{item_name}] (${price:.2f})!")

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

# --- NEW: END OF DAY ARCHIVE & RESET FUNCTION ---
def close_out_day():
    """Archives today's transactions into a dated JSON file and resets live sales to $0.00."""
    conn = get_db_connection()
    cursor = conn.cursor()
    
    cursor.execute("SELECT id, timestamp, item_name, category, amount, hashed_card_token FROM transactions")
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
            "hashed_card_token": r[5]
        })
        
    today_date = datetime.now().strftime("%Y-%m-%d")
    archive_filename = f"daily_ledger_{today_date}.json"
    
    # Save or append to the dated JSON archive file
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