"""Competitor comparison: CSV validation, name matching, the comparison math, staleness,
and the upload page. Uploaded files go to a temp COMPETITOR_DIR; dates use a fixed
"today" so results never depend on when the tests run."""
import io
from datetime import date

import pytest

import competitors as comp
import pos_system as pos
from conftest import ROOT

TODAY = date(2026, 11, 28)
HEADER = "restaurant,item_name,category,price,date_checked,source_url\n"
SAMPLE = ROOT / "samples" / "competitors_SAMPLE_FAKE.csv"
SAMPLE_MATCHES = ROOT / "samples" / "competitor_matches_SAMPLE.csv"

MENU = [  # (name, category, price_cents) shaped like competitors.load_menu()
    {"name": "Chicken 65", "category": "Non Veg Appetizers", "price_cents": 1399},
    {"name": "Paneer 555", "category": "Veg Appetizers", "price_cents": 1599},
    {"name": "Garlic Naan", "category": "Tandoor Breads", "price_cents": 499},
    {"name": "Chicken Tikka Masala", "category": "Non Veg Curries", "price_cents": 1699},
    {"name": "Mango Lassi", "category": "Beverages", "price_cents": 399},
]


def row(restaurant, item, price_cents, checked=TODAY, category="Non Veg Appetizers"):
    return {"restaurant": restaurant, "item_name": item, "category": category,
            "price_cents": price_cents, "date_checked": checked, "source_url": ""}


# ---------------------------------------------------------------- parsing

def test_parse_accepts_spreadsheet_variations():
    text = ("﻿# comment line\n"
            "Restaurant,Item Name,Category,Price,Date Checked,Source URL,Notes\n"
            "\n"
            "A,Chicken 65,Non Veg Appetizers,$12.5,11/3/2026,https://example.com/a,extra col\n"
            "B,Garlic Naan,Tandoor Breads,4,2026-11-01,\n")
    rows, errors, warnings = comp.parse_competitors_csv(text.lstrip("﻿"), TODAY)
    assert errors == [] and warnings == []
    assert rows[0]["price_cents"] == 1250 and rows[0]["date_checked"] == date(2026, 11, 3)
    assert rows[1]["price_cents"] == 400 and rows[1]["source_url"] == ""


@pytest.mark.parametrize("line, message", [
    (",Chicken 65,Cat,1.00,2026-11-01,", "restaurant is empty"),
    ("A,,Cat,1.00,2026-11-01,", "item_name is empty"),
    ("A,Dish,,1.00,2026-11-01,", "category is empty"),
    ("A,Dish,Cat,-1,2026-11-01,", "price"),
    ("A,Dish,Cat,1.234,2026-11-01,", "price"),
    ("A,Dish,Cat,abc,2026-11-01,", "price"),
    ("A,Dish,Cat,1.00,2026-13-01,", "date_checked"),
    ("A,Dish,Cat,1.00,yesterday,", "date_checked"),
    ("A,Dish,Cat,1.00,2026-11-29,", "in the future"),
    ("A,Dish,Cat,1.00,2026-11-01,javascript:alert(1)", "source_url"),
    ("A,Dish,Cat,1.00,2026-11-01,ftp://example.com", "source_url"),
])
def test_parse_rejects_bad_rows_with_line_numbers(line, message):
    rows, errors, _ = comp.parse_competitors_csv(HEADER + "A,Good,Cat,1.00,2026-11-01,\n" + line + "\n", TODAY)
    assert len(errors) == 1 and errors[0].startswith("Line 3:") and message in errors[0]


@pytest.mark.parametrize("text, message", [
    ("", "empty"),
    ("restaurant,item_name,price\nA,B,1\n", "missing column(s) category, date_checked, source_url"),
    (HEADER, "no data rows"),
])
def test_parse_rejects_bad_files(text, message):
    rows, errors, _ = comp.parse_competitors_csv(text, TODAY)
    assert rows == [] and message in errors[0]


