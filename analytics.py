"""Sales analytics on the orders / order_items tables, using pandas.

Two layers:
  * Loaders (load_orders, load_order_items) are the only functions that touch SQLite.
  * Everything else is a pure function: DataFrame in, DataFrame/number out. Tests can
    build small DataFrames by hand and check the math without a database.

Money comes out of SQLite as integer cents. Analytics functions work in cents too and
only the output columns ending in "_dollars" are converted, so sums never drift.

Charts (render_charts) are drawn server-side with Matplotlib and returned as base64 PNGs.
"""
import base64
import io
from datetime import datetime, timedelta

import matplotlib
matplotlib.use("Agg")  # no GUI: we're drawing inside a web server
import matplotlib.pyplot as plt
import matplotlib.ticker as mticker
import matplotlib.dates as mdates
import numpy as np
import pandas as pd

import pos_system as pos

# Restaurant opening hours (24h clock, end exclusive). Orders outside are flagged.
OPEN_HOUR, CLOSE_HOUR = 11, 23

# Anomaly thresholds. Kept as constants so the page and tests can show/override them.
Z_THRESHOLD = 3.0            # |z| on order total above this is unusual
MAX_NORMAL_LINES = 10        # more distinct items than this in one order is unusual
BURST_ORDERS = 5             # this many orders on one card...
BURST_WINDOW = "60min"       # ...within this window is a possible fraud/test burst
LOW_DAY_FRACTION = 0.25      # a day with fewer orders than 25% of the median day


# ---------------------------------------------------------------- loaders (I/O)

def _date_filter(start, end, column="o.created_at"):
    """SQL WHERE fragment + params for an inclusive YYYY-MM-DD date range (either optional)."""
    clauses, params = [], []
    if start:
        clauses.append(f"{column} >= ?")
        params.append(f"{start} 00:00:00")
    if end:
        # end is inclusive, so compare against the start of the following day
        next_day = datetime.strptime(end, "%Y-%m-%d") + timedelta(days=1)
        clauses.append(f"{column} < ?")
        params.append(next_day.strftime("%Y-%m-%d 00:00:00"))
    return (" WHERE " + " AND ".join(clauses)) if clauses else "", params


def load_orders(conn, start=None, end=None):
    """One row per order: order_id, created_at (datetime), source, total_cents, card_last4,
    card_token, line_count (distinct items in the order)."""
    where, params = _date_filter(start, end)
    df = pd.read_sql_query(f'''
        SELECT o.id AS order_id, o.created_at, o.source, o.total_cents,
               o.card_last4, o.card_token, COUNT(oi.id) AS line_count
        FROM orders o LEFT JOIN order_items oi ON oi.order_id = o.id
        {where}
        GROUP BY o.id ORDER BY o.created_at, o.id
    ''', conn, params=params)
    df["created_at"] = pd.to_datetime(df["created_at"])
    return df


def load_order_items(conn, start=None, end=None):
    """One row per order line, with unit_cost_cents from the CURRENT menu cost.

    Costs aren't snapshotted at sale time, so margin uses today's cost. Lines whose item
    is no longer on the menu (or has no cost) get NaN cost and are left out of margins.
    The join falls back to item name for legacy rows that have no menu_item_id.
    """
    where, params = _date_filter(start, end)
    df = pd.read_sql_query(f'''
        SELECT oi.order_id, o.created_at, oi.item_name, oi.category,
               oi.unit_price_cents, oi.quantity,
               ROUND(m.cost * 100) AS unit_cost_cents
        FROM order_items oi
        JOIN orders o ON o.id = oi.order_id
        LEFT JOIN menu m ON m.id = COALESCE(oi.menu_item_id,
                                            (SELECT id FROM menu WHERE name = oi.item_name))
        {where}
    ''', conn, params=params)
    df["created_at"] = pd.to_datetime(df["created_at"])
    return df


# ---------------------------------------------------------------- pure functions

def _dollars(cents):
    return cents / 100


def average_order_value(orders):
    """Mean order total in dollars (0.0 when there are no orders)."""
    if orders.empty:
        return 0.0
    return round(_dollars(orders["total_cents"].mean()), 2)


def daily_revenue(orders):
    """One row per calendar day in the range, days with no sales included as 0.
    Columns: date, orders, revenue_dollars."""
    if orders.empty:
        return pd.DataFrame(columns=["date", "orders", "revenue_dollars"])
    daily = (orders.set_index("created_at")
             .resample("D")["total_cents"].agg(["count", "sum"])  # resample fills gaps
             .rename(columns={"count": "orders", "sum": "revenue_cents"}))
    daily["revenue_dollars"] = _dollars(daily["revenue_cents"])
    daily.index = daily.index.date
    return daily.rename_axis("date").reset_index()[["date", "orders", "revenue_dollars"]]


