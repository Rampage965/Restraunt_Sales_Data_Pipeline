Security
========

The dashboard holds a real restaurant's sales history and sits on the public
internet. This page explains what protects it and why each choice was made.

Payments are simulated
----------------------

Real payments never touch this code. They stay on the restaurant's card terminal and
existing online-ordering site, which are PCI-compliant services. The checkout here is
a simulator for the demo copy and is disabled unless ``DEMO_MODE=1``
(:func:`server.demo_only`). That removes the biggest risk entirely.

Card tokenization
-----------------

Even simulated card numbers are handled as if they were real:

1. :func:`pos_system.normalize_card_number` validates format and the
   :term:`Luhn check`.
2. :func:`pos_system.tokenize_card` computes ``HMAC-SHA256(CARD_TOKEN_SECRET,
   number)``, a :term:`token`.
3. Only the token and the last 4 digits are stored (``orders.card_token``,
   ``orders.card_last4``).

**Why HMAC and not a plain hash.** Card numbers are guessable: a known bank prefix, a
Luhn check digit and few unknown digits. Anyone holding a plain SHA-256 of a card
number could hash every possible number until one matches. HMAC mixes in a secret
key, so without ``CARD_TOKEN_SECRET`` the tokens are useless to an attacker, while the
same card still gets the same token (so repeat customers and card bursts can be
detected). The original version used unkeyed SHA-256; those values were erased by a
migration (:func:`pos_system._migrate_transactions_table`).

What is never stored
--------------------

* **Full card numbers.** They exist only inside one call to
  :func:`pos_system.process_payment`, are never logged, and the terminal reads them
  with ``getpass`` so they don't stay on screen. A test checks that no full number
  appears anywhere in the database file.
* **Expiry dates and CVCs.** Never collected.
* **Customer names, phone numbers, emails or addresses.** Never collected.
* **The owner's password.** Only a salted scrypt hash (``OWNER_PASSWORD_HASH``).

Owner login
-----------

There is exactly one account, the owner, with no sign-up or password reset.

* **Password hashing.** :mod:`set_password` stores a salted scrypt hash
  (Werkzeug ``generate_password_hash``); login uses ``check_password_hash``.
* **Everything is protected by default.** :func:`server.require_login` runs before
  every request; only ``/login`` and static files are public. A test requests every
  registered route logged out, so a new route can't be accidentally public.
* **Brute force.** 5 wrong passwords from one IP lock it out for 15 minutes (429).
* **Session cookie.** Signed with ``SECRET_KEY``; ``HttpOnly`` (JavaScript can't read
  it); ``SameSite=Lax`` (other sites can't make logged-in POSTs, a basic
  :term:`CSRF` guard); ``Secure`` when ``SECURE_COOKIES=1``; expires after 12 hours.
* **Session fixation.** The session is cleared and re-created at login
  (:term:`session fixation`).
* **Open redirects.** The ``next`` parameter must be a local path
  (:func:`server.safe_next`), so a crafted login link can't bounce the owner to
  another site.
* **Logout is POST only**, so an image or link on another page can't log the owner out.

Input handling
--------------

* **SQL injection.** Every query uses :term:`parameterized SQL` (``?`` placeholders).
* **Validation.** API inputs are type- and range-checked (strings vs numbers, ``True``
  not accepted as 1, quantities 1-99, costs 0-9999.99 with 2 decimals). Prices always
  come from the database, never from the client.
* **Request size.** Bodies over 16 KB are rejected (413).
* **XSS.** Jinja2 escapes all template output; page JavaScript builds the cart with
  ``textContent``, never ``innerHTML`` with user data.
* **Errors.** API errors are JSON with safe messages; exception details are never
  sent to the client (500 handler). Flask's debugger is off unless ``FLASK_DEBUG=1``.

Competitor data
---------------

* **No scraping.** The app never fetches competitors' websites. The owner records
  prices by hand; ``source_url`` is only a note and is never requested.
* **Safe links.** ``source_url`` must start with ``http://`` or ``https://`` (a
  ``javascript:`` link would run code when clicked), is HTML-escaped, and opens with
  ``rel="noopener noreferrer nofollow"``.
* **Upload limits.** Only the competitor upload accepts up to 1 MB (set per request);
  every other route keeps the 16 KB limit. At most 5,000 rows. Files are validated
  completely before anything is saved, and written atomically.
* **Sample data can't reach the real dashboard.** Restaurant names containing "FAKE"
  are refused unless ``DEMO_MODE=1``.

Data safety
-----------

* **Real and demo data are separate.** ``DATABASE`` points the real app at its own
  file; the seed script refuses to run unless ``DEMO_MODE=1`` and marks every row
  ``source='seed'``.
* **Nothing deletes sales.** The day close-out archives to JSON without deleting;
  migrations copy rather than drop.
* **Backups.** :mod:`backup_db` keeps 14 daily copies. Backups, ``.env``, databases
  and ledgers are all gitignored.
* **Tests never touch real data.** They use throwaway secrets and temporary
  databases (see :doc:`testing`); so does this documentation build.
