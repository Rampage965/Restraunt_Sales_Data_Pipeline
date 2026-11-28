import os
from datetime import datetime, timedelta

from flask import Flask, jsonify, request, render_template
import pos_system as pos  # importing this also loads .env
import analytics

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


DASHBOARD_DEFAULT_DAYS = 90


def parse_date_param(name):
    """Returns (date string or None, error message or None) for a YYYY-MM-DD query param."""
    value = request.args.get(name, "").strip()
    if not value:
        return None, None
    try:
        return datetime.strptime(value, "%Y-%m-%d").strftime("%Y-%m-%d"), None
    except ValueError:
        return None, f"{name} must be a date in YYYY-MM-DD format."


# Sales dashboard: analytics + server-side Matplotlib charts for a date range.
# Default range is the last 90 days, ending today.
@app.route('/orders')
def orders_page():
    start, err1 = parse_date_param("start")
    end, err2 = parse_date_param("end")
    error = err1 or err2
    today = datetime.now().date()
    end = end or today.isoformat()
    start = start or (today - timedelta(days=DASHBOARD_DEFAULT_DAYS - 1)).isoformat()
    if not error and start > end:  # ISO dates compare correctly as strings
        error = "start must be on or before end."
    if error:
        return render_template('orders.html', error=error, start=start, end=end), 400

    conn = pos.get_db_connection()
    try:
        report = analytics.build_report(conn, start, end)
    finally:
        conn.close()
    rules = {  # shown under the anomalies table so flags are explainable
        "z": analytics.Z_THRESHOLD, "lines": analytics.MAX_NORMAL_LINES,
        "burst": analytics.BURST_ORDERS, "window": analytics.BURST_WINDOW,
        "low_day": int(analytics.LOW_DAY_FRACTION * 100),
        "open": analytics.OPEN_HOUR, "close": analytics.CLOSE_HOUR,
    }
    return render_template('orders.html', report=report, start=start, end=end, rules=rules)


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


MAX_CART_LINES = 50


def read_json_body():
    """Returns (dict, None) or (None, error_response) for a non-JSON / non-object body."""
    if not request.is_json:
        return None, error_response("Request must be JSON (Content-Type: application/json).", 415)
    # silent=True returns None on malformed JSON instead of raising and sending an HTML page
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, error_response("Request body must be a JSON object.", 400)
    return data, None


def validate_item_name(item_name, label="item_name"):
    """Returns an error message, or None if the name is acceptable."""
    if not isinstance(item_name, str) or not item_name.strip():
        return f"{label} is required and must be a non-empty string."
    if len(item_name) > MAX_ITEM_NAME_LENGTH:
        return f"{label} is too long."
    return None


def run_checkout(requested_items, card_number, source):
    """Shared by /api/order and /api/checkout: card check, charge, save, map errors."""
    # Must be a string: a JSON number would drop leading zeros and lose precision.
    if not isinstance(card_number, str) or not card_number.strip():
        return None, error_response("card_number is required and must be a string.", 400)
    try:
        return pos.checkout(requested_items, card_number, source), None
    except pos.ItemNotFoundError as e:
        return None, error_response(str(e), 404)
    except pos.ItemOutOfStockError as e:
        # 409 Conflict: the request is valid, but the item's current state blocks it
        return None, error_response(str(e), 409)
    except pos.InvalidCardError as e:
        return None, error_response(str(e), 400)
    except pos.CardDeclinedError as e:
        return None, error_response(str(e), 402)  # 402 Payment Required
    except ValueError as e:  # merged quantity over the limit
        return None, error_response(str(e), 400)


# 4. Single-item order (kept for backward compatibility; same request/response as before).
# Internally it's just a one-line order with quantity 1.
@app.route('/api/order', methods=['POST'])
def place_order():
    data, err = read_json_body()
    if err:
        return err

    item_name = data.get("item_name")
    message = validate_item_name(item_name)
    if message:
        return error_response(message, 400)

    result, err = run_checkout([(item_name.strip(), 1)], data.get("card_number"), "web_single")
    if err:
        return err

    item = result["lines"][0]
    # 201 Created: a new order record now exists
    return jsonify({
        "success": True,
        "message": f"Order logged for {item['item_name']} on card ending {result['card_last4']}!",
        "transaction_id": result["order_id"],  # old key name, kept for existing clients
        "order_id": result["order_id"],
        "card_last4": result["card_last4"],
    }), 201


# 5. Cart checkout: {"items": [{"item_name": "...", "quantity": 2}, ...], "card_number": "..."}
@app.route('/api/checkout', methods=['POST'])
def checkout():
    data, err = read_json_body()
    if err:
        return err

    items = data.get("items")
    if not isinstance(items, list) or not items:
        return error_response("items is required and must be a non-empty list.", 400)
    if len(items) > MAX_CART_LINES:
        return error_response(f"A cart can have at most {MAX_CART_LINES} lines.", 400)

    requested = []
    for i, entry in enumerate(items):
        if not isinstance(entry, dict):
            return error_response(f"items[{i}] must be an object.", 400)
        message = validate_item_name(entry.get("item_name"), f"items[{i}].item_name")
        if message:
            return error_response(message, 400)
        quantity = entry.get("quantity")
        # bool is a subclass of int in Python, so True would otherwise pass as 1
        if (not isinstance(quantity, int) or isinstance(quantity, bool)
                or not 1 <= quantity <= pos.MAX_QUANTITY):
            return error_response(
                f"items[{i}].quantity must be a whole number from 1 to {pos.MAX_QUANTITY}.", 400)
        requested.append((entry["item_name"].strip(), quantity))

    result, err = run_checkout(requested, data.get("card_number"), "web_cart")
    if err:
        return err

    return jsonify({
        "success": True,
        "message": f"Order #{result['order_id']} placed on card ending {result['card_last4']}!",
        "order_id": result["order_id"],
        "total": result["total_cents"] / 100,
        "card_last4": result["card_last4"],
        "items": [{"item_name": l["item_name"], "quantity": l["quantity"],
                   "unit_price": l["unit_price_cents"] / 100} for l in result["lines"]],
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