def weekly_revenue(orders):
    """Weeks starting Monday. Columns: week_start, orders, revenue_dollars.
    The first and last weeks may be partial if the range doesn't align to Mondays."""
    if orders.empty:
        return pd.DataFrame(columns=["week_start", "orders", "revenue_dollars"])
    # Bins are [Monday, next Monday): closed="left" and label="left" name each by its Monday
    weekly = (orders.set_index("created_at")
              .resample("W-MON", label="left", closed="left")["total_cents"]
              .agg(["count", "sum"]))
    weekly["revenue_dollars"] = _dollars(weekly["sum"])
    weekly.index = weekly.index.date
    return (weekly.rename(columns={"count": "orders"}).rename_axis("week_start")
            .reset_index()[["week_start", "orders", "revenue_dollars"]])


def _performance(items, keys):
    """Shared by item/category performance: units, revenue, cost, margin per group."""
    columns = keys + ["units", "revenue_dollars", "cost_dollars",
                      "gross_margin_dollars", "margin_pct"]
    if items.empty:
        return pd.DataFrame(columns=columns)
    df = items.assign(
        revenue_cents=items["unit_price_cents"] * items["quantity"],
        cost_cents=items["unit_cost_cents"] * items["quantity"],
    )
    # Margin only counts lines with a known cost, so a missing cost doesn't look like 100%.
    df["costed_revenue_cents"] = df["revenue_cents"].where(df["cost_cents"].notna())
    g = df.groupby(keys).agg(
        units=("quantity", "sum"),
        revenue_cents=("revenue_cents", "sum"),
        cost_cents=("cost_cents", lambda s: s.sum(min_count=1)),  # all-NaN stays NaN
        costed_revenue_cents=("costed_revenue_cents", "sum"),
    ).reset_index()
    margin_cents = g["costed_revenue_cents"] - g["cost_cents"]
    g["revenue_dollars"] = _dollars(g["revenue_cents"])
    g["cost_dollars"] = _dollars(g["cost_cents"])
    g["gross_margin_dollars"] = _dollars(margin_cents)
    g["margin_pct"] = (margin_cents / g["costed_revenue_cents"] * 100).round(1)
    return g.sort_values("revenue_cents", ascending=False)[columns].reset_index(drop=True)


def item_performance(items):
    """Per menu item: category, units, revenue, cost, gross margin ($ and %), by revenue desc."""
    return _performance(items, ["item_name", "category"])


def category_performance(items):
    """Per category: units, revenue, cost, gross margin ($ and %), by revenue desc."""
    return _performance(items, ["category"])


def gross_margin_pct(items):
    """Overall gross margin % across lines with a known cost (None if none are costed)."""
    costed = items[items["unit_cost_cents"].notna()]
    revenue = (costed["unit_price_cents"] * costed["quantity"]).sum()
    if revenue == 0:
        return None
    cost = (costed["unit_cost_cents"] * costed["quantity"]).sum()
    return round(float((revenue - cost) / revenue * 100), 1)


def peak_hours(orders):
    """One row per hour 0-23: orders, revenue_dollars, avg_orders_per_day
    (averaged over days that had any sales, so empty days don't dilute it)."""
    hours = pd.DataFrame({"hour": range(24)})
    if orders.empty:
        return hours.assign(orders=0, revenue_dollars=0.0, avg_orders_per_day=0.0)
    days_with_sales = orders["created_at"].dt.date.nunique()
    g = (orders.groupby(orders["created_at"].dt.hour)["total_cents"]
         .agg(["count", "sum"]).rename_axis("hour").reset_index())
    out = hours.merge(g, on="hour", how="left").fillna(0)
    out["orders"] = out["count"].astype(int)
    out["revenue_dollars"] = _dollars(out["sum"])
    out["avg_orders_per_day"] = (out["orders"] / days_with_sales).round(2)
    return out[["hour", "orders", "revenue_dollars", "avg_orders_per_day"]]


def add_z_scores(orders):
    """Adds a z_score column: z-score of log(total) over the given orders.

    Order totals are right-skewed (many $20-60 orders, a long tail of big ones), so a
    z-score on raw dollars flags lots of ordinary large orders. On a log scale the
    distribution is close to normal and only genuinely extreme totals stand out.
    log1p (log of 1 + x) keeps a $0 order finite. std is 0 when every total is equal;
    z is then 0 for all (nothing stands out)."""
    logs = np.log1p(orders["total_cents"])
    std = logs.std(ddof=0)
    z = (logs - logs.mean()) / std if std else 0.0
    return orders.assign(z_score=z)


