Configuration
=============

The owner dashboard is configured by environment variables, normally kept in ``.env``
in the project folder (start from ``.env.example``). The website is configured by
``site/config.json``. The menu for both is ``menu.json``.

``.env`` variables
------------------

``.env`` is loaded by :mod:`pos_system` on import, using an absolute path so it also
works under a WSGI server. Real environment variables win over ``.env``. Never commit
``.env``: it is gitignored and :mod:`set_password` makes it readable by your user only.

.. list-table::
   :header-rows: 1
   :widths: 22 12 66

   * - Variable
     - Required
     - Meaning
   * - ``CARD_TOKEN_SECRET``
     - yes
     - Secret key for card :term:`tokens <token>` (:term:`HMAC`-SHA256), at least 32
       characters. Generate with
       ``python -c "import secrets; print(secrets.token_hex(32))"``. The app refuses
       to start without it. If it changes, the same card gets a different token, so
       repeat-card and burst detection can't link old and new orders.
   * - ``SECRET_KEY``
     - yes
     - Signs the login session cookie; anyone who has it can forge a login. Created
       by ``scripts/set_password.py``.
   * - ``OWNER_PASSWORD_HASH``
     - yes
     - Salted scrypt hash of the owner password. Set it with
       ``scripts/set_password.py``; don't edit by hand.
   * - ``DEMO_MODE``
     - no
     - ``1`` = public demo copy: ordering page and checkout API on, seed script
       allowed. Anything else (default) = real use: ordering and checkout disabled,
       seed script refuses to run.
   * - ``DATABASE``
     - no
     - SQLite file, relative to the project folder (absolute paths also work).
       Default ``pos_database.db``. Use a separate file for real sales, e.g.
       ``rajni_real.db``, so demo data never mixes in.
   * - ``SECURE_COOKIES``
     - no
     - ``1`` on an HTTPS server: the session cookie is only sent over HTTPS. Leave
       ``0`` for ``http://127.0.0.1`` or you won't stay logged in.
   * - ``COMPETITOR_DIR``
     - no
     - Folder for the competitor CSVs uploaded on the Competitors page, relative to
       the project folder (absolute paths also work). Default ``data`` (gitignored).
       Use a different folder for the demo copy, e.g. ``data-demo``, so demo and real
       competitor data never mix.
   * - ``PORT``
     - no
     - Port for ``python server.py`` (default 5055; macOS uses 5000 for AirPlay).
       Not used on PythonAnywhere.
   * - ``FLASK_DEBUG``
     - no
     - ``1`` turns on Flask's debugger for local development only. Never on a
       public server: the debugger lets anyone run Python on the machine.

Fixed settings in code (change them in the source if needed): the competitor
thresholds (:data:`competitors.STALE_DAYS`, :data:`competitors.PRICE_BAND_PCT`,
:data:`competitors.MATCH_THRESHOLD`),
:data:`server.MAX_LOGIN_FAILURES`, :data:`server.LOCKOUT_SECONDS`, session lifetime
(12 hours), request body limit (16 KB), and the anomaly thresholds in
:mod:`analytics` (:data:`analytics.Z_THRESHOLD` and friends).

``menu.json``
-------------

A list of dishes, shared by the website and the POS. Order in the file is the order on
the website and in the cost editor.

=================  =============================================================
Field              Meaning
=================  =============================================================
``category``       Section name. Sections starting with "Veg" are marked
                   vegetarian on the website.
``name``           Dish name; must be unique. Used to match database rows.
``price``          Selling price in dollars.
``cost``           Starting food cost in dollars for a **new** item. After that
                   the database value (Food costs page) is used; see
                   :func:`pos_system.load_menu_from_json`.
``description``    One line shown on the menu.
``in_stock``       ``false`` hides it from the POS and blocks ordering.
=================  =============================================================

.. _competitor-files:

Competitor files
----------------

Uploaded on the Competitors page and stored in ``COMPETITOR_DIR``. Both are CSV
(UTF-8; in Excel use *Save As → CSV UTF-8*). Header names are case-insensitive and
may use spaces (``Date Checked``). Blank lines and lines starting with ``#`` are
ignored. Extra columns are ignored. Sample files, clearly marked fake, are in
``samples/``.

``competitors.csv``: one row per dish per restaurant per check.

