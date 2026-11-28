"""Checkout validation (/api/checkout, /api/order) and card data storage."""
import hashlib
import hmac
import sqlite3

import pytest

from conftest import CARD_SECRET

GOOD_CARD = "4242 4242 4242 4242"
GOOD_DIGITS = "4242424242424242"
DECLINED_CARD = "4000 0000 0000 0002"


def cart(*items, card=GOOD_CARD):
    return {"items": [{"item_name": n, "quantity": q} for n, q in items], "card_number": card}


def count_orders(db):
    with sqlite3.connect(db) as conn:
        return conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]


# ------------------------------------------------------------------ happy path

def test_checkout_prices_from_database_and_merges_lines(owner, db):
    body = cart(("Tomato Soup", 2), ("masala dosa", 1), ("Tomato Soup", 1))
    body["items"][0]["price"] = 0.01  # a client-sent price must be ignored
    r = owner.post("/api/checkout", json=body)

    assert r.status_code == 201
    data = r.get_json()
    # Tomato Soup 8.99 x 3 + Masala Dosa 13.99 = 40.96 (duplicate lines merged)
    assert data["total"] == pytest.approx(40.96)
    assert data["card_last4"] == "4242"
    assert [(i["item_name"], i["quantity"]) for i in data["items"]] == [
        ("Tomato Soup", 3), ("Masala Dosa", 1)]  # stored menu spelling, not the request's

    with sqlite3.connect(db) as conn:
        total, source = conn.execute("SELECT total_cents, source FROM orders").fetchone()
        lines = conn.execute(
            "SELECT item_name, unit_price_cents, quantity FROM order_items ORDER BY id").fetchall()
    assert (total, source) == (4096, "web_cart")
    assert lines == [("Tomato Soup", 899, 3), ("Masala Dosa", 1399, 1)]


def test_single_item_order_endpoint_still_works(owner, db):
    r = owner.post("/api/order", json={"item_name": "Masala Dosa", "card_number": GOOD_CARD})
    assert r.status_code == 201
    data = r.get_json()
    assert data["order_id"] == data["transaction_id"]  # old key kept for old clients
    assert count_orders(db) == 1


# ------------------------------------------------------------------ rejected requests

@pytest.mark.parametrize("body, status, message", [
    ({"card_number": GOOD_CARD}, 400, "items is required"),
    ({"items": [], "card_number": GOOD_CARD}, 400, "items is required"),
    ({"items": "Tomato Soup", "card_number": GOOD_CARD}, 400, "items is required"),
    ({"items": ["Tomato Soup"], "card_number": GOOD_CARD}, 400, "must be an object"),
    (cart(("", 1)), 400, "item_name is required"),
    (cart(("x" * 101, 1)), 400, "too long"),
    (cart(("Tomato Soup", 0)), 400, "quantity"),
    (cart(("Tomato Soup", 100)), 400, "quantity"),
    (cart(("Tomato Soup", -1)), 400, "quantity"),
    (cart(("Tomato Soup", 1.5)), 400, "quantity"),
    (cart(("Tomato Soup", "2")), 400, "quantity"),
    (cart(("Tomato Soup", True)), 400, "quantity"),  # bool is an int in Python
    (cart(("Tomato Soup", 60), ("Tomato Soup", 60)), 400, "can't be more than"),  # merged > 99
    ({"items": [{"item_name": "Tomato Soup", "quantity": 1}] * 51, "card_number": GOOD_CARD},
     400, "at most 50"),
    (cart(("Not A Real Dish", 1)), 404, "not on the menu"),
    (cart(("Mirapakaya Pakora", 1)), 409, "out of stock"),  # in_stock: false in menu.json
    ({"items": [{"item_name": "Tomato Soup", "quantity": 1}]}, 400, "card_number is required"),
    (cart(("Tomato Soup", 1), card=4242424242424242), 400, "must be a string"),
    (cart(("Tomato Soup", 1), card="4242 4242 4242 4241"), 400, "invalid"),  # fails Luhn
    (cart(("Tomato Soup", 1), card="4242-abcd-4242-4242"), 400, "only contain digits"),
    (cart(("Tomato Soup", 1), card="4242 4242"), 400, "13 to 19 digits"),
    (cart(("Tomato Soup", 1), card=DECLINED_CARD), 402, "declined"),
])
def test_checkout_rejects_bad_requests(owner, db, body, status, message):
    r = owner.post("/api/checkout", json=body)
    assert r.status_code == status
    data = r.get_json()
    assert data["success"] is False
    assert message.lower() in data["error"].lower()
    assert count_orders(db) == 0  # nothing saved, nothing charged


