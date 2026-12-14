import json

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

import main

client = TestClient(main.app)


@pytest.fixture
def root(tmp_path, monkeypatch):
    r = (tmp_path / "root").resolve()
    r.mkdir()
    monkeypatch.setattr(main.config, "WORKSPACE_ROOT", r)
    return r


def test_accepts_directory_inside_root(root):
    inner = root / "proj"
    inner.mkdir()
    assert main.resolve_workspace(str(inner)) == inner


def test_accepts_root_itself(root):
    assert main.resolve_workspace(str(root)) == root


def test_rejects_path_that_is_not_a_directory(root):
    f = root / "file.txt"
    f.write_text("x")
    with pytest.raises(HTTPException) as exc:
        main.resolve_workspace(str(f))
    assert exc.value.status_code == 400
    assert "not a directory" in exc.value.detail


def test_rejects_directory_outside_root(root, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(HTTPException) as exc:
        main.resolve_workspace(str(other))
    assert exc.value.status_code == 400
    assert "outside allowed root" in exc.value.detail


def test_rejects_sibling_with_same_prefix(root):
    evil = root.parent / (root.name + "-evil")
    evil.mkdir()
    with pytest.raises(HTTPException) as exc:
        main.resolve_workspace(str(evil))
    assert exc.value.status_code == 400


def test_rejects_home_folder(tmp_path, monkeypatch):
    home = (tmp_path / "home").resolve()
    home.mkdir()
    monkeypatch.setattr(main.config, "WORKSPACE_ROOT", tmp_path.resolve())
    monkeypatch.setattr(main.Path, "home", staticmethod(lambda: home))
    with pytest.raises(HTTPException) as exc:
        main.resolve_workspace(str(home))
    assert exc.value.status_code == 400
    assert "home folder" in exc.value.detail


def test_rejects_drive_root(tmp_path, monkeypatch):
    anchor = tmp_path.resolve().anchor
    monkeypatch.setattr(main.config, "WORKSPACE_ROOT", tmp_path.resolve())
    with pytest.raises(HTTPException) as exc:
        main.resolve_workspace(anchor)
    assert exc.value.status_code == 400
    assert "drive root" in exc.value.detail


def test_accepts_any_directory_when_no_root_is_set(tmp_path, monkeypatch):
    monkeypatch.setattr(main.config, "WORKSPACE_ROOT", None)
    proj = tmp_path.resolve() / "some" / "project"
    proj.mkdir(parents=True)
    assert main.resolve_workspace(str(proj)) == proj


def test_outside_root_error_names_the_root(root, tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    with pytest.raises(HTTPException) as exc:
        main.resolve_workspace(str(other))
    assert str(root) in exc.value.detail


def test_liveness_endpoint_is_available():
    response = client.get("/health/live")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_readiness_endpoint_reports_provider(monkeypatch):
    monkeypatch.setattr(main.config, "API_KEY", "test-key")
    response = client.get("/health/ready")
    assert response.status_code == 200
    assert response.json()["status"] == "ready"


def test_session_create_get_list_and_delete(tmp_path):
    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(main.config, "WORKSPACE_ROOT", tmp_path)
    created = client.post(
        "/api/sessions",
        params={"workspace": str(tmp_path), "title": "Unit session"},
    )
    assert created.status_code == 200
    session_id = created.json()["id"]
    listed = client.get("/api/sessions", params={"workspace": str(tmp_path)})
    assert listed.status_code == 200
    assert any(item["id"] == session_id for item in listed.json()["sessions"])
    deleted = client.delete(f"/api/sessions/{session_id}")
    assert deleted.status_code == 200
    monkeypatch.undo()


def test_usage_endpoint_reports_totals():
    response = client.get("/api/usage")
    assert response.status_code == 200
    assert "persistent_totals" in response.json()
    assert "process_totals" in response.json()


def test_session_token_budget_reserves_prompt_and_caps_output(monkeypatch, tmp_path):
    store = main.SessionStore(tmp_path / "sessions.sqlite3")
    session = store.create(tmp_path)
    store.record_usage(session["id"], "test-model", 10, 20, 1)
    monkeypatch.setattr(main, "sessions", store)
    monkeypatch.setattr(main.config, "SESSION_TOKEN_BUDGET", 100)
    monkeypatch.setattr(main.config, "MAX_COMPLETION_TOKENS", 40)

    max_tokens = main._session_output_token_limit(
        session["id"], [{"role": "user", "content": "question"}]
    )

    assert 1 <= max_tokens <= 40
    store.release_usage_reservation(session["id"])
    monkeypatch.setattr(main.config, "SESSION_TOKEN_BUDGET", 30)
    with pytest.raises(main.llm_client.UsageBudgetExceeded, match="budget is exhausted"):
        main._session_output_token_limit(session["id"], [{"role": "user", "content": "question"}])


def test_plan_endpoint_uses_workspace_file_inventory(monkeypatch, root):
    (root / "helper.py").write_text("def run():\n    pass\n", encoding="utf-8")
    (root / "app.py").write_text("import helper\n", encoding="utf-8")
    seen = {}

    def fake(messages):
        seen["prompt"] = messages[0]["content"]
        return "Plan"

    monkeypatch.setattr(main, "get_response", fake)
    response = client.post(
        "/api/plan",
        json={"workspace": str(root), "task": "add a feature"},
    )
    assert response.status_code == 200
    assert response.json()["plan"] == "Plan"
    assert {"from": "app.py", "to": "helper.py"} in response.json()["dependencies"]["edges"]
    assert "app.py -> helper.py" in seen["prompt"]


def test_review_endpoint_returns_structured_review(monkeypatch):
    monkeypatch.setattr(main, "get_response", lambda messages: "## Findings\n- LOW: none")
    response = client.post(
        "/api/review",
        json={"code": "x = 1", "language": "python", "start_line": 12},
    )
    assert response.status_code == 200
    assert "Findings" in response.json()["review"]


def test_explain_endpoint_returns_validated_structured_output(monkeypatch):
    result = {
        "summary": "Returns the input.",
        "flow": ["Line 1 declares the function.", "Line 2 returns the value."],
        "symbols": [{"name": "identity", "role": "function"}],
        "caveats": [],
    }
    monkeypatch.setattr(main, "get_response", lambda messages: json.dumps(result))

    response = client.post(
        "/api/explain",
        json={"code": "def identity(value):\n    return value", "language": "python", "start_line": 1},
    )

    assert response.status_code == 200
    assert response.json()["explanation"] == result


def test_explain_endpoint_surfaces_invalid_model_output(monkeypatch):
    monkeypatch.setattr(main, "get_response", lambda messages: "not json")

    response = client.post("/api/explain", json={"code": "pass"})

    assert response.status_code == 502
    assert response.json()["detail"] == "Model returned invalid structured explanation"


def test_http_telemetry_endpoint_has_request_metrics():
    client.get("/health/live")
    response = client.get("/api/telemetry")
    assert response.status_code == 200
    assert any(row["path"] == "/health/live" for row in response.json()["requests"])