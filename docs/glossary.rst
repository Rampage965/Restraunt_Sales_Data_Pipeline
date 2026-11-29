Glossary
========

.. glossary::
   :sorted:

   AOV
   average order value
      Revenue divided by the number of orders. Shown on the dashboard
      (:func:`analytics.average_order_value`).

   anomaly
      An order or day that looks unusual enough for the owner to check: a very large
      total, an order outside opening hours, a card used many times in an hour, or a
      very slow day. See :func:`analytics.detect_anomalies`.

   cents
      All money in ``orders`` and ``order_items`` is stored as whole numbers of cents
      ($8.99 → 899). Floating-point dollars can't represent most prices exactly
      (``0.1 + 0.2 != 0.3``), so sums of thousands of orders would drift. Integer
      cents add up exactly. Converted with :func:`pos_system.to_cents`.

   CSRF
   cross-site request forgery
      Another website making the owner's browser send a request (with their login
      cookie) to this app. Blocked for POSTs by the ``SameSite=Lax`` cookie setting.

   DEMO_MODE
      Environment variable. ``1`` makes this a public demo copy with the ordering
      page, checkout and seed data; anything else is real use. See
      :doc:`configuration`.

   food cost
      What the ingredients of one plate cost. Set per item on the Food costs page;
      used for :term:`gross margin`.

   fuzzy matching
      Deciding two differently spelled names mean the same thing ("Chiken Tikka
      Masala" = "Chicken Tikka Masala") by how similar they are, scored 0-1. Used to
      match competitor dishes to ours (:func:`competitors.name_score`); a score of
      0.85 or more counts as a match. Overrides handle the cases it gets wrong.

   gross margin
      Revenue minus food cost, in dollars or as a percentage of revenue:
      ``(price - cost) / price``. Items with no cost on file are left out rather
      than counted as 100%. The cost editor colors margins green (65%+), amber
      (50-65%) or red (under 50%).

   HMAC
      Hash-based message authentication code. A hash (here SHA-256) computed with a
      secret key. Without the key nobody can compute or reverse it, even for guessable
      inputs like card numbers. See :doc:`security`.

   idempotent
      Safe to run more than once with the same result. Database setup, migrations,
      the menu load, backups on the same day and the day close-out are all
      idempotent, so restarting the server never duplicates or damages data.

   JSON-LD
      Structured data in a ``<script type="application/ld+json">`` tag that tells
      search engines the restaurant's address, hours and menu (schema.org).

   Luhn check
      A checksum built into every card number: double every second digit from the
      right (subtracting 9 if over 9), add everything, and a valid number totals a
      multiple of 10. Catches typos before a "charge" is attempted.
      See :func:`pos_system.luhn_check`.

   median
      The middle value when sorted. Used for "a normal day" in the low-volume-day
      rule because one terrible day can't drag it down the way it would an average.

   migration
      Code that upgrades an existing database to a newer schema without losing data
      (e.g. adding the ``cost`` column, copying legacy transactions into orders).

   open redirect
      A login page that redirects to any URL given in a parameter can be abused in
      phishing links. :func:`server.safe_next` only allows paths on this site.

   parameterized SQL
      Passing values to SQLite separately from the query text (``WHERE name = ?``),
      so a value can never be run as SQL. Prevents SQL injection.

   seed data
      Fake orders created by :mod:`seed_data` for demos and local testing, marked
      ``source='seed'``. Never allowed in the real database.

   session fixation
      An attack where someone plants a known session id before the victim logs in.
      Prevented by clearing the session at login.

   stale
      A competitor price checked more than 60 days ago. Still compared, but marked so
      the owner knows to re-check it.

   source
      Column on ``orders`` recording where an order came from (``web_cart``,
      ``web_single``, ``terminal``, ``seed``, ``legacy``).

   token
   tokenization
      Replacing a card number with a value (here an :term:`HMAC`) that identifies the
      card but can't be turned back into it.

   transaction
      A group of database writes that either all happen or none do. An order and its
      lines are saved in one transaction, so a crash can't leave half an order. (Also
      the name of the legacy ``transactions`` table.)

   WSGI
      The standard interface between Python web apps and web servers. PythonAnywhere
      loads ``server.app`` through a WSGI file.

   z-score
      How many standard deviations a value is from the mean. The dashboard computes
      it on the logarithm of order totals, because totals are skewed (many small
      orders, a few large ones); an order with z above 3 is flagged as
      ``high_total``. See :func:`analytics.add_z_scores`.
