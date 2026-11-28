import os

from flask import Flask, jsonify, request, render_template
import pos_system as pos  # importing this also loads .env

app = Flask(__name__)

# Reject request bodies over 16 KB. An order is a few hundred bytes; this stops someone
# from tying up the server by posting huge payloads.
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024

MAX_ITEM_NAME_LENGTH = 100

# 1. Check the secret, set up DB and load menu JSON into SQLite on startup
pos.get_card_secret()  # crash now with a clear message instead of on the first order
pos.setup_database()
pos.load_menu_from_json("menu.json")


def error_response(message, status):
    """Every API error has the same JSON shape, so the frontend handles them one way."""
    return jsonify({"success": False, "error": message}), status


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
    # --- Validate the request shape before touching the database ---
    if not request.is_json:
        return error_response("Request must be JSON (Content-Type: application/json).", 415)

    # silent=True returns None on malformed JSON instead of raising and sending an HTML page
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return error_response("Request body must be a JSON object.", 400)

    item_name = data.get("item_name")
    card_number = data.get("card_number")

    if not isinstance(item_name, str) or not item_name.strip():
        return error_response("item_name is required and must be a non-empty string.", 400)
    if len(item_name) > MAX_ITEM_NAME_LENGTH:
        return error_response("item_name is too long.", 400)
    # Must be a string: a JSON number would drop leading zeros and lose precision.
    if not isinstance(card_number, str) or not card_number.strip():
        return error_response("card_number is required and must be a string.", 400)

    # --- Business rules ---
    item = pos.find_menu_item(item_name.strip())
    if item is None:
        return error_response(f"'{item_name.strip()}' is not on the menu.", 404)
    if not item["in_stock"]:
        # 409 Conflict: the request is valid, but the item's current state blocks it
        return error_response(f"'{item['name']}' is out of stock.", 409)

    # The price always comes from the database, never from the client.
    try:
        payment = pos.process_payment(card_number, item["price"])
    except pos.InvalidCardError as e:
        return error_response(str(e), 400)
    except pos.CardDeclinedError as e:
        return error_response(str(e), 402)  # 402 Payment Required

    transaction_id = pos.record_transaction(
        item["name"], item["category"], item["price"],
        payment["card_token"], payment["card_last4"],
    )

    # 201 Created: a new transaction record now exists
    return jsonify({
        "success": True,
        "message": f"Order logged for {item['name']} on card ending {payment['card_last4']}!",
        "transaction_id": transaction_id,
        "card_last4": payment["card_last4"],
    }), 201


# --- JSON error handlers ---
# Without these, Flask answers API errors with HTML pages, which the frontend's
# response.json() can't parse. Non-API pages keep Flask's normal behavior.

@app.errorhandler(404)
def handle_404(e):
    if request.path.startswith("/api/"):
        return error_response("Endpoint not found.", 404)
    return e


@app.errorhandler(405)
def handle_405(e):
    if request.path.startswith("/api/"):
        return error_response(f"{request.method} is not allowed on this endpoint.", 405)
    return e


@app.errorhandler(413)
def handle_413(e):
    return error_response("Request body is too large.", 413)


@app.errorhandler(500)
def handle_500(e):
    # Never send the exception text to the client: it can leak internals.
    if request.path.startswith("/api/"):
        return error_response("Internal server error.", 500)
    return "Internal server error", 500


if __name__ == '__main__':
    # Debug mode is off unless FLASK_DEBUG=1. Its in-browser debugger lets anyone who
    # can reach the page run Python on your machine and inspect variables, card numbers included.
    app.run(port=5000, debug=os.environ.get("FLASK_DEBUG") == "1")
