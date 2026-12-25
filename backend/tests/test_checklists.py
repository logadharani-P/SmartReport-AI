"""Smart Checklist Manager tests: CRUD, progress, persistence and user isolation."""
from __future__ import annotations


def test_empty_checklists(client, alice):
    response = client.get("/api/checklists", headers=alice["headers"])
    assert response.status_code == 200
    assert response.json() == {"items": [], "total": 0}


def test_checklist_and_task_lifecycle(client, alice):
    headers = alice["headers"]

    created = client.post(
        "/api/checklists",
        headers=headers,
        json={"title": "  Product Launch  ", "description": "Everything needed for launch day"},
    )
    assert created.status_code == 201, created.text
    checklist = created.json()
    cid = checklist["id"]
    assert checklist["title"] == "Product Launch"
    assert checklist["description"] == "Everything needed for launch day"
    assert checklist["tasks"] == []
    assert checklist["progress"] == 0 and checklist["task_count"] == 0

    # Add three tasks.
    for title, desc in [("Finalise pricing", "Check margins"), ("Prepare demo", None), ("Notify customers", "Email list")]:
        payload = {"title": title}
        if desc:
            payload["description"] = desc
        response = client.post(f"/api/checklists/{cid}/tasks", headers=headers, json=payload)
        assert response.status_code == 201, response.text
    detail = client.get(f"/api/checklists/{cid}", headers=headers).json()
    assert detail["task_count"] == 3 and detail["completed_count"] == 0 and detail["progress"] == 0
    assert [t["title"] for t in detail["tasks"]] == ["Finalise pricing", "Prepare demo", "Notify customers"]
    task_ids = [t["id"] for t in detail["tasks"]]

    # Toggle the first task complete via PUT.
    updated = client.put(f"/api/tasks/{task_ids[0]}", headers=headers, json={"is_completed": True})
    assert updated.status_code == 200, updated.text
    body = updated.json()
    assert body["completed_count"] == 1 and body["progress"] == 33
    assert body["tasks"][0]["is_completed"] is True

    # Toggle second via PATCH and edit its title/description.
    patched = client.patch(
        f"/api/tasks/{task_ids[1]}",
        headers=headers,
        json={"is_completed": True, "title": "Prepare product demo", "description": "Live walkthrough"},
    )
    body = patched.json()
    assert body["completed_count"] == 2 and body["progress"] == 67
    assert body["tasks"][1]["title"] == "Prepare product demo"
    assert body["tasks"][1]["description"] == "Live walkthrough"

    # Untoggle first.
    undone = client.put(f"/api/tasks/{task_ids[0]}", headers=headers, json={"is_completed": False})
    assert undone.json()["completed_count"] == 1

    # List reflects computed progress.
    listing = client.get("/api/checklists", headers=headers).json()
    assert listing["total"] == 1
    summary = listing["items"][0]
    assert summary["task_count"] == 3 and summary["completed_count"] == 1 and summary["progress"] == 33

    # Edit checklist metadata.
    renamed = client.put(
        f"/api/checklists/{cid}",
        headers=headers,
        json={"title": "Launch Checklist", "description": None},
    )
    assert renamed.status_code == 200
    assert renamed.json()["title"] == "Launch Checklist"
    assert renamed.json()["description"] is None

    # Delete a task and confirm progress recomputes.
    deleted = client.delete(f"/api/tasks/{task_ids[2]}", headers=headers)
    assert deleted.status_code == 200
    detail = client.get(f"/api/checklists/{cid}", headers=headers).json()
    assert detail["task_count"] == 2 and detail["completed_count"] == 1 and detail["progress"] == 50

    # Delete the checklist; tasks are removed too.
    assert client.delete(f"/api/checklists/{cid}", headers=headers).status_code == 200
    assert client.get(f"/api/checklists/{cid}", headers=headers).status_code == 404
    assert client.get("/api/checklists", headers=headers).json()["total"] == 0

    from sqlalchemy import func, select

    from app.database.session import SessionLocal
    from app.models.checklist import ChecklistTask

    db = SessionLocal()
    try:
        remaining = db.scalar(select(func.count(ChecklistTask.id)))
        assert remaining == 0
    finally:
        db.close()


def test_multiple_checklists_and_validation(client, alice):
    headers = alice["headers"]
    first = client.post("/api/checklists", headers=headers, json={"title": "Work"}).json()
    second = client.post("/api/checklists", headers=headers, json={"title": "Personal"}).json()
    client.post(f"/api/checklists/{first['id']}/tasks", headers=headers, json={"title": "Task A"})
    client.post(f"/api/checklists/{second['id']}/tasks", headers=headers, json={"title": "Task B"})
    listing = client.get("/api/checklists", headers=headers).json()
    assert listing["total"] == 2
    assert {item["title"] for item in listing["items"]} == {"Work", "Personal"}

    # Whitespace-only or empty fields are rejected.
    assert client.post("/api/checklists", headers=headers, json={"title": "   "}).status_code == 422
    assert client.post("/api/checklists", headers=headers, json={"title": ""}).status_code == 422
    assert (
        client.post(
            "/api/checklists", headers=headers, json={"title": "x" * 200}
        ).status_code
        == 422
    )
    assert client.post(f"/api/checklists/{first['id']}/tasks", headers=headers, json={"title": "  "}).status_code == 422
    assert client.post("/api/checklists/99999/tasks", headers=headers, json={"title": "Ghost"}).status_code == 404


def test_checklists_are_isolated_between_users(client, alice, bob):
    a_headers, b_headers = alice["headers"], bob["headers"]
    checklist = client.post("/api/checklists", headers=a_headers, json={"title": "Alice private"}).json()
    task = client.post(f"/api/checklists/{checklist['id']}/tasks", headers=a_headers, json={"title": "Secret task"}).json()
    task_id = task["tasks"][0]["id"]

    assert client.get("/api/checklists", headers=b_headers).json()["total"] == 0
    assert client.get(f"/api/checklists/{checklist['id']}", headers=b_headers).status_code == 404
    assert client.put(f"/api/checklists/{checklist['id']}", headers=b_headers, json={"title": "Hacked"}).status_code == 404
    assert client.delete(f"/api/checklists/{checklist['id']}", headers=b_headers).status_code == 404
    assert client.post(f"/api/checklists/{checklist['id']}/tasks", headers=b_headers, json={"title": "Injected"}).status_code == 404
    assert client.put(f"/api/tasks/{task_id}", headers=b_headers, json={"is_completed": True}).status_code == 404
    assert client.delete(f"/api/tasks/{task_id}", headers=b_headers).status_code == 404

    # Alice's data is untouched.
    detail = client.get(f"/api/checklists/{checklist['id']}", headers=a_headers).json()
    assert detail["title"] == "Alice private"
    assert detail["task_count"] == 1 and detail["tasks"][0]["is_completed"] is False