def test_parse_row_limit(monkeypatch):
    monkeypatch.setattr(comp, "MAX_ROWS", 2)
    _, errors, _ = comp.parse_competitors_csv(HEADER + "A,B,C,1,2026-11-01,\n" * 3, TODAY)
    assert "Too many rows" in errors[0]


def test_unknown_category_is_a_warning_not_an_error():
    rows, errors, warnings = comp.parse_competitors_csv(
        HEADER + "A,Gobi Manchurian,Indo-Chinese,12.00,2026-11-01,\n", TODAY, {"Veg Curries"})
    assert errors == [] and len(rows) == 1 and "Indo-Chinese" in warnings[0]


def test_parse_overrides():
    text = ("restaurant,competitor_item,our_item\n"
            ",Chicken 65 Dry,chicken 65\n"        # our name matched case-insensitively
            ",Malai Kofta,-\n"
            "Shop A,Naan,Garlic Naan\n")
    overrides, errors = comp.parse_overrides_csv(text, {d["name"] for d in MENU})
    assert errors == []
    assert overrides == {("", "chicken 65 dry"): "Chicken 65", ("", "malai kofta"): None,
                         ("shop a", "naan"): "Garlic Naan"}


def test_parse_overrides_rejects_unknown_our_item():
    _, errors = comp.parse_overrides_csv(
        "restaurant,competitor_item,our_item\n,X,Not On Menu\n,,Chicken 65\n", {"Chicken 65"})
    assert "Line 2" in errors[0] and "not on our menu" in errors[0]
    assert "Line 3" in errors[1] and "competitor_item is empty" in errors[1]


# ---------------------------------------------------------------- matching

def test_normalize_and_score():
    assert comp.normalize_name(" Veg Samosa (3 pieces) ") == "veg samosa"
    assert comp.name_score("Chicken Tikka Masala", "Tikka Masala Chicken") == 1.0
    assert comp.name_score("Paneer 65", "Paneer 555") == 0.0  # numbers differ: never a match


@pytest.mark.parametrize("theirs, method, ours", [
    ("chicken 65", "exact", "Chicken 65"),                       # case/spacing only
    ("Chiken Tikka Masala", "fuzzy", "Chicken Tikka Masala"),   # typo
    ("Chicken 65 Dry", "none", None),                           # too different without an override
    ("Paneer 65", "none", None),                                # number mismatch
    ("Sweet Lassi", "none", None),                              # a different dish
])
def test_match_without_overrides(theirs, method, ours):
    m = comp.match_item(theirs, "Shop A", MENU, {})
    assert (m["method"], m["our_item"]) == (method, ours)


def test_overrides_win_and_restaurant_specific_beats_general():
    overrides = {("", "chicken 65 dry"): "Chicken 65",
                 ("", "naan"): None, ("shop a", "naan"): "Garlic Naan",
                 ("", "chiken tikka masala"): None}
    assert comp.match_item("Chicken 65 Dry", "Shop B", MENU, overrides)["our_item"] == "Chicken 65"
    assert comp.match_item("Naan", "Shop A", MENU, overrides)["our_item"] == "Garlic Naan"
    assert comp.match_item("Naan", "Shop B", MENU, overrides)["our_item"] is None
    # "-" override stops a fuzzy match that would otherwise happen
    m = comp.match_item("Chiken Tikka Masala", "Shop B", MENU, overrides)
    assert (m["method"], m["our_item"]) == ("override", None)


# ---------------------------------------------------------------- report math

def test_staleness_boundary_is_60_days():
    assert not comp.is_stale(date(2026, 9, 29), TODAY)  # exactly 60 days
    assert comp.is_stale(date(2026, 9, 28), TODAY)      # 61 days


