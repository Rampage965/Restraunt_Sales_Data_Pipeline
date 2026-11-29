:mod:`server` --- Flask web app
===============================

.. currentmodule:: server

**Source:** ``server.py``

**What it does and why.** This is the website the owner logs into. It turns HTTP
requests into calls to :mod:`pos_system` and :mod:`analytics` and renders the
templates. It is deliberately thin: validation and HTTP concerns live here, while
business logic (prices, payments, database) lives in :mod:`pos_system`, so the
terminal POS and the tests use exactly the same rules.

Things to know:

* **Everything needs the owner login** except ``/login`` and static files, enforced
  in one place (:func:`require_login`). A test requests every registered route logged
  out, so a new route can't be public by accident.
* **API errors are always JSON** with a proper status code, built by
  :func:`error_response`; the 404/405/413/500 handlers keep it that way.
* **Config is read at import time** and missing secrets stop the app immediately
  (:func:`require_env`).
* Route functions document their URL in the first line; the full API with request and
  response examples is in :doc:`/http-api`.

.. rubric:: Module reference

.. automodule:: server
