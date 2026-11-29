Overview
========

Rajni POS is the software side of **Rajni Indian Cuisine**, a family restaurant at
3230 Caliber St, Suite C101, Suwanee, GA. It is used for real by the owner, so two
rules shape everything:

* **Real payments never go through this code.** They stay on the restaurant's
  existing card terminal and online-ordering site. The checkout here is simulated and
  only switched on in the public demo copy (``DEMO_MODE=1``).
* **Sales data is precious.** Nothing deletes or rewrites orders; money is stored in
  integer :term:`cents`; full card numbers are never stored (:doc:`security`).

The three parts
---------------

1. **Public website** (``site/``)
   Static HTML/CSS for customers: home, menu, about, hours & location, catering.
   :mod:`build_site` generates it from ``menu.json`` and ``site/config.json``.
   Hosted on Netlify. No server code runs for it.

2. **Owner dashboard** (Flask + SQLite)
   Behind one owner password. The sales dashboard (``/orders``) shows revenue, order
   count, :term:`AOV`, :term:`gross margin`, peak hours and anomaly flags for any date
   range, with charts drawn on the server. The food-cost editor (``/costs``) sets what
   each dish costs to make, which drives the margin numbers. The Competitors page
   (``/competitors``) compares our prices and menu with competitors', from a
   spreadsheet the owner fills in by hand. Hosted on PythonAnywhere.

3. **Demo POS** (``/``, ``/api/checkout``)
   A small cart-and-checkout page with simulated card payments, plus a terminal POS
   (``python pos_system.py``). It exists to generate realistic orders and to show how
   the pipeline works; it is disabled unless ``DEMO_MODE=1``. The seed script
   (:mod:`seed_data`) fills a demo database with ~90 days of fake orders.

Architecture
------------

.. code-block:: text

    menu.json ──┬──> scripts/build_site.py ──> site/public/   (static website, Netlify)
                │          ▲ site/config.json + site/templates/
                │
                └──> pos_system.load_menu_from_json()  (on every server start)
                                 │
     browser ──HTTP──> server.py (Flask)                        (PythonAnywhere)
                         │   ├─ /login, /logout     owner session
                         │   ├─ /orders  ──> analytics.build_report() ──> Matplotlib PNGs
                         │   ├─ /costs, /api/costs  food-cost editor
                         │   ├─ /competitors/*  ──> competitors.build_report()
                         │   │                      (CSV files in COMPETITOR_DIR)
                         │   └─ /, /api/*           demo POS (DEMO_MODE=1 only)
                         ▼
                    pos_system.py ──SQL──> SQLite file (DATABASE)
                         ▲                   menu · orders · order_items
     terminal ───────────┘                   (+ legacy transactions)

     scripts/seed_data.py ──> demo DB only        scripts/backup_db.py ──> backups/

* :mod:`server` handles HTTP: login, validation, JSON errors and templates.
* :mod:`pos_system` owns the database and the simulated card processor. Every write
  of an order goes through :func:`pos_system.checkout` or
  :func:`pos_system.insert_order`.
* :mod:`competitors` validates the owner's competitor CSVs, matches dish names to our
  menu and builds the comparison. It never fetches anything from the web.
* :mod:`analytics` reads orders into pandas and computes everything on the dashboard.
  Apart from its two loaders it is pure functions, which keeps the math testable.
* The templates (``templates/``) are Jinja2 with vanilla JavaScript; the shared
  stylesheet ``static/app.css`` reuses the website's colors and fonts so it all looks
  like one product. There are no frontend frameworks and no JavaScript chart libraries.

Repository layout
-----------------

.. code-block:: text

    server.py, pos_system.py, analytics.py,  the app
    competitors.py
    menu.json                                the menu (website + POS)
    templates/, static/                      owner pages (Jinja2, CSS)
    scripts/                                 build_site, seed_data, set_password, backup_db
    site/                                    website source (config, templates, assets) and build output
    samples/                                 fake sample competitor CSVs for testing
    tests/                                   pytest suite (temp databases only)
    docs/                                    this documentation (Sphinx)
