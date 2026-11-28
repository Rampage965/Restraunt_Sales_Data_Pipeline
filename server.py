import os
import re
import sys
import time
from datetime import datetime, timedelta

from flask import Flask, jsonify, request, render_template, redirect, session, url_for
from werkzeug.security import check_password_hash
import pos_system as pos  # importing this also loads .env
import analytics

app = Flask(__name__)


# --- Owner login config ---
def require_env(name, hint):
    """Stop at startup with a clear message instead of failing on the first request."""
    value = os.environ.get(name, "").strip()
    if not value:
        sys.exit(f"{name} is not set in .env. {hint}")
    return value


# SECRET_KEY signs the session cookie; anyone who has it can forge a login.
app.config["SECRET_KEY"] = require_env("SECRET_KEY", "Run: python scripts/set_password.py")
OWNER_PASSWORD_HASH = require_env("OWNER_PASSWORD_HASH", "Run: python scripts/set_password.py")
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,    # page JavaScript can't read the cookie
    SESSION_COOKIE_SAMESITE="Lax",   # other sites can't make logged-in POSTs (basic CSRF guard)
    # Cookie only sent over HTTPS. Set SECURE_COOKIES=1 on the server; leave it off for
    # http://127.0.0.1 or the login cookie would never be sent back.
    SESSION_COOKIE_SECURE=os.environ.get("SECURE_COOKIES") == "1",
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
)

# Pages anyone can open without logging in.
PUBLIC_ENDPOINTS = {"login", "static"}

# Brute-force guard: after MAX_LOGIN_FAILURES wrong passwords from one IP, that IP is
# locked out for LOCKOUT_SECONDS. In memory only, so a restart clears it (fine for one owner).
MAX_LOGIN_FAILURES = 5
LOCKOUT_SECONDS = 15 * 60
login_failures = {}  # ip -> list of failure timestamps

# Reject request bodies over 16 KB. An order is a few hundred bytes; this stops someone
# from tying up the server by posting huge payloads.
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024

MAX_ITEM_NAME_LENGTH = 100

# 1. Check the secret, set up DB and load menu JSON into SQLite on startup
pos.get_card_secret()  # crash now with a clear message instead of on the first order
pos.setup_database()
# Absolute path: PythonAnywhere's WSGI process does not start in the project folder.
pos.load_menu_from_json(os.path.join(pos.BASE_DIR, "menu.json"))


def error_response(message, status):
    """Every API error has the same JSON shape, so the frontend handles them one way."""
    return jsonify({"success": False, "error": message}), status


@app.before_request
def require_login():
    """Every route except the login page needs the owner to be logged in."""
    if request.endpoint in PUBLIC_ENDPOINTS or session.get("owner"):
        return None
    if request.path.startswith("/api/"):
        return error_response("Login required.", 401)
    return redirect(url_for("login", next=request.full_path.rstrip("?")))


@app.context_processor
def template_globals():
    # Lets templates hide demo-only links when DEMO_MODE is off.
    return {"demo_mode": pos.demo_mode()}


def safe_next(target):
    """Only redirect to paths on this site. "//evil.com" or "https://..." would send
    the owner to another site right after logging in (open redirect)."""
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("orders_page")


def recent_failures(ip):
    cutoff = time.time() - LOCKOUT_SECONDS
    failures = [t for t in login_failures.get(ip, []) if t > cutoff]
    login_failures[ip] = failures
    return failures


@app.route('/login', methods=['GET', 'POST'])
def login():
    next_url = request.values.get("next", "")
    if request.method == 'GET':
        if session.get("owner"):
            return redirect(safe_next(next_url))
        return render_template('login.html', next=next_url)

    ip = request.remote_addr or "unknown"
    if len(recent_failures(ip)) >= MAX_LOGIN_FAILURES:
        return render_template('login.html', next=next_url,
                               error="Too many wrong passwords. Try again in 15 minutes."), 429
    password = request.form.get("password", "")
    if not check_password_hash(OWNER_PASSWORD_HASH, password):
        login_failures[ip].append(time.time())
        return render_template('login.html', next=next_url, error="Wrong password."), 401

    login_failures.pop(ip, None)
    session.clear()  # drop any pre-login session data (session fixation)
    session["owner"] = True
    session.permanent = True  # expires after PERMANENT_SESSION_LIFETIME
    return redirect(safe_next(next_url))


# POST only, so a link or <img> on another page can't log the owner out.
@app.route('/logout', methods=['POST'])
def logout():
    session.clear()
    return redirect(url_for("login"))


