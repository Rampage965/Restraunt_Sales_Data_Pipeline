"""Food-cost editor: costs live in the DB only; menu.json is never written and a menu
reload (= app restart) never overwrites an edited cost. Uses the temp DB from `db`."""
import html as htmllib
import json

import pytest

import pos_system as pos
from conftest import ROOT

MENU_JSON = ROOT / "menu.json"


def db_row(name):
    conn = pos.get_db_connection()
    try:
        return conn.execute("SELECT category, name, price, description, in_stock, cost FROM menu WHERE name = ?",
                            (name,)).fetchone()
    finally:
        conn.close()


def db_cost(name):
    return db_row(name)[5]


def save(owner, costs):
    return owner.post("/api/costs", json={"costs": costs})


def test_page_lists_every_item(owner):
    r = owner.get("/costs")
    assert r.status_code == 200
    page = r.get_data(as_text=True)
    for item in json.loads(MENU_JSON.read_text()):
        assert f'data-name="{htmllib.escape(item["name"])}"' in page


def test_page_shows_db_cost_not_menu_json(owner):
    save(owner, [{"name": "Tomato Soup", "cost": "4.44"}])
    page = owner.get("/costs").get_data(as_text=True)
    assert 'value="4.44"' in page


def test_save_changes_only_cost_column_and_never_menu_json(owner):
    menu_before = MENU_JSON.read_bytes()
    others_before = {n: db_row(n) for n in ("Tomato Soup", "Milagu Rasam", "Mushroom Soup")}
    r = save(owner, [{"name": "Tomato Soup", "cost": "2.10"}, {"name": "Milagu Rasam", "cost": 3}])
    assert r.status_code == 200 and r.get_json()["saved"] == 2

    assert MENU_JSON.read_bytes() == menu_before  # the editor never writes menu.json
    assert db_cost("Tomato Soup") == 2.10 and db_cost("Milagu Rasam") == 3.0
    for name, before in others_before.items():
        after = db_row(name)
        assert after[:5] == before[:5]  # category, name, price, description, stock untouched
    assert db_row("Mushroom Soup") == others_before["Mushroom Soup"]  # unedited item untouched


def test_menu_reload_keeps_edited_costs(owner, db):
    """server.py reloads menu.json on every startup; edited costs must survive it."""
    save(owner, [{"name": "Tomato Soup", "cost": "2.22"}, {"name": "Milagu Rasam", "cost": "0"}])
    pos.load_menu_from_json(str(MENU_JSON))
    pos.load_menu_from_json(str(MENU_JSON))
    assert db_cost("Tomato Soup") == 2.22
    assert db_cost("Milagu Rasam") == 0.0  # zero is a real cost, not "missing"


def test_menu_json_cost_is_starting_value_for_new_items(db, tmp_path):
    new_item = {"category": "Soups", "name": "Test Soup", "price": 5.0, "cost": 1.25,
                "description": "", "in_stock": True}
    path = tmp_path / "menu.json"
    path.write_text(json.dumps([new_item]))
    pos.load_menu_from_json(str(path))
    assert db_cost("Test Soup") == 1.25  # new item: takes menu.json's cost

    path.write_text(json.dumps([{**new_item, "cost": 9.99, "price": 6.0}]))
    pos.load_menu_from_json(str(path))
    assert db_cost("Test Soup") == 1.25    # existing cost kept
    assert db_row("Test Soup")[2] == 6.0   # other fields still follow menu.json


def test_menu_json_fills_missing_cost(db, tmp_path):
    conn = pos.get_db_connection()
    conn.execute("UPDATE menu SET cost = NULL WHERE name = 'Tomato Soup'")  # temp test DB only
    conn.commit()
    conn.close()
    pos.load_menu_from_json(str(MENU_JSON))
    assert db_cost("Tomato Soup") == 1.53


@pytest.mark.parametrize("cost", ["-1", "-0.01", -2, "1.234", "abc", "", "1e2", "1,000", "10000",
                                  None, True, [], "$5", " .5", "nan", float("inf")])
def test_invalid_costs_rejected_and_nothing_saved(owner, cost):
    before = (db_cost("Tomato Soup"), db_cost("Milagu Rasam"))
    r = save(owner, [{"name": "Milagu Rasam", "cost": "4.00"}, {"name": "Tomato Soup", "cost": cost}])
    assert r.status_code == 400
    body = r.get_json()
    assert body["success"] is False and "Tomato Soup" in body["problems"]
    # all-or-nothing: the valid Milagu Rasam row wasn't saved either
    assert (db_cost("Tomato Soup"), db_cost("Milagu Rasam")) == before


@pytest.mark.parametrize("cost, expected", [("0", 0.0), ("0.5", 0.5), (" 7.25 ", 7.25), ("9999.99", 9999.99), (1.5, 1.5)])
def test_valid_costs_accepted(owner, cost, expected):
    assert save(owner, [{"name": "Tomato Soup", "cost": cost}]).status_code == 200
    assert db_cost("Tomato Soup") == expected


def test_unknown_item_rejected(owner):
    r = save(owner, [{"name": "Not A Dish", "cost": "1.00"}])
    assert r.status_code == 400 and "Not A Dish" in r.get_json()["problems"]


@pytest.mark.parametrize("body", [{}, {"costs": []}, {"costs": "x"}, {"costs": [{"cost": "1"}]}, {"costs": ["x"]}])
def test_bad_body_shape(owner, body):
    r = owner.post("/api/costs", json=body)
    assert r.status_code == 400 and r.get_json()["success"] is False
