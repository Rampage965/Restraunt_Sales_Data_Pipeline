"""Analytics math on small, hand-checkable data."""
import math
import sqlite3
from datetime import date

import pandas as pd
import pytest

import analytics as a
import pos_system as pos

# 2026-11-02 is a Monday.
MON, TUE, WED = "2026-11-02", "2026-11-03", "2026-11-04"


def orders_df(rows):
    """rows: (order_id, 'YYYY-MM-DD HH:MM', total_cents[, card_token[, line_count]])"""
    out = []
    for r in rows:
        oid, ts, cents = r[:3]
        token = r[3] if len(r) > 3 else None
        lines = r[4] if len(r) > 4 else 1
        out.append({"order_id": oid, "created_at": pd.Timestamp(ts), "source": "web_cart",
                    "total_cents": cents, "card_last4": "4242" if token else None,
                    "card_token": token, "line_count": lines})
    return pd.DataFrame(out)


def items_df(rows):
    """rows: (item_name, category, unit_price_cents, quantity, unit_cost_cents or None)"""
    return pd.DataFrame([{"order_id": 1, "created_at": pd.Timestamp(MON), "item_name": n,
                          "category": c, "unit_price_cents": p, "quantity": q,
                          "unit_cost_cents": math.nan if cost is None else cost}
                         for n, c, p, q, cost in rows])


# ------------------------------------------------------------------ revenue

def test_average_order_value():
    orders = orders_df([(1, f"{MON} 12:00", 1000), (2, f"{MON} 13:00", 2000), (3, f"{TUE} 12:00", 3000)])
    assert a.average_order_value(orders) == 20.0
    assert a.average_order_value(orders_df([])) == 0.0


def test_daily_revenue_includes_zero_days():
    orders = orders_df([(1, f"{MON} 12:00", 1000), (2, f"{MON} 19:00", 2050), (3, f"{WED} 12:00", 3000)])
    daily = a.daily_revenue(orders)
    assert daily.to_dict("records") == [
        {"date": date(2026, 11, 2), "orders": 2, "revenue_dollars": 30.50},
        {"date": date(2026, 11, 3), "orders": 0, "revenue_dollars": 0.0},  # gap filled
        {"date": date(2026, 11, 4), "orders": 1, "revenue_dollars": 30.0},
    ]


def test_weekly_revenue_weeks_start_monday():
    # Sunday 11-01 belongs to the week of Mon 10-26; Mon 11-02 starts a new week.
    orders = orders_df([(1, "2026-11-01 12:00", 1000), (2, f"{MON} 00:30", 2000),
                        (3, "2026-11-08 23:59", 500)])  # Sunday: still week of 11-02
    weekly = a.weekly_revenue(orders)
    assert weekly.to_dict("records") == [
        {"week_start": date(2026, 10, 26), "orders": 1, "revenue_dollars": 10.0},
        {"week_start": date(2026, 11, 2), "orders": 2, "revenue_dollars": 25.0},
    ]


# ------------------------------------------------------------------ margins

ITEMS = items_df([
    ("Dosa", "Dosa Specials", 1000, 2, 400),     # revenue 20.00, cost 8.00
    ("Idli", "Veg Appetizers", 500, 1, 100),     # revenue  5.00, cost 1.00
    ("Mystery", "Dosa Specials", 700, 1, None),  # revenue  7.00, cost unknown
])


def test_item_performance():
    perf = a.item_performance(ITEMS).set_index("item_name")
    assert list(perf.index) == ["Dosa", "Mystery", "Idli"]  # by revenue, high to low
    assert perf.loc["Dosa", ["units", "revenue_dollars", "cost_dollars",
                             "gross_margin_dollars", "margin_pct"]].tolist() == [2, 20.0, 8.0, 12.0, 60.0]
    assert perf.loc["Idli", "margin_pct"] == 80.0
    # Unknown cost: margin is unknown, not 100%.
    assert math.isnan(perf.loc["Mystery", "cost_dollars"])
    assert math.isnan(perf.loc["Mystery", "margin_pct"])


def test_category_performance_ignores_uncosted_lines_in_margin():
    cat = a.category_performance(ITEMS).set_index("category")
    dosa = cat.loc["Dosa Specials"]
    assert dosa["units"] == 3
    assert dosa["revenue_dollars"] == 27.0         # all revenue counts toward revenue...
    assert dosa["gross_margin_dollars"] == 12.0    # ...but margin only uses costed lines
    assert dosa["margin_pct"] == 60.0              # 12 / 20, not 19 / 27


def test_overall_gross_margin_pct():
    assert a.gross_margin_pct(ITEMS) == 64.0  # (25 - 9) / 25
    assert a.gross_margin_pct(items_df([("Mystery", "X", 700, 1, None)])) is None


# ------------------------------------------------------------------ peak hours

def test_peak_hours_averages_over_days_with_sales():
    orders = orders_df([(1, f"{MON} 12:05", 1000), (2, f"{WED} 12:55", 3000), (3, f"{MON} 18:00", 500)])
    hours = a.peak_hours(orders).set_index("hour")
    assert len(hours) == 24
    assert hours.loc[12].tolist() == [2, 40.0, 1.0]  # 2 orders over 2 sales days (Tue had none)
    assert hours.loc[18].tolist() == [1, 5.0, 0.5]
    assert hours.loc[3, "orders"] == 0


# ------------------------------------------------------------------ anomalies

def only(flags, rule):
    return flags[flags["rule"] == rule]


def quiet(orders, **kw):
    """Anomalies with the low-volume-day rule off unless asked for."""
    kw.setdefault("low_day_fraction", 0)
    return a.detect_anomalies(orders, **kw)


