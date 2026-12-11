"""Check changed Git-tree source files, without reading arbitrary worktree paths."""

from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import io
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys

from source_size_constants import (
    ADDED_STATUSES, ANNOTATION_MESSAGE_ESCAPES, ANNOTATION_PROPERTY_ESCAPES,
    CATEGORY_FIXTURE, CATEGORY_GENERATED, CATEGORY_LOCKFILE, CATEGORY_MIGRATION,
    CATEGORY_NON_SOURCE, CATEGORY_SOURCE, CATEGORY_VENDORED, CHANGED_STATUSES,
    DEFAULT_BASE, DEFAULT_HEAD, EMPTY_OBJECT_ID, EVENT_COMPLETED, EVENT_FAILED,
    EXCLUSIONS, FIXTURE_DIRECTORIES, GENERATED_DIRECTORIES,
    GENERATED_NAME_MARKERS, GITHUB_ACTIONS_ENV, LOCKFILE_NAMES, MAXIMUM_LINES,
    MIGRATION_DIRECTORIES, REGULAR_FILE_MODES, SHEBANG_MARKER, SOURCE_NAMES,
    SOURCE_SUFFIXES, TARGET_LINES, VENDORED_DIRECTORIES,
)


class CheckError(Exception):
    """Safe operational reason code; never exposes Git stderr or blob data."""


@dataclass(frozen=True)
class TreeEntry:
    mode: str
    object_type: str
    object_id: str


@dataclass(frozen=True)
class ChangedPath:
    path: str
    previous_path: str | None = None
    added: bool = False


def git(repo: Path, *arguments: str, data: bytes | None = None) -> bytes:
    result = subprocess.run(
        ["git", "-c", "core.fsmonitor=false", "-C", str(repo), *arguments],
        input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, check=False,
    )
    if result.returncode:
        raise CheckError("git_command_failed")
    return result.stdout


def resolve_commit(repo: Path, revision: str) -> str:
    if not revision or revision.startswith("-") or any(c.isspace() for c in revision):
        raise CheckError("invalid_revision")
    value = git(repo, "rev-parse", "--verify", "--end-of-options", revision + "^{commit}")
    return value.decode("ascii").strip()


def changed_paths(output: bytes) -> list[ChangedPath]:
    fields = output.split(b"\0")
    if fields and fields[-1] == b"":
        fields.pop()
    paths = {}
    index = 0
    while index < len(fields):
        status = fields[index].decode("ascii")
        index += 1
        if not status or status[0] not in CHANGED_STATUSES:
            raise CheckError("invalid_diff_status")
        previous_path = None
        if status[0] in {"R", "C"}:
            if index >= len(fields):
                raise CheckError("invalid_diff_record")
            previous_path = fields[index].decode("utf-8", errors="surrogateescape")
            index += 1
        if index >= len(fields):
            raise CheckError("invalid_diff_record")
        path = fields[index].decode("utf-8", errors="surrogateescape")
        paths[path] = ChangedPath(path, previous_path, status[0] in ADDED_STATUSES)
        index += 1
    return [paths[path] for path in sorted(paths)]


def tree_entries(repo: Path, revision: str) -> dict[str, TreeEntry]:
    entries = {}
    for record in git(repo, "ls-tree", "-r", "-z", revision).split(b"\0"):
        if not record:
            continue
        metadata, path = record.split(b"\t", 1)
        mode, object_type, object_id = metadata.decode("ascii").split(" ")
        entries[path.decode("utf-8", errors="surrogateescape")] = TreeEntry(
            mode, object_type, object_id,
        )
    return entries


def read_blobs(repo: Path, entries: dict[str, TreeEntry]) -> dict[str, bytes]:
    """Use validated Git object IDs, not path expressions or shell commands."""
    object_ids = sorted({entry.object_id for entry in entries.values() if entry.object_type == "blob"})
    if not object_ids:
        return {}
    output = git(repo, "cat-file", "--batch", data=("\n".join(object_ids) + "\n").encode("ascii"))
    stream = io.BytesIO(output)
    blobs = {}
    for expected in object_ids:
        header = stream.readline().decode("ascii").strip().split(" ")
        if len(header) != 3 or header[0] != expected or header[1] != "blob":
            raise CheckError("invalid_blob_response")
        size = int(header[2])
        value = stream.read(size)
        if len(value) != size or stream.read(1) != b"\n":
            raise CheckError("truncated_blob_response")
        blobs[expected] = value
    return blobs


