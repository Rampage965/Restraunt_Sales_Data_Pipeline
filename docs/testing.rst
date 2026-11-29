Testing & CI
============

Running the tests
-----------------

.. code-block:: bash

    source .venv/bin/activate
    python -m pytest                 # whole suite, about 10 seconds
    python -m pytest tests/test_costs.py -k invalid   # one file / matching tests

No ``.env`` is needed. ``tests/conftest.py`` sets throwaway secrets and a temporary
``DATABASE`` **before** :mod:`server` or :mod:`pos_system` is imported (environment
variables win over ``.env``), and every test that touches data gets its own fresh
SQLite file through the ``db`` fixture. A test can never open the real database.

Fixtures (``tests/conftest.py``):

``db``
    A brand-new database with ``menu.json`` loaded; returns its path.
``client``
    A logged-out Flask test client on a fresh database.
``owner``
    The same client, already logged in as the owner.

What is covered
---------------

=========================  =================================================================
File                       Covers
=========================  =================================================================
``test_checkout.py``       Checkout prices from the database and merges lines; the legacy
                           ``/api/order``; every validation error and status code; JSON
                           errors for bad JSON, oversized bodies, unknown routes and wrong
                           methods; demo mode off blocks checkout; **a full card number is
                           never stored in any column** and never echoed; declined /
                           invalid cards leave nothing behind.
``test_auth.py``           Every registered route requires login (so new routes can't be
                           public by accident); redirects vs 401 JSON; wrong password;
                           lockout; open-redirect protection; logout.
``test_analytics.py``      The math on small hand-made DataFrames with known answers:
                           AOV, daily/weekly revenue (zero days, Monday weeks), item and
                           category margins (uncosted lines excluded), peak hours, z-scores
                           and every anomaly rule; the loaders and full report on a known
                           database; the dashboard renders.
``test_costs.py``          Cost editor: validation (negative, 3 decimals, text, exponents,
                           booleans, unknown items...), all-or-nothing saves, only the cost
                           column changes, ``menu.json`` is never written, and **edited
                           costs survive a menu reload / restart**.
``test_backup.py``         Dated backup is a readable copy; only the newest 14 are kept.
``test_site_build.py``     Launch build refuses while blockers remain; draft build works;
                           the menu page and schema.org data match ``menu.json``; images
                           with other extensions are found; hours merging.
``test_competitors.py``    CSV validation (spreadsheet formats, every bad-row case with line
                           numbers, limits), name matching (exact, fuzzy, numbers must
                           agree, overrides), min/median/max and the 10% band edges,
                           latest-price-only, the 60-day stale boundary, missing dishes,
                           variety, uploads (all-or-nothing, previous kept, size limit only
                           on this route, sample refused outside demo mode, safe links).
``test_docs.py``           Every route (method + path) is listed in :doc:`http-api`; every
                           module, class and function has a docstring; every module has a
                           library page.
=========================  =================================================================

Docstring examples (``>>>``) are also run as tests in CI (see below), so they can't
drift from the code.

Continuous integration
----------------------

GitHub Actions (``.github/workflows/tests.yml``) runs on every push to any branch and
on every pull request, with two jobs:

``pytest``
    Installs ``requirements-dev.txt`` and runs ``python -m pytest``.
``docs``
    Runs the docstring examples (``pytest --doctest-modules`` on the app and scripts)
    and builds this documentation with ``sphinx -W --keep-going``, so a broken
    cross-reference, a bad docstring or a missing page fails the build.

Publishing the docs
-------------------

``.github/workflows/docs-pages.yml`` rebuilds the docs (with ``-W``) on every push to
``main`` and publishes them to GitHub Pages at
https://rampage965.github.io/Restraunt_Sales_Data_Pipeline/. It can also be run by
hand from the Actions tab. One-time repo setting: *Settings → Pages → Build and
deployment → Source: GitHub Actions*.

Building the docs
-----------------

.. code-block:: bash

    python -m sphinx -W --keep-going -b html docs docs/_build/html
    open docs/_build/html/index.html

``docs/conf.py`` sets throwaway secrets and a temporary database before autodoc
imports the modules, exactly like the tests. ``docs/_build/`` is gitignored.
