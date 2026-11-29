"""Flask web app: owner login, sales dashboard, food-cost editor and demo ordering API.

This is the entry point (``python server.py``, or ``from server import app`` in a WSGI
file). Importing it reads config from the environment / ``.env``, exits with a clear
message if a required secret is missing, creates or migrates the database and loads
``menu.json``.

What it serves:

* ``/login``, ``/logout``: one owner password (see :doc:`/security`).
* ``/orders``: the sales dashboard, built by :func:`analytics.build_report`.
* ``/costs`` and ``/api/costs``: the food-cost editor.
* ``/``, ``/api/menu``, ``/api/checkout``, ``/api/order``: the demo POS, available
  only when ``DEMO_MODE=1``.

Every route except ``/login`` and static files requires the owner login
(:func:`require_login`). API errors are always JSON (``{"success": false, "error":
...}``) with a proper status code. The full route list is in :doc:`/http-api`.
"""
import os
import re
import sys
import time
from datetime import date, datetime, timedelta

from flask import Flask, Response, jsonify, request, render_template, redirect, session, url_for
from werkzeug.security import check_password_hash
import pos_system as pos  # importing this also loads .env
import analytics
import competitors

app = Flask(__name__)


# --- Owner login config ---
def require_env(name, hint):
    """Read a required environment variable or stop the app.

    Failing at startup with a clear message is better than failing on the first request.

    Args:
        name (str): Variable name.
        hint (str): What to do about it, added to the error message.

    Returns:
        str: The value, stripped of whitespace.

    Raises:
        SystemExit: If the variable is missing or empty.
    """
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
PUBLIC_ENDPOINTS = {"login", "static"}  #: Endpoints reachable without logging in. A test checks every other route is protected.

# Brute-force guard: after MAX_LOGIN_FAILURES wrong passwords from one IP, that IP is
# locked out for LOCKOUT_SECONDS. In memory only, so a restart clears it (fine for one owner).
MAX_LOGIN_FAILURES = 5  #: Wrong passwords from one IP before it is locked out.
LOCKOUT_SECONDS = 15 * 60  #: How long a lockout lasts (15 minutes).
login_failures = {}  # ip -> list of failure timestamps

# Reject request bodies over 16 KB. An order is a few hundred bytes; this stops someone
# from tying up the server by posting huge payloads.
app.config["MAX_CONTENT_LENGTH"] = 16 * 1024

MAX_ITEM_NAME_LENGTH = 100  #: Longest item name accepted by the order APIs.

# 1. Check the secret, set up DB and load menu JSON into SQLite on startup
pos.get_card_secret()  # crash now with a clear message instead of on the first order
pos.setup_database()
# Absolute path: PythonAnywhere's WSGI process does not start in the project folder.
pos.load_menu_from_json(os.path.join(pos.BASE_DIR, "menu.json"))


def error_response(message, status):
    """Build the standard JSON error response.

    Every API error has the same shape, so the frontend handles them one way.

    Args:
        message (str): Human-readable error, safe to show the user.
        status (int): HTTP status code.

    Returns:
        tuple[flask.Response, int]: ``{"success": false, "error": message}`` and ``status``.
    """
    return jsonify({"success": False, "error": message}), status


@app.before_request
def require_login():
    """Block every request from a visitor who isn't logged in (runs before each request).

    Endpoints in :data:`PUBLIC_ENDPOINTS` are let through. Otherwise API requests get a
    401 JSON error and pages redirect to ``/login?next=<page>``.

    Returns:
        None to continue, or the 401 / redirect response.
    """
    if request.endpoint in PUBLIC_ENDPOINTS or session.get("owner"):
        return None
    if request.path.startswith("/api/"):
        return error_response("Login required.", 401)
    return redirect(url_for("login", next=request.full_path.rstrip("?")))


