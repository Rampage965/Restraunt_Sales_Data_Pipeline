# Rajni POS — Restaurant POS web app + sales data pipeline

## Stack
Flask (server.py), SQLite, pos_system.py (DB logic + terminal POS), menu.json loaded into SQLite on startup, Jinja2 templates + vanilla JS only. No frontend frameworks.

## Rules
- One phase at a time. Stop after each phase and wait for my go-ahead.
- Simple, readable code. Comment anything non-obvious.
- No frameworks, auth systems, or Docker. Don't delete existing features.
- Verify your own work (run server, hit endpoints, query DB, run tests). Never give me a manual checklist. Fix failures before reporting.
- Phase report: short pass/fail table, files changed, decisions needed. Max ~15 lines.
- Be concise: no preamble, no recaps, don't print whole files, read only what you need.
- Ask only when a decision is genuinely mine; otherwise pick the simplest option and note it.
- Commit at the end of each phase after I approve.

## Phases
- [x] 1 Security: simulated payments, HMAC-SHA256 card tokens (CARD_TOKEN_SECRET in .env), store token + last 4 only, Luhn, parameterized SQL, input validation, JSON errors with proper status codes.
- [x] 2 Orders + seed data: orders/order_items tables (cents, source column), cart + /api/checkout, /api/order kept, legacy migration, close-out stops deleting. scripts/seed_data.py: ~90 days, lunch/dinner rushes, weekend spikes, item popularity weights, deliberate anomalies, configurable volume, prints row counts.
- [ ] 3 Analytics (pandas): add "cost" per item in menu.json. analytics.py: daily/weekly revenue, revenue + gross margin by item/category, peak hours, AOV, anomaly detection (z-score on order totals + rule flags). Pure testable functions. Server-side Matplotlib charts on orders.html (no JS chart libs).
- [ ] 4 ETL on close-out: /orders/close-day extracts the day's orders, transforms with analytics, loads into daily_summary table + CSV in exports/. Idempotent for the same day.
- [ ] 5 REST API: GET /api/menu, /api/transactions?date=, /api/summary?start=&end=, /api/anomalies. Validation + proper status codes.
- [ ] 6 Tests + CI: pytest (checkout validation, full card never stored, analytics math on known data, API via test client, ETL idempotency) with temp DB. GitHub Actions on every push.
- [ ] 7 Deploy prep + README: pinned requirements.txt, env-var config, PythonAnywhere instructions. README: description, screenshot placeholders, architecture, setup, API docs, tests, demo link placeholder.

## Known issues
- menu.json category typo "Briyani" → "Biryani".

## Running
cp .env.example .env, set CARD_TOKEN_SECRET (python -c "import secrets; print(secrets.token_hex(32))"), python server.py → http://127.0.0.1:5000. Test cards: 4242 4242 4242 4242 approves, 4000 0000 0000 0002 declines.
