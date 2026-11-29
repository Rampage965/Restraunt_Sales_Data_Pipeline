:mod:`set_password` --- Set the owner password
==============================================

.. currentmodule:: set_password

**Source:** ``scripts/set_password.py`` · **Run:** ``python scripts/set_password.py``

**What it does and why.** The dashboard has exactly one login: the owner. This script
asks for the password (hidden, twice) and stores only a salted hash of it in ``.env``,
so the password itself is never written anywhere. It also creates the session signing
key (``SECRET_KEY``) the first time. See :doc:`/security`.

.. rubric:: Module reference

.. automodule:: set_password
