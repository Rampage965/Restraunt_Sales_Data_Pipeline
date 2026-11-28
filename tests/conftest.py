"""Shared test setup.

server.py reads its config (secrets, password hash, database path) when it is
imported, and pos_system loads .env. So the test environment is set HERE, at the
top, before either module is imported. Environment variables that are already set
win over .env, so a developer's real .env and real database are never used.

Every test that touches the database gets its own fresh temp SQLite file
(the `db` fixture). No test ever opens pos_database.db or the owner's real DB.
"""
import os
import tempfile
from pathlib import Path

import pytest
from werkzeug.security import generate_password_hash

ROOT = Path(__file__).resolve().parent.parent
OWNER_PASSWORD = "correct horse battery staple"
CARD_SECRET = "test-secret-" + "x" * 40

# Where server.py's import-time setup_database() writes. Thrown away after the run.
_IMPORT_DB_DIR = tempfile.mkdtemp(prefix="rajni-tests-")
os.environ.update({
    "CARD_TOKEN_SECRET": CARD_SECRET,
    "SECRET_KEY": "test-session-key",
    "OWNER_PASSWORD_HASH": generate_password_hash(OWNER_PASSWORD),
    "DATABASE": os.path.join(_IMPORT_DB_DIR, "import.db"),  # absolute: never the project DB
    "DEMO_MODE": "1",
    "SECURE_COOKIES": "0",
    "FLASK_DEBUG": "0",
})

import pos_system as pos  # noqa: E402  (must come after the env setup above)
import server  # noqa: E402


@pytest.fixture
def db(tmp_path, monkeypatch):
    """A brand-new database with the menu loaded. Returns its path."""
    path = str(tmp_path / "test.db")
    monkeypatch.setattr(pos, "DB_NAME", path)  # get_db_connection() reads this each call
    pos.setup_database()
    pos.load_menu_from_json(str(ROOT / "menu.json"))
    # Belt and braces: fail loudly if anything ever points at a project DB file.
    assert Path(pos.DB_NAME).parent == tmp_path
    return path


@pytest.fixture
def client(db):
    """Logged-out test client on a fresh DB."""
    server.app.config["TESTING"] = True
    server.login_failures.clear()  # lockout state is in memory; don't leak between tests
    with server.app.test_client() as c:
        yield c


@pytest.fixture
def owner(client):
    """Test client already logged in as the owner."""
    r = client.post("/login", data={"password": OWNER_PASSWORD})
    assert r.status_code == 302
    return client


def pytest_sessionfinish(session, exitstatus):
    import shutil
    shutil.rmtree(_IMPORT_DB_DIR, ignore_errors=True)
