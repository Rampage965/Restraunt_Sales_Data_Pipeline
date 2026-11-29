"""Fills the database with ~90 days of realistic fake orders for the analytics pipeline.

Used for the public demo copy and for trying the dashboard locally. It refuses to run
unless ``DEMO_MODE=1``, so fake orders can never reach the real sales database.

Usage (from the project root)::

    python scripts/seed_data.py                      # 90 days ending yesterday, seed 42
    python scripts/seed_data.py --days 30 --orders-per-day 40 --seed 7
    python scripts/seed_data.py --reset              # replace earlier seed data

Every row it writes has ``orders.source = 'seed'``, so real sales are never touched and
``--reset`` deletes only seed rows. The same ``--seed`` always produces the same orders
(card tokens depend on ``CARD_TOKEN_SECRET``, so those change if the secret does).
Seeded days end yesterday, so today's summary / close-out show only real orders.

The data has lunch (12-13) and dinner (18-20) rushes, weekend spikes, a slow Monday,
weighted item popularity and four deliberate anomalies for the detector and the tests.
Grep for "ANOMALY" to find the code that creates each one. Day positions are fractions
of the range; with the default 90 days they are day indexes 25, 45, 59 and 74
(0 = first seeded day)::

    ANOMALY 1  HUGE ORDER       one order with 32 distinct menu items (normal max: 5),
                                at 19:30 on the day at 50% of the range.
    ANOMALY 2  3 AM BIG TOTAL   one order at 03:12 (restaurant hours are 11:00-22:59)
                                totalling $1,009.50, on the day at 66% of the range.
    ANOMALY 3  NEAR-ZERO DAY    the day at 28% of the range has exactly 1 order.
    ANOMALY 4  CARD BURST       card ending 1111 is used for 12 orders between 18:00
                                and 18:55 on the day at 83% of the range, and never
                                anywhere else.
"""
import argparse
import os
import random
import sys
from datetime import datetime, timedelta

# Make `import pos_system` work when run as `python scripts/seed_data.py`.
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import pos_system as pos  # noqa: E402  (also loads .env)

# --- Item popularity --------------------------------------------------------------
#: Relative popularity. An item with weight 10 is picked ~10x as often as weight 1.
#: Items not listed get the default for their category below.
ITEM_WEIGHTS = {
    "Butter Chicken": 12,
    "Hyderabadi Chicken Dum Biryani": 12,
    "Rajni Special Chicken Biryani": 10,
    "Chicken Tikka Masala": 9,
    "Garlic Naan": 14,
    "Butter Naan": 11,
    "Masala Dosa": 10,
    "Mango Lassi": 10,
    "Madras Filter Coffee": 8,
    "Chicken 65": 8,
    "Paneer Butter Masala": 8,
    "Gobi 65": 6,
    "Tandoor Chicken": 6,
    "Gulab Jamun": 6,
    "Veg Samosa (3 pieces)": 6,
    # Long tail: rarely ordered
    "Aatu Kaal, Margandam Soup": 0.5,
    "Ennai Katharikai Kozhambu": 0.7,
    "Baby Corn Veppudu": 0.6,
    "Melagai Podi Idly": 0.8,
}
CATEGORY_DEFAULT_WEIGHT = {
    "Beverages": 4, "Tandoor Breads": 4, "Non Veg Curries": 4,
    "Signature Specials (Biryani)": 4, "Dosa Specials": 3, "Veg Curries": 3,
    "Non Veg Appetizers": 2.5, "Veg Appetizers": 2, "Tandoor Specials": 2.5,
    "Desserts": 2, "Soups": 1.5,
}

# --- Time patterns ----------------------------------------------------------------
#: Relative order volume per hour of day (24h). Open from 11 AM until 11 PM, with a
#: lunch rush from 12 to 2 PM and a dinner rush from 6 to 9 PM.
HOUR_WEIGHTS = {11: 4, 12: 10, 13: 9, 14: 4, 15: 2, 16: 2, 17: 5,
                18: 10, 19: 12, 20: 9, 21: 4, 22: 2}
# Monday=0 ... Sunday=6. Weekends spike, Monday is slow.
WEEKDAY_MULTIPLIER = {0: 0.75, 1: 0.9, 2: 0.9, 3: 1.0, 4: 1.3, 5: 1.6, 6: 1.4}

# How many distinct items in a normal order (1-5) and how likely each is.
LINES_PER_ORDER = [1, 2, 3, 4, 5]
LINES_WEIGHTS = [25, 35, 22, 12, 6]

CUSTOMER_COUNT = 200  #: Number of distinct fake customer cards.
BURST_CARD = "4111111111111111"  # ANOMALY 4: ends in 1111; excluded from the normal pool


def luhn_check_digit(partial):
    """Return the digit that makes ``partial + digit`` pass the :term:`Luhn check`.

    Args:
        partial (str): All digits of a card number except the last.

    Returns:
        str: One digit.

    Example:
        >>> luhn_check_digit("424242424242424")
        '2'
    """
    for d in "0123456789":
        if pos.luhn_check(partial + d):
            return d


