"""Dashboard statistics, activity feed, security headers and rate limiting."""
from __future__ import annotations

import uuid

from app.core.config import settings
from app.core.rate_limit import limiter
from tests.conftest import upload_and_convert


def test_dashboard_empty_state(client, alice):
    response = client.get("/api/dashboard/summary", headers=alice["headers"])
    assert response.status_code == 200
    data = response.json()
    assert data["user"]["email"] == alice["email"]
    assert data["stats"] == {
        "documents_converted": 0,
        "conversions_failed": 0,
        "checklists": 0,
        "tasks_pending": 0,
        "tasks_completed": 0,
        "stored_files": 0,
        "storage_bytes": 0,
    }
    assert data["recent_activity"] == []
    assert data["recent_documents"] == []


def test_dashboard_reflects_real_activity(client, alice, image_text_file, pdf_text_file, sample_grammar_check):
    headers = alice["headers"]

    # One completed conversion (PNG -> JPG, no heavy engines) and one real failed conversion.
    _, ok = upload_and_convert(client, headers, image_text_file, "jpg")
    assert ok.json()["status"] == "completed", ok.text
    _, failed = upload_and_convert(client, headers, pdf_text_file, "xlsx")
    assert failed.json()["status"] == "failed"

    # Checklist with one completed and one pending task.
    checklist = client.post("/api/checklists", headers=headers, json={"title": "Dashboard checklist"}).json()
    task1 = client.post(f"/api/checklists/{checklist['id']}/tasks", headers=headers, json={"title": "Done task"}).json()["tasks"][0]
    client.post(f"/api/checklists/{checklist['id']}/tasks", headers=headers, json={"title": "Pending task"})
    client.put(f"/api/tasks/{task1['id']}", headers=headers, json={"is_completed": True})

    # Encrypted stored file.
    assert client.post(
        "/api/vault/setup",
        headers=headers,
        json={"password": "VaultPass123", "confirm_password": "VaultPass123"},
    ).status_code == 201
    stored_content = b"dashboard storage bytes"
    stored = client.post(
        "/api/files",
        headers=headers,
        files={"file": ("dash.txt", stored_content, "text/plain")},
    )
    assert stored.status_code == 201, stored.text

    data = client.get("/api/dashboard/summary", headers=headers).json()
    stats = data["stats"]
    assert stats["documents_converted"] == 1
    assert stats["conversions_failed"] == 1
    assert stats["checklists"] == 1
    assert stats["tasks_completed"] == 1
    assert stats["tasks_pending"] == 1
    assert stats["stored_files"] == 1
    assert stats["storage_bytes"] == len(stored_content)

    kinds = {item["kind"] for item in data["recent_activity"]}
    assert kinds == {"conversion", "checklist", "file"}
    # Most recent first.
    timestamps = [item["timestamp"] for item in data["recent_activity"]]
    assert timestamps == sorted(timestamps, reverse=True)
    conversion_titles = {item["title"] for item in data["recent_activity"] if item["kind"] == "conversion"}
    assert "status_report.png" in conversion_titles and "project_brief.pdf" in conversion_titles

    docs = data["recent_documents"]
    assert len(docs) == 2
    completed_doc = next(d for d in docs if d["status"] == "completed")
    assert completed_doc["output_format"] == "jpg"
    assert completed_doc["download_url"] == f"/api/converter/download/{completed_doc['id']}"
    failed_doc = next(d for d in docs if d["status"] == "failed")
    assert failed_doc["download_url"] is None
    assert failed_doc["error_message"]

    # Another user sees a completely empty dashboard (strict isolation).
    other = client.post(
        "/api/auth/register",
        json={
            "full_name": "Other User",
            "email": "other@example.com",
            "password": "OtherPass123",
            "confirm_password": "OtherPass123",
        },
    ).json()
    other_headers = {"Authorization": f"Bearer {other['access_token']}"}
    other_summary = client.get("/api/dashboard/summary", headers=other_headers).json()
    assert other_summary["stats"]["documents_converted"] == 0
    assert other_summary["stats"]["checklists"] == 0
    assert other_summary["stats"]["stored_files"] == 0
    assert other_summary["recent_activity"] == []
    assert other_summary["recent_documents"] == []


def test_health_and_security_headers(client):
    health = client.get("/api/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "ok" and body["database"] is True
    assert health.headers["x-content-type-options"] == "nosniff"
    assert health.headers["x-frame-options"] == "DENY"
    assert health.headers["referrer-policy"] == "no-referrer"
    assert health.headers["cache-control"] == "no-store"

    missing = client.get("/api/does-not-exist")
    assert missing.status_code == 404
    assert set(missing.json().keys()) == {"detail"}

    invalid = client.post("/api/auth/register", json={"full_name": "X", "email": "bad", "password": "short"})
    assert invalid.status_code == 422
    text = invalid.text
    assert "Traceback" not in text and "backend" not in text.lower() and "File \"" not in text


def test_login_rate_limiting(client, monkeypatch, alice):
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    limiter.reset()
    try:
        statuses = []
        for index in range(16):
            response = client.post(
                "/api/auth/login",
                json={"email": alice["email"], "password": f"WrongPass{index}"},
            )
            statuses.append(response.status_code)
        assert statuses[:15] == [401] * 15
        assert statuses[15] == 429
        last = response
        assert "too many requests" in last.json()["detail"].lower()
        assert int(last.headers["retry-after"]) >= 1
    finally:
        limiter.reset()


def test_vault_unlock_rate_limiting(client, monkeypatch, alice):
    headers = alice["headers"]
    assert client.post(
        "/api/vault/setup",
        headers=headers,
        json={"password": "VaultPass123", "confirm_password": "VaultPass123"},
    ).status_code == 201
    client.post("/api/vault/lock", headers=headers)
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    limiter.reset()
    try:
        statuses = [
            client.post("/api/vault/unlock", headers=headers, json={"password": f"WrongPass{i}"}).status_code
            for i in range(11)
        ]
        assert statuses[:10] == [401] * 10
        assert statuses[10] == 429
        # Even the right password is throttled while the window is exhausted.
        blocked = client.post("/api/vault/unlock", headers=headers, json={"password": "VaultPass123"})
        assert blocked.status_code == 429
    finally:
        limiter.reset()


def test_generic_error_does_not_leak_internals(client, alice, monkeypatch):
    """Unexpected exceptions must produce a sanitized 500 response."""
    from fastapi.testclient import TestClient

    from app.main import create_app
    from app.api import dashboard as dashboard_api

    def explode(*args, **kwargs):
        raise RuntimeError("secret internal path C:\\Users\\secret\\db and password=hunter2")

    app = create_app()
    for route in app.routes:
        if getattr(route, "path", "") == "/api/dashboard/summary" and "GET" in getattr(route, "methods", set()):
            route.endpoint = explode
            route.dependant.call = explode
    with TestClient(app, raise_server_exceptions=False) as failing_client:
        response = failing_client.get("/api/dashboard/summary", headers=alice["headers"])
    assert response.status_code == 500
    detail = response.json()["detail"].lower()
    assert "unexpected server error" in detail
    assert "secret" not in detail and "hunter2" not in detail and "c:\\" not in detail
    _ = dashboard_api, uuid
