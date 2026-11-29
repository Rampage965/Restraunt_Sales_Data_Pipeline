"""Owner login: every page except /login needs it."""
import pytest

import server
from conftest import OWNER_PASSWORD

PROTECTED_PAGES = ["/", "/orders", "/costs", "/competitors", "/competitors/upload", "/orders?start=2026-01-01&end=2026-01-31"]
PROTECTED_API = [("GET", "/api/menu"), ("POST", "/api/costs"), ("POST", "/api/checkout"), ("POST", "/api/order")]


def test_every_route_is_protected_except_login_and_static(client):
    """Requests every registered route logged out, so a newly added route can't be
    public by accident."""
    assert server.PUBLIC_ENDPOINTS == {"login", "static"}
    checked = 0
    for rule in server.app.url_map.iter_rules():
        if rule.endpoint in server.PUBLIC_ENDPOINTS:
            continue
        for method in rule.methods & {"GET", "POST"}:
            r = client.open(rule.rule, method=method, json={})
            assert r.status_code in (302, 401), (method, rule.rule, r.status_code)
            checked += 1
    assert checked >= 6  # /, /orders, /logout, /api/menu, /api/order, /api/checkout


@pytest.mark.parametrize("path", PROTECTED_PAGES)
def test_pages_redirect_to_login(client, path):
    r = client.get(path)
    assert r.status_code == 302
    assert "/login?next=" in r.headers["Location"]


@pytest.mark.parametrize("method, path", PROTECTED_API)
def test_api_returns_401_json(client, method, path):
    r = client.open(path, method=method, json={})
    assert r.status_code == 401
    assert r.get_json() == {"success": False, "error": "Login required."}


def test_login_page_is_public(client):
    assert client.get("/login").status_code == 200


def test_wrong_password_is_rejected(client):
    r = client.post("/login", data={"password": "nope"})
    assert r.status_code == 401
    assert client.get("/orders").status_code == 302  # still logged out


def test_login_then_access_then_logout(client):
    r = client.post("/login", data={"password": OWNER_PASSWORD, "next": "/orders"})
    assert r.status_code == 302 and r.headers["Location"] == "/orders"
    assert client.get("/orders").status_code == 200
    assert client.get("/api/menu").status_code == 200

    assert client.get("/logout").status_code == 405  # GET can't log you out (link/img CSRF)
    assert client.post("/logout").status_code == 302
    assert client.get("/orders").status_code == 302


@pytest.mark.parametrize("next_url", ["//evil.example", "https://evil.example/x", "/\\evil.example"])
def test_login_never_redirects_off_site(client, next_url):
    r = client.post("/login", data={"password": OWNER_PASSWORD, "next": next_url})
    assert r.status_code == 302
    assert r.headers["Location"] == "/orders"


def test_lockout_after_repeated_failures(client):
    for _ in range(server.MAX_LOGIN_FAILURES):
        assert client.post("/login", data={"password": "nope"}).status_code == 401
    # Locked out: even the right password is refused for now.
    r = client.post("/login", data={"password": OWNER_PASSWORD})
    assert r.status_code == 429
    assert client.get("/orders").status_code == 302


def test_session_cookie_is_httponly(client):
    r = client.post("/login", data={"password": OWNER_PASSWORD})
    cookie = r.headers["Set-Cookie"]
    assert "HttpOnly" in cookie and "SameSite=Lax" in cookie
