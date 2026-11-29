Life of an order
================

This tutorial follows one order, **2 × Garlic Naan and 1 × Butter Chicken paid with
4242 4242 4242 4242**, from the demo POS page to the sales dashboard, naming every
function it passes through. Open the source next to it (each function name links to
its reference entry, which has a ``[source]`` link).

.. code-block:: text

    browser cart ──POST /api/checkout──> server.checkout ──> server.run_checkout
        ──> pos_system.checkout ──> price_order ──> process_payment ──> insert_order
        ──> SQLite (orders + order_items)
        ──> GET /orders ──> analytics.build_report ──> dashboard

1. The cart (browser)
---------------------

``templates/index.html`` loads the menu from ``GET /api/menu`` (:func:`server.get_menu`)
and keeps the cart in a JavaScript array of ``{name, quantity}``. The total shown on
screen is computed in cents (``Math.round(price * 100) * quantity``) so it matches the
server exactly, but it is only for display: **the server re-prices everything**.

When you press *Checkout*, the page checks the card is 13-19 digits (quick feedback
only; the server checks again) and sends:

.. code-block:: http

    POST /api/checkout HTTP/1.1
    Content-Type: application/json

    {"items": [{"item_name": "Garlic Naan", "quantity": 2},
               {"item_name": "Butter Chicken", "quantity": 1}],
     "card_number": "4242 4242 4242 4242"}

The checkout button is disabled while the request is in flight, so a double-click
can't charge twice.

2. Login and demo checks (server)
---------------------------------

Before any route runs, :func:`server.require_login` checks the session. Not logged in?
The API answers ``401 {"success": false, "error": "Login required."}``.

The request then reaches :func:`server.checkout`, which:

1. calls :func:`server.demo_only`: with ``DEMO_MODE`` off it answers 403, because real
   payments must stay on the card terminal;
2. calls :func:`server.read_json_body`: 415 if it isn't JSON, 400 if it isn't an
   object;
3. validates the shape: ``items`` is a list of 1 to :data:`server.MAX_CART_LINES`
   objects, each with a name (:func:`server.validate_item_name`) and a whole-number
   quantity from 1 to 99 (``True`` is rejected even though Python treats it as 1);
4. hands ``[("Garlic Naan", 2), ("Butter Chicken", 1)]`` to :func:`server.run_checkout`
   with source ``"web_cart"``.

:func:`server.run_checkout` checks that ``card_number`` is a string (a JSON number
would lose leading zeros), calls :func:`pos_system.checkout`, and translates its
exceptions into HTTP status codes (400, 402, 404, 409).

3. Pricing (pos_system)
-----------------------

:func:`pos_system.checkout` runs three steps. First :func:`pos_system.price_order`:

* each name is looked up case-insensitively with :func:`pos_system.find_menu_item`;
  unknown → :class:`~pos_system.ItemNotFoundError` (404), out of stock →
  :class:`~pos_system.ItemOutOfStockError` (409);
* the price comes **from the database**, converted with :func:`pos_system.to_cents`
  (``to_cents(4.99) == 499``). The client never sends a price;
* repeated items are merged into one line, and a merged quantity over
  :data:`pos_system.MAX_QUANTITY` raises ``ValueError`` (400).

Result: two lines and ``total_cents = 2 × 499 + 1699 = 2697``.

4. Payment (pos_system)
-----------------------

Next :func:`pos_system.process_payment` "charges" the total:

1. :func:`pos_system.normalize_card_number` strips spaces and dashes, requires 13-19
   digits and runs the :term:`Luhn check` (:func:`pos_system.luhn_check`). A typo
   raises :class:`~pos_system.InvalidCardError` (400).
2. Numbers in :data:`pos_system.DECLINED_TEST_CARDS` raise
   :class:`~pos_system.CardDeclinedError` (402).
3. :func:`pos_system.tokenize_card` turns the number into an :term:`HMAC`-SHA256
   :term:`token` using ``CARD_TOKEN_SECRET``.

It returns only ``{"card_token": "9f2c…", "card_last4": "4242"}``. The full number
goes out of scope here and is never stored or logged (see :doc:`/security`).

5. Saving (pos_system → SQLite)
-------------------------------

Finally :func:`pos_system.checkout` opens a connection and, inside ``with conn:`` (one
transaction: commit on success, roll back on any error), calls
:func:`pos_system.insert_order`, which writes:

* one ``orders`` row: ``created_at`` (local time), ``source='web_cart'``,
  ``total_cents``, ``card_token``, ``card_last4``;
* one ``order_items`` row per line, with the item's name, category and unit price
  **copied** at sale time, so a later menu change doesn't rewrite history.

Either both are saved or neither is. See :doc:`/data-model`.

6. The response
---------------

Back in :func:`server.checkout`, the result becomes:

.. code-block:: http

    HTTP/1.1 201 Created

    {"success": true, "order_id": 6012, "total": 26.97, "card_last4": "4242",
     "message": "Order #6012 placed on card ending 4242!",
     "items": [{"item_name": "Garlic Naan", "quantity": 2, "unit_price": 4.99},
               {"item_name": "Butter Chicken", "quantity": 1, "unit_price": 16.99}]}

(``order_id`` will differ; the prices are the current menu's: 2 × $4.99 + $16.99.) The page shows the message and clears the cart and
card field.

7. On the dashboard
-------------------

When the owner opens ``GET /orders``, :func:`server.orders_page` validates the date
range (:func:`server.parse_date_param`) and calls :func:`analytics.build_report`:

1. :func:`analytics.load_orders` reads our order (with ``line_count = 2``) and
   :func:`analytics.load_order_items` reads its two lines, joining each to the
   **current** food cost from the ``menu`` table.
2. :func:`analytics.summarize` adds it to revenue, order count and :term:`AOV`;
   :func:`analytics.daily_revenue` and :func:`analytics.weekly_revenue` add it to
   today's and this week's totals.
3. :func:`analytics.item_performance` and :func:`analytics.category_performance` count
   2 naan and 1 butter chicken toward units, revenue and :term:`gross margin`.
4. :func:`analytics.peak_hours` counts it in its hour of day.
5. :func:`analytics.detect_anomalies` checks it against every rule. A normal order
   isn't flagged; one placed at 3 AM, or the 5th order on this card within an hour,
   would be.
6. The ``chart_*`` functions draw PNGs, and ``templates/orders.html`` renders the page.

Today's partial day is left off the daily chart, so our order appears there tomorrow;
it is in every other number immediately.