def test_non_json_and_malformed_json_get_json_errors(owner, db):
    r = owner.post("/api/checkout", data="items=1", content_type="application/x-www-form-urlencoded")
    assert r.status_code == 415 and r.get_json()["success"] is False
    r = owner.post("/api/checkout", data="{not json", content_type="application/json")
    assert r.status_code == 400 and r.get_json()["success"] is False
    r = owner.post("/api/checkout", json=["a", "list"])
    assert r.status_code == 400


def test_oversized_body_is_rejected(owner, db):
    r = owner.post("/api/checkout", data="x" * 20000, content_type="application/json")
    assert r.status_code == 413
    assert r.get_json()["success"] is False


def test_unknown_api_route_and_wrong_method_return_json(owner):
    r = owner.get("/api/nope")
    assert r.status_code == 404 and r.get_json()["success"] is False
    r = owner.get("/api/checkout")
    assert r.status_code == 405 and r.get_json()["success"] is False


def test_checkout_disabled_when_demo_mode_off(owner, db, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "0")
    for path, body in [("/api/checkout", cart(("Tomato Soup", 1))),
                       ("/api/order", {"item_name": "Tomato Soup", "card_number": GOOD_CARD})]:
        r = owner.post(path, json=body)
        assert r.status_code == 403
        assert "DEMO_MODE" in r.get_json()["error"]
    assert count_orders(db) == 0
    # The ordering page sends the owner to the dashboard instead.
    r = owner.get("/")
    assert r.status_code == 302 and r.headers["Location"].endswith("/orders")


# ------------------------------------------------------------------ card data storage

def all_stored_text(db):
    """Every value in every column of every table, as text."""
    values = []
    with sqlite3.connect(db) as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")]
        for table in tables:
            for row in conn.execute(f'SELECT * FROM "{table}"'):
                values += ["" if v is None else str(v) for v in row]
    return values


def test_full_card_number_is_never_stored(owner, db):
    for card in (GOOD_CARD, "4242-4242-4242-4242", GOOD_DIGITS):
        assert owner.post("/api/checkout", json=cart(("Tomato Soup", 1), card=card)).status_code == 201
    assert owner.post("/api/order",
                      json={"item_name": "Masala Dosa", "card_number": GOOD_CARD}).status_code == 201

    # Not in any column of any table...
    for value in all_stored_text(db):
        assert GOOD_DIGITS not in value.replace(" ", "").replace("-", "")
    # ...and not anywhere in the raw database file (catches free-space / journal leftovers).
    raw = open(db, "rb").read()
    for form in (GOOD_DIGITS, GOOD_CARD, "4242-4242-4242-4242"):
        assert form.encode() not in raw

    # What IS stored: last 4 + an HMAC-SHA256 token keyed with the secret.
    expected_token = hmac.new(CARD_SECRET.encode(), GOOD_DIGITS.encode(), hashlib.sha256).hexdigest()
    with sqlite3.connect(db) as conn:
        rows = conn.execute("SELECT card_token, card_last4 FROM orders").fetchall()
    assert len(rows) == 4
    assert set(rows) == {(expected_token, "4242")}  # same card -> same token, any formatting
    # The token is not a plain (unkeyed) hash of the card number.
    assert expected_token != hashlib.sha256(GOOD_DIGITS.encode()).hexdigest()


def test_declined_and_invalid_cards_leave_nothing_behind(owner, db):
    owner.post("/api/checkout", json=cart(("Tomato Soup", 1), card=DECLINED_CARD))
    owner.post("/api/checkout", json=cart(("Tomato Soup", 1), card="4242 4242 4242 4241"))
    assert count_orders(db) == 0
    raw = open(db, "rb").read()
    assert b"4000000000000002" not in raw and b"4242424242424241" not in raw


def test_card_number_not_echoed_in_responses(owner):
    r = owner.post("/api/checkout", json=cart(("Tomato Soup", 1)))
    assert GOOD_DIGITS not in r.get_data(as_text=True)
    r = owner.post("/api/checkout", json=cart(("Tomato Soup", 1), card=DECLINED_CARD))
    assert "4000000000000002" not in r.get_data(as_text=True)
