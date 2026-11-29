Run everything locally
======================

You need Python 3.13 and git. All commands run from the project root.

1. Install
----------

.. code-block:: bash

    git clone https://github.com/Rampage965/Restraunt_Sales_Data_Pipeline.git
    cd Restraunt_Sales_Data_Pipeline
    python3.13 -m venv .venv
    source .venv/bin/activate
    pip install -r requirements-dev.txt     # app + pytest + Sphinx

Always use the project's ``.venv`` (not conda or the system Python).

2. Configure
------------

.. code-block:: bash

    cp .env.example .env
    python -c "import secrets; print(secrets.token_hex(32))"

Paste the printed value into ``CARD_TOKEN_SECRET`` in ``.env``. For a local demo also
set ``DEMO_MODE=1``. Then set the owner password; this writes ``SECRET_KEY`` and
``OWNER_PASSWORD_HASH`` to ``.env`` (only the hash, never the password):

.. code-block:: bash

    python scripts/set_password.py

Every variable is described in :doc:`/configuration`.

3. Add demo data (optional)
---------------------------

With ``DEMO_MODE=1``:

.. code-block:: bash

    python scripts/seed_data.py             # ~90 days ending yesterday

It prints how many orders it created and the dates of the four deliberate anomalies.
Run it again with ``--reset`` to replace the seed data.

4. Start the dashboard
----------------------

.. code-block:: bash

    python server.py

Open http://127.0.0.1:5055 (``PORT`` in ``.env``) and log in with your password.

* **Sales** (``/orders``): the dashboard. Try the 7/30/90 day buttons.
* **Food costs** (``/costs``): change a cost and watch the margin update.
* **POS** (``/``, demo mode only): add items to the cart and check out with
  ``4242 4242 4242 4242`` (approved) or ``4000 0000 0000 0002`` (declined). There is
  no expiry date or CVC: the simulator only checks the number.

The terminal POS works too: ``python pos_system.py``.

5. Build the website
--------------------

.. code-block:: bash

    python scripts/build_site.py --draft    # preview build, lists launch blockers
    open site/public/index.html

6. Run the tests
----------------

.. code-block:: bash

    python -m pytest

Tests use throwaway secrets and temporary databases; they never read ``.env`` or
touch your database. See :doc:`/testing`.

7. Build these docs
-------------------

.. code-block:: bash

    python -m sphinx -W --keep-going -b html docs docs/_build/html
    open docs/_build/html/index.html        # macOS; on Linux use xdg-open

``-W`` turns every warning into an error, the same as CI. The published copy is at
https://rampage965.github.io/Restraunt_Sales_Data_Pipeline/.