def test_latest_price_per_restaurant_and_dish_is_used():
    rows = [row("A", "Chicken 65", 1000, date(2026, 8, 1)), row("A", "chicken 65", 1500, date(2026, 11, 1)),
            row("A", "Chicken 65", 1200, date(2026, 10, 1))]
    latest = comp.latest_rows(rows)
    assert [r["price_cents"] for r in latest] == [1500]


def test_price_comparison_min_median_max_and_position():
    rows = [row("A", "Chicken 65", 1000), row("B", "Chicken 65", 1200), row("C", "Chicken 65", 1300),
            row("A", "Garlic Naan", 500, category="Tandoor Breads"),
            row("B", "Mango Lassi", 500, date(2026, 9, 1), "Beverages")]
    report = comp.build_report(rows, {}, MENU, TODAY)
    by_item = {p["item"]: p for p in report["prices"]}

    c65 = by_item["Chicken 65"]  # ours 13.99 vs median 12.00 → +16.6% → high
    assert (c65["min_cents"], c65["median_cents"], c65["max_cents"], c65["n"]) == (1000, 1200, 1300, 3)
    assert c65["diff_pct"] == 16.6 and c65["position"] == "high" and c65["restaurants"] == ["A", "B", "C"]
    assert by_item["Garlic Naan"]["position"] == "in line"   # 4.99 vs 5.00 → -0.2%
    lassi = by_item["Mango Lassi"]                           # 3.99 vs 5.00 → -20.2% → low, stale
    assert lassi["position"] == "low" and lassi["diff_pct"] == -20.2 and lassi["stale"]
    assert [p["item"] for p in report["prices"]] == ["Chicken 65", "Garlic Naan", "Mango Lassi"]
    assert [p["item"] for p in report["high"]] == ["Chicken 65"]
    assert [p["item"] for p in report["low"]] == ["Mango Lassi"]
    assert report["stale_rows"] == 1 and report["restaurants"] == 3


def test_price_band_edges():
    # ours 1399: median 1272 → +9.98% (in line); median 1271 → +10.07% (high)
    in_line = comp.price_comparison([{**row("A", "x", 1272), "our_item": "Chicken 65"}], MENU, TODAY)
    high = comp.price_comparison([{**row("A", "x", 1271), "our_item": "Chicken 65"}], MENU, TODAY)
    assert in_line[0]["position"] == "in line" and high[0]["position"] == "high"


def test_missing_dishes_grouped_across_restaurants():
    rows = [row("A", "Gobi Manchurian", 1300, category="Indo-Chinese"),
            row("B", "gobi manchurian", 1200, date(2026, 1, 1), "Indo-Chinese"),
            row("A", "Dal Makhani", 1350, category="Veg Curries"),
            row("A", "Chicken 65", 1300)]
    missing = comp.build_report(rows, {}, MENU, TODAY)["missing"]
    assert [m["item"] for m in missing] == ["Gobi Manchurian", "Dal Makhani"]  # 2 restaurants first
    gobi = missing[0]
    assert gobi["restaurants"] == ["A", "B"] and (gobi["min_cents"], gobi["max_cents"]) == (1200, 1300)
    assert gobi["stale"] and not missing[1]["stale"]


def test_menu_variety_and_freshness():
    rows = [row("B", "Chicken 65", 1300), row("B", "Gobi Manchurian", 1300, category="Indo-Chinese"),
            row("A", "Garlic Naan", 400, date(2026, 8, 1), "Tandoor Breads")]
    report = comp.build_report(rows, {}, MENU, TODAY)
    variety = report["variety"]
    assert variety["categories"][-1] == "Indo-Chinese"  # ours first (menu order), extras after
    assert [r["restaurant"] for r in variety["rows"]] == ["Rajni (us)", "A", "B"]
    assert variety["rows"][0]["total"] == len(MENU)
    assert variety["rows"][2]["counts"] == {"Non Veg Appetizers": 1, "Indo-Chinese": 1}
    fresh = {f["restaurant"]: f for f in report["freshness"]}
    assert fresh["A"]["stale"] and fresh["A"]["stale_items"] == 1 and not fresh["B"]["stale"]
    assert fresh["B"]["dishes"] == 2 and fresh["B"]["last_checked"] == TODAY


