from session_store import SessionStore


def test_session_create_get_update_and_delete(tmp_path):
    db_path = tmp_path / "sessions.sqlite3"
    store = SessionStore(db_path)
    session = store.create(tmp_path, "Test", [{"role": "user", "content": "hello"}])
    assert store.get(session["id"])["title"] == "Test"
    assert SessionStore(db_path).get(session["id"])["history"][0]["content"] == "hello"
    store.save(session["id"], [{"role": "assistant", "content": "hi"}], "Updated")
    assert store.get(session["id"])["history"][0]["content"] == "hi"
    assert store.delete(session["id"]) is True
    assert store.get(session["id"]) is None


def test_checkpoint_round_trip_and_usage(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite3")
    session = store.create(tmp_path)
    snapshot = {"app.py": "cHJpbnQoMSk="}
    checkpoint = store.checkpoint(session["id"], "Before edit", tmp_path, snapshot)
    assert checkpoint["snapshot"] == snapshot
    store.record_usage(session["id"], "test-model", 100, 50, 25)
    usage = store.usage(session["id"])
    assert usage["calls"] == 1
    assert usage["input_tokens"] == 100
    assert usage["output_tokens"] == 50


def test_request_telemetry_aggregates_without_query_values(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite3")
    store.record_request("GET", "/api/sessions", 200, 15)
    store.record_request("GET", "/api/sessions", 500, 35)
    rows = store.telemetry()
    assert rows == [{
        "method": "GET",
        "path": "/api/sessions",
        "requests": 2,
        "avg_duration_ms": 25.0,
        "errors": 1,
    }]


def test_confirmation_is_persistent_expiring_and_single_use(tmp_path):
    path = tmp_path / "sessions.sqlite3"
    first = SessionStore(path)
    assert first.create_confirmation("id", {"command": "pytest"}, 200, 100, now=100)
    second = SessionStore(path)

    assert second.consume_confirmation("id", now=150) == {"command": "pytest"}
    assert first.consume_confirmation("id", now=150) is None

    assert first.create_confirmation("expired", {"command": "rm"}, 200, 100, now=100)
    assert second.consume_confirmation("expired", now=200) is None


def test_deleting_a_session_cancels_its_pending_confirmations(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite3")
    session = store.create(tmp_path)
    assert store.create_confirmation(
        "approval", {"session_id": session["id"]}, 200, 100, now=100
    )

    assert store.delete(session["id"])
    assert store.consume_confirmation("approval", now=150) is None


def test_usage_reservations_serialize_concurrent_session_requests(tmp_path):
    store = SessionStore(tmp_path / "sessions.sqlite3")
    session = store.create(tmp_path)

    assert store.reserve_usage(session["id"], 10, 100, 50, now=100) == 50
    try:
        store.reserve_usage(session["id"], 10, 100, 50, now=101)
        assert False, "concurrent reservation should be rejected"
    except RuntimeError as exc:
        assert "already using" in str(exc)
    store.release_usage_reservation(session["id"])
    assert store.reserve_usage(session["id"], 10, 100, 50, now=102) == 50
