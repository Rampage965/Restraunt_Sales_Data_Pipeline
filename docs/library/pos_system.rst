:mod:`pos_system` --- Database, payments and terminal POS
=========================================================

.. currentmodule:: pos_system

**Source:** ``pos_system.py``

**What it does and why.** This module owns the SQLite database and the simulated card
processor. Keeping every order write and every card-handling line in one file makes it
easy to check the two things that matter most: money is always integer cents, and a
full card number never reaches the database, a file or a log. It also runs a small
terminal POS for testing without a browser (``python pos_system.py``).

Main entry points:

* :func:`setup_database` and :func:`load_menu_from_json`: run on every server start.
* :func:`checkout`: price → charge → save, used by the web API and the terminal.
  Walked through step by step in :doc:`/tutorial/life-of-an-order`.

Tables are described in :doc:`/data-model`; tokenization in :doc:`/security`.

.. rubric:: Module reference

.. automodule:: pos_system
