from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
MIB = 1024 * 1024
CHUNK = MIB
MAX_JSON = 128 * 1024
MAX_FILE_BYTES = (1 << 63) - 1
TERMINAL = {"returning", "completed", "failed", "canceled", "interrupted", "expired"}
ACTIVE = {"uploading", "queued", "running"}


class Problem(Exception):
    def __init__(self, code: str, status: int = 400):
        super().__init__(code)
        self.code, self.status = code, status


def submission_digest(body) -> str:
    """Canonical fingerprint shared by initial job creation and draft verification."""
    return hashlib.sha256(json.dumps(body, sort_keys=True, allow_nan=False).encode()).hexdigest()


def digest(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for data in iter(lambda: stream.read(CHUNK), b""):
            h.update(data)
    return h.hexdigest()


def atomic_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".write-", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False, indent=2, allow_nan=False)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def outside_checkout(path: Path) -> Path:
    path = path.expanduser().resolve()
    if path == ROOT or ROOT in path.parents:
        raise Problem("private_state_must_be_outside_checkout")
    path.mkdir(parents=True, exist_ok=True)
    return path


def state_lock(root: Path):
    stream = (root / "controller.lock").open("a+b")
    stream.seek(0)
    try:
        if os.name == "nt":
            import msvcrt
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        stream.close()
        raise Problem("controller_already_running", 409) from None
    return stream


def private_location() -> Path:
    """Return the requested path without initializing private state."""
    base = Path(os.environ.get("LOCALAPPDATA", str(Path.home() / ".local" / "share")))
    return Path(os.environ.get("SCS_PRIVATE_DIR", str(base / "SuperComputeScheduler")))


def private_root() -> Path:
    return outside_checkout(private_location())


def relative_name(value: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 180:
        raise Problem("invalid_relative_path")
    parts = PurePosixPath(value).parts
    reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
    if (value.startswith("/") or "\\" in value or ":" in value or any(
        p in {".", ".."} or p.endswith((" ", ".")) or p.split(".")[0].upper() in reserved
        or re.search(r'[<>"|?*\x00-\x1f]', p) for p in parts
    ) or "/".join(parts) != value):
        raise Problem("invalid_relative_path")
    return value


def child(root: Path, name: str) -> Path:
    path = root / relative_name(name)
    resolved = path.resolve()
    if root.resolve() not in resolved.parents:
        raise Problem("path_escape")
    current = path
    while current != root:
        if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
            raise Problem("links_forbidden")
        current = current.parent
    return path


def input_files(root: Path):
    for path in sorted(root.rglob("*")):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise Problem("links_forbidden")
        if path.is_file():
            name = relative_name(path.relative_to(root).as_posix())
            yield name, path


def manifest(root: Path):
    return [{"path": name, "size": path.stat().st_size, "sha256": digest(path)}
            for name, path in input_files(root)]


def tree_bytes(root: Path) -> int:
    total = 0
    for directory, dirs, files in os.walk(root, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(directory) / d).is_symlink()
                   and not (hasattr(Path(directory) / d, "is_junction") and (Path(directory) / d).is_junction())]
        for name in files:
            p = Path(directory) / name
            if not p.is_symlink():
                try:
                    total += p.stat().st_size
                except FileNotFoundError:
                    pass
    return total


def positive(value, name, minimum=1, maximum=10**9):
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise Problem("invalid_" + name)
    return value
