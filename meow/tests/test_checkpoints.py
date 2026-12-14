import pytest

from checkpoints import capture_workspace, restore_workspace
from session_store import SessionStore


def test_checkpoint_restore_removes_added_file_and_restores_changed_file(tmp_path):
    original = tmp_path / "a.txt"
    original.write_text("before", encoding="utf-8")
    snapshot = capture_workspace(tmp_path)

    original.write_text("after", encoding="utf-8")
    (tmp_path / "added.txt").write_text("new", encoding="utf-8")
    restore_workspace(tmp_path, snapshot)

    assert original.read_text(encoding="utf-8") == "before"
    assert not (tmp_path / "added.txt").exists()


def test_checkpoint_excludes_protected_files_and_preserves_oversized_files(tmp_path):
    protected = tmp_path / ".env"
    protected.write_text("secret", encoding="utf-8")
    large = tmp_path / "large.bin"
    large.write_bytes(b"x" * 2_000_001)
    snapshot = capture_workspace(tmp_path)

    protected.write_text("changed secret", encoding="utf-8")
    large.write_bytes(b"changed")
    (tmp_path / "new.txt").write_text("new", encoding="utf-8")
    restore_workspace(tmp_path, snapshot)

    assert protected.read_text(encoding="utf-8") == "changed secret"
    assert large.read_bytes() == b"changed"
    assert not (tmp_path / "new.txt").exists()


def test_restore_never_follows_a_symlink_outside_workspace(tmp_path):
    outside = tmp_path.parent / "outside.txt"
    outside.write_text("outside", encoding="utf-8")
    link = tmp_path / "link.txt"
    try:
        link.symlink_to(outside)
    except OSError:
        return
    snapshot = {"files": {"link.txt": "bmV3"}, "preserved": []}
    restore_workspace(tmp_path, snapshot)
    assert outside.read_text(encoding="utf-8") == "outside"


def test_invalid_checkpoint_is_rejected_before_workspace_changes(tmp_path):
    original = tmp_path / "a.txt"
    original.write_text("before", encoding="utf-8")

    with pytest.raises(ValueError):
        restore_workspace(tmp_path, {"files": {"a.txt": "not-base64"}, "preserved": []})

    assert original.read_text(encoding="utf-8") == "before"


def test_restore_route_requires_confirmation_and_saves_rollback(tmp_path, monkeypatch):
    import main
    from fastapi.testclient import TestClient

    client = TestClient(main.app)
    monkeypatch.setattr(main.config, "WORKSPACE_ROOT", tmp_path)
    (tmp_path / "file.txt").write_text("before", encoding="utf-8")
    session = main.sessions.create(tmp_path, "rollback test")
    checkpoint = main.sessions.checkpoint(
        session["id"], "before change", tmp_path, capture_workspace(tmp_path)
    )
    (tmp_path / "file.txt").write_text("after", encoding="utf-8")
    denied = client.post(
        f"/api/checkpoints/{checkpoint['id']}/restore",
        json={"confirmed": False},
    )
    assert denied.status_code == 400
    result = client.post(
        f"/api/checkpoints/{checkpoint['id']}/restore",
        json={"confirmed": True},
    )
    assert result.status_code == 200
    assert (tmp_path / "file.txt").read_text(encoding="utf-8") == "before"
    assert main.sessions.get_checkpoint(result.json()["rollback_checkpoint_id"])
    main.sessions.delete(session["id"])
