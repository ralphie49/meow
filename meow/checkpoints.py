import base64
import os
from pathlib import Path

from guardrails import check_path

SKIPPED_DIRS = {".git", "node_modules", "venv", ".venv", "__pycache__"}
MAX_FILE_BYTES = 2_000_000
MAX_CHECKPOINT_BYTES = 50_000_000


def capture_workspace(workspace):
    root = Path(workspace).resolve()
    snapshot = {}
    preserved = []
    total_bytes = 0
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS]
        for name in files:
            path = Path(current) / name
            try:
                rel = path.relative_to(root).as_posix()
                if check_path(rel):
                    preserved.append(rel)
                    continue
                resolved = path.resolve()
                if resolved != root and root not in resolved.parents:
                    preserved.append(rel)
                    continue
                data = path.read_bytes()
                if len(data) > MAX_FILE_BYTES:
                    preserved.append(rel)
                    continue
                if total_bytes + len(data) > MAX_CHECKPOINT_BYTES:
                    preserved.append(rel)
                    continue
                snapshot[rel] = base64.b64encode(data).decode("ascii")
                total_bytes += len(data)
            except (OSError, ValueError):
                try:
                    preserved.append(path.relative_to(root).as_posix())
                except ValueError:
                    pass
                continue
    return {"files": snapshot, "preserved": preserved}


def restore_workspace(workspace, snapshot):
    root = Path(workspace).resolve()
    if not isinstance(snapshot, dict) or not isinstance(snapshot.get("files"), dict):
        raise ValueError("Invalid checkpoint format")
    snapshot_files = snapshot.get("files", {})
    preserved_files = snapshot.get("preserved", [])
    if not isinstance(preserved_files, list) or any(not isinstance(path, str) for path in preserved_files):
        raise ValueError("Invalid checkpoint format")
    preserved = set(preserved_files)
    decoded = {}
    total_bytes = 0
    encoded_bytes = 0
    for rel, encoded in snapshot_files.items():
        if not isinstance(rel, str) or not isinstance(encoded, str) or check_path(rel):
            continue
        candidate = root / rel
        resolved = candidate.resolve()
        if resolved == root or root not in resolved.parents:
            continue
        if len(encoded) > ((MAX_FILE_BYTES + 2) // 3) * 4:
            raise ValueError(f"Checkpoint file exceeds the {MAX_FILE_BYTES}-byte restore limit: {rel}")
        encoded_bytes += len(encoded)
        if encoded_bytes > ((MAX_CHECKPOINT_BYTES + 2) // 3) * 4:
            raise ValueError(f"Checkpoint exceeds the {MAX_CHECKPOINT_BYTES}-byte restore limit")
        data = base64.b64decode(encoded, validate=True)
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"Checkpoint file exceeds the {MAX_FILE_BYTES}-byte restore limit: {rel}")
        total_bytes += len(data)
        if total_bytes > MAX_CHECKPOINT_BYTES:
            raise ValueError(f"Checkpoint exceeds the {MAX_CHECKPOINT_BYTES}-byte restore limit")
        decoded[rel] = data
    current_files = set()
    for current, dirs, filenames in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIPPED_DIRS]
        for name in filenames:
            item = Path(current) / name
            rel = item.relative_to(root).as_posix()
            if not check_path(rel):
                current_files.add(rel)

    desired = set(decoded)
    for rel in current_files - desired - preserved:
        candidate = root / rel
        path = candidate.resolve()
        if root in path.parents and not check_path(rel) and candidate.is_file():
            candidate.unlink()

    for rel, data in decoded.items():
        candidate = root / rel
        if candidate.is_symlink():
            continue
        path = candidate.resolve()
        if path != root and root not in path.parents:
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
