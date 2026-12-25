"""Encrypted Secure Storage tests: vault lifecycle, AES-256-GCM blobs, folders and isolation."""
from __future__ import annotations

import io
import secrets

from app.core.config import settings


def _setup_vault(client, headers, password="VaultPass123", minutes=10):
    return client.post(
        "/api/vault/setup",
        headers=headers,
        json={"password": password, "confirm_password": password, "auto_lock_minutes": minutes},
    )


def _upload(client, headers, name: str, content: bytes, mime="text/plain", folder_id=None):
    data = {"folder_id": str(folder_id)} if folder_id is not None else {}
    return client.post(
        "/api/files",
        headers=headers,
        data=data,
        files={"file": (name, content, mime)},
    )


def test_vault_setup_status_unlock_lock(client, alice):
    headers = alice["headers"]
    status = client.get("/api/vault/status", headers=headers).json()
    assert status["configured"] is False and status["unlocked"] is False

    # Storage endpoints refuse access before the vault exists.
    assert client.get("/api/files", headers=headers).status_code == 409
    assert _upload(client, headers, "note.txt", b"hello").status_code == 409
    assert client.post("/api/vault/lock", headers=headers).status_code == 200

    # Invalid setup payloads.
    mismatch = client.post(
        "/api/vault/setup",
        headers=headers,
        json={"password": "VaultPass123", "confirm_password": "VaultPass124"},
    )
    assert mismatch.status_code == 422
    weak = client.post(
        "/api/vault/setup",
        headers=headers,
        json={"password": "password", "confirm_password": "password"},
    )
    assert weak.status_code == 422

    created = _setup_vault(client, headers)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["configured"] is True and body["unlocked"] is True
    assert body["auto_lock_minutes"] == 10
    assert body["encryption_algorithm"] == "AES-256-GCM"
    assert body["kdf"] == "Argon2id"
    assert body["expires_at"]

    # Setting up twice is refused.
    assert _setup_vault(client, headers).status_code == 409

    # Vault password is not stored in plaintext anywhere.
    from sqlalchemy import select

    from app.database.session import SessionLocal
    from app.models.storage import VaultSettings

    db = SessionLocal()
    try:
        row = db.scalar(select(VaultSettings).where(VaultSettings.user_id == alice["user"]["id"]))
        assert row is not None
        assert "VaultPass123" not in row.password_verifier
        assert row.password_verifier.startswith("$argon2id$")
        assert len(row.kdf_salt) >= 16
    finally:
        db.close()

    # Persisted status.
    status = client.get("/api/vault/status", headers=headers).json()
    assert status["configured"] is True and status["unlocked"] is True

    locked = client.post("/api/vault/lock", headers=headers).json()
    assert locked["configured"] is True and locked["unlocked"] is False
    assert client.get("/api/files", headers=headers).status_code == 423
    assert _upload(client, headers, "note.txt", b"hello").status_code == 423
    # Auto-lock settings cannot be changed while locked.
    assert client.put("/api/vault/settings", headers=headers, json={"auto_lock_minutes": 5}).status_code == 423

    # Wrong password is rejected without unlocking.
    wrong = client.post("/api/vault/unlock", headers=headers, json={"password": "WrongPass123"})
    assert wrong.status_code == 401
    assert "incorrect" in wrong.json()["detail"].lower()
    assert client.get("/api/vault/status", headers=headers).json()["unlocked"] is False

    unlocked = client.post("/api/vault/unlock", headers=headers, json={"password": "VaultPass123"})
    assert unlocked.status_code == 200
    assert unlocked.json()["unlocked"] is True

    changed = client.put("/api/vault/settings", headers=headers, json={"auto_lock_minutes": 25})
    assert changed.status_code == 200
    assert changed.json()["auto_lock_minutes"] == 25
    assert client.put("/api/vault/settings", headers=headers, json={"auto_lock_minutes": 0}).status_code == 422
    assert client.put("/api/vault/settings", headers=headers, json={"auto_lock_minutes": 500}).status_code == 422


