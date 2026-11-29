:mod:`competitors` --- Competitor price comparison
==================================================

.. currentmodule:: competitors

**Source:** ``competitors.py``

**What it does and why.** The owner wants to know whether our prices are in line with
nearby Indian restaurants, which popular dishes we don't offer, and how our menu's
size compares. He checks competitors' menus himself and records them in a
spreadsheet; this module validates that spreadsheet, works out which competitor dish
is which of ours, and builds the comparison shown on the Competitors page.

Things to know:

* **No scraping, ever.** Nothing here makes a network request. ``source_url`` is a
  note of where a price was seen, and must be ``http(s)://`` so it is safe to show as
  a link.
* **Files, not the database.** Uploads are saved to :func:`competitor_dir`; each
  upload replaces the file and keeps the previous one as ``.prev.csv``.
* **Matching** (:func:`match_item`): manual override → exact name → fuzzy. Fuzzy
  matching uses Python's built-in ``difflib`` (no extra dependency) on normalized
  names, ignores word order, and refuses names whose numbers differ ("Paneer 65" vs
  "Paneer 555"). Anything accepted below an exact match is listed on the page for
  review, along with near misses that may need an override.
* **Prices:** only the latest check of each dish at each restaurant is used. A dish
  is "high" / "low" when ours is more than :data:`PRICE_BAND_PCT` % above / below the
  competitors' median, and a price is stale after :data:`STALE_DAYS` days.

File formats are in :ref:`competitor-files`.

.. rubric:: Module reference

.. automodule:: competitors
