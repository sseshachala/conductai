"""Warn-first logging-redaction and env-config checks on lines added by a change.

Reads blobs from the Git object store only (never worktree paths). Findings are
advisory unless --strict is given; the Source quality workflow runs warn-first.
"""

from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys

from check_source_size import CheckError, git, resolve_commit
from code_quality_constants import (
    ENV_ALLOWED_DIRECTORIES, ENV_ALLOWED_NAME_MARKERS, ENV_ALLOWED_NAMES,
    ENV_GET_ATTRIBUTES, ENV_SCOPE_PREFIX, EVENT_COMPLETED, EVENT_FAILED,
    GITHUB_ACTIONS_ENV, LOG_METHODS, LOG_RECEIVERS, LOG_SCOPE_PREFIXES,
    RULE_ENV_READ, RULE_LOG_REDACTION, SAFE_AFFIX_RE, SENSITIVE_RE,
    SUPPRESSION_MARKERS,
)

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


def sensitive_name(name: str) -> bool:
    return bool(SENSITIVE_RE.search(name)) and not SAFE_AFFIX_RE.search(name)


def expression_names(node: ast.AST) -> list[str]:
    """Identifier-ish names inside an expression, ignoring call results and literals."""
    names = []
    for child in ast.walk(node):
        if isinstance(child, ast.Name):
            names.append(child.id)
        elif isinstance(child, ast.Attribute):
            names.append(child.attr)
        elif isinstance(child, ast.Subscript) and isinstance(child.slice, ast.Constant) \
                and isinstance(child.slice.value, str):
            names.append(child.slice.value)
    return names


def is_log_call(node: ast.Call) -> bool:
    func = node.func
    if not isinstance(func, ast.Attribute) or func.attr not in LOG_METHODS:
        return False
    receiver = func.value
    return isinstance(receiver, ast.Name) and receiver.id in LOG_RECEIVERS


def _expression_is_call_result(node: ast.AST) -> bool:
    # len(token), bool(secret), token[:4] etc. describe a value, not carry it.
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Name) \
        and node.func.id in {"len", "bool", "type", "id", "hash"}


def log_call_findings(call: ast.Call) -> list[str]:
    reasons = []
    for keyword in call.keywords:
        if keyword.arg and sensitive_name(keyword.arg) and not _expression_is_call_result(keyword.value):
            reasons.append(f"keyword '{keyword.arg}'")
    payloads = list(call.args) + [k.value for k in call.keywords if k.arg is None]
    for arg in payloads:
        if isinstance(arg, ast.JoinedStr):
            literal = "".join(v.value for v in arg.values if isinstance(v, ast.Constant))
            for value in arg.values:
                if isinstance(value, ast.FormattedValue) and not _expression_is_call_result(value.value):
                    hits = [n for n in expression_names(value.value) if sensitive_name(n)]
                    if hits:
                        reasons.append(f"f-string value '{hits[0]}'")
            if SENSITIVE_RE.search(literal) and any(isinstance(v, ast.FormattedValue) for v in arg.values) \
                    and not any("f-string value" in r for r in reasons):
                reasons.append("f-string text names a secret field")
        elif isinstance(arg, (ast.Name, ast.Attribute)):
            hits = [n for n in expression_names(arg) if sensitive_name(n)]
            if hits:
                reasons.append(f"argument '{hits[0]}'")
        elif isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr == "format":
            hits = [n for a in arg.args for n in expression_names(a) if sensitive_name(n)]
            if hits:
                reasons.append(f"format argument '{hits[0]}'")
    return reasons


def is_env_read(node: ast.AST) -> bool:
    if isinstance(node, ast.Subscript):
        return _is_environ(node.value)
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
        func = node.func
        if func.attr == "getenv" and isinstance(func.value, ast.Name) and func.value.id == "os":
            return True
        if func.attr in ENV_GET_ATTRIBUTES and _is_environ(func.value):
            return True
    return False


def _is_environ(node: ast.AST) -> bool:
    return isinstance(node, ast.Attribute) and node.attr == "environ" \
        and isinstance(node.value, ast.Name) and node.value.id == "os"