def physical_lines(content: bytes) -> int:
    normalized = content.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    return normalized.count(b"\n") + int(bool(normalized) and not normalized.endswith(b"\n"))


def source_path(path: str, content: bytes) -> bool:
    candidate = PurePosixPath(path)
    return (
        candidate.suffix in SOURCE_SUFFIXES
        or candidate.name in SOURCE_NAMES
        or candidate.name.startswith("Dockerfile.")
        or (not candidate.suffix and content.startswith(SHEBANG_MARKER))
    )


def _contains_sequence(parts: tuple[str, ...], sequence: tuple[str, ...]) -> bool:
    width = len(sequence)
    return any(parts[i:i + width] == sequence for i in range(len(parts) - width + 1))


def classify(path: str, content: bytes, maintained: bool = False) -> str:
    """Classify by Git path only; directory names come from the tree, not the disk."""
    candidate = PurePosixPath(path)
    directories = candidate.parts[:-1]
    if candidate.name in LOCKFILE_NAMES:
        return CATEGORY_LOCKFILE
    if VENDORED_DIRECTORIES.intersection(directories):
        return CATEGORY_VENDORED
    if GENERATED_DIRECTORIES.intersection(directories) or any(
        marker in candidate.name for marker in GENERATED_NAME_MARKERS
    ):
        return CATEGORY_GENERATED
    if FIXTURE_DIRECTORIES.intersection(directories):
        return CATEGORY_FIXTURE
    if not (maintained or source_path(path, content)):
        return CATEGORY_NON_SOURCE
    if any(_contains_sequence(directories, sequence) for sequence in MIGRATION_DIRECTORIES):
        return CATEGORY_MIGRATION
    return CATEGORY_SOURCE


def inspect_entries(
    entries: dict[str, TreeEntry], blobs: dict[str, bytes],
    maintained_paths: frozenset[str] = frozenset(),
    added_paths: frozenset[str] | None = None,
) -> dict:
    """added_paths=None means every entry is new (inventory/initial commit)."""
    exemptions = {item.path: item for item in EXCLUSIONS}
    if len(exemptions) != len(EXCLUSIONS) or any(
        not all((item.path, item.reason, item.owner, item.provenance))
        or PurePosixPath(item.path).is_absolute()
        or ".." in PurePosixPath(item.path).parts
        or any(c in item.path for c in "*?[")
        for item in EXCLUSIONS
    ):
        raise CheckError("invalid_exclusion_policy")
    checked, warnings, violations, excluded, review = [], [], [], [], []
    for path, entry in sorted(entries.items()):
        content = blobs.get(entry.object_id, b"")
        category = classify(path, content, path in maintained_paths)
        if category == CATEGORY_NON_SOURCE:
            continue
        if path in exemptions:
            excluded.append({**asdict(exemptions[path]), "category": "approved_exclusion"})
            continue
        if category not in {CATEGORY_SOURCE, CATEGORY_MIGRATION}:
            excluded.append({"path": path, "category": category})
            continue
        row = {"path": path, "lines": physical_lines(content)}
        checked.append(row)
        historical = category == CATEGORY_MIGRATION and added_paths is not None and path not in added_paths
        if entry.object_type != "blob" or entry.mode not in REGULAR_FILE_MODES:
            violations.append({**row, "reason": "unsupported_source_entry"})
        elif row["lines"] > MAXIMUM_LINES and historical:
            review.append({**row, "reason": "historical_migration_review"})
        elif row["lines"] > MAXIMUM_LINES:
            violations.append({**row, "reason": "maximum_exceeded"})
        elif row["lines"] > TARGET_LINES:
            warnings.append(row)
    return {
        "checked": checked, "warnings": warnings, "violations": violations,
        "excluded": excluded, "review_required": review,
    }