def test_review_lists_fuzzy_matches_and_near_misses():
    rows = [row("A", "Chiken Tikka Masala", 1600, category="x"), row("A", "Chicken 65 Dry", 1400),
            row("A", "Kothu Parotta", 1300, category="x")]
    report = comp.build_report(rows, {}, MENU, TODAY)
    assert [r["item_name"] for r in report["review"]] == ["Chiken Tikka Masala"]
    assert [(r["item_name"], r["best_guess"]) for r in report["near_misses"]] == [("Chicken 65 Dry", "Chicken 65")]


def test_sample_file_is_fake_and_valid():
    text = SAMPLE.read_text()
    assert text.startswith("# FAKE SAMPLE DATA")
    rows, errors, _ = comp.parse_competitors_csv(text, TODAY)
    assert errors == [] and rows
    assert all(r["restaurant"].startswith("FAKE ") for r in rows)
    assert all(r["source_url"].startswith("https://example.com/") for r in rows)
    menu = [{"name": n} for n in pos_menu_names()]
    _, errors = comp.parse_overrides_csv(SAMPLE_MATCHES.read_text(), {m["name"] for m in menu})
    assert errors == []


def pos_menu_names():
    import json
    return [i["name"] for i in json.loads((ROOT / "menu.json").read_text())]


# ---------------------------------------------------------------- upload + pages

@pytest.fixture
def comp_dir(tmp_path, monkeypatch):
    path = tmp_path / "competitor-data"
    monkeypatch.setenv("COMPETITOR_DIR", str(path))  # absolute: never the project's data/
    return path


def upload(client, kind, data, filename="file.csv"):
    if isinstance(data, str):
        data = data.encode()
    return client.post("/competitors/upload", data={"kind": kind, "file": (io.BytesIO(data), filename)},
                       content_type="multipart/form-data")


def test_pages_render_empty_then_with_sample(owner, comp_dir):
    assert "No competitor data yet" in owner.get("/competitors").get_data(as_text=True)
    assert upload(owner, "competitors", SAMPLE.read_bytes()).status_code == 200
    assert upload(owner, "matches", SAMPLE_MATCHES.read_bytes()).status_code == 200
    page = owner.get("/competitors").get_data(as_text=True)
    for text in ("Priced high", "Gobi Manchurian", "FAKE Dosa Hut", "Menu variety", "Close but not matched"):
        assert text in page
    assert "built-in method" not in page  # a Jinja dict-key clash would print this
    assert owner.get("/competitors/upload").status_code == 200


def test_upload_saves_file_and_keeps_previous(owner, comp_dir):
    first = HEADER + "A,Chicken 65,Non Veg Appetizers,12.99,2026-11-01,\n"
    second = HEADER + "B,Chicken 65,Non Veg Appetizers,13.99,2026-11-02,\n"
    r = upload(owner, "competitors", first)
    assert r.status_code == 200 and "Saved competitors.csv: 1 prices from 1 restaurants" in r.get_data(as_text=True)
    upload(owner, "competitors", second)
    assert (comp_dir / "competitors.csv").read_text() == second
    assert (comp_dir / "competitors.prev.csv").read_text() == first
    download = owner.get("/competitors/download/competitors")
    assert download.status_code == 200 and download.get_data(as_text=True) == second
    assert "attachment" in download.headers["Content-Disposition"]


def test_bad_upload_saves_nothing(owner, comp_dir):
    upload(owner, "competitors", HEADER + "A,Chicken 65,Cat,12.99,2026-11-01,\n")
    before = (comp_dir / "competitors.csv").read_text()
    r = upload(owner, "competitors", HEADER + "A,Good,Cat,1.00,2026-11-01,\nB,Bad,Cat,-5,2026-11-01,\n")
    assert r.status_code == 400 and "Nothing was saved" in r.get_data(as_text=True)
    assert (comp_dir / "competitors.csv").read_text() == before


