import time


def test_stale_update_gets_409(client):
    t = client.post("/api/v1/tasks", json={"title": "shared"}).json()
    # device A updates with version 1 -> ok, now version 2
    assert client.patch(f"/api/v1/tasks/{t['id']}", json={"version": 1, "title": "from A"}).status_code == 200
    # device B still holds version 1 -> conflict, gets current state back
    r = client.patch(f"/api/v1/tasks/{t['id']}", json={"version": 1, "title": "from B"})
    assert r.status_code == 409
    current = r.json()["detail"]["current"]
    assert current["title"] == "from A" and current["version"] == 2
    # B retries with the fresh version -> ok
    r = client.patch(f"/api/v1/tasks/{t['id']}", json={"version": 2, "title": "from B"})
    assert r.status_code == 200 and r.json()["version"] == 3


def test_stale_delete_and_list_update_get_409(client):
    t = client.post("/api/v1/tasks", json={"title": "x"}).json()
    client.patch(f"/api/v1/tasks/{t['id']}", json={"version": 1, "done": True})
    assert client.delete(f"/api/v1/tasks/{t['id']}", params={"version": 1}).status_code == 409
    assert client.delete(f"/api/v1/tasks/{t['id']}", params={"version": 2}).status_code == 204
    lst = client.post("/api/v1/lists", json={"name": "L"}).json()
    client.patch(f"/api/v1/lists/{lst['id']}", json={"version": 1, "name": "L2"})
    assert client.patch(f"/api/v1/lists/{lst['id']}", json={"version": 1, "name": "L3"}).status_code == 409


def test_updated_since(client):
    old = client.post("/api/v1/tasks", json={"title": "old"}).json()
    gone = client.post("/api/v1/tasks", json={"title": "will be deleted"}).json()
    time.sleep(0.01)
    checkpoint = client.get("/api/v1/sync").json()["server_time"]
    time.sleep(0.01)
    new = client.post("/api/v1/tasks", json={"title": "new"}).json()
    client.delete(f"/api/v1/tasks/{gone['id']}")

    changed = client.get("/api/v1/tasks", params={"updated_since": checkpoint}).json()
    by_id = {t["id"]: t for t in changed}
    assert set(by_id) == {new["id"], gone["id"]}
    assert old["id"] not in by_id
    assert by_id[gone["id"]]["deleted_at"] is not None  # tombstone so other devices drop it
    # normal listing hides deleted tasks
    assert gone["id"] not in [t["id"] for t in client.get("/api/v1/tasks").json()]


def test_sync_endpoint(client):
    first = client.get("/api/v1/sync").json()
    assert first["tasks"] == [] and first["lists"] == []
    time.sleep(0.01)
    client.post("/api/v1/lists", json={"name": "Errands"})
    client.post("/api/v1/tasks", json={"title": "a"})
    delta = client.get("/api/v1/sync", params={"since": first["server_time"]}).json()
    assert len(delta["tasks"]) == 1 and len(delta["lists"]) == 1
    assert delta["server_time"] > first["server_time"]
    empty = client.get("/api/v1/sync", params={"since": delta["server_time"]}).json()
    assert empty["tasks"] == [] and empty["lists"] == []
