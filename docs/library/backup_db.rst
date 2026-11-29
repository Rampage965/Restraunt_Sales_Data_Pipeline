:mod:`backup_db` --- Daily database backup
==========================================

.. currentmodule:: backup_db

**Source:** ``scripts/backup_db.py`` · **Run:** ``python scripts/backup_db.py``

**What it does and why.** All sales history lives in one SQLite file, so losing it
means losing everything. This script saves a dated copy to ``backups/`` and keeps the
last 14 days. On PythonAnywhere it runs as a daily scheduled task (see the README).
It uses SQLite's backup API, so the copy is consistent even while the dashboard is
being used. ``backups/`` is gitignored because it contains sales data.

.. rubric:: Module reference

.. automodule:: backup_db
