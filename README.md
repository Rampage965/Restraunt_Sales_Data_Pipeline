# Rajni POS: restaurant website + sales dashboard

[![tests](https://github.com/Rampage965/Restraunt_Sales_Data_Pipeline/actions/workflows/tests.yml/badge.svg)](https://github.com/Rampage965/Restraunt_Sales_Data_Pipeline/actions/workflows/tests.yml)

Built for **Rajni Indian Cuisine** (3230 Caliber St, Suite C101, Suwanee, GA). The project has two parts:

1. **Public website** (`site/`): static HTML/CSS for customers (home, menu, about, hours & location, catering). It is generated from `menu.json` and `site/config.json` and hosted on **Netlify**.
2. **Owner dashboard** (Flask + SQLite): a sales dashboard with revenue, gross margin, peak hours and anomaly flags, behind one owner login. It is hosted on **PythonAnywhere**.

Real orders and payments stay on the restaurant's existing card terminal and online-ordering site. The dashboard's ordering/checkout pages are a **demo only** (`DEMO_MODE=1`) and use simulated payments.

**Live demo:** _TODO: link to public demo copy (seed data, DEMO_MODE=1)_

| Website | Dashboard | Demo ordering page |
|---|---|---|
| _screenshot placeholder_ | _screenshot placeholder_ | _screenshot placeholder_ |

## Architecture

```
menu.json ─┬─> scripts/build_site.py ─> site/public/  (static site, Netlify)
           │        ▲ site/config.json + site/templates/
           │
           └─> pos_system.py (SQLite: menu, orders, order_items)
                    ▲
               server.py (Flask) ── templates/ (login, dashboard, demo ordering)
                    │
               analytics.py (pandas metrics + server-side Matplotlib charts)
```

- **`server.py`**: Flask app. Handles login, the dashboard, and the demo ordering/checkout API.
- **`pos_system.py`**: database logic (parameterized SQL, prices stored in cents), the simulated card processor (Luhn check, HMAC-SHA256 card tokens, only the token + last 4 digits are stored), and a terminal POS (`python pos_system.py`).
- **`analytics.py`**: pure, testable functions for daily/weekly revenue, revenue and margin by item and category, peak hours, average order value, and anomaly detection (z-score on log order totals + rule flags). Charts are rendered as PNGs on the server, so there's no JS chart library.
- **`scripts/`**: `build_site.py` (website), `seed_data.py` (demo data, ~90 days with rushes and anomalies), `set_password.py` (owner login), `backup_db.py` (daily DB backup).
- **Food costs** live in the database and are edited on the `/costs` page. The `cost` in `menu.json` is only the starting value for new items; reloading the menu never overwrites a cost already in the DB.
- **Styling**: `static/app.css` reuses the public website's colors, fonts and header, so the owner pages and the site look like one product. All pages are mobile-first.
- No frontend frameworks: Jinja2 templates + vanilla JS.

## Local setup (dashboard)

```bash
python3.13 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt          # runtime deps + pytest
cp .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"   # paste into CARD_TOKEN_SECRET in .env
python scripts/set_password.py               # sets SECRET_KEY + OWNER_PASSWORD_HASH
# optional demo data (requires DEMO_MODE=1 in .env):
python scripts/seed_data.py                  # --days, --orders-per-day, --seed, --reset
python server.py                             # http://127.0.0.1:5055
```

Test cards (demo checkout): `4242 4242 4242 4242` approves, `4000 0000 0000 0002` declines.

### Configuration (`.env`)

| Variable | Purpose |
|---|---|
| `CARD_TOKEN_SECRET` | HMAC key for card tokens (32+ chars) |
| `SECRET_KEY`, `OWNER_PASSWORD_HASH` | Owner login. Set them with `scripts/set_password.py` |
| `DEMO_MODE` | `1` = ordering page, checkout and seed script enabled. `0` (default) = dashboard only |
| `DATABASE` | SQLite file. Keep the real DB (e.g. `rajni_real.db`) separate from the demo DB |
| `COMPETITOR_DIR` | Folder for uploaded competitor CSVs (default `data`, gitignored) |
| `SECURE_COOKIES` | `1` on HTTPS hosts, `0` for local http |
| `PORT`, `FLASK_DEBUG` | Local dev server only. Never set `FLASK_DEBUG=1` on a public server |

## Routes

| Route | Method | Notes |
|---|---|---|
| `/login`, `/logout` | GET/POST, POST | The only public page is `/login` |
| `/orders?start=YYYY-MM-DD&end=YYYY-MM-DD` | GET | Sales dashboard (default: last 90 days) |
| `/costs` | GET | Food-cost editor with live margin % |
| `/competitors` | GET | Competitor price comparison (from a hand-filled CSV; never scraped) |
| `/competitors/upload` | GET/POST | Upload `competitors.csv` / `competitor_matches.csv` (samples in `samples/`, fake) |
| `/competitors/download/<kind>` | GET | Download the current competitor file to edit |
| `/api/costs` | POST | Save costs: `{"costs": [{"name": "...", "cost": "1.50"}]}`. Non-negative, max 2 decimals; all-or-nothing |
| `/` | GET | Demo ordering page (DEMO_MODE only) |
| `/api/menu` | GET | Menu as JSON |
| `/api/checkout` | POST | Cart checkout with a simulated card payment (DEMO_MODE only) |
| `/api/order` | POST | Legacy single-item order (DEMO_MODE only) |

Every route except `/login` requires the owner login. API errors return JSON with proper status codes.

## Developer docs

**Online: https://rampage965.github.io/Restraunt_Sales_Data_Pipeline/** (rebuilt and published by GitHub Actions on every push to `main`).

Full developer documentation (Sphinx, styled like docs.python.org) lives in `docs/`: overview, tutorials, a reference page per module, the HTTP API, data model, configuration, security, glossary and changelog.

```bash
python -m sphinx -W --keep-going -b html docs docs/_build/html
open docs/_build/html/index.html
```

## Tests + CI

```bash
python -m pytest
```

The tests cover checkout validation, a check that full card numbers are never stored, analytics math on known data, login protection on every page, cost-editor validation (and that edited costs survive a restart), DB backups, and the site build. They use throwaway secrets and a temp DB, so no `.env` is needed and real data is never touched. GitHub Actions (`.github/workflows/tests.yml`) runs them on every push and pull request, and also builds the docs with warnings as errors.

## Deploy: public website (Netlify)

The site is prebuilt and committed. Netlify only serves `site/public/` (see `netlify.toml`) and doesn't need a build command.

1. Edit `site/config.json` (hours, phone, ordering URL, photos) and/or `menu.json`.
2. Preview: `python scripts/build_site.py --draft`. This lists any remaining placeholders and marks the pages noindex.
3. Launch build: `python scripts/build_site.py`. It refuses to build while placeholders remain.
4. Commit and push. Netlify (connected to this repo, publish dir from `netlify.toml`) redeploys.
5. Custom domain: Netlify → Domain management → add the domain, then point DNS at Netlify. HTTPS is automatic. Set `site_url` in `config.json` to the final domain and rebuild (it is used in the sitemap and canonical links).

## Deploy: owner dashboard (PythonAnywhere)

1. **Bash console:**
   ```bash
   git clone https://github.com/Rampage965/Restraunt_Sales_Data_Pipeline.git
   cd Restraunt_Sales_Data_Pipeline
   python3.13 -m venv .venv && source .venv/bin/activate
   pip install -r requirements.txt
   cp .env.example .env && nano .env    # CARD_TOKEN_SECRET, DATABASE=rajni_real.db, SECURE_COOKIES=1, DEMO_MODE=0
   python scripts/set_password.py
   ```
2. **Web tab** → Add a new web app → *Manual configuration* → Python 3.13.
   - *Virtualenv*: `/home/<username>/Restraunt_Sales_Data_Pipeline/.venv`
   - *Force HTTPS*: on
3. **WSGI file** (link on the Web tab). Replace its contents with:
   ```python
   import sys
   sys.path.insert(0, "/home/<username>/Restraunt_Sales_Data_Pipeline")
   from server import app as application   # .env is loaded from the project folder
   ```
4. Click **Reload**, then open `https://<username>.pythonanywhere.com/login`.
5. **Updating:** `git pull` (plus `pip install -r requirements.txt` if it changed), then Reload. The `.env` file and the database are gitignored, so a pull never overwrites them.
6. **Public demo copy:** set up a second web app (or a second account) with `DEMO_MODE=1`, `DATABASE=demo.db`, and run `python scripts/seed_data.py`. Never point it at the real DB.

### Daily database backup

The database is a single SQLite file in the project folder. `scripts/backup_db.py` copies it to
`backups/<db name>-YYYY-MM-DD.db` and keeps the newest 14 (`backups/` is gitignored). To run it daily:

1. PythonAnywhere **Tasks** tab → *Scheduled tasks* → pick a time when the restaurant is closed (e.g. 04:00 UTC).
2. Command:
   ```bash
   /home/<username>/Restraunt_Sales_Data_Pipeline/.venv/bin/python /home/<username>/Restraunt_Sales_Data_Pipeline/scripts/backup_db.py
   ```
3. Check the task log after the first run; it prints the backup's path.

Backups live on the same server as the database, so also download one from the **Files** tab now and then for an off-site copy.
