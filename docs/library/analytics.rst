:mod:`analytics` --- Sales metrics, anomalies and charts
========================================================

.. currentmodule:: analytics

**Source:** ``analytics.py``

**What it does and why.** Everything on the sales dashboard is computed here: revenue
by day and week, average order value, revenue and :term:`gross margin` by item and
category, busiest hours, and unusual orders. Only two functions read the database;
the rest take pandas DataFrames and return DataFrames or numbers. That split is why
the tests can check the math on a handful of hand-made rows.

Margins use each item's **current** cost from the ``menu`` table (edited on the Food
costs page), not the cost at the time of sale. Items with no cost are left out of
margin figures rather than counted as 100% margin.

Anomaly detection (:func:`detect_anomalies`) combines a statistical test, a
:term:`z-score` on the log of order totals, with simple rules (off hours, very large
orders, card bursts, very slow days). Every flag comes with a plain-English detail so
the owner can see why it was raised.

.. rubric:: Module reference

.. automodule:: analytics
