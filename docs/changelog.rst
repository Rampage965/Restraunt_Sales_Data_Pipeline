Changelog
=========

Changes by phase, newest first. Every phase updates this page.

Phase C --- Competitor comparison
---------------------------------

* New Competitors tab (``/competitors``): our price vs competitor min/median/max per
  dish, dishes priced more than 10% above/below the median, dishes competitors sell
  that we don't, menu variety by category per restaurant, data freshness (stale after
  60 days) and a review list of fuzzy matches and near misses.
* Data comes from ``competitors.csv``, filled in by hand and uploaded at
  ``/competitors/upload`` (validated, all-or-nothing, previous file kept). Nothing is
  ever scraped.
* Dish matching: manual overrides (``competitor_matches.csv``), exact names, then
  fuzzy matching with ``difflib``.
* Fake sample files in ``samples/``; refused by the real dashboard.
* New ``COMPETITOR_DIR`` setting. Phone nav now wraps so every link stays visible.

Phase D --- Developer documentation
-----------------------------------

* Google-style docstrings for every module, class and function, with examples that
  run as tests.
* This documentation: Sphinx with python-docs-theme, autodoc + napoleon. Overview,
  tutorials, library reference, HTTP API, data model, configuration, security,
  testing, glossary and changelog.
* CI builds the docs with warnings as errors, and publishes them to GitHub Pages on
  every push to ``main``.
* No behavior changes.

Phase 5b --- Food-cost editor, mobile layout, backups
-----------------------------------------------------

* ``/costs`` page and ``POST /api/costs``: edit food cost per item with live margin %;
  validation (non-negative, at most 2 decimals); all-or-nothing saves.
* Costs live in the database only; ``menu.json`` cost is the starting value for new
  items and a restart never overwrites an edited cost.
* Login, POS and dashboard restyled to match the public website
  (``static/app.css``); dashboard works on a phone (quick ranges, 2×2 summary,
  scrollable tables, charts redrawn for small screens).
* ``scripts/backup_db.py``: daily dated backups, newest 14 kept.

Phase 7 --- Deploy prep
-----------------------

* Pinned ``requirements.txt``; README with architecture, setup, routes and
  PythonAnywhere + Netlify deploy steps.

Phase 6 --- Tests and CI
------------------------

* pytest suite on temporary databases: checkout validation, card numbers never
  stored, analytics math, login required everywhere, site build.
* GitHub Actions runs the suite on every push.

Phase W --- Public website
--------------------------

* Static, mobile-first restaurant website in ``site/``, generated from
  ``site/config.json`` and ``menu.json`` by ``scripts/build_site.py``: home, menu,
  about, hours & location, catering.
* Draft builds with a PREVIEW banner; launch builds refuse while placeholders remain.
* Real hours, takeout window, weekend specials and a photo shot list.

Phase 4 --- Real-use prep
-------------------------

* Owner login (hashed password, Flask session, lockout); every page protected.
* ``DEMO_MODE``: ordering and checkout only in the demo copy; seed script refuses
  otherwise.
* ``DATABASE`` and ``PORT`` from the environment, so the real database is separate.

Phase 3 --- Analytics
---------------------

* ``cost`` per item in ``menu.json``.
* ``analytics.py`` (pandas): daily/weekly revenue, revenue and gross margin by item
  and category, peak hours, AOV, anomaly detection.
* Dashboard at ``/orders`` with server-side Matplotlib charts.
* Follow-up: anomaly z-score flags only unusually *high* totals, on a log scale.

Phase 2 --- Orders and seed data
--------------------------------

* ``orders`` / ``order_items`` tables in integer cents with a ``source`` column; cart
  checkout (``/api/checkout``); ``/api/order`` kept; legacy transactions migrated;
  day close-out no longer deletes orders.
* ``scripts/seed_data.py``: ~90 days of realistic orders with deliberate anomalies.

Phase 1 --- Security
--------------------

* Simulated payments; HMAC-SHA256 card tokens with ``CARD_TOKEN_SECRET``; only token
  and last 4 digits stored; Luhn check.
* Parameterized SQL, input validation, JSON errors with proper status codes.
