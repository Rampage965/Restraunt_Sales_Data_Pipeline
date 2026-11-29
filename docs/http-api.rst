HTTP API reference
==================

Every route served by :mod:`server`. Base URL locally: ``http://127.0.0.1:5055``.

Conventions
-----------

* **Login.** Every route except ``/login`` and ``/static/...`` requires the owner
  session cookie. Without it, pages redirect (302) to ``/login?next=<page>`` and API
  routes answer ``401 {"success": false, "error": "Login required."}``.
* **Demo-only routes** (marked *demo*) work only when ``DEMO_MODE=1``. Otherwise pages
  redirect to ``/orders`` and API routes answer ``403``.
* **API errors** always have the shape ``{"success": false, "error": "<message>"}``.
  The message is safe to show to a user.
* **Request bodies** for POST APIs must be JSON (``Content-Type: application/json``)
  and at most 16 KB.

Errors any API route can return:

======  ===========================================================================
Status  When
======  ===========================================================================
400     Body is not a JSON object, or a field is invalid (message says which).
401     Not logged in.
404     Unknown ``/api/...`` path (``"Endpoint not found."``).
405     Wrong HTTP method (``"POST is not allowed on this endpoint."``).
413     Body over 16 KB.
415     Body is not JSON (wrong ``Content-Type``).
500     Unexpected server error (``"Internal server error."``; details never sent).
======  ===========================================================================

Logging in with curl
--------------------

curl examples below reuse a cookie jar created by logging in once:

.. code-block:: bash

    curl -c cookies.txt -d 'password=YOUR-PASSWORD' http://127.0.0.1:5055/login

Pages
-----

``GET /login``, ``POST /login``
    *Public.* :func:`server.login`. GET shows the form, or redirects to ``next`` if
    already logged in. POST takes form fields ``password`` and optional ``next``
    (a local path; anything else is replaced by ``/orders``).

    ======  ==============================================================
    302     Logged in; redirect to ``next`` (default ``/orders``).
    401     Wrong password (form shown again).
    429     5 wrong passwords from this IP in 15 minutes; locked out.
    ======  ==============================================================

    .. code-block:: bash

        curl -i -c cookies.txt -d 'password=YOUR-PASSWORD&next=/costs' http://127.0.0.1:5055/login

``POST /logout``
    *Login required.* :func:`server.logout`. Clears the session; 302 to ``/login``.
    POST only, so another site can't log the owner out with a link.

    .. code-block:: bash

        curl -i -b cookies.txt -X POST http://127.0.0.1:5055/logout

``GET /orders``
    *Login required.* :func:`server.orders_page`. The sales dashboard. Query
    parameters ``start`` and ``end`` (``YYYY-MM-DD``, inclusive, both optional;
    default: the last 90 days ending today).

    ======  ==============================================================
    200     Dashboard HTML.
    400     Malformed date, or ``start`` after ``end`` (page shows the error).
    ======  ==============================================================

    .. code-block:: bash

        curl -b cookies.txt 'http://127.0.0.1:5055/orders?start=2026-11-01&end=2026-11-30'

``GET /costs``
    *Login required.* :func:`server.costs_page`. The food-cost editor (HTML, 200).

    .. code-block:: bash

        curl -b cookies.txt http://127.0.0.1:5055/costs

``GET /competitors``
    *Login required.* :func:`server.competitors_page`. The competitor comparison:
    our price vs competitor min/median/max per dish, dishes priced high/low, dishes
    competitors sell that we don't, menu variety by category, data freshness and
    matches to review. Shows "No competitor data yet" until a file is uploaded. 200.

    .. code-block:: bash

        curl -b cookies.txt http://127.0.0.1:5055/competitors

``GET /competitors/upload``, ``POST /competitors/upload``
    *Login required.* :func:`server.competitors_upload`. GET shows the upload page.
    POST is ``multipart/form-data`` with fields ``kind`` (``competitors`` or
    ``matches``) and ``file`` (the CSV, UTF-8, up to 1 MB; the 16 KB limit doesn't
    apply here). The whole file is validated; nothing is saved unless it is all valid.
    Formats: :ref:`competitor-files`.

    ======  ==============================================================
    200     Saved (the page says how many rows) or the GET page.
    400     Missing ``kind``/``file``, not UTF-8, or invalid rows (every
            problem listed with its line number), or sample data while
            ``DEMO_MODE`` is off.
    413     File over 1 MB.
    ======  ==============================================================

    .. code-block:: bash

        curl -b cookies.txt -F kind=competitors -F file=@competitors.csv \
             http://127.0.0.1:5055/competitors/upload

