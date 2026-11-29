:mod:`seed_data` --- Demo order generator
=========================================

.. currentmodule:: seed_data

**Source:** ``scripts/seed_data.py`` · **Run:** ``python scripts/seed_data.py [--days N] [--orders-per-day N] [--seed N] [--reset]``

**What it does and why.** A dashboard with no data shows nothing, and the owner's real
sales must never be used for demos or tests. This script fills a **demo** database
with realistic fake orders: lunch and dinner rushes, busy weekends, popular and
rarely-ordered dishes, and four deliberate anomalies that the detector should catch.

It refuses to run unless ``DEMO_MODE=1``. Every row is marked ``source='seed'`` so it
can be told apart from (and never mixed with) real sales, and the same ``--seed``
always produces the same orders.

.. rubric:: Module reference

.. automodule:: seed_data