@app.context_processor
def template_globals():
    # Lets templates hide demo-only links when DEMO_MODE is off.
    """Variables available in every template: ``demo_mode`` (bool), used to hide demo-only links."""
    return {"demo_mode": pos.demo_mode()}


def safe_next(target):
    """Return ``target`` if it is a path on this site, else the dashboard URL.

    Prevents an :term:`open redirect`: ``//evil.com`` or ``https://...`` would send the
    owner to another site right after logging in.

    Args:
        target (str): The ``next`` value from the login form or URL.

    Returns:
        str: A safe local path.
    """
    if target and target.startswith("/") and not target.startswith("//") and "\\" not in target:
        return target
    return url_for("orders_page")


def recent_failures(ip):
    """Return the failed-login timestamps for ``ip`` within the lockout window.

    Older entries are dropped as a side effect, so the dict doesn't grow forever.

    Args:
        ip (str): Client IP address.

    Returns:
        list[float]: Unix timestamps of recent failures (the stored list, so callers can
        append to it).
    """
    cutoff = time.time() - LOCKOUT_SECONDS
    failures = [t for t in login_failures.get(ip, []) if t > cutoff]
    login_failures[ip] = failures
    return failures


@app.route('/login', methods=['GET', 'POST'])
def login():
    """``GET/POST /login``: owner login page.

    GET shows the form (or redirects if already logged in). POST checks the password
    against ``OWNER_PASSWORD_HASH``. After :data:`MAX_LOGIN_FAILURES` wrong passwords an IP
    is locked out for :data:`LOCKOUT_SECONDS`. On success the session is cleared and
    re-created (stops :term:`session fixation`) and the owner is sent to ``next``.

    Returns:
        The page (200), a redirect (302), the page with "Wrong password." (401) or with a
        lockout message (429).
    """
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
    """``POST /logout``: clear the session and go to the login page.

    POST only, so a link or ``<img>`` on another site can't log the owner out.
    """
    session.clear()
    return redirect(url_for("login"))


def demo_only():
    """Guard for demo-only routes.

    Returns:
        None when ``DEMO_MODE=1`` (the route may run). Otherwise a 403 JSON error for API
        paths, or a redirect to the dashboard for pages.
    """
    if pos.demo_mode():
        return None
    if request.path.startswith("/api/"):
        return error_response("Online ordering is disabled (DEMO_MODE is off).", 403)
    return redirect(url_for("orders_page"))


# 2. Serve index.html (demo ordering page) from templates/ folder
@app.route('/')
def home():
    """``GET /``: the demo ordering (POS) page. Demo mode only; otherwise redirects to ``/orders``."""
    return demo_only() or render_template('index.html')


DASHBOARD_DEFAULT_DAYS = 90  #: Days shown by default on the dashboard (ending today).


def parse_date_param(name):
    """Read and validate a ``YYYY-MM-DD`` query parameter.

    Args:
        name (str): Query parameter name, e.g. ``"start"``.

    Returns:
        tuple[str or None, str or None]: ``(date, None)`` if valid, ``(None, None)`` if
        absent, ``(None, error message)`` if malformed.
    """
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
    """``GET /orders``: the sales dashboard.

    Query parameters ``start`` and ``end`` (``YYYY-MM-DD``, inclusive) pick the range;
    the default is the last :data:`DASHBOARD_DEFAULT_DAYS` days. The range lives in the
    URL, so a view can be bookmarked.

    Returns:
        The dashboard (200), or the page with an error message (400) for a bad date or
        ``start`` after ``end``.
    """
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

MAX_COST = 9999.99  #: Largest food cost the cost editor accepts.
# Plain non-negative decimal with at most 2 places: "3", "3.5", "3.50". No signs,
# exponents ("1e2") or thousands separators.
COST_PATTERN = re.compile(r"\d{1,4}(\.\d{1,2})?")


