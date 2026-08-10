from flask import Flask, jsonify, request, render_template
from flask_cors import CORS
import pos_system as pos

app = Flask(__name__)
CORS(app)

# 1. Setup DB and Load Menu JSON into SQLite on startup
pos.setup_database()
pos.load_menu_from_json("menu.json")

# 2. Serve index.html from templates/ folder
@app.route('/')
def home():
    return render_template('index.html')

# 3. API Endpoint to send menu to JavaScript
@app.route('/api/menu', methods=['GET'])
def get_menu():
    conn = pos.get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT category, name, price, description FROM menu WHERE in_stock = 1 ORDER BY category, name")
    rows = cursor.fetchall()
    conn.close()
    
    # Format each SQL row as a dictionary
    menu_data = [
        {"category": r[0], "name": r[1], "price": float(r[2]), "description": r[3]} 
        for r in rows
    ]
    return jsonify(menu_data)

# 4. API Endpoint to process live order
@app.route('/api/order', methods=['POST'])
def place_order():
    data = request.json
    item_name = data.get('item_name')
    card_number = data.get('card_number')
    
    if not item_name or not card_number or len(card_number) < 4:
        return jsonify({"success": False, "error": "Invalid input details"}), 400
        
    conn = pos.get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT category, price, in_stock FROM menu WHERE name = ?", (item_name,))
    result = cursor.fetchone()
    
    if not result:
        conn.close()
        return jsonify({"success": False, "error": "Item not found"}), 404
        
    cat, price, in_stock = result
    hashed_token = pos.hash_sensitive_data(card_number)
    timestamp = pos.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    cursor.execute('''
        INSERT INTO transactions (timestamp, item_name, category, amount, hashed_card_token)
        VALUES (?, ?, ?, ?, ?)
    ''', (timestamp, item_name, cat, price, hashed_token))
    
    conn.commit()
    conn.close()
    
    return jsonify({"success": True, "message": f"Order logged for {item_name}!"})

if __name__ == '__main__':
    app.run(port=5000, debug=True)