def test_bad_override_upload_saves_nothing(owner, comp_dir):
    r = upload(owner, "matches", "restaurant,competitor_item,our_item\n,X,Not A Dish\n")
    assert r.status_code == 400 and not (comp_dir / "competitor_matches.csv").exists()


@pytest.mark.parametrize("form, message", [
    ({"kind": "nope"}, "Choose which file"),
    ({"kind": "competitors"}, "Choose a CSV file"),
])
def test_upload_form_validation(owner, comp_dir, form, message):
    r = owner.post("/competitors/upload", data=form, content_type="multipart/form-data")
    assert r.status_code == 400 and message in r.get_data(as_text=True)


def test_non_utf8_upload_rejected(owner, comp_dir):
    r = upload(owner, "competitors", (HEADER + "Café,Dish,Cat,1.00,2026-11-01,\n").encode("latin-1"))
    assert r.status_code == 400 and "UTF-8" in r.get_data(as_text=True)


def test_upload_size_limit_only_for_this_route(owner, comp_dir):
    big = HEADER + "A,B,C,1.00,2026-11-01,\n" * 50_000  # ~1.2 MB
    r = upload(owner, "competitors", big)
    assert r.status_code == 413 and "too large" in r.get_data(as_text=True)
    # A normal-size file well over the app-wide 16 KB limit is fine here...
    ok = HEADER + "".join(f"A,Dish {i},C,1.00,2026-11-01,\n" for i in range(1000))
    assert len(ok) > 16 * 1024 and upload(owner, "competitors", ok).status_code == 200
    # ...while the JSON APIs keep their 16 KB limit.
    assert owner.post("/api/costs", data="x" * 20_000, content_type="application/json").status_code == 413


def test_sample_data_refused_unless_demo_mode(owner, comp_dir, monkeypatch):
    monkeypatch.setenv("DEMO_MODE", "0")
    r = upload(owner, "competitors", SAMPLE.read_bytes())
    assert r.status_code == 400 and "fake sample" in r.get_data(as_text=True)
    assert not (comp_dir / "competitors.csv").exists()
    monkeypatch.setenv("DEMO_MODE", "1")
    assert upload(owner, "competitors", SAMPLE.read_bytes()).status_code == 200


def test_source_links_are_safe(owner, comp_dir):
    upload(owner, "competitors", HEADER + 'A,Chicken 65,Non Veg Appetizers,12.99,2026-11-01,https://example.com/"onmouseover=x\n')
    page = owner.get("/competitors").get_data(as_text=True)
    assert 'rel="noopener noreferrer nofollow"' in page
    assert '"onmouseover' not in page  # quote is escaped, can't break out of href


def test_download_unknown_or_missing(owner, comp_dir):
    assert owner.get("/competitors/download/nope").status_code == 404
    assert owner.get("/competitors/download/matches").status_code == 404


def test_saved_file_with_problems_still_shows_page(owner, comp_dir):
    """A saved override naming a dish later removed from the menu is reported, not a crash."""
    upload(owner, "competitors", HEADER + "A,Chicken 65,Non Veg Appetizers,12.99,2026-11-01,\n")
    comp_dir.joinpath("competitor_matches.csv").write_text(
        "restaurant,competitor_item,our_item\n,X,Removed Dish\n")
    page = owner.get("/competitors").get_data(as_text=True)
    assert "competitor_matches.csv: Line 2" in page and "Chicken 65" in page


def test_menu_loaded_from_database(db):
    conn = pos.get_db_connection()
    try:
        menu = comp.load_menu(conn)
    finally:
        conn.close()
    assert menu[0] == {"name": "Tomato Soup", "category": "Soups", "price_cents": 899}