def evaluate(repo: Path, base: str, head: str, inventory: bool = False) -> dict:
    head_sha = resolve_commit(repo, head)
    all_entries = tree_entries(repo, head_sha)
    maintained_paths = set()
    added_paths = None
    if inventory or base == EMPTY_OBJECT_ID:
        base_sha = None
        selected = all_entries
    else:
        base_sha = resolve_commit(repo, base)
        changes = changed_paths(git(
            repo, "diff", "--name-status", "-z", "--find-renames",
            "--diff-filter=ACMRT", base_sha, head_sha, "--",
        ))
        selected = {change.path: all_entries[change.path] for change in changes if change.path in all_entries}
        added_paths = frozenset(change.path for change in changes if change.added)
        before = tree_entries(repo, base_sha)
        previous = {
            change.path: before[change.previous_path or change.path]
            for change in changes if (change.previous_path or change.path) in before
        }
        old_blobs = read_blobs(repo, previous)
        for change in changes:
            entry = previous.get(change.path)
            if entry and source_path(change.previous_path or change.path, old_blobs.get(entry.object_id, b"")):
                maintained_paths.add(change.path)
    results = inspect_entries(
        selected, read_blobs(repo, selected), frozenset(maintained_paths), added_paths,
    )
    return {
        "event": EVENT_COMPLETED,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "status": "reported" if inventory else ("failed" if results["violations"] else "passed"),
        "component": "source_quality",
        "base_sha": base_sha, "head_sha": head_sha,
        "mode": "inventory" if inventory else "changed_files",
        "target_lines": TARGET_LINES, "maximum_lines": MAXIMUM_LINES,
        "checked_files": len(results["checked"]), **results,
    }


def _escape(value: str, escapes: tuple[tuple[str, str], ...]) -> str:
    for original, replacement in escapes:
        value = value.replace(original, replacement)
    return value


def summary_lines(report: dict, annotations: bool) -> list[str]:
    """Human-readable outcome for stderr; paths are escaped for CI annotations."""
    lines = []
    for row in report["violations"]:
        message = (
            f"{row['lines']} lines exceeds the {MAXIMUM_LINES}-line maximum for "
            "new/modified maintained source; split it by responsibility"
            if row["reason"] == "maximum_exceeded"
            else "symlink or non-regular source entry is not allowed"
        )
        if annotations:
            path = _escape(row["path"], ANNOTATION_PROPERTY_ESCAPES)
            lines.append(f"::error file={path},title=Source size::{_escape(message, ANNOTATION_MESSAGE_ESCAPES)}")
        else:
            lines.append(f"source-size: FAIL {row['path']!r}: {message}")
    for row in report["review_required"]:
        text = f"{row['path']!r} is a historical migration over {MAXIMUM_LINES} lines; scoped review required"
        lines.append(f"::warning ::{_escape(text, ANNOTATION_MESSAGE_ESCAPES)}" if annotations else f"source-size: REVIEW {text}")
    if report["violations"]:
        lines.append(
            f"source-size: {len(report['violations'])} changed file(s) exceed {MAXIMUM_LINES} lines "
            f"(target {TARGET_LINES}). See CONTRIBUTING.md#file-size-and-module-boundaries."
        )
    return lines


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--head", default=DEFAULT_HEAD)
    parser.add_argument("--inventory", action="store_true", help="Report all tracked source as debt; do not fail on size")
    options = parser.parse_args()
    try:
        report = evaluate(options.repo, options.base, options.head, options.inventory)
    except (CheckError, OSError, ValueError, UnicodeError):
        print(json.dumps({"event": EVENT_FAILED, "level": "error", "component": "source_quality", "reason": "source_tree_unavailable"}), file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=True, sort_keys=True))
    if not options.inventory:
        annotations = os.environ.get(GITHUB_ACTIONS_ENV) == "true"
        for line in summary_lines(report, annotations):
            print(line, file=sys.stderr)
    return int(report["status"] == "failed")


if __name__ == "__main__":
    raise SystemExit(main())
