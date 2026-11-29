"""Keeps the developer docs in step with the code (CLAUDE.md: every phase updates them).

* Every Flask route is listed in docs/http-api.rst.
* Every module, class and function (including private and nested ones) has a docstring.
* Every module has its own page in docs/library/.
"""
import ast
import re

import pytest

import server
from conftest import ROOT

DOCUMENTED_MODULES = ["pos_system.py", "server.py", "analytics.py", "competitors.py", "scripts/build_site.py",
                      "scripts/seed_data.py", "scripts/set_password.py", "scripts/backup_db.py"]


def test_every_route_is_in_http_api_docs():
    """Each method + path must appear as ``METHOD /path`` (e.g. ``POST /api/costs``)."""
    page = (ROOT / "docs" / "http-api.rst").read_text()
    for rule in server.app.url_map.iter_rules():
        # Flask's /static/<path:filename> is written /static/<path> in the docs.
        path = re.sub(r"<(\w+):\w+>", r"<\1>", rule.rule)
        for method in sorted(rule.methods & {"GET", "POST"}):
            assert f"``{method} {path}``" in page, f"{method} {path} missing from docs/http-api.rst"


@pytest.mark.parametrize("path", DOCUMENTED_MODULES)
def test_everything_has_a_docstring(path):
    tree = ast.parse((ROOT / path).read_text())
    missing = [] if ast.get_docstring(tree) else ["<module>"]
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and not ast.get_docstring(node):
            missing.append(f"{node.name} (line {node.lineno})")
    assert not missing, f"{path}: add Google-style docstrings to {missing}"


@pytest.mark.parametrize("path", DOCUMENTED_MODULES)
def test_every_module_has_a_library_page(path):
    module = path.rsplit("/", 1)[-1].removesuffix(".py")
    page = ROOT / "docs" / "library" / f"{module}.rst"
    assert page.exists() and f".. automodule:: {module}" in page.read_text()
