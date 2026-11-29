:mod:`build_site` --- Build the public website
==============================================

.. currentmodule:: build_site

**Source:** ``scripts/build_site.py`` · **Run:** ``python scripts/build_site.py [--draft]``

**What it does and why.** The restaurant website is plain static HTML so it is fast,
free to host and has nothing to hack. This script generates it from two files the
owner can edit: ``site/config.json`` (hours, phone, photos, text) and ``menu.json``
(the same menu the POS uses, so prices never disagree). It also writes search-engine
files (sitemap, robots.txt, schema.org markup with opening hours and the menu).

The normal build refuses to run while anything is still a placeholder (example
emails, missing photos, unchecked ``launch_checks``), so an unfinished site can't be
published by mistake. ``--draft`` builds anyway for previewing, marked so search
engines ignore it. Every config field is listed in :doc:`/configuration`.

.. rubric:: Module reference

.. automodule:: build_site