def detect_anomalies(orders, z_threshold=Z_THRESHOLD, max_lines=MAX_NORMAL_LINES,
                     burst_orders=BURST_ORDERS, burst_window=BURST_WINDOW,
                     low_day_fraction=LOW_DAY_FRACTION, today=None):
    """Flags unusual orders and days. Returns one row per (thing, rule) with columns:
    date, order_id (None for day-level flags), rule, detail.

    Rules:
      high_total              z-score of log(order total) above z_threshold. High side
                              only: small orders (a single coffee) are normal, not suspicious.
      off_hours               order placed outside OPEN_HOUR..CLOSE_HOUR
      large_order             more than max_lines distinct items
      card_burst              burst_orders+ orders on one card within burst_window
      low_volume_day          a day with < low_day_fraction x the median day's orders
                              (days >= `today` are skipped: they're still in progress)
    An order can appear under several rules.
    """
    columns = ["date", "order_id", "rule", "detail"]
    if orders.empty:
        return pd.DataFrame(columns=columns)
    flags = []

    def flag(rows, rule, detail_fn):
        for _, r in rows.iterrows():
            flags.append({"date": r["created_at"].date(), "order_id": int(r["order_id"]),
                          "rule": rule, "detail": detail_fn(r)})

    df = add_z_scores(orders)
    flag(df[df["z_score"] > z_threshold], "high_total",
         lambda r: f"${r.total_cents / 100:,.2f} (z = {r.z_score:.1f})")

    hour = df["created_at"].dt.hour
    flag(df[(hour < OPEN_HOUR) | (hour >= CLOSE_HOUR)], "off_hours",
         lambda r: f"placed at {r.created_at:%H:%M} (open {OPEN_HOUR}:00-{CLOSE_HOUR}:00)")

    flag(df[df["line_count"] > max_lines], "large_order",
         lambda r: f"{r.line_count} distinct items (normal max {max_lines})")

    # Card burst: for each order, count orders on the same card in the trailing window.
    # rolling() on a time index does this per card; any order where the count reaches
    # the limit marks its whole card+window, so every order in the burst is flagged.
    carded = df[df["card_token"].notna()].sort_values("created_at")
    if not carded.empty:
        counts = (carded.set_index("created_at").groupby("card_token")["order_id"]
                  .rolling(burst_window).count().reset_index(name="n"))
        window = pd.Timedelta(burst_window)
        burst_ids = set()
        for _, hit in counts[counts["n"] >= burst_orders].iterrows():
            same_card = carded[(carded["card_token"] == hit["card_token"])
                               & (carded["created_at"] > hit["created_at"] - window)
                               & (carded["created_at"] <= hit["created_at"])]
            burst_ids.update(same_card["order_id"])
        burst = carded[carded["order_id"].isin(burst_ids)]
        per_card = burst.groupby("card_token")["order_id"].transform("count")
        flag(burst.assign(n=per_card), "card_burst",
             lambda r: f"card ending {r.card_last4} used {r.n} times in a burst "
                       f"({burst_orders}+ orders within {burst_window})")

    # Low-volume days: compared against the median, which one bad day can't drag down.
    daily = daily_revenue(orders)
    median = daily["orders"].median()
    low = daily[daily["orders"] < median * low_day_fraction]
    if today is not None:
        low = low[low["date"] < today]
    for _, d in low.iterrows():
        flags.append({"date": d["date"], "order_id": None, "rule": "low_volume_day",
                      "detail": f"{d['orders']} orders (median day: {median:.0f})"})

    out = pd.DataFrame(flags, columns=columns)
    out["order_id"] = out["order_id"].astype("Int64")  # nullable int: day flags have none
    return out.sort_values(["date", "order_id", "rule"], na_position="first").reset_index(drop=True)


def summarize(orders, items):
    """Headline numbers for the dashboard."""
    return {
        "orders": int(len(orders)),
        "revenue_dollars": float(_dollars(orders["total_cents"].sum())) if len(orders) else 0.0,
        "aov_dollars": average_order_value(orders),
        "gross_margin_pct": gross_margin_pct(items),
        "first_day": orders["created_at"].min().date() if len(orders) else None,
        "last_day": orders["created_at"].max().date() if len(orders) else None,
    }


# ---------------------------------------------------------------- charts

# Palette matches the restaurant website (site/assets/css/style.css): brand red for
# single-series charts, red + saffron when comparing two measures, on the cards' paper color.
RED, SAFFRON = "#c41e24", "#e9a23b"
TEXT, MUTED, GRID, PAPER = "#2b1a12", "#6a5546", "#eadcc6", "#fffaf2"
# Charts are drawn narrow (6.4in) with large text so they stay readable when a phone
# shrinks the image to ~360px wide; desktop shows them at their natural size.
CHART_W = 6.4


