"""Authentication, session and account security tests."""
from __future__ import annotations

from app.core.config import settings


def test_register_login_logout_flow(client):
    payload = {
        "full_name": "Ada Lovelace",
        "email": "Ada@Example.com",
        "password": "Analytic123",
        "confirm_password": "Analytic123",
    }
    response = client.post("/api/auth/register", json=payload)
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user"]["email"] == "ada@example.com"
    assert body["user"]["full_name"] == "Ada Lovelace"
    assert body["user"]["vault_configured"] is False
    assert body["access_token"]
    assert "password" not in str(body).lower() or "password" not in body["user"]
    assert response.cookies.get(settings.cookie_name)

    # Cookie session works for /me.
    me = client.get("/api/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "ada@example.com"

    # Duplicate registration (case-insensitive) is rejected.
    dup = client.post("/api/auth/register", json={**payload, "email": "ADA@example.com"})
    assert dup.status_code == 409
    assert "already exists" in dup.json()["detail"].lower()

    # Logout clears the cookie and invalidates existing tokens.
    old_token = body["access_token"]
    logout = client.post("/api/auth/logout")
    assert logout.status_code == 200
    assert not client.cookies.get(settings.cookie_name)
    assert client.get("/api/auth/me").status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {old_token}"}).status_code == 401

    # Wrong password vs correct password.
    assert client.post("/api/auth/login", json={"email": "ada@example.com", "password": "Wrong12345"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": "nobody@example.com", "password": "Wrong12345"}).status_code == 401
    login = client.post("/api/auth/login", json={"email": "ada@example.com", "password": "Analytic123"})
    assert login.status_code == 200
    fresh_token = login.json()["access_token"]
    assert fresh_token != old_token
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {fresh_token}"}).status_code == 200


def test_registration_validation(client):
    base = {
        "full_name": "Valid Name",
        "email": "valid@example.com",
        "password": "Password123",
        "confirm_password": "Password123",
    }
    cases = [
        {**base, "full_name": "A"},
        {**base, "email": "not-an-email"},
        {**base, "password": "short1", "confirm_password": "short1"},
        {**base, "password": "onlyletters", "confirm_password": "onlyletters"},
        {**base, "password": "12345678", "confirm_password": "12345678"},
        {**base, "confirm_password": "Password124"},
    ]
    for payload in cases:
        response = client.post("/api/auth/register", json=payload)
        assert response.status_code == 422, payload


def test_protected_endpoints_require_auth(client):
    checks = [
        ("get", "/api/auth/me"),
        ("get", "/api/dashboard/summary"),
        ("get", "/api/checklists"),
        ("get", "/api/converter/history"),
        ("get", "/api/converter/status/1"),
        ("get", "/api/converter/download/1"),
        ("get", "/api/vault/status"),
        ("get", "/api/files"),
        ("get", "/api/folders"),
    ]
    for method, url in checks:
        response = getattr(client, method)(url)
        assert response.status_code == 401, (url, response.status_code)
        assert "detail" in response.json()

    # Invalid / tampered token is rejected.
    bad = client.get("/api/auth/me", headers={"Authorization": "Bearer not.a.real.token"})
    assert bad.status_code == 401


def test_profile_update_and_change_password(client, alice):
    headers = alice["headers"]
    updated = client.put("/api/auth/profile", json={"full_name": "  Alice   Updated  "}, headers=headers)
    assert updated.status_code == 200
    assert updated.json()["full_name"] == "Alice Updated"

    short = client.put("/api/auth/profile", json={"full_name": "A"}, headers=headers)
    assert short.status_code == 422

    wrong = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "Nope12345", "new_password": "NewPassw0rd", "confirm_password": "NewPassw0rd"},
    )
    assert wrong.status_code == 400

    unchanged = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "Passw0rd123", "new_password": "Passw0rd123", "confirm_password": "Passw0rd123"},
    )
    assert unchanged.status_code == 422

    changed = client.post(
        "/api/auth/change-password",
        headers=headers,
        json={"current_password": "Passw0rd123", "new_password": "NewPassw0rd1", "confirm_password": "NewPassw0rd1"},
    )
    assert changed.status_code == 200
    new_token = changed.json()["access_token"]
    # Old token is invalidated by token_version bump; the new one works.
    assert client.get("/api/auth/me", headers=headers).status_code == 401
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {new_token}"}).status_code == 200
    # Old password no longer works, new one does.
    assert client.post("/api/auth/login", json={"email": alice["email"], "password": "Passw0rd123"}).status_code == 401
    assert client.post("/api/auth/login", json={"email": alice["email"], "password": "NewPassw0rd1"}).status_code == 200


def test_password_is_hashed_in_database(client):
    from sqlalchemy import select

    from app.database.session import SessionLocal
    from app.models.user import User

    client.post(
        "/api/auth/register",
        json={
            "full_name": "Hash Check",
            "email": "hash@example.com",
            "password": "SecretPass123",
            "confirm_password": "SecretPass123",
        },
    )
    db = SessionLocal()
    try:
        user = db.scalar(select(User).where(User.email == "hash@example.com"))
        assert user is not None
        assert user.password_hash.startswith("$argon2id$")
        assert "SecretPass123" not in user.password_hash
    finally:
        db.close()