def test_z_score_on_log_totals():
    orders = orders_df([(1, f"{MON} 12:00", 1000), (2, f"{MON} 13:00", 1000)])
    assert a.add_z_scores(orders)["z_score"].tolist() == [0.0, 0.0]  # no spread: nothing stands out
    orders = orders_df([(i, f"{MON} 12:00", c) for i, c in enumerate([100, 1000, 10000])])
    z = a.add_z_scores(orders)["z_score"]
    assert z.mean() == pytest.approx(0) and z.std(ddof=0) == pytest.approx(1)


def test_high_total_flags_only_the_big_outlier():
    normal = [1800 + 50 * (i % 12) for i in range(40)]  # $18-$23.50
    rows = [(i, f"{MON} 12:00", c) for i, c in enumerate(normal)]
    rows += [(100, f"{MON} 13:00", 90000),  # $900 catering-size order
             (101, f"{MON} 13:00", 150)]   # $1.50 coffee: small is normal, not flagged
    flags = only(quiet(orders_df(rows)), "high_total")
    assert flags["order_id"].tolist() == [100]
    assert "$900.00" in flags.iloc[0]["detail"]


def test_off_hours_uses_open_and_close():
    orders = orders_df([(1, f"{MON} 02:00", 1000), (2, f"{MON} 10:59", 1000), (3, f"{MON} 11:00", 1000),
                        (4, f"{MON} 22:59", 1000), (5, f"{MON} 23:00", 1000)])
    assert only(quiet(orders), "off_hours")["order_id"].tolist() == [1, 2, 5]


def test_large_order():
    orders = orders_df([(1, f"{MON} 12:00", 1000, None, 10), (2, f"{MON} 12:00", 1000, None, 11)])
    assert only(quiet(orders), "large_order")["order_id"].tolist() == [2]


def test_card_burst_needs_five_on_one_card_within_an_hour():
    rows = [(i, f"{MON} 12:{10 * i:02d}", 1000, "card-A") for i in range(5)]         # 5 in 40 min
    rows += [(10 + i, f"{MON} 1{3 + i}:00", 1000, "card-B") for i in range(5)]       # 5, an hour apart
    rows += [(20 + i, f"{MON} 12:0{i}", 1000, "card-C") for i in range(4)]           # only 4
    flags = only(quiet(orders_df(rows)), "card_burst")
    assert sorted(flags["order_id"].tolist()) == [0, 1, 2, 3, 4]
    assert "used 5 times" in flags.iloc[0]["detail"]


def test_low_volume_day_and_today_is_skipped():
    rows, oid = [], 0
    for day, n in [("2026-11-02", 10), ("2026-11-03", 10), ("2026-11-04", 10), ("2026-11-05", 1)]:
        for _ in range(n):
            rows.append((oid, f"{day} 12:00", 1000))
            oid += 1
    orders = orders_df(rows)
    low = only(a.detect_anomalies(orders), "low_volume_day")
    assert low["date"].tolist() == [date(2026, 11, 5)]
    assert low["order_id"].isna().all()
    # The day still in progress isn't judged yet.
    assert only(a.detect_anomalies(orders, today=date(2026, 11, 5)), "low_volume_day").empty


def test_empty_inputs_are_safe():
    empty = orders_df([])
    assert a.daily_revenue(empty).empty and a.weekly_revenue(empty).empty
    assert a.detect_anomalies(empty).empty
    assert a.peak_hours(empty)["orders"].sum() == 0


# ------------------------------------------------------------------ SQL loaders on a temp DB

def test_loaders_and_report_on_known_orders(db):
    def line(name, qty):
        item = pos.find_menu_item(name)
        return {"menu_item_id": item["id"], "item_name": item["name"], "category": item["category"],
                "unit_price_cents": item["price_cents"], "quantity": qty}

    conn = sqlite3.connect(db)
    with conn:
        cur = conn.cursor()
        # Tomato Soup: price 8.99, cost 1.53. Masala Dosa: price 13.99 (cost from menu.json).
        pos.insert_order(cur, [line("Tomato Soup", 2), line("Masala Dosa", 1)], 2 * 899 + 1399,
                         "seed", "tok", "4242", created_at=f"{MON} 12:30:00")
        pos.insert_order(cur, [line("Tomato Soup", 1)], 899, "seed", "tok", "4242",
                         created_at=f"{WED} 19:00:00")
        pos.insert_order(cur, [line("Tomato Soup", 1)], 899, "seed", None, None,
                         created_at="2026-11-10 12:00:00")  # outside the range below

    orders = a.load_orders(conn, MON, WED)  # inclusive date range
    assert orders["total_cents"].tolist() == [3197, 899]
    assert orders["line_count"].tolist() == [2, 1]

    items = a.load_order_items(conn, MON, WED)
    soup = items[items["item_name"] == "Tomato Soup"]
    assert soup["unit_cost_cents"].unique().tolist() == [153]  # current menu cost, in cents

    report = a.build_report(conn, MON, WED)
    conn.close()
    s = report["summary"]
    assert (s["orders"], s["revenue_dollars"], s["aov_dollars"]) == (2, 40.96, 20.48)
    assert (s["first_day"], s["last_day"]) == (date(2026, 11, 2), date(2026, 11, 4))
    for chart in report["charts"].values():
        assert chart  # each Matplotlib chart rendered to a non-empty base64 PNG


def test_dashboard_page_renders_with_data(owner, db):
    owner.post("/api/checkout", json={"items": [{"item_name": "Tomato Soup", "quantity": 2}],
                                      "card_number": "4242 4242 4242 4242"})
    r = owner.get("/orders")
    assert r.status_code == 200
    assert b"data:image/png;base64," in r.data
    assert owner.get("/orders?start=2026-13-01").status_code == 400
    assert owner.get("/orders?start=2026-11-05&end=2026-11-01").status_code == 400