def parse_cost(value):
    """Validate one food cost from the cost editor.

    Accepts a string or a JSON number: 0 to :data:`MAX_COST`, at most 2 decimal places,
    no sign, exponent or thousands separator.

    Args:
        value: The submitted value.

    Returns:
        tuple[float or None, str or None]: ``(cost, None)`` if valid, otherwise
        ``(None, message)``. The message completes the sentence "Cost ...".

    Example:
        >>> parse_cost("2.50")
        (2.5, None)
        >>> parse_cost("-1")
        (None, "can't be negative")
        >>> parse_cost("1.234")[1]
        'must be a dollar amount from 0 to 9,999.99 with at most 2 decimals'
    """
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
    """``GET /costs``: the food-cost editor.

    Lists every menu item from the database (in ``menu.json`` order, grouped by category)
    with its price and current cost. The page's JavaScript shows margin % live and saves
    through :func:`save_costs`.
    """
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
    """``POST /api/costs``: save food costs to the database.

    Body: ``{"costs": [{"name": "Tomato Soup", "cost": "1.53"}, ...]}``. Only the
    ``cost`` column changes. All-or-nothing: if any entry is invalid nothing is saved and
    every problem is returned. ``menu.json`` is never written.

    Returns:
        200 ``{"success": true, "saved": n, "message": ...}``, or 400 with
        ``{"success": false, "error": ..., "problems": {name: message}}``.
    """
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


# --- Competitor comparison ---
# The owner records competitor prices by hand in competitors.csv and uploads it here.
# Nothing is ever fetched from competitors' websites. Files live in COMPETITOR_DIR
# (see competitors.py), not in the database.

@app.template_filter("dollars")
def dollars_filter(cents):
    """Jinja filter: integer cents → ``"$1,234.50"``."""
    return f"${cents / 100:,.2f}"


def load_competitor_data():
    """Read and validate the saved competitor files against the current menu.

    Returns:
        tuple: ``(rows, overrides, menu, problems)``. ``rows`` is None when nothing has
        been uploaded. ``problems`` lists errors in the saved files (e.g. an override
        naming a dish that was since removed from the menu); valid rows still load.
    """
    conn = pos.get_db_connection()
    try:
        menu = competitors.load_menu(conn)
    finally:
        conn.close()
    problems = []
    rows = None
    text = competitors.read_saved("competitors")
    if text is not None:
        rows, errors, _ = competitors.parse_competitors_csv(text, date.today())
        problems += [f"competitors.csv: {e}" for e in errors]
    overrides = {}
    text = competitors.read_saved("matches")
    if text is not None:
        overrides, errors = competitors.parse_overrides_csv(text, {d["name"] for d in menu})
        problems += [f"competitor_matches.csv: {e}" for e in errors]
    return rows, overrides, menu, problems


@app.route('/competitors')
def competitors_page():
    """``GET /competitors``: compare our prices and menu with competitors'.

    Shows our price vs competitor min/median/max per dish, where we're priced high or
    low, dishes competitors sell that we don't, menu variety by category, how fresh
    each restaurant's prices are, and fuzzy matches to double-check. Built by
    :func:`competitors.build_report`.
    """
    rows, overrides, menu, problems = load_competitor_data()
    report = competitors.build_report(rows, overrides, menu, date.today()) if rows else None
    return render_template('competitors.html', report=report, problems=problems,
                           today=date.today(), stale_days=competitors.STALE_DAYS,
                           band=competitors.PRICE_BAND_PCT)


def render_upload_page(**messages):
    """Render the upload page with current file info plus ``error``/``errors``/``success``/``warnings``."""
    conn = pos.get_db_connection()
    try:
        menu = competitors.load_menu(conn)
    finally:
        conn.close()
    files = {}
    for kind, name in competitors.FILES.items():
        path = competitors.file_path(kind)
        files[kind] = {"name": name, "exists": os.path.exists(path),
                       "updated": datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M")
                       if os.path.exists(path) else None}
    categories = list(dict.fromkeys(d["category"] for d in menu))  # unique, menu order
    return render_template('competitors_upload.html', files=files, categories=categories,
                           menu=menu, limit_kb=competitors.MAX_UPLOAD_BYTES // 1024,
                           **messages)