``GET /competitors/download/<kind>``
    *Login required.* :func:`server.competitors_download`. The current
    ``competitors.csv`` (``kind=competitors``) or ``competitor_matches.csv``
    (``kind=matches``) as a download, to edit and re-upload. 404 if the kind is
    unknown or nothing was uploaded yet.

    .. code-block:: bash

        curl -b cookies.txt -OJ http://127.0.0.1:5055/competitors/download/competitors

``GET /``
    *Login required, demo.* :func:`server.home`. The demo POS page (200), or 302 to
    ``/orders`` when demo mode is off.

``GET /static/<path>``
    *Public.* Stylesheet and logo for the owner pages (``static/``).

JSON API
--------

``GET /api/menu``
    *Login required.* :func:`server.get_menu`. In-stock menu items sorted by category,
    then name. Prices in dollars.

    .. code-block:: bash

        curl -b cookies.txt http://127.0.0.1:5055/api/menu

    ``200`` (one item shown):

    .. code-block:: json

        [{"category": "Beverages", "name": "Madras Filter Coffee", "price": 3.49,
          "description": "Frothed milk with coffee decoction."}]

``POST /api/costs``
    *Login required.* :func:`server.save_costs`. Save food costs (database only; only
    the ``cost`` column changes). All-or-nothing.

    Request:

    .. code-block:: json

        {"costs": [{"name": "Tomato Soup", "cost": "1.53"},
                   {"name": "Mango Lassi", "cost": 0.9}]}

    ``cost`` is a string or number from 0 to 9999.99 with at most 2 decimals.

    ======  ==============================================================
    200     ``{"success": true, "saved": 2, "message": "Saved 2 costs."}``
    400     ``costs`` missing/empty/not a list, an entry without a ``name``, or
            invalid entries: ``{"success": false, "error": "Some costs are
            invalid; nothing was saved.", "problems": {"Tomato Soup": "can't be
            negative"}}``. Unknown items appear in ``problems`` as ``"is not on
            the menu"``.
    ======  ==============================================================

    .. code-block:: bash

        curl -b cookies.txt -H 'Content-Type: application/json' \
             -d '{"costs": [{"name": "Tomato Soup", "cost": "1.60"}]}' \
             http://127.0.0.1:5055/api/costs

``POST /api/checkout``
    *Login required, demo.* :func:`server.checkout`. Cart checkout with a simulated
    card payment. Walked through in :doc:`tutorial/life-of-an-order`.

    Request:

    .. code-block:: json

        {"items": [{"item_name": "Garlic Naan", "quantity": 2},
                   {"item_name": "Butter Chicken", "quantity": 1}],
         "card_number": "4242 4242 4242 4242"}

    * ``items``: 1 to 50 objects; ``item_name`` non-empty string (≤ 100 characters,
      case-insensitive match); ``quantity`` whole number 1-99. Repeated items are
      merged; the merged quantity must still be ≤ 99.
    * ``card_number``: string of 13-19 digits (spaces/dashes allowed) passing the
      :term:`Luhn check`. ``4000 0000 0000 0002`` is always declined.

    ======  ==============================================================
    201     Order saved (see below).
    400     Invalid items/quantity/card format.
    402     Card declined (``"Card was declined."``).
    403     Demo mode is off.
    404     An item isn't on the menu.
    409     An item is out of stock.
    ======  ==============================================================

    ``201``:

    .. code-block:: json

        {"success": true, "order_id": 6012, "total": 26.97, "card_last4": "4242",
         "message": "Order #6012 placed on card ending 4242!",
         "items": [{"item_name": "Garlic Naan", "quantity": 2, "unit_price": 4.99},
                   {"item_name": "Butter Chicken", "quantity": 1, "unit_price": 16.99}]}

    .. code-block:: bash

        curl -b cookies.txt -H 'Content-Type: application/json' \
             -d '{"items": [{"item_name": "Garlic Naan", "quantity": 2}], "card_number": "4242 4242 4242 4242"}' \
             http://127.0.0.1:5055/api/checkout

``POST /api/order``
    *Login required, demo.* :func:`server.place_order`. Legacy single-item order, kept
    for old clients. Same validation, errors and status codes as ``/api/checkout``.

    Request: ``{"item_name": "Masala Dosa", "card_number": "4242424242424242"}``

    ``201``:

    .. code-block:: json

        {"success": true, "message": "Order logged for Masala Dosa on card ending 4242!",
         "transaction_id": 6013, "order_id": 6013, "card_last4": "4242"}

    ``transaction_id`` is the old name for ``order_id``.

    .. code-block:: bash

        curl -b cookies.txt -H 'Content-Type: application/json' \
             -d '{"item_name": "Masala Dosa", "card_number": "4242424242424242"}' \
             http://127.0.0.1:5055/api/order
