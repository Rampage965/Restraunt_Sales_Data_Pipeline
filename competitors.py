"""Competitor price comparison: parse the owner's competitor CSVs and compare prices.

The owner checks competitors' menus by hand and records what they see in
``competitors.csv``. Nothing here ever fetches a web page: ``source_url`` is only a
note of where a price was seen, shown as a link. Uploaded files are stored in
:func:`competitor_dir` (``COMPETITOR_DIR`` in ``.env``, default ``data/``), never in
the database.

Two layers, like :mod:`analytics`:

* **File I/O** (:func:`read_saved`, :func:`save_upload`, :func:`load_menu`).
* **Pure functions** for everything else: parse and validate CSV text, match
  competitor dish names to our menu (exact → manual override → fuzzy), and build the
  comparison tables. Tests call them with small inputs and a fixed ``today``.

Money is integer :term:`cents` throughout; only keys ending in ``_dollars`` are
dollars.

Example:
    >>> normalize_name("Hot & Sour Veg Soup (Large)")
    'hot and sour veg soup'
    >>> round(name_score("Chicken Tikka Masala", "Tikka Masala Chicken"), 2)
    1.0
"""
import csv
import io
import os
import re
import statistics
from datetime import date, datetime
from difflib import SequenceMatcher

import pos_system as pos

#: A price checked more than this many days ago is flagged as stale.
STALE_DAYS = 60
#: Fuzzy name score (0-1) needed to match a competitor dish to one of ours.
MATCH_THRESHOLD = 0.85
#: Best scores from this up to MATCH_THRESHOLD are listed as near misses to review.
NEAR_MISS_THRESHOLD = 0.70
#: Our price more than this % above / below the competitor median is "high" / "low".
PRICE_BAND_PCT = 10
#: Largest accepted upload, in bytes (the rest of the app keeps its 16 KB limit).
MAX_UPLOAD_BYTES = 1024 * 1024
#: Most data rows accepted in one file.
MAX_ROWS = 5000
#: Restaurant names containing this are sample data, refused unless DEMO_MODE=1.
FAKE_MARKER = "FAKE"

COMPETITOR_COLUMNS = ["restaurant", "item_name", "category", "price", "date_checked", "source_url"]
OVERRIDE_COLUMNS = ["restaurant", "competitor_item", "our_item"]
#: ``our_item`` values meaning "this competitor dish is NOT one of ours".
NO_MATCH_VALUES = {"", "-", "none"}

#: File name per upload kind (``kind`` in the upload form).
FILES = {"competitors": "competitors.csv", "matches": "competitor_matches.csv"}

PRICE_PATTERN = re.compile(r"\$?\s*(\d{1,4})(?:\.(\d{1,2}))?")
URL_PATTERN = re.compile(r"https?://\S+", re.IGNORECASE)


# ---------------------------------------------------------------- files (I/O)

def competitor_dir():
    """Folder holding the uploaded CSVs.

    ``COMPETITOR_DIR`` from the environment, relative to the project folder (like
    ``DATABASE``), default ``data``. Read on every call so tests can point it at a
    temp folder.

    Returns:
        str: Absolute path (may not exist yet).
    """
    return os.path.join(pos.BASE_DIR, os.environ.get("COMPETITOR_DIR", "").strip() or "data")


def file_path(kind):
    """Path of the saved file for ``kind`` (``"competitors"`` or ``"matches"``).

    Raises:
        KeyError: Unknown kind.
    """
    return os.path.join(competitor_dir(), FILES[kind])


def read_saved(kind):
    """Text of the saved file for ``kind``, or None if nothing was uploaded yet."""
    try:
        with open(file_path(kind), encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def save_upload(kind, text):
    """Save validated CSV text as the current file for ``kind``.

    The current file (if any) is kept as ``<name>.prev.csv``, so one bad upload can be
    undone by hand. The new file is written to a temp name and renamed, so a crash
    can't leave a half-written file.

    Args:
        kind (str): ``"competitors"`` or ``"matches"``.
        text (str): The CSV, already validated by the matching ``parse_*`` function.
    """
    path = file_path(kind)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        os.replace(path, path.removesuffix(".csv") + ".prev.csv")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="") as f:
        f.write(text)
    os.replace(tmp, path)


def load_menu(conn):
    """Our menu from the database (current prices), in menu order.

    Args:
        conn (sqlite3.Connection): Open connection.

    Returns:
        list[dict]: ``name``, ``category``, ``price_cents``.
    """
    rows = conn.execute("SELECT name, category, price FROM menu ORDER BY rowid").fetchall()
    return [{"name": n, "category": c, "price_cents": pos.to_cents(p)} for n, c, p in rows]