@app.route('/competitors/upload', methods=['GET', 'POST'])
def competitors_upload():
    """``GET/POST /competitors/upload``: upload competitors.csv or competitor_matches.csv.

    POST is a multipart form with ``kind`` (``competitors`` or ``matches``) and
    ``file``. The whole file is validated first; if anything is wrong nothing is
    saved and every problem is listed (400). On success the file replaces the
    current one (the old one is kept as ``.prev.csv``). Sample data (restaurant names
    containing "FAKE") is refused unless ``DEMO_MODE=1``.

    Returns:
        The page (200), the page with errors (400), or with a size error (413).
    """
    if request.method == 'GET':
        return render_upload_page()

    # Raise the 16 KB app-wide limit for this request only. Must be set before the
    # form is read.
    request.max_content_length = competitors.MAX_UPLOAD_BYTES
    kind = request.form.get("kind", "")
    upload = request.files.get("file")
    if kind not in competitors.FILES:
        return render_upload_page(error="Choose which file you're uploading."), 400
    if upload is None or not upload.filename:
        return render_upload_page(error="Choose a CSV file to upload."), 400
    text, error = competitors.decode_upload(upload.read())
    if error:
        return render_upload_page(error=error), 400

    conn = pos.get_db_connection()
    try:
        menu = competitors.load_menu(conn)
    finally:
        conn.close()
    warnings = []
    if kind == "competitors":
        rows, errors, warnings = competitors.parse_competitors_csv(
            text, date.today(), {d["category"] for d in menu})
        fake = sorted({r["restaurant"] for r in rows
                       if re.search(rf"\b{competitors.FAKE_MARKER}\b", r["restaurant"], re.IGNORECASE)})
        if fake and not pos.demo_mode():
            errors.append("This looks like the fake sample file (restaurants: " + ", ".join(fake)
                          + "). Sample data is only allowed when DEMO_MODE=1.")
        summary = f"{len(rows)} prices from {len({r['restaurant'] for r in rows})} restaurants"
    else:
        overrides, errors = competitors.parse_overrides_csv(text, {d["name"] for d in menu})
        summary = f"{len(overrides)} match overrides"
    if errors:
        return render_upload_page(errors=errors, error="Nothing was saved. Fix these and upload again:"), 400

    competitors.save_upload(kind, text)
    return render_upload_page(success=f"Saved {competitors.FILES[kind]}: {summary}.", warnings=warnings)


@app.route('/competitors/download/<kind>')
def competitors_download(kind):
    """``GET /competitors/download/<kind>``: download the current file to edit it.

    ``kind`` is ``competitors`` or ``matches``. 404 if unknown or not uploaded yet.
    """
    if kind not in competitors.FILES:
        return "Unknown file.", 404
    text = competitors.read_saved(kind)
    if text is None:
        return "Nothing uploaded yet.", 404
    return Response(text, mimetype="text/csv", headers={
        "Content-Disposition": f'attachment; filename="{competitors.FILES[kind]}"'})


# 3. API Endpoint to send menu to JavaScript
@app.route('/api/menu', methods=['GET'])
def get_menu():
    """``GET /api/menu``: in-stock menu items as JSON, sorted by category then name.

    Returns:
        list[dict]: ``category``, ``name``, ``price`` (dollars), ``description``.
    """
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


MAX_CART_LINES = 50  #: Most lines (distinct items) in one checkout request.


def read_json_body():
    """Parse the request body as a JSON object.

    Returns:
        tuple: ``(dict, None)`` on success, or ``(None, error response)``: 415 if the
        Content-Type isn't JSON, 400 if the body isn't a JSON object.
    """
    if not request.is_json:
        return None, error_response("Request must be JSON (Content-Type: application/json).", 415)
    # silent=True returns None on malformed JSON instead of raising and sending an HTML page
    data = request.get_json(silent=True)
    if not isinstance(data, dict):
        return None, error_response("Request body must be a JSON object.", 400)
    return data, None


