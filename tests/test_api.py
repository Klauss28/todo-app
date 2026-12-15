def test_health(anon):
    r = anon.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_index_and_docs_served(anon):
    assert "<title>Todo</title>" in anon.get("/").text
    assert anon.get("/docs").status_code == 200
    assert "/api/v1/tasks" in anon.get("/openapi.json").json()["paths"]


def test_list_crud(client):
    r = client.post("/api/v1/lists", json={"name": "Work"})
    assert r.status_code == 201
    lst = r.json()
    assert lst["version"] == 1
    assert client.post("/api/v1/lists", json={"name": "Work"}).status_code == 409  # duplicate name

    r = client.patch(f"/api/v1/lists/{lst['id']}", json={"name": "Job", "version": 1})
    assert r.status_code == 200 and r.json()["name"] == "Job" and r.json()["version"] == 2
    assert [x["name"] for x in client.get("/api/v1/lists").json()] == ["Job"]

    t = client.post("/api/v1/tasks", json={"title": "in list", "list_id": lst["id"]}).json()
    assert client.delete(f"/api/v1/lists/{lst['id']}").status_code == 204
    assert client.get(f"/api/v1/lists/{lst['id']}").status_code == 404
    assert client.get(f"/api/v1/tasks/{t['id']}").json()["list_id"] is None  # task kept


def test_task_crud(client):
    lst = client.post("/api/v1/lists", json={"name": "Home"}).json()
    r = client.post("/api/v1/tasks", json={
        "title": "Buy milk", "notes": "2 litres", "due_date": "2026-12-24",
        "priority": 2, "tags": ["Shopping", " errands "], "list_id": lst["id"]})
    assert r.status_code == 201
    t = r.json()
    assert t["tags"] == ["errands", "shopping"]
    assert t["done"] is False and t["version"] == 1
    assert t["created_at"] == t["updated_at"]

    assert client.get(f"/api/v1/tasks/{t['id']}").json()["title"] == "Buy milk"

    r = client.patch(f"/api/v1/tasks/{t['id']}", json={"version": 1, "done": True, "tags": ["food"]})
    assert r.status_code == 200
    u = r.json()
    assert u["done"] is True and u["version"] == 2 and u["tags"] == ["food"]
    assert u["title"] == "Buy milk"  # untouched fields stay
    assert u["updated_at"] > u["created_at"]

    assert client.delete(f"/api/v1/tasks/{t['id']}").status_code == 204
    assert client.get(f"/api/v1/tasks/{t['id']}").status_code == 404
    assert client.delete(f"/api/v1/tasks/{t['id']}").status_code == 404


def test_validation(client):
    assert client.post("/api/v1/tasks", json={"title": ""}).status_code == 422
    assert client.post("/api/v1/tasks", json={"title": "x", "priority": 5}).status_code == 422
    assert client.post("/api/v1/tasks", json={"title": "x", "due_date": "not-a-date"}).status_code == 422
    assert client.post("/api/v1/tasks", json={"title": "x", "list_id": 999}).status_code == 404
    t = client.post("/api/v1/tasks", json={"title": "x"}).json()
    assert client.patch(f"/api/v1/tasks/{t['id']}", json={"done": True}).status_code == 422  # version required


def test_filters_and_search(client):
    work = client.post("/api/v1/lists", json={"name": "Work"}).json()["id"]
    mk = lambda **kw: client.post("/api/v1/tasks", json=kw).json()
    a = mk(title="Write report", list_id=work, tags=["writing"], due_date="2026-12-10")
    b = mk(title="Call bank", notes="about the 50% fee", due_date="2026-12-20")
    c = mk(title="Report expenses", list_id=work, done=True)

    ids = lambda **p: [t["id"] for t in client.get("/api/v1/tasks", params=p).json()]
    assert set(ids(list_id=work)) == {a["id"], c["id"]}
    assert ids(no_list=True) == [b["id"]]
    assert set(ids(done=False)) == {a["id"], b["id"]}
    assert ids(done=True) == [c["id"]]
    assert ids(tag="writing") == [a["id"]]
    assert ids(due_before="2026-12-15") == [a["id"]]
    assert ids(due_after="2026-12-15") == [b["id"]]
    assert set(ids(q="report")) == {a["id"], c["id"]}
    assert ids(q="50%") == [b["id"]]  # search in notes, % is literal
    assert ids(q="%") == [b["id"]]


def test_users_are_isolated(client, other_client):
    t = client.post("/api/v1/tasks", json={"title": "secret"}).json()
    assert other_client.get(f"/api/v1/tasks/{t['id']}").status_code == 404
    assert other_client.get("/api/v1/tasks").json() == []
    assert other_client.patch(f"/api/v1/tasks/{t['id']}", json={"version": 1, "title": "x"}).status_code == 404
