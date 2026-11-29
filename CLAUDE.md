# Rajni POS — Restaurant POS web app + sales data pipeline

Will be used for real by Rajni Indian Cuisine (owner: my dad). Real payments stay on his
existing card terminal; this app is a sales dashboard fed by his POS exports, hosted on
PythonAnywhere. The ordering/checkout pages are demo-only (DEMO_MODE).

## Stack
Flask (server.py), SQLite, pos_system.py (DB logic + terminal POS), menu.json loaded into SQLite on startup, Jinja2 templates + vanilla JS only. No frontend frameworks.

## Rules
- One phase at a time. Stop after each phase and wait for my go-ahead.
- Simple, readable code. Comment anything non-obvious.
- No frameworks or Docker. No auth systems beyond one simple owner login. Don't delete existing features.
- Verify your own work (run server, hit endpoints, query DB, run tests). Never give me a manual checklist. Fix failures before reporting.
- Phase report: short pass/fail table, files changed, decisions needed. Max ~15 lines.
- Be concise: no preamble, no recaps, don't print whole files, read only what you need.
- Ask only when a decision is genuinely mine; otherwise pick the simplest option and note it.
- Commit at the end of each phase after I approve.
- Never delete or modify rows in any database unless I explicitly ask. Tests must use a temp DB.
- Every phase keeps the developer docs current: Google-style docstrings on every new or changed function/class/module, the matching docs/ pages (HTTP API, data model, configuration, security, tutorials...), and a docs/changelog.rst entry. Docs must build with `python -m sphinx -W --keep-going -b html docs docs/_build/html` (CI enforces it; tests/test_docs.py checks routes and docstrings).

## Phases
- [x] 1 Security: simulated payments, HMAC-SHA256 card tokens (CARD_TOKEN_SECRET in .env), store token + last 4 only, Luhn, parameterized SQL, input validation, JSON errors with proper status codes.
- [x] 2 Orders + seed data: orders/order_items tables (cents, source column), cart + /api/checkout, /api/order kept, legacy migration, close-out stops deleting. scripts/seed_data.py: ~90 days, lunch/dinner rushes, weekend spikes, item popularity weights, deliberate anomalies, configurable volume, prints row counts.
- [x] 3 Analytics (pandas): add "cost" per item in menu.json. analytics.py: daily/weekly revenue, revenue + gross margin by item/category, peak hours, AOV, anomaly detection (high-side z-score on log order totals + rule flags). Pure testable functions. Server-side Matplotlib charts on orders.html (no JS chart libs).
- [x] 4 Real-use prep: owner login (werkzeug password hashing, Flask session, SECRET_KEY + OWNER_PASSWORD_HASH in .env, protect every page except login). DEMO_MODE env var (when off: ordering page and checkout disabled, no seed data). DATABASE path from env var so his real DB is separate from the demo DB.
- [x] W Public restaurant website for Rajni Indian Cuisine, 3230 Caliber St, Suite C101, Suwanee, GA. Static HTML/CSS in /site, no frameworks, mobile-first. Pages: home (hero photo, Order Online button linking to the existing ordering site, call + directions buttons), menu (generated from menu.json by a small build script), about, hours & location with embedded map, catering/contact. Placeholders for photos, hours, phone, ordering URL and story until I provide them. Deploy target: GitHub Pages or Netlify with a custom domain. Real orders and payments stay on the existing ordering site.
- [ ] 5 Sales import: upload page for his POS CSV export, saved as source='import', skips already-imported orders, reports unmatched item names, never stores customer or card info. BLOCKED until I have a sample export file.
- [x] 5b Food-cost editor page + mobile-friendly layout for all pages. Costs live in the DB only (menu.json cost = starting value for new items). Owner pages share the website's look (static/app.css). scripts/backup_db.py: daily DB backup, keeps 14.
- [x] 6 Tests + CI: pytest (checkout validation, full card never stored, analytics math on known data, login required on protected pages, import dedupe + no card/customer data stored) with temp DB. GitHub Actions on every push.
- [x] D Developer docs (docs.python.org style): Google-style docstrings everywhere; Sphinx + python-docs-theme + autodoc/napoleon in docs/ (overview, tutorials incl. "life of an order", library reference per module, HTTP API, data model, configuration, security, testing & CI, glossary, changelog); sphinx -W in CI. No behavior changes.
- [x] C Competitor comparison tab: competitors.csv (restaurant, item name, category, price, date checked, source URL) filled in by hand + upload page, never scraped; files in COMPETITOR_DIR (default data/, gitignored). Matching: competitor_matches.csv overrides → exact → difflib fuzzy (0.85, numbers must agree). Our price vs min/median/max, high/low (>10% from median), dishes we don't offer, variety by category, stale after 60 days. Fake samples in samples/ (refused unless DEMO_MODE=1).
- [x] 7 Deploy prep + README: pinned requirements.txt, env-var config, PythonAnywhere instructions. README: description, screenshot placeholders, architecture, setup, short list of routes/endpoints, tests, demo link placeholder (public demo copy with seed data).

## Future phases (not started)
- [ ] O Our own online ordering site. Discuss with dad first.
- [ ] H Hosting on dad's paid hosting. Discuss with dad first.
- [ ] P AI phone answering. Discuss with dad first.

## Running
Use the project .venv (source .venv/bin/activate), not conda.
cp .env.example .env, set CARD_TOKEN_SECRET (python -c "import secrets; print(secrets.token_hex(32))"), run python scripts/set_password.py, then python server.py → http://127.0.0.1:5055 (PORT in .env). Test cards: 4242 4242 4242 4242 approves, 4000 0000 0000 0002 declines.