def validate_item_name(item_name, label="item_name"):
    """Check an item name from an API request.

    Args:
        item_name: The submitted value.
        label (str): Field name to use in the error message.

    Returns:
        str or None: An error message, or None if the name is acceptable.
    """
    if not isinstance(item_name, str) or not item_name.strip():
        return f"{label} is required and must be a non-empty string."
    if len(item_name) > MAX_ITEM_NAME_LENGTH:
        return f"{label} is too long."
    return None


def run_checkout(requested_items, card_number, source):
    """Shared by ``/api/order`` and ``/api/checkout``: check the card field, call
    :func:`pos_system.checkout`, and map its exceptions to HTTP errors.

    Args:
        requested_items (list[tuple[str, int]]): ``(item_name, quantity)`` pairs.
        card_number: The submitted ``card_number`` (must be a string).
        source (str): Order source to store.

    Returns:
        tuple: ``(result dict, None)`` on success, or ``(None, error response)`` with
        400 (bad card / quantity), 402 (declined), 404 (unknown item) or 409 (out of stock).
    """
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
    """``POST /api/order``: legacy single-item order (demo mode only).

    Kept for backward compatibility. Body: ``{"item_name": "...", "card_number": "..."}``.
    Internally a one-line order with quantity 1.

    Returns:
        201 with ``success``, ``message``, ``transaction_id`` (old name), ``order_id``,
        ``card_last4``; or a JSON error (see :func:`run_checkout`).
    """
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
    """``POST /api/checkout``: cart checkout with a simulated card payment (demo mode only).

    Body: ``{"items": [{"item_name": "...", "quantity": 2}, ...], "card_number": "..."}``.
    Validates the shape (1 to :data:`MAX_CART_LINES` lines, quantity 1-99) and calls
    :func:`run_checkout`. See :doc:`/tutorial/life-of-an-order`.

    Returns:
        201 with ``order_id``, ``total`` (dollars), ``card_last4``, ``message`` and the
        priced ``items``; or a JSON error.
    """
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
    """404 handler: JSON for ``/api/`` paths, Flask's normal page otherwise."""
    if request.path.startswith("/api/"):
        return error_response("Endpoint not found.", 404)
    return e


@app.errorhandler(405)
def handle_405(e):
    """405 handler: JSON for ``/api/`` paths (wrong HTTP method), Flask's normal page otherwise."""
    if request.path.startswith("/api/"):
        return error_response(f"{request.method} is not allowed on this endpoint.", 405)
    return e


@app.errorhandler(413)
def handle_413(e):
    """413 handler: request body over the limit.

    The limit is 16 KB (``MAX_CONTENT_LENGTH``) except for competitor uploads
    (:data:`competitors.MAX_UPLOAD_BYTES`); those get the upload page back with a message.
    """
    if request.path == "/competitors/upload":
        limit_kb = competitors.MAX_UPLOAD_BYTES // 1024
        return render_upload_page(error=f"The file is too large (limit {limit_kb} KB)."), 413
    return error_response("Request body is too large.", 413)


@app.errorhandler(500)
def handle_500(e):
    # Never send the exception text to the client: it can leak internals.
    """500 handler. Never sends the exception text to the client, because it can leak internals."""
    if request.path.startswith("/api/"):
        return error_response("Internal server error.", 500)
    return "Internal server error", 500


if __name__ == '__main__':
    # Debug mode is off unless FLASK_DEBUG=1. Its in-browser debugger lets anyone who
    # can reach the page run Python on your machine and inspect variables, card numbers included.
    # Default 5055, not Flask's 5000: macOS AirPlay Receiver already listens on 5000.
    app.run(port=int(os.environ.get("PORT", "5055")), debug=os.environ.get("FLASK_DEBUG") == "1")
