"""Sphinx configuration for the Rajni POS developer docs.

Build (from the project root):
    python -m sphinx -W --keep-going -b html docs docs/_build/html

autodoc imports the real modules, and importing server.py / pos_system.py creates a
database and needs secrets. So, like tests/conftest.py, throwaway values are set HERE
before anything is imported. Environment variables win over .env, so the docs build
never reads real secrets or touches a real database.
"""
import os
import sys
import tempfile
from datetime import date

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "scripts")]  # project modules + scripts/*.py

_DOCS_DB_DIR = tempfile.mkdtemp(prefix="rajni-docs-")
os.environ.update({
    "CARD_TOKEN_SECRET": "docs-build-only-" + "x" * 40,
    "SECRET_KEY": "docs-build-only",
    "OWNER_PASSWORD_HASH": "docs-build-only",
    "DATABASE": os.path.join(_DOCS_DB_DIR, "docs.db"),  # absolute: never the project DB
    "DEMO_MODE": "0",
})

project = "Rajni POS"
author = "Rajni POS developers"
copyright = f"{date.today().year}, {author}"
release = version = "1.0"

extensions = [
    "sphinx.ext.autodoc",
    "sphinx.ext.napoleon",   # Google-style docstrings
    "sphinx.ext.viewcode",   # [source] links next to every function
]

# Google style only; show each function in source order with private helpers (_name)
# included, because this is documentation for people working on the code.
napoleon_google_docstring = True
napoleon_numpy_docstring = False
autodoc_default_options = {
    "members": True,
    "private-members": True,
    "member-order": "bysource",
    "show-inheritance": True,
}
autodoc_preserve_defaults = True  # show "start=None", not a resolved object repr

html_theme = "python_docs_theme"  # the theme docs.python.org uses
html_theme_options = {
    # Used by the theme's mobile menu and favicon; the desktop header is overridden in
    # _templates/layout.html.
    "root_name": "Rajni POS",
    "root_url": "",
    "root_icon": "logo.svg",
    "root_icon_alt_text": "Rajni POS",
    "root_include_title": False,
}
templates_path = ["_templates"]
html_title = f"{project} {release} documentation"
html_short_title = project
html_static_path = ["_static"]
html_css_files = ["custom.css"]
html_sidebars = {"**": ["localtoc.html", "relations.html", "searchbox.html"]}
html_show_sourcelink = False

exclude_patterns = ["_build"]
