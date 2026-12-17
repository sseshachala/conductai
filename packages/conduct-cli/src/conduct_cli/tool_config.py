"""Locked, atomic edits of structured tool configuration; no shell evaluation.

Two optional scopes change how ``edit_document`` finishes an edit:
``preview_changes`` records the planned text and writes nothing (setup
``--dry-run``); ``backup_changes`` copies each file once, before its first
change, so a setup or removal can be undone by hand.
"""
from contextlib import contextmanager, nullcontext
import contextvars
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import tempfile

from .credential_lock import credential_lock

_SCOPE = contextvars.ContextVar("conduct_tool_config_scope", default=None)
BACKUP_MANIFEST = "manifest.json"


@contextmanager
def preview_changes():
    """Yield {path: {"before": text, "after": text}}; nothing is written."""
    changes = {}
    token = _SCOPE.set({"mode": "preview", "changes": changes})
    try:
        yield changes
    finally:
        _SCOPE.reset(token)


@contextmanager
def backup_changes(directory):
    """Yield {path: backup path or None (file was new)} for files changed in scope."""
    changes = {}
    token = _SCOPE.set({"mode": "backup", "directory": Path(directory), "changes": changes})
    try:
        yield changes
    finally:
        _SCOPE.reset(token)


def preview_active():
    scope = _SCOPE.get()
    return bool(scope and scope["mode"] == "preview")


def backup_directory(label):
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    return Path.home() / ".conduct" / "backups" / f"{label}-{stamp}"


def _write_private(path, text):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(text)
    try:
        temporary.chmod(0o600)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def _backup(scope, path, before):
    changes = scope["changes"]
    if str(path) in changes:
        return
    directory = scope["directory"]
    directory.mkdir(parents=True, exist_ok=True)
    os.chmod(directory, 0o700)
    if path.exists():
        target = directory / f"{len(changes):02d}-{path.name}"
        _write_private(target, before)  # may contain credentials; owner-only like the source
        changes[str(path)] = str(target)
    else:
        changes[str(path)] = None  # created by this command; remove it to undo
    _write_private(directory / BACKUP_MANIFEST, json.dumps(changes, indent=2) + "\n")


@contextmanager
def edit_document(path):
    path = Path(path)
    scope = _SCOPE.get()
    preview = scope if scope and scope["mode"] == "preview" else None
    # A preview only reads, so it takes no lock and creates no lock file. A real
    # edit deletes its lock file on release so no ``*.refresh.lock`` is left in
    # the client's configuration folder.
    with nullcontext() if preview else credential_lock(path, discard=True):
        if path.is_symlink():
            raise ValueError("Symlinked configuration is not writable")
        if path.exists() and (not path.is_file() or path.stat().st_size > 1_000_000):
            raise ValueError("Invalid or oversized configuration")
        before = path.read_text(encoding="utf-8") if path.exists() else ""
        planned = preview["changes"].get(str(path)) if preview else None
        current = planned["after"] if planned else before  # chain edits within one preview
        if path.suffix == ".toml":
            import tomlkit
            document = tomlkit.parse(current)
            encode = tomlkit.dumps
        else:
            document = json.loads(current) if current else {}
            encode = lambda value: json.dumps(value, indent=2) + "\n"
        if not isinstance(document, dict):
            raise ValueError("Configuration must be an object")
        initial = encode(document)
        yield document
        after = encode(document)
        if after == initial:
            return
        if preview:
            preview["changes"][str(path)] = {"before": planned["before"] if planned else before,
                                             "after": after}
            return
        if scope and scope["mode"] == "backup":
            _backup(scope, path, before)
        _write_private(path, after)