def make_customer_cards(rng):
    """Generate :data:`CUSTOMER_COUNT` distinct valid test card numbers.

    Never returns the burst card or a declined test card.

    Args:
        rng (random.Random): Seeded random generator.

    Returns:
        list[str]: Sorted card numbers (sorted so the output is deterministic).
    """
    cards = set()
    while len(cards) < CUSTOMER_COUNT:
        partial = "4" + "".join(rng.choice("0123456789") for _ in range(14))
        card = partial + luhn_check_digit(partial)
        if card not in pos.DECLINED_TEST_CARDS and card[-4:] != BURST_CARD[-4:]:
            cards.add(card)
    return sorted(cards)  # sorted so the order (and so the output) is deterministic


def load_menu(cursor):
    """Read in-stock menu items and their popularity weights.

    Args:
        cursor (sqlite3.Cursor): Open cursor.

    Returns:
        tuple[list[dict], list[float]]: Menu items shaped like order lines (without
        quantity) and one weight per item, from :data:`ITEM_WEIGHTS` or the category default.

    Raises:
        SystemExit: If :data:`ITEM_WEIGHTS` names an item that isn't on the menu (so a
            renamed dish isn't silently ignored).
    """
    rows = cursor.execute(
        "SELECT id, name, category, price FROM menu WHERE in_stock = 1 ORDER BY id").fetchall()
    menu = [{"menu_item_id": r[0], "item_name": r[1], "category": r[2],
             "unit_price_cents": pos.to_cents(r[3])} for r in rows]
    names = {m["item_name"] for m in menu}
    # Fail loudly if the menu was renamed, instead of silently ignoring a weight.
    unknown = sorted(set(ITEM_WEIGHTS) - names)
    if unknown:
        sys.exit(f"ITEM_WEIGHTS lists items not on the menu: {unknown}")
    weights = [ITEM_WEIGHTS.get(m["item_name"], CATEGORY_DEFAULT_WEIGHT.get(m["category"], 1))
               for m in menu]
    return menu, weights


def build_lines(picks):
    """Merge ``(menu_item, quantity)`` picks into order lines and total them.

    Args:
        picks (list[tuple[dict, int]]): Items from :func:`load_menu` with quantities.

    Returns:
        tuple[list[dict], int]: Lines (as :func:`pos_system.insert_order` expects) and the
        total in cents.
    """
    lines = {}
    for item, qty in picks:
        line = lines.setdefault(item["menu_item_id"], {**item, "quantity": 0})
        line["quantity"] += qty
    lines = list(lines.values())
    return lines, sum(l["unit_price_cents"] * l["quantity"] for l in lines)


def random_normal_order(rng, menu, weights):
    """Build one ordinary order: 1-5 weighted items, breads usually in 2s.

    Args:
        rng (random.Random): Seeded random generator.
        menu (list[dict]): From :func:`load_menu`.
        weights (list[float]): From :func:`load_menu`.

    Returns:
        tuple[list[dict], int]: Lines and total cents, from :func:`build_lines`.
    """
    n_lines = rng.choices(LINES_PER_ORDER, LINES_WEIGHTS)[0]
    picks = []
    for item in rng.choices(menu, weights, k=n_lines):
        # Breads usually come in 2s; everything else is mostly 1, sometimes 2-3.
        if item["category"] == "Tandoor Breads":
            qty = rng.choices([1, 2, 3, 4], [30, 45, 15, 10])[0]
        else:
            qty = rng.choices([1, 2, 3], [80, 15, 5])[0]
        picks.append((item, qty))
    return build_lines(picks)


def random_time(rng, day):
    """Pick a time on ``day`` following the lunch/dinner rush pattern in :data:`HOUR_WEIGHTS`.

    Args:
        rng (random.Random): Seeded random generator.
        day (datetime.datetime): Midnight of the day.

    Returns:
        datetime.datetime: The order time.
    """
    hour = rng.choices(list(HOUR_WEIGHTS), list(HOUR_WEIGHTS.values()))[0]
    return day.replace(hour=hour, minute=rng.randrange(60), second=rng.randrange(60))