=================  =============================================================
Column             Meaning
=================  =============================================================
``restaurant``     Competitor name (≤ 100 characters). Names containing the word
                   "FAKE" are refused unless ``DEMO_MODE=1``.
``item_name``      Dish name as they write it (≤ 100).
``category``       Use our category names where possible so the variety table lines
                   up; others are accepted with a warning (≤ 60).
``price``          ``14.99`` or ``$14.99``; 0 to 9999.99, at most 2 decimals.
``date_checked``   ``2026-11-10`` or ``11/10/2026``; not in the future. Older than
                   60 days = stale.
``source_url``     Optional. Where the price was seen; must start with
                   ``http://`` or ``https://``.
=================  =============================================================

Keep old checks in the file if you like: only the newest row for each restaurant +
dish is compared.

``competitor_matches.csv``: optional manual match overrides.

===================  ===========================================================
Column               Meaning
===================  ===========================================================
``restaurant``       Blank = applies to every restaurant; otherwise only that one
                     (wins over a blank-restaurant row).
``competitor_item``  The competitor's dish name (case and punctuation don't matter).
``our_item``         Exact name of our dish, or ``-`` / blank / ``none`` for "not one
                     of our dishes" (stops a wrong fuzzy match).
===================  ===========================================================

Example::

    restaurant,competitor_item,our_item
    ,Chicken 65 Dry,Chicken 65
    ,Malai Kofta,-
    Example Bistro,Naan,Plain Naan

``site/config.json``
--------------------

Read by :mod:`build_site`. Keys starting with ``_`` are help text and ignored. A
launch build refuses to run while any value looks like a placeholder
(``placeholder``, ``example.com``, 555-01xx phone numbers), a photo file is missing, or
a ``launch_checks`` item is not ``true``.

.. list-table::
   :header-rows: 1
   :widths: 30 70

   * - Field
     - Meaning
   * - ``name``, ``tagline``
     - Restaurant name and the short tagline on the home page.
   * - ``site_url``
     - Final public URL, used in the sitemap, canonical links and schema.org data.
   * - ``ordering_url``
     - The existing online-ordering site that the Order buttons link to.
   * - ``order_button_text``, ``order_button_short``
     - Label for big Order buttons, and the short one for the header / phone bar.
   * - ``phone_display``, ``phone_tel``
     - Phone as shown, and in ``+1...`` form for tap-to-call links.
   * - ``email``
     - Contact / catering email.
   * - ``address``
     - ``street``, ``city``, ``region``, ``postal_code``, ``country``. Used for the
       map, directions link and schema.org.
   * - ``parking_note``
     - Shown on the Hours & Location page.
   * - ``timezone``
     - IANA timezone (``America/New_York``) for the "Open now" badge.
   * - ``hours``
     - Dine-in hours per day (``mon`` ... ``sun``): a list of ``["HH:MM", "HH:MM"]``
       ranges, 24-hour; empty list = closed.
   * - ``takeout_hours``
     - Optional, same format, for days when takeout hours differ. Merged with
       dine-in hours for search engines.
   * - ``price_range``, ``cuisines``
     - schema.org fields (e.g. ``"$$"``, ``["Indian", ...]``).
   * - ``logo``, ``photos.hero``, ``photos.about``, ``photos.catering``
     - Image paths relative to ``site/assets/``. Any of jpg/png/webp works; a
       placeholder is used (and a launch blocker listed) until the file exists.
   * - ``featured_dishes``
     - List of ``{"name", "photo"}``. Names must match ``menu.json`` exactly; price
       and description come from the menu.
   * - ``specials``
     - ``heading``, ``intro``, ``highlights`` (list) and ``photo`` for the weekend
       specials section.
   * - ``instagram_handle``
     - Handle without ``@``.
   * - ``story``
     - Paragraphs for the About page.
   * - ``catering``
     - ``intro``, ``offerings`` (list) and ``lead_time``.
   * - ``contact_form``
     - ``"netlify"`` = working form on Netlify; ``"none"`` = hide it.
   * - ``social``
     - ``instagram``, ``facebook``, ``google_reviews`` URLs (empty = hidden).
   * - ``launch_checks``
     - Things a person must confirm (menu matches the live menu, hours confirmed,
       real logo and photos, ...). Each must be ``true`` for a launch build.
   * - ``meta_descriptions``
     - Search-result description per page (``home``, ``menu``, ``about``,
       ``hours``, ``catering``).