def demo_only():
    """Response for demo-only routes when DEMO_MODE is off (real payments stay on the
    restaurant's card terminal), or None when the route may run."""
    if pos.demo_mode():
        return None
    if request.path.startswith("/api/"):
        return error_response("Online ordering is disabled (DEMO_MODE is off).", 403)
    return redirect(url_for("orders_page"))


# 2. Serve index.html (demo ordering page) from templates/ folder
@app.route('/')
def home():
    return demo_only() or render_template('index.html')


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
    presets = [  # one-tap ranges, mainly for checking on a phone
        {"label": label, "start": (today - timedelta(days=days - 1)).isoformat(), "end": today.isoformat()}
        for label, days in [("Today", 1), ("7 days", 7), ("30 days", 30), ("90 days", 90)]
    ]
    if error:
        return render_template('orders.html', error=error, start=start, end=end, presets=presets), 400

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
    return render_template('orders.html', report=report, start=start, end=end, rules=rules,
                           presets=presets)


# --- Food-cost editor ---
# Costs live in the database only. menu.json's "cost" is just the starting value for new
# items (see pos.load_menu_from_json), so a restart never undoes an edit made here.
# Only the cost column is ever changed; names, prices, descriptions and stock are left alone.

MAX_COST = 9999.99
# Plain non-negative decimal with at most 2 places: "3", "3.5", "3.50". No signs,
# exponents ("1e2") or thousands separators.
COST_PATTERN = re.compile(r"\d{1,4}(\.\d{1,2})?")


def parse_cost(value):
    """Returns (cost as float, None) or (None, error message)."""
    if isinstance(value, bool):  # bool is an int subclass; True must not pass as 1
        return None, "must be a number"
    if isinstance(value, (int, float)):
        value = repr(value)  # 1.5 -> "1.5", 1e-05 -> "1e-05" (rejected below)
    if not isinstance(value, str):
        return None, "must be a number"
    value = value.strip()
    if value.startswith("-"):
        return None, "can't be negative"
    if not COST_PATTERN.fullmatch(value):
        return None, f"must be a dollar amount from 0 to {MAX_COST:,.2f} with at most 2 decimals"
    return round(float(value), 2), None


@app.route('/costs')
def costs_page():
    conn = pos.get_db_connection()
    try:
        # rowid = insertion order, i.e. the order of menu.json (same as the printed menu)
        rows = conn.execute("SELECT category, name, price, cost FROM menu ORDER BY rowid").fetchall()
    finally:
        conn.close()
    categories = {}  # categories in first-seen order, items as listed
    for category, name, price, cost in rows:
        categories.setdefault(category, []).append({"name": name, "price": price, "cost": cost})
    return render_template('costs.html', categories=categories, max_cost=MAX_COST)


# {"costs": [{"name": "Tomato Soup", "cost": "1.53"}, ...]}. All-or-nothing: if any entry
# is invalid, nothing is saved and every problem is returned so the page can mark it.
@app.route('/api/costs', methods=['POST'])
def save_costs():
    data, err = read_json_body()
    if err:
        return err
    entries = data.get("costs")
    if not isinstance(entries, list) or not entries:
        return error_response("costs is required and must be a non-empty list.", 400)

    conn = pos.get_db_connection()
    try:
        menu_names = {row[0] for row in conn.execute("SELECT name FROM menu")}
    finally:
        conn.close()
    updates, problems = {}, {}
    for i, entry in enumerate(entries):
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            return error_response(f"costs[{i}] must be an object with a name.", 400)
        name = entry["name"]
        if name not in menu_names:
            problems[name] = "is not on the menu"
            continue
        cost, message = parse_cost(entry.get("cost"))
        if message:
            problems[name] = message
        else:
            updates[name] = cost
    if problems:
        return jsonify({"success": False, "error": "Some costs are invalid; nothing was saved.",
                        "problems": problems}), 400

    conn = pos.get_db_connection()
    try:
        conn.executemany("UPDATE menu SET cost = ? WHERE name = ?",
                         [(cost, name) for name, cost in updates.items()])
        conn.commit()
    finally:
        conn.close()
    return jsonify({"success": True, "saved": len(updates),
                    "message": f"Saved {len(updates)} cost{'s' if len(updates) != 1 else ''}."})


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
    blocked = demo_only()
    if blocked:
        return blocked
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
    blocked = demo_only()
    if blocked:
        return blocked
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
    # Default 5055, not Flask's 5000: macOS AirPlay Receiver already listens on 5000.
    app.run(port=int(os.environ.get("PORT", "5055")), debug=os.environ.get("FLASK_DEBUG") == "1")