def module_level_nodes(tree: ast.Module):
    """Yield module-scope statements, descending into if/try/with but not defs."""
    stack = list(tree.body)
    while stack:
        statement = stack.pop()
        if isinstance(statement, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            continue
        yield statement
        for field in ("body", "orelse", "finalbody", "handlers"):
            stack.extend(getattr(statement, field, []) or [])


def env_scope(path: str) -> bool:
    if not path.startswith(ENV_SCOPE_PREFIX) or not path.endswith(".py"):
        return False
    pure = PurePosixPath(path)
    if pure.name in ENV_ALLOWED_NAMES or pure.name.startswith("test_"):
        return False
    if any(marker in pure.name for marker in ENV_ALLOWED_NAME_MARKERS):
        return False
    return not (set(pure.parts[:-1]) & ENV_ALLOWED_DIRECTORIES)


def log_scope(path: str) -> bool:
    if not path.endswith(".py") or not path.startswith(LOG_SCOPE_PREFIXES):
        return False
    parts = path.split("/")
    return "tests" not in parts and not parts[-1].startswith("test_")


def touches(node: ast.AST, added: set[int] | None) -> bool:
    if added is None:
        return True
    end = getattr(node, "end_lineno", node.lineno) or node.lineno
    return any(n in added for n in range(node.lineno, end + 1))


def suppressed(lines: list[str], node: ast.AST, rule: str) -> bool:
    end = getattr(node, "end_lineno", node.lineno) or node.lineno
    marker = SUPPRESSION_MARKERS[rule]
    return any(marker in lines[i - 1] for i in range(node.lineno, min(end, len(lines)) + 1))


def analyze(path: str, source: str, added: set[int] | None) -> list[dict]:
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return []
    lines = source.splitlines()
    findings = []
    if log_scope(path):
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and is_log_call(node) and touches(node, added) \
                    and not suppressed(lines, node, RULE_LOG_REDACTION):
                reasons = log_call_findings(node)
                if reasons:
                    findings.append(finding(RULE_LOG_REDACTION, path, node.lineno,
                                            "log call passes a sensitive-looking value: " + "; ".join(sorted(set(reasons)))))
    if env_scope(path):
        for statement in module_level_nodes(tree):
            for node in ast.walk(statement):
                if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                    continue
                if is_env_read(node) and touches(node, added) and not suppressed(lines, node, RULE_ENV_READ):
                    findings.append(finding(RULE_ENV_READ, path, node.lineno,
                                            "module-level environment read outside a config/constants module"))
    unique = {(f["rule"], f["line"]): f for f in findings}
    return [unique[k] for k in sorted(unique, key=lambda k: (k[1], k[0]))]


def finding(rule: str, path: str, line: int, message: str) -> dict:
    return {"rule": rule, "path": path, "line": line, "message": message}


def added_lines(diff: bytes) -> set[int]:
    result: set[int] = set()
    for raw in diff.decode("utf-8", errors="replace").splitlines():
        match = HUNK_RE.match(raw)
        if match:
            start, count = int(match.group(1)), int(match.group(2) or "1")
            result.update(range(start, start + count))
    return result


def evaluate(repo: Path, base: str | None, head: str) -> dict:
    head_sha = resolve_commit(repo, head)
    if base is None:
        names = git(repo, "ls-tree", "-r", "-z", "--name-only", head_sha).split(b"\0")
    else:
        base_sha = resolve_commit(repo, base)
        names = git(repo, "diff", "--name-only", "-z", "--diff-filter=ACMRT",
                    base_sha, head_sha, "--").split(b"\0")
    findings, scanned = [], 0
    for raw in names:
        if not raw:
            continue
        path = raw.decode("utf-8", errors="surrogateescape")
        if not (log_scope(path) or env_scope(path)):
            continue
        try:
            source = git(repo, "show", f"{head_sha}:{path}").decode("utf-8")
        except (CheckError, UnicodeDecodeError):
            continue
        added = None
        if base is not None:
            added = added_lines(git(repo, "diff", "-U0", "--no-color", base_sha, head_sha, "--", path))
        scanned += 1
        findings.extend(analyze(path, source, added))
    return {"event": EVENT_COMPLETED, "generated_at": datetime.now(timezone.utc).isoformat(),
            "scanned_files": scanned, "finding_count": len(findings), "findings": findings}


def annotation(item: dict) -> str:
    message = item["message"].replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")
    path = item["path"].replace("%", "%25").replace(":", "%3A").replace(",", "%2C")
    return f"::warning file={path},line={item['line']},title={item['rule']}::{message}"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=".")
    parser.add_argument("--base", help="merge base; omit with --all")
    parser.add_argument("--head", default="HEAD")
    parser.add_argument("--all", action="store_true", help="scan every tracked file (false-positive audit)")
    parser.add_argument("--strict", action="store_true", help="exit 1 on findings")
    args = parser.parse_args()
    if not args.all and not args.base:
        parser.error("--base is required unless --all is given")
    try:
        report = evaluate(Path(args.repo), None if args.all else args.base, args.head)
    except CheckError as error:
        print(json.dumps({"event": EVENT_FAILED, "reason": str(error)}), file=sys.stderr)
        return 2
    annotate = os.environ.get(GITHUB_ACTIONS_ENV) == "true"
    for item in report["findings"]:
        print(annotation(item) if annotate else f"{item['path']}:{item['line']}: [{item['rule']}] {item['message']}",
              file=sys.stderr)
    print(json.dumps(report, indent=2))
    return 1 if args.strict and report["finding_count"] else 0


if __name__ == "__main__":
    sys.exit(main())