def _style(ax, title):
    """Recessive axes: no top/right spines, light horizontal grid, muted tick labels."""
    ax.set_title(title, loc="left", fontsize=14, fontweight="bold", color=TEXT, pad=10)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    for side in ("left", "bottom"):
        ax.spines[side].set_color(GRID)
    ax.tick_params(colors=MUTED, labelsize=11, length=0)
    ax.set_axisbelow(True)
    ax.set_facecolor(PAPER)


def _to_base64(fig):
    buf = io.BytesIO()
    fig.savefig(buf, format="png", dpi=150, bbox_inches="tight", facecolor=PAPER)
    plt.close(fig)  # free memory: figures otherwise pile up in a long-running server
    return base64.b64encode(buf.getvalue()).decode("ascii")


def chart_daily_revenue(daily):
    fig, ax = plt.subplots(figsize=(CHART_W, 3.4))
    _style(ax, "Daily revenue")
    if not daily.empty:
        ax.plot(pd.to_datetime(daily["date"]), daily["revenue_dollars"], color=RED, linewidth=2)
        ax.fill_between(pd.to_datetime(daily["date"]), daily["revenue_dollars"],
                        color=RED, alpha=0.08)
    ax.yaxis.set_major_formatter(mticker.StrMethodFormatter("${x:,.0f}"))
    ax.grid(axis="y", color=GRID)
    ax.set_ylim(bottom=0)
    # Short labels ("Sep", "08", ...) instead of rotated full dates: fits a phone screen.
    locator = mdates.AutoDateLocator(maxticks=6)
    ax.xaxis.set_major_locator(locator)
    formatter = mdates.ConciseDateFormatter(locator)
    formatter.offset_formats = [""] * 6  # drop the "2026-Dec" label in the corner
    ax.xaxis.set_major_formatter(formatter)
    return _to_base64(fig)


def chart_category(categories):
    """Horizontal grouped bars: revenue vs gross margin per category (same $ axis)."""
    cats = categories.iloc[::-1]  # largest at the top
    fig, ax = plt.subplots(figsize=(CHART_W - 1.8, 0.5 * max(len(cats), 1) + 1.2))  # narrower: category labels add ~2in on the left
    _style(ax, "Revenue vs. margin by category")
    y = range(len(cats))
    h = 0.38
    ax.barh([i + h / 2 for i in y], cats["revenue_dollars"], height=h, color=RED, edgecolor=PAPER, linewidth=1,
            label="Revenue")
    ax.barh([i - h / 2 for i in y], cats["gross_margin_dollars"], height=h, color=SAFFRON, edgecolor=PAPER, linewidth=1,
            label="Gross margin")
    ax.set_yticks(list(y), cats["category"])
    # "$20k" with at most 4 ticks: full "$20,000" labels overlap at phone width.
    ax.xaxis.set_major_locator(mticker.MaxNLocator(4))
    ax.xaxis.set_major_formatter(mticker.FuncFormatter(lambda x, _: f"${x / 1000:,.0f}k" if x else "$0"))
    ax.grid(axis="x", color=GRID)
    ax.legend(frameon=False, fontsize=11, loc="lower right", labelcolor=TEXT)
    return _to_base64(fig)


def chart_peak_hours(hours):
    fig, ax = plt.subplots(figsize=(CHART_W, 3.4))
    _style(ax, "Avg orders per hour")
    ax.bar(hours["hour"], hours["avg_orders_per_day"], color=RED, width=0.8)
    ax.set_xticks(range(0, 24, 3), [f"{h:02d}:00" for h in range(0, 24, 3)])  # every 3h fits a phone
    ax.grid(axis="y", color=GRID)
    return _to_base64(fig)


def build_report(conn, start=None, end=None):
    """Everything the orders page needs, in one call."""
    orders = load_orders(conn, start, end)
    items = load_order_items(conn, start, end)
    daily = daily_revenue(orders)
    categories = category_performance(items)
    hours = peak_hours(orders)
    return {
        "summary": summarize(orders, items),
        "weekly": weekly_revenue(orders),
        "item_table": item_performance(items),  # not "items": clashes with dict.items() in Jinja
        "categories": categories,
        "hours": hours,
        "anomalies": detect_anomalies(orders, today=datetime.now().date()),
        "charts": {
            # today is still in progress, so its partial total would look like a crash
            "daily": chart_daily_revenue(daily[daily["date"] < datetime.now().date()]),
            "category": chart_category(categories),
            "hours": chart_peak_hours(hours),
        },
    }