def test_encrypted_upload_download_rename_move_search_and_delete(client, alice):
    headers = alice["headers"]
    assert _setup_vault(client, headers).status_code == 201
    uid = alice["user"]["id"]

    # Folders.
    reports = client.post("/api/folders", headers=headers, json={"folder_name": "Reports"})
    assert reports.status_code == 201, reports.text
    folder_id = reports.json()["id"]
    child = client.post(
        "/api/folders", headers=headers, json={"folder_name": "2026", "parent_folder_id": folder_id}
    )
    assert child.status_code == 201
    child_id = child.json()["id"]
    assert (
        client.post("/api/folders", headers=headers, json={"folder_name": "reports"}).status_code == 409
    ), "duplicate folder names in the same parent must be rejected"
    assert client.post("/api/folders", headers=headers, json={"folder_name": "Bad/Name"}).status_code == 422
    assert (
        client.post("/api/folders", headers=headers, json={"folder_name": "X", "parent_folder_id": 99999}).status_code
        == 404
    )

    # Upload a file into Reports.
    content = ("Confidential quarterly notes. " * 40 + "\n").encode("utf-8")
    uploaded = _upload(client, headers, "notes.txt", content, folder_id=folder_id)
    assert uploaded.status_code == 201, uploaded.text
    first = uploaded.json()
    assert first["original_filename"] == "notes.txt"
    assert first["file_format"] == "txt"
    assert first["encrypted"] is True
    assert first["folder_id"] == folder_id
    assert first["file_size"] == len(content)

    # Same name again in the same folder is de-duplicated automatically.
    second = _upload(client, headers, "notes.txt", b"second file", folder_id=folder_id).json()
    assert second["original_filename"] == "notes (1).txt"

    # Blob on disk is AES-GCM encrypted, unreadable and carries the SRV1 magic header.
    from sqlalchemy import select

    from app.database.session import SessionLocal
    from app.models.storage import StoredFile

    db = SessionLocal()
    try:
        rows = list(db.scalars(select(StoredFile).where(StoredFile.user_id == uid)).all())
        assert len(rows) == 2
        first_row = next(r for r in rows if r.original_filename == "notes.txt")
        assert first_row.stored_filename.startswith(f"{uid}/") and first_row.stored_filename.endswith(".enc")
        blob_path = settings.vault_dir / first_row.stored_filename
        blob = blob_path.read_bytes()
        assert blob[:4] == b"SRV1"
        assert content not in blob
        assert b"Confidential quarterly notes" not in blob
        assert len(blob) == len(content) + 4 + 12 + 16  # magic + nonce + ciphertext + GCM tag
        # Stored outside any public directory and not under the original filename.
        assert not (settings.vault_dir / "notes.txt").exists()
        assert first_row.encryption_metadata["algorithm"] == "AES-256-GCM"
        # Two uploads use different nonces, so identical plaintext yields different blobs.
        third = _upload(client, headers, "copy.txt", content, folder_id=folder_id)
        assert third.status_code == 201
        third_row = db.scalar(select(StoredFile).where(StoredFile.id == third.json()["id"]))
        db.refresh(third_row)
        assert (settings.vault_dir / third_row.stored_filename).read_bytes()[4:16] != blob[4:16]
    finally:
        db.close()

    # Download returns the exact original bytes (decrypted in memory) with safe headers.
    download = client.get(first["download_url"], headers=headers)
    assert download.status_code == 200
    assert download.content == content
    assert "attachment" in download.headers["content-disposition"]
    assert "notes.txt" in download.headers["content-disposition"]
    assert download.headers["cache-control"] == "no-store"

    # Listing: root shows only the folder; Reports shows files + child folder.
    root = client.get("/api/files", headers=headers).json()
    assert root["folder_id"] is None
    assert root["files"] == []
    assert [f["folder_name"] for f in root["folders"]] == ["Reports"]
    assert [b["folder_name"] for b in root["breadcrumbs"]] == ["All Files"]

    in_reports = client.get("/api/files", headers=headers, params={"folder_id": folder_id}).json()
    assert in_reports["total_files"] == 3
    assert [f["folder_name"] for f in in_reports["folders"]] == ["2026"]
    assert [b["id"] for b in in_reports["breadcrumbs"]] == [None, folder_id]
    assert {f["original_filename"] for f in in_reports["files"]} == {"notes.txt", "notes (1).txt", "copy.txt"}

    # Sorting.
    by_name = client.get(
        "/api/files", headers=headers, params={"folder_id": folder_id, "sort": "name", "order": "asc"}
    ).json()
    assert [f["original_filename"] for f in by_name["files"]] == ["copy.txt", "notes (1).txt", "notes.txt"]
    by_size = client.get(
        "/api/files", headers=headers, params={"folder_id": folder_id, "sort": "size", "order": "desc"}
    ).json()
    sizes = [f["file_size"] for f in by_size["files"]]
    assert sizes == sorted(sizes, reverse=True)
    assert sizes[0] == len(content) and sizes[-1] == len(b"second file")

    # Search spans all folders.
    for folder_target, name in [(None, "root_plan.txt"), (folder_id, "quarterly_plan.txt"), (child_id, "nested_plan.txt")]:
        assert _upload(client, headers, name, b"plan data", folder_id=folder_target).status_code == 201
    found = client.get("/api/files", headers=headers, params={"search": "PLAN"}).json()
    assert found["total_files"] == 3
    assert {f["original_filename"] for f in found["files"]} == {"root_plan.txt", "quarterly_plan.txt", "nested_plan.txt"}
    assert found["folders"] == []

    # Rename (must keep a matching extension) and move.
    renamed = client.put(f"/api/files/{first['id']}", headers=headers, json={"original_filename": "renamed_notes.txt"})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["original_filename"] == "renamed_notes.txt"
    bad_ext = client.put(f"/api/files/{first['id']}", headers=headers, json={"original_filename": "renamed_notes.pdf"})
    assert bad_ext.status_code == 400
    conflict = client.put(
        f"/api/files/{first['id']}", headers=headers, json={"original_filename": "notes (1).txt"}
    )
    assert conflict.status_code == 409

    moved = client.put(f"/api/files/{first['id']}", headers=headers, json={"folder_id": child_id})
    assert moved.status_code == 200 and moved.json()["folder_id"] == child_id
    in_child = client.get(
        "/api/files", headers=headers, params={"folder_id": child_id, "sort": "name", "order": "asc"}
    ).json()
    assert [f["original_filename"] for f in in_child["files"]] == ["nested_plan.txt", "renamed_notes.txt"]
    assert client.get(first["download_url"], headers=headers).content == content

    # Folder rename.
    renamed_folder = client.put(f"/api/folders/{folder_id}", headers=headers, json={"folder_name": "Finance Reports"})
    assert renamed_folder.status_code == 200 and renamed_folder.json()["folder_name"] == "Finance Reports"
    crumbs = client.get("/api/files", headers=headers, params={"folder_id": child_id}).json()["breadcrumbs"]
    assert [b["folder_name"] for b in crumbs] == ["All Files", "Finance Reports", "2026"]

    # Delete a file: metadata gone, blob gone.
    assert client.delete(f"/api/files/{second['id']}", headers=headers).status_code == 200
    assert client.get(second["download_url"], headers=headers).status_code == 404
    assert client.delete(f"/api/files/{second['id']}", headers=headers).status_code == 404

    # Delete folder recursively removes children and blobs.
    db = SessionLocal()
    try:
        child_blob_names = [
            r.stored_filename
            for r in db.scalars(select(StoredFile).where(StoredFile.user_id == uid, StoredFile.folder_id == child_id)).all()
        ]
    finally:
        db.close()
    assert len(child_blob_names) == 2
    deleted = client.delete(f"/api/folders/{folder_id}", headers=headers)
    assert deleted.status_code == 200 and deleted.json()["deleted_files"] == 4
    for name in child_blob_names:
        assert not (settings.vault_dir / name).exists()
    remaining = client.get("/api/files", headers=headers).json()
    assert remaining["total_files"] == 1 and remaining["folders"] == []
    assert client.get(f"/api/files/{first['id']}", headers=headers).status_code == 404


