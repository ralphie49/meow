import pytest
from fastapi import HTTPException

import main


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