def fmt(dt):
    """Format a datetime the way the database stores it: ``"YYYY-MM-DD HH:MM:SS"``."""
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def main():
    """Parse the command line, generate the orders and insert them in one transaction.

    Exits with an error if ``DEMO_MODE`` isn't 1, if ``--days`` is under 7, or if seed
    orders already exist and ``--reset`` wasn't given. Prints row counts and the anomaly
    dates at the end.
    """
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--days", type=int, default=90, help="days of history (default 90)")
    parser.add_argument("--orders-per-day", type=int, default=60,
                        help="average orders on a normal Thursday; other days scale (default 60)")
    parser.add_argument("--seed", type=int, default=42, help="random seed (default 42)")
    parser.add_argument("--end-date", help="last seeded day, YYYY-MM-DD (default yesterday)")
    parser.add_argument("--db", default=pos.DB_NAME, help="SQLite file (default: DATABASE from .env)")
    parser.add_argument("--reset", action="store_true", help="delete existing seed rows first")
    args = parser.parse_args()

    # Fake orders must never end up in the real sales database.
    if not pos.demo_mode():
        sys.exit("Refusing to seed: DEMO_MODE is not 1. Seed data is for the demo database only.")
    if args.days < 7:
        sys.exit("--days must be at least 7 (the anomalies need room).")
    if args.orders_per_day < 1:
        sys.exit("--orders-per-day must be at least 1.")

    pos.DB_NAME = args.db
    pos.get_card_secret()  # clear error now if .env is missing
    pos.setup_database()
    pos.load_menu_from_json(os.path.join(ROOT, "menu.json"))

    rng = random.Random(args.seed)
    end = (datetime.strptime(args.end_date, "%Y-%m-%d") if args.end_date
           else datetime.now() - timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    start = end - timedelta(days=args.days - 1)
    days = [start + timedelta(days=i) for i in range(args.days)]

    # Anomaly days, as fractions of the range so they work for any --days.
    near_zero_day = days[int(args.days * 0.28)]   # ANOMALY 3
    huge_day = days[int(args.days * 0.50)]        # ANOMALY 1
    three_am_day = days[int(args.days * 0.66)]    # ANOMALY 2
    burst_day = days[int(args.days * 0.83)]       # ANOMALY 4

    conn = pos.get_db_connection()
    cursor = conn.cursor()

    existing = cursor.execute("SELECT COUNT(*) FROM orders WHERE source = 'seed'").fetchone()[0]
    if existing and not args.reset:
        conn.close()
        sys.exit(f"{existing} seed orders already exist. Re-run with --reset to replace them.")
    if existing:
        # order_items rows go too, via ON DELETE CASCADE.
        cursor.execute("DELETE FROM orders WHERE source = 'seed'")

    menu, weights = load_menu(cursor)
    by_name = {m["item_name"]: m for m in menu}
    # Tokenize each fake card once; the raw numbers never touch the database.
    customers = [(pos.tokenize_card(c), c[-4:]) for c in make_customer_cards(rng)]

    orders = []  # (created_at, lines, total_cents, token, last4)

    def add(created_at, lines_total, card=None):
        """Queue one order for insertion; a random customer card is used unless ``card`` is given."""
        token, last4 = card or rng.choice(customers)
        orders.append((fmt(created_at), lines_total[0], lines_total[1], token, last4))

    for day in days:
        if day == near_zero_day:
            # ANOMALY 3: near-zero sales day, a single small lunch order.
            add(day.replace(hour=12, minute=40), build_lines([(by_name["Mango Lassi"], 1)]))
            continue
        expected = args.orders_per_day * WEEKDAY_MULTIPLIER[day.weekday()]
        count = max(1, round(rng.gauss(expected, expected * 0.15)))
        for _ in range(count):
            add(random_time(rng, day), random_normal_order(rng, menu, weights))

    # ANOMALY 1: huge order, 32 distinct menu items, qty 1 each (normal max is 5 items).
    add(huge_day.replace(hour=19, minute=30),
        build_lines([(item, 1) for item in rng.sample(menu, 32)]))

    # ANOMALY 2: $1,009.50 order at 03:12, when the restaurant is closed.
    add(three_am_day.replace(hour=3, minute=12, second=7), build_lines([
        (by_name["Mutton Sukka"], 20),     # 20 x 21.99 = 439.80
        (by_name["Goat Nanjilnadu"], 15),  # 15 x 18.99 = 284.85
        (by_name["Tandoor Chicken"], 15),  # 15 x 18.99 = 284.85
    ]))

    # ANOMALY 4: card ending 1111 used 12 times in under an hour (18:00-18:55).
    burst_card = (pos.tokenize_card(BURST_CARD), BURST_CARD[-4:])
    for i in range(12):
        add(burst_day.replace(hour=18, minute=i * 5, second=rng.randrange(60)),
            random_normal_order(rng, menu, weights), card=burst_card)

    # Insert in time order so order ids increase with created_at, like real sales.
    orders.sort(key=lambda o: o[0])
    with conn:  # one transaction: all orders or none
        for created_at, lines, total, token, last4 in orders:
            pos.insert_order(cursor, lines, total, "seed", token, last4, created_at)

    item_rows = cursor.execute('''
        SELECT COUNT(*) FROM order_items oi JOIN orders o ON o.id = oi.order_id
        WHERE o.source = 'seed' ''').fetchone()[0]
    conn.close()

    print(f"Seeded {fmt(start)[:10]} to {fmt(end)[:10]} ({args.days} days, seed {args.seed})"
          + (f", replacing {existing} old seed orders" if existing else ""))
    print(f"  orders created:      {len(orders)}")
    print(f"  order_items created: {item_rows}")
    print("  anomalies:")
    print(f"    1 huge order (32 items)   {fmt(huge_day)[:10]} 19:30")
    print(f"    2 3 AM $1,009.50 order    {fmt(three_am_day)[:10]} 03:12")
    print(f"    3 near-zero day (1 order) {fmt(near_zero_day)[:10]}")
    print(f"    4 card ...1111 x12 burst  {fmt(burst_day)[:10]} 18:00-18:55")


if __name__ == "__main__":
    main()