def test_invalid_storage_uploads_are_rejected(client, alice):
    headers = alice["headers"]
    assert _setup_vault(client, headers).status_code == 201
    bad = _upload(client, headers, "malware.exe", b"MZ\x90\x00not allowed")
    assert bad.status_code == 400
    spoof = _upload(client, headers, "fake.txt", b"\x89PNG\r\n\x1a\n" + b"\x00" * 64, mime="text/plain")
    assert spoof.status_code == 400
    empty = _upload(client, headers, "empty.txt", b"")
    assert empty.status_code == 400
    # Nothing was stored by the rejected attempts.
    listing = client.get("/api/files", headers=headers).json()
    assert listing["total_files"] == 0


def test_auto_lock_after_inactivity(client, alice):
    from app.database.session import SessionLocal
    from app.storage import vault as vault_module

    headers = alice["headers"]
    assert _setup_vault(client, headers, minutes=1).status_code == 201
    uid = alice["user"]["id"]
    note = _upload(client, headers, "auto.txt", b"auto lock data")
    assert note.status_code == 201

    # Simulate inactivity longer than the configured 1-minute auto-lock window.
    entry = vault_module._key_cache[uid]
    entry.last_activity -= 61

    status = client.get("/api/vault/status", headers=headers).json()
    assert status["configured"] is True and status["unlocked"] is False
    assert status["expires_at"] is None
    assert client.get("/api/files", headers=headers).status_code == 423
    assert client.get(note.json()["download_url"], headers=headers).status_code == 423

    # A fresh unlock restores access.
    assert client.post("/api/vault/unlock", headers=headers, json={"password": "VaultPass123"}).status_code == 200
    assert client.get(note.json()["download_url"], headers=headers).content == b"auto lock data"