def decode_upload(data):
    """Decode uploaded bytes as UTF-8 (a BOM from Excel is removed).

    Returns:
        tuple[str or None, str or None]: ``(text, None)`` or ``(None, error message)``.
    """
    try:
        return data.decode("utf-8-sig"), None
    except UnicodeDecodeError:
        return None, "The file isn't UTF-8 text. In Excel use Save As → CSV UTF-8."


# ---------------------------------------------------------------- parsing (pure)

def _header_key(cell):
    """``"Date Checked"`` → ``"date_checked"``, ``"Source URL"`` → ``"source_url"``."""
    return re.sub(r"[\s\-]+", "_", cell.strip().lower())


def _csv_rows(text):
    """Yield ``(line_number, cells)`` for non-blank rows; lines starting with ``#`` are comments."""
    reader = csv.reader(io.StringIO(text))
    for cells in reader:
        if not any(c.strip() for c in cells) or cells[0].lstrip().startswith("#"):
            continue
        yield reader.line_num, [c.strip() for c in cells]


def _read_table(text, required):
    """Find the header row and map each later row to a dict of the required columns.

    Returns:
        tuple[list[tuple[int, dict]], list[str]]: ``(line, row)`` pairs and errors.
    """
    rows = list(_csv_rows(text))
    if not rows:
        return [], ["The file is empty."]
    header_line, header = rows[0]
    keys = [_header_key(c) for c in header]
    missing = [c for c in required if c not in keys]
    if missing:
        return [], [f"Line {header_line}: missing column(s) {', '.join(missing)}. "
                    f"The first row must be: {', '.join(required)}."]
    index = {c: keys.index(c) for c in required}
    out = []
    for line, cells in rows[1:]:
        cells += [""] * (len(keys) - len(cells))  # short rows: missing cells are blank
        out.append((line, {c: cells[i] for c, i in index.items()}))
    if len(out) > MAX_ROWS:
        return [], [f"Too many rows ({len(out)}); the limit is {MAX_ROWS}."]
    return out, []


def parse_price(text):
    """Parse a price such as ``"12.99"`` or ``"$12.99"`` into cents.

    Returns:
        int or None: Cents, or None if it isn't a price from 0 to 9999.99 with at most
        2 decimals.

    Example:
        >>> parse_price("$12.5")
        1250
        >>> parse_price("-3") is None
        True
    """
    m = PRICE_PATTERN.fullmatch(text.strip())
    if not m:
        return None
    return int(m.group(1)) * 100 + int((m.group(2) or "0").ljust(2, "0"))


