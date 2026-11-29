Data model
==========

One SQLite file (``DATABASE`` in ``.env``). The schema is created and migrated by
:func:`pos_system.setup_database` on every start; every step is :term:`idempotent`.

.. code-block:: text

    menu                          orders                        order_items
    ─────────────                 ─────────────                 ──────────────────
    id  ◄─────────────────┐       id  ◄──────────────────────── order_id  (CASCADE)
    category              └────────────────────────────────────  menu_item_id
    name (UNIQUE)                 created_at                    item_name    ┐ copied at
    price                         source                        category     │ sale time
    description                   total_cents                   unit_price_cents ┘
    in_stock                      card_token                    quantity
    cost                          card_last4

    transactions  (legacy, read-only: copied into orders/order_items once)

* An **order** has one or more **order_items** (one per distinct dish).
  ``order_items.order_id`` → ``orders.id``; deleting an order deletes its lines.
* Each line points at the **menu** item it came from (``menu_item_id`` → ``menu.id``)
  but also keeps its own copy of the name, category and price, so editing or removing
  a dish never rewrites past sales.
* Food cost is **not** copied: analytics joins each line to the menu's current cost.

Money is always integer :term:`cents` in ``orders`` and ``order_items``. ``menu`` keeps
dollars as ``REAL`` because it mirrors ``menu.json``; :func:`pos_system.to_cents`
converts at sale time.

``menu``
--------

The menu, loaded from ``menu.json`` on every start by
:func:`pos_system.load_menu_from_json` (matched by name).

================  ========  =================================================================
Column            Type      Meaning
================  ========  =================================================================
``id``            INTEGER   Primary key. Order follows ``menu.json`` (used to sort the cost
                            editor).
``category``      TEXT      Section, e.g. ``Tandoor Breads``. Follows ``menu.json``.
``name``          TEXT      Dish name, unique. Follows ``menu.json``.
``price``         REAL      Selling price in dollars. Follows ``menu.json``.
``description``   TEXT      Short description. Follows ``menu.json``.
``in_stock``      INTEGER   1 = can be ordered, 0 = out of stock. Follows ``menu.json``.
``cost``          REAL      Food cost per plate in dollars, for margins. **Owned by the
                            database**: set from ``menu.json`` only when the item is new
                            or has no cost; edited on the Food costs page. NULL = unknown
                            (left out of margins).
================  ========  =================================================================

``orders``
----------

One row per checkout. Indexed on ``created_at``.

================  ========  =================================================================
Column            Type      Meaning
================  ========  =================================================================
``id``            INTEGER   Primary key (the order number shown to users).
``created_at``    TEXT      Local time, ``YYYY-MM-DD HH:MM:SS``. Text in this format sorts
                            and compares correctly.
``source``        TEXT      Where the order came from; must be one of
                            :data:`pos_system.ORDER_SOURCES`: ``web_cart``, ``web_single``
                            (``/api/order``), ``terminal``, ``seed`` (fake demo data),
                            ``legacy`` (migrated).
``total_cents``   INTEGER   Order total in cents, ≥ 0. Equals the sum of its lines.
``card_token``    TEXT      :term:`HMAC`-SHA256 :term:`token` of the card number (64 hex
                            characters). Lets analytics spot the same card twice without
                            storing the number. NULL for some legacy rows.
``card_last4``    TEXT      Last 4 digits, for receipts and anomaly details.
================  ========  =================================================================

``order_items``
---------------

One row per distinct dish in an order. Indexed on ``order_id``;
``(order_id, menu_item_id)`` is unique.

====================  ========  ===========================================================
Column                Type      Meaning
====================  ========  ===========================================================
``id``                INTEGER   Primary key.
``order_id``          INTEGER   The order (``orders.id``). ``ON DELETE CASCADE``.
``menu_item_id``      INTEGER   The menu item (``menu.id``); NULL for legacy rows whose
                                dish was removed. Analytics falls back to matching by name.
``item_name``         TEXT      Dish name at sale time.
``category``          TEXT      Category at sale time.
``unit_price_cents``  INTEGER   Price of one, in cents, at sale time. ≥ 0.
``quantity``          INTEGER   1 to 99.
====================  ========  ===========================================================

``transactions`` (legacy)
-------------------------

The original single-item sales table. Nothing writes to it any more; on first start
after Phase 2 each row was copied into ``orders``/``order_items`` with
``source='legacy'``. It is kept so no old data is ever lost. Columns: ``id``,
``timestamp``, ``item_name``, ``category``, ``amount`` (dollars), ``card_token``,
``card_last4``. Old unkeyed SHA-256 tokens were erased by
:func:`pos_system._migrate_transactions_table` (see :doc:`security`).

Files outside the database
--------------------------

``menu.json``
    The menu (website and POS): ``category``, ``name``, ``price``, ``cost`` (starting
    value only), ``description``, ``in_stock``.
``daily_ledger_YYYY-MM-DD.json``
    Written by the terminal's close-out (:func:`pos_system.close_out_day`). Gitignored.
``<COMPETITOR_DIR>/competitors.csv``, ``competitor_matches.csv``
    Competitor prices and match overrides uploaded on the Competitors page (formats in
    :ref:`competitor-files`). The previous upload of each is kept as ``*.prev.csv``.
    Not in the database: they are the owner's own spreadsheet, replaced as a whole on
    each upload. Gitignored.
``backups/<db>-YYYY-MM-DD.db``
    Daily copies from :mod:`backup_db`, newest 14 kept. Gitignored.