def test_storage_isolation_between_users(client, make_user):
    alice = make_user("storage-alice@example.com", full_name="Storage Alice")
    bob = make_user("storage-bob@example.com", full_name="Storage Bob")
    a_headers, b_headers = alice["headers"], bob["headers"]
    assert _setup_vault(client, a_headers, password="AliceVault123").status_code == 201
    assert _setup_vault(client, b_headers, password="BobVault123").status_code == 201
    assert client.get("/api/vault/status", headers=b_headers).json()["unlocked"] is True

    folder = client.post("/api/folders", headers=a_headers, json={"folder_name": "Private"}).json()
    uploaded = _upload(client, a_headers, "secret.txt", b"Alice secret", folder_id=folder["id"]).json()

    # Bob cannot see or touch Alice's folder/file, even with his own unlocked vault.
    assert client.get("/api/files", headers=b_headers).json()["total_files"] == 0
    assert client.get("/api/files", headers=b_headers, params={"folder_id": folder["id"]}).status_code == 404
    assert client.get(uploaded["download_url"], headers=b_headers).status_code == 404
    assert client.put(f"/api/files/{uploaded['id']}", headers=b_headers, json={"original_filename": "stolen.txt"}).status_code == 404
    assert client.delete(f"/api/files/{uploaded['id']}", headers=b_headers).status_code == 404
    assert client.put(f"/api/folders/{folder['id']}", headers=b_headers, json={"folder_name": "Mine"}).status_code == 404
    assert client.delete(f"/api/folders/{folder['id']}", headers=b_headers).status_code == 404
    assert client.get("/api/folders", headers=b_headers).json()["folders"] == []
    # Bob cannot move his own file into Alice's folder.
    bob_folder = client.post("/api/folders", headers=b_headers, json={"folder_name": "BobFolder"}).json()
    bob_file = _upload(client, b_headers, "bob.txt", b"Bob data", folder_id=bob_folder["id"]).json()
    assert client.put(f"/api/files/{bob_file['id']}", headers=b_headers, json={"folder_id": folder["id"]}).status_code == 404

    # Alice's data is intact.
    assert client.get(uploaded["download_url"], headers=a_headers).content == b"Alice secret"
    assert client.get(uploaded["download_url"], headers=b_headers).status_code == 404
    # Bob's file is encrypted under his own user directory.
    assert bob_file["encrypted"] is True
    from pathlib import Path

    bob_user_dir = settings.vault_dir / str(bob["user"]["id"])
    blobs = list(bob_user_dir.glob("*.enc"))
    assert len(blobs) == 1
    assert b"Bob data" not in blobs[0].read_bytes()
    # Locking Alice's vault does not affect Bob's unlocked vault.
    client.post("/api/vault/lock", headers=a_headers)
    assert client.get("/api/files", headers=b_headers).status_code == 200
    assert client.get(uploaded["download_url"], headers=a_headers).status_code == 423


def test_blob_tampering_is_detected(client, alice):
    headers = alice["headers"]
    assert _setup_vault(client, headers).status_code == 201
    uploaded = _upload(client, headers, "integrity.txt", b"integrity matters").json()

    from sqlalchemy import select

    from app.database.session import SessionLocal
    from app.models.storage import StoredFile

    db = SessionLocal()
    try:
        row = db.scalar(select(StoredFile).where(StoredFile.id == uploaded["id"]))
        blob_path = settings.vault_dir / row.stored_filename
    finally:
        db.close()
    raw = bytearray(blob_path.read_bytes())
    raw[-20] ^= 0xFF  # flip bits inside the ciphertext/tag
    blob_path.write_bytes(bytes(raw))

    response = client.get(uploaded["download_url"], headers=headers)
    assert response.status_code == 500
    assert "integrity" in response.json()["detail"].lower()
    assert b"integrity matters" not in response.content