def parse_date(text):
    """Parse ``YYYY-MM-DD`` or ``M/D/YYYY`` (what US spreadsheets export).

    Returns:
        datetime.date or None: None if neither format matches.

    Example:
        >>> parse_date("11/3/2026")
        datetime.date(2026, 11, 3)
    """
    for fmt in ("%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text.strip(), fmt).date()
        except ValueError:
            pass
    return None


def parse_competitors_csv(text, today, our_categories=()):
    """Validate competitors.csv text and turn it into rows.

    Columns (header names are case-insensitive; spaces are fine): ``restaurant``,
    ``item_name``, ``category``, ``price``, ``date_checked``, ``source_url``. Extra
    columns are ignored. Blank lines and lines starting with ``#`` are skipped.

    Args:
        text (str): The CSV.
        today (datetime.date): Dates after this are rejected.
        our_categories (collection of str): Our menu categories; any other category
            produces a warning (not an error), since variety-by-category only lines up
            when competitors use the same names.

    Returns:
        tuple[list[dict], list[str], list[str]]: ``(rows, errors, warnings)``. Each row
        has ``restaurant``, ``item_name``, ``category``, ``price_cents``,
        ``date_checked`` (date) and ``source_url``. When ``errors`` is non-empty the
        file must not be saved.
    """
    table, errors = _read_table(text, COMPETITOR_COLUMNS)
    if errors:
        return [], errors, []
    rows, warnings, unknown_categories = [], [], set()
    for line, r in table:
        problems = []
        for col, limit in (("restaurant", 100), ("item_name", 100), ("category", 60)):
            if not r[col]:
                problems.append(f"{col} is empty")
            elif len(r[col]) > limit:
                problems.append(f"{col} is longer than {limit} characters")
        price = parse_price(r["price"])
        if price is None:
            problems.append(f"price {r['price']!r} isn't a dollar amount like 12.99")
        checked = parse_date(r["date_checked"])
        if checked is None:
            problems.append(f"date_checked {r['date_checked']!r} isn't a date like 2026-11-28")
        elif checked > today:
            problems.append(f"date_checked {checked} is in the future")
        url = r["source_url"]
        # Only http(s) links: a "javascript:" URL shown as a link would run code.
        if url and (len(url) > 500 or not URL_PATTERN.fullmatch(url)):
            problems.append("source_url must start with http:// or https://")
        if problems:
            errors.append(f"Line {line}: " + "; ".join(problems) + ".")
            continue
        if our_categories and r["category"] not in our_categories:
            unknown_categories.add(r["category"])
        rows.append({"restaurant": r["restaurant"], "item_name": r["item_name"],
                     "category": r["category"], "price_cents": price,
                     "date_checked": checked, "source_url": url})
    if not errors and not rows:
        errors.append("The file has a header but no data rows.")
    if unknown_categories:
        warnings.append("Categories not on our menu (fine, but they won't line up in the "
                        "variety table): " + ", ".join(sorted(unknown_categories)) + ".")
    return rows, errors, warnings


def parse_overrides_csv(text, our_names):
    """Validate competitor_matches.csv (manual match overrides).

    Columns: ``restaurant`` (blank = every restaurant), ``competitor_item`` and
    ``our_item``. ``our_item`` must be one of our menu items, or blank / ``-`` /
    ``none`` to say "this dish is not on our menu" (stops a wrong fuzzy match).

    Args:
        text (str): The CSV.
        our_names (collection of str): Our menu item names.

    Returns:
        tuple[dict, list[str]]: Overrides keyed by
        ``(restaurant lowercased or "", normalized competitor item)`` → our item name
        or None; and errors.

    Example:
        >>> ov, errs = parse_overrides_csv(
        ...     "restaurant,competitor_item,our_item\\n,Chicken 65 Dry,Chicken 65\\n",
        ...     {"Chicken 65"})
        >>> ov
        {('', 'chicken 65 dry'): 'Chicken 65'}
    """
    table, errors = _read_table(text, OVERRIDE_COLUMNS)
    if errors:
        return {}, errors
    by_lower = {n.lower(): n for n in our_names}
    overrides = {}
    for line, r in table:
        if not r["competitor_item"]:
            errors.append(f"Line {line}: competitor_item is empty.")
            continue
        ours = r["our_item"]
        if ours.lower() in NO_MATCH_VALUES:
            target = None
        elif ours.lower() in by_lower:
            target = by_lower[ours.lower()]
        else:
            errors.append(f"Line {line}: our_item {ours!r} is not on our menu "
                          "(use the exact menu name, or - for no match).")
            continue
        overrides[(r["restaurant"].lower(), normalize_name(r["competitor_item"]))] = target
    return overrides, errors


# ---------------------------------------------------------------- matching (pure)

def normalize_name(name):
    """Lowercase, drop ``(...)`` notes, ``&`` → ``and``, keep only letters/digits.

    Example:
        >>> normalize_name("Veg Samosa (3 pieces)")
        'veg samosa'
    """
    name = re.sub(r"\([^)]*\)", " ", name.lower()).replace("&", " and ")
    return " ".join(re.sub(r"[^a-z0-9]+", " ", name).split())


def name_score(a, b):
    """Similarity of two dish names from 0 (different) to 1 (same).

    The best of a character comparison and the same comparison with words sorted
    (so word order doesn't matter). Names whose numbers differ always score 0:
    "Paneer 65" and "Paneer 555" are different dishes however similar they look.

    Example:
        >>> name_score("Paneer 65", "Paneer 555")
        0.0
        >>> round(name_score("Chiken Tikka Masala", "Chicken Tikka Masala"), 2)
        0.97
    """
    a, b = normalize_name(a), normalize_name(b)
    if re.findall(r"\d+", a) != re.findall(r"\d+", b):
        return 0.0
    plain = SequenceMatcher(None, a, b).ratio()
    by_words = SequenceMatcher(None, " ".join(sorted(a.split())), " ".join(sorted(b.split()))).ratio()
    return max(plain, by_words)


def match_item(item_name, restaurant, menu, overrides):
    """Find which of our dishes a competitor dish is.

    Order: a restaurant-specific override, an any-restaurant override, an exact
    (normalized) name match, then the best fuzzy match scoring at least
    :data:`MATCH_THRESHOLD`.

    Args:
        item_name (str): Competitor's dish name.
        restaurant (str): Competitor's name.
        menu (list[dict]): From :func:`load_menu`.
        overrides (dict): From :func:`parse_overrides_csv`.

    Returns:
        dict: ``our_item`` (name or None), ``method`` (``"override"``, ``"exact"``,
        ``"fuzzy"`` or ``"none"``), ``score`` (best fuzzy score, 1.0 for exact) and
        ``best_guess`` (closest dish even when below the threshold).
    """
    key = normalize_name(item_name)
    for scope in (restaurant.lower(), ""):
        if (scope, key) in overrides:
            return {"our_item": overrides[(scope, key)], "method": "override", "score": None,
                    "best_guess": None}
    for dish in menu:
        if normalize_name(dish["name"]) == key:
            return {"our_item": dish["name"], "method": "exact", "score": 1.0, "best_guess": None}
    scored = [(name_score(item_name, d["name"]), d["name"]) for d in menu]
    score, best = max(scored, default=(0.0, None))
    if score >= MATCH_THRESHOLD:
        return {"our_item": best, "method": "fuzzy", "score": score, "best_guess": best}
    return {"our_item": None, "method": "none", "score": score, "best_guess": best}


# ---------------------------------------------------------------- report (pure)

def is_stale(checked, today):
    """True if a price checked on ``checked`` is more than :data:`STALE_DAYS` old.

    Example:
        >>> is_stale(date(2026, 9, 29), date(2026, 11, 28))   # 60 days
        False
        >>> is_stale(date(2026, 9, 28), date(2026, 11, 28))   # 61 days
        True
    """
    return (today - checked).days > STALE_DAYS


def latest_rows(rows):
    """Keep only the most recent check of each dish at each restaurant.

    The CSV can hold history (the same dish checked several times); comparisons use
    the latest price. On a tie, the later row in the file wins.

    Returns:
        list[dict]: One row per (restaurant, normalized dish name).
    """
    latest = {}
    for r in rows:
        key = (r["restaurant"].lower(), normalize_name(r["item_name"]))
        if key not in latest or r["date_checked"] >= latest[key]["date_checked"]:
            latest[key] = r
    return list(latest.values())


def _median_cents(values):
    """Median of cent amounts, rounded to a whole cent (the median of 2 values can be x.5)."""
    return int(round(statistics.median(values)))


def price_comparison(matched, menu, today, band_pct=PRICE_BAND_PCT):
    """Our price vs competitors' for each of our dishes that competitors also sell.

    Args:
        matched (list[dict]): Latest rows with ``our_item`` filled in
            (see :func:`build_report`).
        menu (list[dict]): From :func:`load_menu`.
        today (datetime.date): For staleness.
        band_pct (float): See :data:`PRICE_BAND_PCT`.

    Returns:
        list[dict]: One per dish: ``item``, ``category``, ``our_cents``, ``min_cents``,
        ``median_cents``, ``max_cents``, ``n`` (prices compared), ``restaurants``,
        ``diff_pct`` (ours vs median, 1 decimal), ``position`` (``"high"``,
        ``"low"`` or ``"in line"``), ``stale`` (any price compared is stale) and
        ``points`` (the competitor rows). Sorted from most overpriced to most
        underpriced.
    """
    by_dish = {}
    for r in matched:
        if r["our_item"]:
            by_dish.setdefault(r["our_item"], []).append(r)
    out = []
    for dish in menu:
        points = by_dish.get(dish["name"])
        if not points:
            continue
        prices = [p["price_cents"] for p in points]
        median = _median_cents(prices)
        diff = round((dish["price_cents"] - median) / median * 100, 1) if median else 0.0
        out.append({
            "item": dish["name"], "category": dish["category"], "our_cents": dish["price_cents"],
            "min_cents": min(prices), "median_cents": median, "max_cents": max(prices),
            "n": len(prices), "restaurants": sorted({p["restaurant"] for p in points}),
            "diff_pct": diff,
            "position": "high" if diff > band_pct else "low" if diff < -band_pct else "in line",
            "stale": any(is_stale(p["date_checked"], today) for p in points),
            "points": sorted(points, key=lambda p: p["price_cents"]),
        })
    return sorted(out, key=lambda d: d["diff_pct"], reverse=True)


def missing_dishes(matched, today):
    """Dishes competitors sell that we don't (rows with no match), grouped by name.

    Returns:
        list[dict]: ``item`` (first spelling seen), ``category``, ``restaurants``,
        ``min_cents``, ``max_cents``, ``stale``. Dishes offered by the most
        restaurants come first.
    """
    groups = {}
    for r in matched:
        if r["our_item"]:
            continue
        g = groups.setdefault(normalize_name(r["item_name"]), {
            "item": r["item_name"], "category": r["category"], "restaurants": set(),
            "prices": [], "stale": False})
        g["restaurants"].add(r["restaurant"])
        g["prices"].append(r["price_cents"])
        g["stale"] = g["stale"] or is_stale(r["date_checked"], today)
    out = [{"item": g["item"], "category": g["category"],
            "restaurants": sorted(g["restaurants"]), "min_cents": min(g["prices"]),
            "max_cents": max(g["prices"]), "stale": g["stale"]} for g in groups.values()]
    return sorted(out, key=lambda d: (-len(d["restaurants"]), d["item"].lower()))


def menu_variety(latest, menu, our_label="Rajni (us)"):
    """Number of dishes per category at each restaurant, us first.

    Args:
        latest (list[dict]): From :func:`latest_rows`.
        menu (list[dict]): From :func:`load_menu`.
        our_label (str): Row label for our restaurant.

    Returns:
        dict: ``categories`` (our categories in menu order, then any others A-Z) and
        ``rows``: list of ``{"restaurant", "counts": {category: n}, "total"}``.
    """
    ours = {}
    for d in menu:
        ours[d["category"]] = ours.get(d["category"], 0) + 1
    counts = {}
    for r in latest:
        c = counts.setdefault(r["restaurant"], {})
        c[r["category"]] = c.get(r["category"], 0) + 1
    extra = sorted({cat for c in counts.values() for cat in c} - set(ours))
    rows = [{"restaurant": our_label, "counts": ours, "total": sum(ours.values())}]
    rows += [{"restaurant": name, "counts": c, "total": sum(c.values())}
             for name, c in sorted(counts.items(), key=lambda kv: kv[0].lower())]
    return {"categories": list(ours) + extra, "rows": rows}


def freshness(latest, today):
    """How up to date each restaurant's prices are.

    Returns:
        list[dict]: Per restaurant (A-Z): ``restaurant``, ``dishes`` (not ``items``,
        which Jinja would read as ``dict.items``), ``last_checked``,
        ``oldest_checked``, ``stale_items`` and ``stale`` (every price is stale).
    """
    by_rest = {}
    for r in latest:
        by_rest.setdefault(r["restaurant"], []).append(r["date_checked"])
    out = []
    for name, dates in sorted(by_rest.items(), key=lambda kv: kv[0].lower()):
        stale_items = sum(is_stale(d, today) for d in dates)
        out.append({"restaurant": name, "dishes": len(dates), "last_checked": max(dates),
                    "oldest_checked": min(dates), "stale_items": stale_items,
                    "stale": stale_items == len(dates)})
    return out


def build_report(rows, overrides, menu, today):
    """Everything the Competitors page shows, in one call.

    Args:
        rows (list[dict]): From :func:`parse_competitors_csv`.
        overrides (dict): From :func:`parse_overrides_csv` (``{}`` if none).
        menu (list[dict]): From :func:`load_menu`.
        today (datetime.date): For staleness.

    Returns:
        dict: ``prices`` (:func:`price_comparison`), ``high`` / ``low`` (subsets of
        prices), ``missing`` (:func:`missing_dishes`), ``variety``
        (:func:`menu_variety`), ``freshness`` (:func:`freshness`), ``review``
        (fuzzy matches to check), ``near_misses`` (unmatched dishes with a close
        guess, candidates for an override), ``stale_rows`` (count) and
        ``restaurants`` (count).
    """
    latest = latest_rows(rows)
    matched = []
    for r in latest:
        m = match_item(r["item_name"], r["restaurant"], menu, overrides)
        matched.append({**r, **m})
    prices = price_comparison(matched, menu, today)
    by_score = lambda r: (-(r["score"] or 0), r["item_name"].lower())  # noqa: E731
    return {
        "prices": prices,
        "high": [p for p in prices if p["position"] == "high"],
        "low": [p for p in prices if p["position"] == "low"],
        "missing": missing_dishes(matched, today),
        "variety": menu_variety(latest, menu),
        "freshness": freshness(latest, today),
        "review": sorted((r for r in matched if r["method"] == "fuzzy"), key=by_score),
        "near_misses": sorted((r for r in matched if r["method"] == "none"
                               and r["score"] >= NEAR_MISS_THRESHOLD), key=by_score),
        "stale_rows": sum(is_stale(r["date_checked"], today) for r in latest),
        "restaurants": len({r["restaurant"] for r in latest}),
    }
