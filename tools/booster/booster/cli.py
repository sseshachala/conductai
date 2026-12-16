from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path

import click

from booster.indexer import SymbolIndexer
from booster.install_files import (  # noqa: F401 - _scrub_mcp_secret re-exported for tests
    _MCP_ENTRY,
    _append_claude_md,
    _append_rules_block,
    _append_verbosity_block,
    _get_instruction_files,
    _install_hook,
    _merge_mcp_json,
    _remove_claude_md,
    _remove_hook,
    _remove_mcp_json,
    _remove_rules_block,
    _remove_verbosity_block,
    _scrub_mcp_secret,
)


_CURSOR_SNIPPET = {
    "mcpServers": {
        "agent-booster": _MCP_ENTRY,
    }
}

_CODEX_SNIPPET = {
    "mcp": {
        "servers": {
            "agent-booster": _MCP_ENTRY,
        }
    }
}


_RULES_BLOCK = """\
<!-- booster:start -->
## Agent Booster — Context-Efficient Reads

Prefer booster MCP tools over native file reads:
- `search_context` instead of searching files — semantic search across all indexed symbols
- `smart_read` instead of reading full files — returns only the relevant symbol slices for a task
- `get_symbols` to survey a file's structure before reading it
- `route_model` at the start of any non-trivial task to pick the right model tier

Run `booster gain` to see token savings.
<!-- booster:end -->"""


@click.group()
def main() -> None:
    pass


@main.command("index")
@click.option("--embed", is_flag=True, default=False)
@click.option("--force", is_flag=True, default=False, help="Re-index all files, ignoring cached hashes.")
@click.option("--tests", is_flag=True, default=False, help="Also build the test-coverage index (symbol_tests table).")
def cmd_index(embed: bool, force: bool, tests: bool) -> None:
    root = Path.cwd()
    indexer = SymbolIndexer(root)
    files, symbols = indexer.index_all(embed=embed, force=force)
    if force:
        click.echo(f"Indexed {files} files, {symbols} symbols. (forced full re-index)")
    else:
        click.echo(f"Indexed {files} changed files, {symbols} symbols. (use --force to re-index all)")
    if tests:
        test_files, refs = indexer.index_tests()
        click.echo(f"Test index: scanned {test_files} test files, recorded {refs} symbol references.")


@main.command("index-push")
def cmd_index_push() -> None:
    """Push local symbol index to team workspace via Guard channel."""
    import gzip, json as _json, urllib.request, urllib.error
    root = Path.cwd()
    cfg_path = Path.home() / ".conductguard" / "config.json"
    if not cfg_path.exists():
        click.echo("Not connected — run: conduct guard sync", err=True)
        raise SystemExit(1)
    cfg = _json.loads(cfg_path.read_text())
    workspace_id = cfg.get("workspace_id", "")
    api_key = cfg.get("api_key", "")
    member_token = cfg.get("member_token", "")
    base_url = cfg.get("api_url", "https://api.conductai.ai").rstrip("/")
    if not workspace_id or (not api_key and not member_token):
        click.echo("Guard config missing credentials — run: conduct guard sync", err=True)
        raise SystemExit(1)

    indexer = SymbolIndexer(root)
    symbols = indexer.export_symbols()
    if not symbols:
        click.echo("No symbols indexed yet — run: booster index")
        return

    repo_key = SymbolIndexer.repo_key(root)
    payload = gzip.compress(_json.dumps({"repo_key": repo_key, "symbols": symbols}).encode())
    headers: dict[str, str] = {"Content-Type": "application/octet-stream", "Content-Encoding": "gzip"}
    if api_key:
        headers["X-Api-Key"] = api_key
    elif member_token:
        headers["Authorization"] = f"Bearer {member_token}"

    try:
        req = urllib.request.Request(
            f"{base_url}/guard/booster-index?workspace_id={workspace_id}&repo_key={repo_key}",
            data=payload, headers=headers, method="POST",
        )
        with urllib.request.urlopen(req, timeout=30):
            pass
        click.echo(f"Pushed {len(symbols):,} symbols (repo: {repo_key})")
    except urllib.error.URLError as e:
        click.echo(f"Push failed: {e}", err=True)
        raise SystemExit(1)


@main.command("index-pull")
def cmd_index_pull() -> None:
    """Pull team symbol index from workspace and merge into local index."""
    import gzip, json as _json, urllib.request, urllib.error
    root = Path.cwd()
    cfg_path = Path.home() / ".conductguard" / "config.json"
    if not cfg_path.exists():
        click.echo("Not connected — run: conduct guard sync", err=True)
        raise SystemExit(1)
    cfg = _json.loads(cfg_path.read_text())
    workspace_id = cfg.get("workspace_id", "")
    api_key = cfg.get("api_key", "")
    member_token = cfg.get("member_token", "")
    base_url = cfg.get("api_url", "https://api.conductai.ai").rstrip("/")

    repo_key = SymbolIndexer.repo_key(root)
    headers: dict[str, str] = {}
    if api_key:
        headers["X-Api-Key"] = api_key
    elif member_token:
        headers["Authorization"] = f"Bearer {member_token}"

    try:
        req = urllib.request.Request(
            f"{base_url}/guard/booster-index?workspace_id={workspace_id}&repo_key={repo_key}",
            headers=headers,
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read()
        data = _json.loads(gzip.decompress(raw))
        symbols = data.get("symbols", [])
    except urllib.error.HTTPError as e:
        if e.code == 404:
            click.echo("No team index found for this repo yet — push one first: booster index-push")
        else:
            click.echo(f"Pull failed: {e}", err=True)
        return
    except urllib.error.URLError as e:
        click.echo(f"Pull failed: {e}", err=True)
        raise SystemExit(1)

    indexer = SymbolIndexer(root)
    imported = indexer.import_symbols(symbols)
    click.echo(f"Merged {imported:,} new symbols from team index (repo: {repo_key})")


@main.command("embed")
def cmd_embed() -> None:
    root = Path.cwd()
    indexer = SymbolIndexer(root)
    n = indexer.build_embeddings()
    click.echo(f"Built embeddings for {n} symbols.")


@main.command("search")
@click.argument("query")
def cmd_search(query: str) -> None:
    """Semantic (vector) search across indexed symbols. Falls back to keyword if no embeddings."""
    root = Path.cwd()
    indexer = SymbolIndexer(root)
    results = indexer.vector_search(query)
    if not results:
        click.echo("No matches.")
        return
    for r in results:
        click.echo(f"{r['file']}:{r['start_line']}  {r['kind']} {r['name']}  {r['signature']}")


@main.command("smart-read")
@click.argument("file_path")
@click.argument("task", default="")
def cmd_smart_read(file_path: str, task: str) -> None:
    """Return only the relevant symbol slices from a file. With no task, returns a symbol outline."""
    import sys
    from booster.retriever import smart_read
    from booster.stats import StatsTracker

    root = Path.cwd()
    indexer = SymbolIndexer(root)

    path = Path(file_path)
    if not path.is_absolute():
        path = root / path
    if not path.exists():
        click.echo(f"File not found: {file_path}", err=True)
        sys.exit(1)

    try:
        rel = str(path.relative_to(root))
    except ValueError:
        rel = str(path)

    full_text = path.read_text(encoding="utf-8", errors="replace")

    if not task:
        # No task = the Read-gate hook. Config files (YAML) pass through to a full
        # Read — agents edit them whole. Fixes already-installed hooks too.
        from booster.langs import is_gated
        if not is_gated(path):
            sys.exit(0)
        # Return full symbol outline so Claude can decide what to read
        symbols = indexer.get_symbols(rel)
        if not symbols:
            sys.exit(0)  # not indexed — let the hook fall through to Read
        lines = [
            f"# {s['kind']} {s['name']}  (lines {s['start_line']}–{s['end_line']})\n{s['signature']}"
            for s in symbols
        ]
        outline = f"# Symbol outline: {rel}  ({len(symbols)} symbols)\n\n" + "\n\n".join(lines)
        click.echo(outline)
        tracker = StatsTracker(root)
        tracker.record(rel, full_text, outline, "outline")
        return

    result = smart_read(path, task, indexer)

    tracker = StatsTracker(root)
    tracker.record(rel, full_text, result, task)

    click.echo(result)


@main.command("serve")
def cmd_serve() -> None:
    from booster.mcp_server import serve
    asyncio.run(serve())


@main.command("init")
@click.argument("platform", type=click.Choice(["claude", "cursor", "windsurf", "codex", "all"]))
@click.option("--yes", "-y", is_flag=True, default=False, help="Skip confirmation prompt.")
def cmd_init(platform: str, yes: bool) -> None:
    root = Path.cwd()

    if platform in ("claude", "all"):
        click.echo()
        click.echo("Agent Booster — Claude Code setup")
        click.echo("\u2500" * 34)
        click.echo("This will make the following changes:")
        click.echo(f"  + .mcp.json                        (add agent-booster MCP server)")
        click.echo(f"  + CLAUDE.md                        (append booster usage rules)")
        click.echo(f"  + .claude/settings.json            (add PreToolUse + UserPromptSubmit hooks)")
        click.echo(f"  + .claude/hooks/booster-gate.py        (blocks Read on indexed files)")
        click.echo(f"  + .claude/hooks/booster-grep-nudge.py  (nudges semantic Grep to search_context)")
        click.echo(f"  + .claude/hooks/booster-route.py       (recommends model tier each turn)")
        click.echo()
        click.echo("All changes are reversible: run 'booster remove claude' to undo.")
        click.echo()

        if not yes:
            click.confirm("Proceed?", default=True, abort=True)

        _merge_mcp_json(root)
        _append_claude_md(root)
        _install_hook(root)

        click.echo()
        click.echo("Indexing repo…")
        import subprocess as _sp
        r = _sp.run(["booster", "index"], cwd=str(root))
        if r.returncode == 0:
            click.echo("Building embeddings…")
            _sp.run(["booster", "embed"], cwd=str(root))

        click.echo()
        click.echo("Done. Hooks are active immediately — no restart needed.")
        click.echo("Optional: restart Claude Code to also activate the MCP server tools.")
        click.echo("To remove at any time: booster remove claude")

    if platform in ("cursor", "all"):
        mcp_path = root / ".cursor" / "mcp.json"
        rules_path = root / ".cursorrules"
        click.echo()
        click.echo("Agent Booster — Cursor setup")
        click.echo("\u2500" * 28)
        click.echo("This will make the following changes:")
        click.echo(f"  + .cursor/mcp.json   (add agent-booster MCP server)")
        click.echo(f"  + .cursorrules       (append booster usage rules)")
        click.echo()
        click.echo("Reversible: run 'booster remove cursor' to undo.")
        click.echo()

        if not yes:
            click.confirm("Proceed?", default=True, abort=True)

        mcp_path.parent.mkdir(exist_ok=True)
        existing: dict = json.loads(mcp_path.read_text()) if mcp_path.exists() else {}
        existing.setdefault("mcpServers", {})["agent-booster"] = _MCP_ENTRY
        mcp_path.write_text(json.dumps(existing, indent=2) + "\n")
        click.echo(f"  wrote .cursor/mcp.json")
        _append_rules_block(rules_path, _RULES_BLOCK, ".cursorrules")
        click.echo()
        click.echo("Done. Restart Cursor to activate the MCP server.")
        click.echo("To keep the index fresh, add to your shell profile (~/.zshrc or ~/.bashrc):")
        click.echo("  cd <project> && booster start")
        click.echo("Or run 'booster start' once per session before opening Cursor.")
        click.echo("To remove: booster remove cursor")

    if platform in ("windsurf", "all"):
        mcp_path = Path.home() / ".windsurf" / "mcp.json"
        rules_path = root / ".windsurfrules"
        click.echo()
        click.echo("Agent Booster — Windsurf setup")
        click.echo("\u2500" * 30)
        click.echo("This will make the following changes:")
        click.echo(f"  + ~/.windsurf/mcp.json  (add agent-booster MCP server)")
        click.echo(f"  + .windsurfrules        (append booster usage rules)")
        click.echo()
        click.echo("Reversible: run 'booster remove windsurf' to undo.")
        click.echo()

        if not yes:
            click.confirm("Proceed?", default=True, abort=True)

        mcp_path.parent.mkdir(parents=True, exist_ok=True)
        existing2: dict = json.loads(mcp_path.read_text()) if mcp_path.exists() else {}
        existing2.setdefault("mcpServers", {})["agent-booster"] = _MCP_ENTRY
        mcp_path.write_text(json.dumps(existing2, indent=2) + "\n")
        click.echo(f"  wrote ~/.windsurf/mcp.json")
        _append_rules_block(rules_path, _RULES_BLOCK, ".windsurfrules")
        click.echo()
        click.echo("Done. Restart Windsurf to activate the MCP server.")
        click.echo("To keep the index fresh, add to your shell profile (~/.zshrc or ~/.bashrc):")
        click.echo("  cd <project> && booster start")
        click.echo("Or run 'booster start' once per session before opening Windsurf.")
        click.echo("To remove: booster remove windsurf")

    if platform in ("codex", "all"):
        agents_md = root / "AGENTS.md"
        codex_cfg = Path.home() / ".codex" / "config.json"
        click.echo()
        click.echo("Agent Booster — Codex setup")
        click.echo("\u2500" * 27)
        click.echo("This will make the following changes:")
        click.echo(f"  + ~/.codex/config.json  (add agent-booster MCP server)")
        click.echo(f"  + AGENTS.md             (append booster usage rules)")
        click.echo()
        click.echo("Reversible: run 'booster remove codex' to undo.")
        click.echo()

        if not yes:
            click.confirm("Proceed?", default=True, abort=True)

        codex_cfg.parent.mkdir(parents=True, exist_ok=True)
        existing3: dict = json.loads(codex_cfg.read_text()) if codex_cfg.exists() else {}
        existing3.setdefault("mcp", {}).setdefault("servers", {})["agent-booster"] = _MCP_ENTRY
        codex_cfg.write_text(json.dumps(existing3, indent=2) + "\n")
        click.echo(f"  wrote ~/.codex/config.json")
        _append_rules_block(agents_md, _RULES_BLOCK, "AGENTS.md")
        click.echo()
        click.echo("Done.")
        click.echo("To keep the index fresh, add to your shell profile (~/.zshrc or ~/.bashrc):")
        click.echo("  cd <project> && booster start")
        click.echo("Or run 'booster start' once per session before opening Codex.")
        click.echo("To remove: booster remove codex")


@main.command("remove")
@click.argument("platform", type=click.Choice(["claude", "cursor", "windsurf", "codex", "all"]))
def cmd_remove(platform: str) -> None:
    root = Path.cwd()

    if platform in ("claude", "all"):
        click.echo("Removing booster from Claude Code:")
        _remove_mcp_json(root)
        _remove_claude_md(root)
        _remove_hook(root)
        click.echo("Done.")

    if platform in ("cursor", "all"):
        click.echo("Removing booster from Cursor:")
        mcp_path = root / ".cursor" / "mcp.json"
        if mcp_path.exists():
            data = json.loads(mcp_path.read_text())
            data.get("mcpServers", {}).pop("agent-booster", None)
            mcp_path.write_text(json.dumps(data, indent=2) + "\n")
            click.echo("  cleaned .cursor/mcp.json")
        _remove_rules_block(root / ".cursorrules", ".cursorrules")
        click.echo("Done.")

    if platform in ("windsurf", "all"):
        click.echo("Removing booster from Windsurf:")
        mcp_path = Path.home() / ".windsurf" / "mcp.json"
        if mcp_path.exists():
            data = json.loads(mcp_path.read_text())
            data.get("mcpServers", {}).pop("agent-booster", None)
            mcp_path.write_text(json.dumps(data, indent=2) + "\n")
            click.echo("  cleaned ~/.windsurf/mcp.json")
        _remove_rules_block(root / ".windsurfrules", ".windsurfrules")
        click.echo("Done.")

    if platform in ("codex", "all"):
        click.echo("Removing booster from Codex:")
        codex_cfg = Path.home() / ".codex" / "config.json"
        if codex_cfg.exists():
            data = json.loads(codex_cfg.read_text())
            data.get("mcp", {}).get("servers", {}).pop("agent-booster", None)
            codex_cfg.write_text(json.dumps(data, indent=2) + "\n")
            click.echo("  cleaned ~/.codex/config.json")
        _remove_rules_block(root / "AGENTS.md", "AGENTS.md")
        click.echo("Done.")


@main.command("start")
@click.option("--foreground", "-f", is_flag=True, default=False, help="Run in foreground (don't fork).")
def cmd_start(foreground: bool) -> None:
    """Bootstrap and start Agent Booster — init, index, and start daemon in one step."""
    from booster.daemon import BoosterDaemon, daemon_ping, start_daemon
    import subprocess as _sp

    root = Path.cwd()

    if foreground:
        click.echo(f"Booster daemon running in foreground (pid {os.getpid()}).")
        BoosterDaemon(root).run()
        return

    # ── 1. Already running? ───────────────────────────────────────────────
    existing = daemon_ping(root)
    if existing:
        click.echo(f"Already running  pid={existing['pid']}  uptime={existing['uptime']}s")
        return

    # ── 2. Detect which AI tools are present ─────────────────────────────
    def _is_wired(platform: str) -> bool:
        if platform == "claude":
            p = root / ".mcp.json"
            return p.exists() and "agent-booster" in p.read_text()
        if platform == "cursor":
            p = root / ".cursor" / "mcp.json"
            return p.exists() and "agent-booster" in p.read_text()
        if platform == "windsurf":
            p = Path.home() / ".windsurf" / "mcp.json"
            return p.exists() and "agent-booster" in p.read_text()
        if platform == "codex":
            p = Path.home() / ".codex" / "config.json"
            return p.exists() and "agent-booster" in p.read_text()
        return False

    def _is_present(platform: str) -> bool:
        if platform == "claude":
            return (root / ".claude").exists() or (root / "CLAUDE.md").exists()
        if platform == "cursor":
            return (root / ".cursor").exists() or (root / ".cursorrules").exists()
        if platform == "windsurf":
            return (root / ".windsurfrules").exists() or (Path.home() / ".windsurf").exists()
        if platform == "codex":
            return (root / "AGENTS.md").exists() or (Path.home() / ".codex").exists()
        return False

    platforms = ["claude", "cursor", "windsurf", "codex"]
    to_init = [p for p in platforms if _is_present(p) and not _is_wired(p)]

    if to_init:
        click.echo(f"Detected: {', '.join(to_init)} — wiring Agent Booster...")
        for platform in to_init:
            _sp.run(["booster", "init", platform, "--yes"], cwd=str(root))

    # ── 3. Index if no DB or DB is empty ─────────────────────────────────
    db_path = root / ".booster" / "symbols.db"
    needs_index = not db_path.exists()
    if not needs_index:
        import sqlite3 as _sq
        try:
            n = _sq.connect(str(db_path)).execute("SELECT COUNT(*) FROM symbols").fetchone()[0]
            needs_index = (n == 0)
        except Exception:
            needs_index = True

    if needs_index:
        click.echo("Indexing project (first time)...")
        _sp.run(["booster", "index"], cwd=str(root))
        click.echo("Building embeddings...")
        _sp.run(["booster", "embed"], cwd=str(root))

    # ── 4. Start daemon ───────────────────────────────────────────────────
    result = start_daemon(root)
    if result is True:
        info = daemon_ping(root)
        pid = info["pid"] if info else "?"
        click.echo(f"Booster running  pid={pid}  model warm  file watcher active")
        click.echo("Tip: run 'booster status' to check, 'booster stop' to stop.")
    elif result is False:
        # start_daemon returns False only when already running — guarded above, shouldn't reach here
        click.echo("Daemon already running.")
    else:
        click.echo("Failed to start daemon. Error output:", err=True)
        click.echo(result, err=True)
        click.echo(f"Full log: {root / '.booster' / 'daemon.log'}", err=True)
        click.echo("If sentence-transformers is missing: pip install 'agent-booster[full]'", err=True)


@main.command("stop")
def cmd_stop() -> None:
    """Stop the running booster daemon."""
    from booster.daemon import stop_daemon
    root = Path.cwd()
    ok = stop_daemon(root)
    click.echo("Daemon stopped." if ok else "No daemon running.")


@main.command("status")
def cmd_status() -> None:
    """Show booster daemon status."""
    from booster.daemon import daemon_ping
    root = Path.cwd()
    info = daemon_ping(root)
    if info:
        uptime = info.get("uptime", 0)
        mins, secs = divmod(uptime, 60)
        click.echo(f"Daemon running  pid={info['pid']}  uptime={mins}m{secs}s  model={info.get('model', '?')}")
        click.echo("File watcher: active (2s debounce)")
    else:
        click.echo("Daemon not running. Start with: booster start")


@main.command("route")
@click.argument("task")
def cmd_route(task: str) -> None:
    from booster.mcp_server import _route_model

    root = Path.cwd()
    indexer = SymbolIndexer(root)
    result = _route_model(indexer, task, [])
    click.echo(f"{result['model']}  ({result['reason']})")


@main.command("gain")
@click.option("--format", "-f", "fmt", type=click.Choice(["text", "json"]), default="text")
@click.option("--team", is_flag=True, default=False, help="Show team-wide savings from Guard (requires conduct guard sync)")
def cmd_gain(fmt: str, team: bool) -> None:
    if team:
        _cmd_gain_team(fmt)
        return

    from booster.stats import StatsTracker

    root = Path.cwd()
    tracker = StatsTracker(root)
    s = tracker.summary()

    if fmt == "json":
        cs = tracker.crusher_summary()
        provider_file = root / ".booster" / "provider"
        provider = provider_file.read_text().strip() if provider_file.exists() else "unknown"
        click.echo(json.dumps({
            **s,
            "crusher": cs,
            "cache_align": {
                "active": provider == "anthropic",
                "provider": provider,
            },
        }))
        return

    if s["total_reads"] == 0:
        click.echo("No data yet. Use booster serve and make some smart_read calls first.")
        return

    click.echo()
    click.echo("Agent Booster — Token Savings Report")
    click.echo("\u2500" * 37)
    click.echo(f"Active days:        {s['active_days']:,}")
    click.echo(f"Total reads:        {s['total_reads']:,}")
    click.echo(f"Tokens served:      {s['slice_tokens']:,}")
    click.echo(f"Tokens saved:       {s['saved_tokens']:,}")
    click.echo(f"Savings rate:       {s['savings_pct']:.0f}%")

    if s["top_files"]:
        click.echo()
        click.echo("Top files by savings:")
        for entry in s["top_files"]:
            name = Path(entry["file"]).name
            click.echo(f"  {name:<24} {entry['saved']:,} tokens saved  ({entry['reads']} reads)")

    # --- Output savings section ---
    verbosity_json = root / ".booster" / "verbosity.json"
    active_verbosity: str | None = None
    if verbosity_json.exists():
        try:
            vdata = json.loads(verbosity_json.read_text())
            active_verbosity = vdata.get("mode")
        except Exception:
            pass

    os_data = tracker.output_summary()
    has_output_data = os_data["sessions_count"] > 0 or active_verbosity is not None

    if has_output_data:
        _VERBOSITY_SAVINGS_RATE = {"lite": 0.30, "full": 0.55, "ultra": 0.75}
        mode_label = active_verbosity or "none"

        if os_data["sessions_count"] > 0:
            # Savings from sessions where actual tokens were captured by stop hook
            real_saved = os_data["total_real_saved"] or 0
            # Savings from legacy estimated-only sessions (pre-stop-hook)
            est_base = os_data["total_estimated"] or 0
            rate = _VERBOSITY_SAVINGS_RATE.get(mode_label, 0.0)
            est_saved = int(est_base * rate) if est_base and rate else 0
            total_output_saved = real_saved + est_saved
            has_real = real_saved > 0
            estimated_note = "" if has_real else "  (estimated)"
            display_rate = int(rate * 100) if rate else 0
        else:
            total_output_saved = 0
            estimated_note = "  (no sessions yet)"
            display_rate = 0

        click.echo()
        click.echo(f"Output savings (verbosity: {mode_label}):")
        click.echo(f"  Sessions tracked:   {os_data['sessions_count']:,}")
        click.echo(f"  Tokens saved:       ~{total_output_saved:,}{estimated_note}")
        click.echo(f"  Savings rate:       ~{display_rate}%")

        combined = s["saved_tokens"] + total_output_saved
        click.echo()
        click.echo(f"Combined savings:     ~{combined:,} tokens")

    # SmartCrusher stats
    cs = tracker.crusher_summary()
    if cs["count"] > 0:
        click.echo()
        click.echo("SmartCrusher (output compression):")
        click.echo(f"  Compressions:       {cs['count']:,}")
        click.echo(f"  Bytes saved:        {cs['saved_bytes']:,}")
        click.echo(f"  Savings rate:       {cs['savings_pct']:.0f}%")

    # Cache-alignment: only meaningful for Anthropic (KV cache prefix stabilization)
    provider_file = root / ".booster" / "provider"
    if provider_file.exists() and provider_file.read_text().strip() == "anthropic":
        click.echo()
        click.echo("Cache alignment:      active (Anthropic KV cache)")
        click.echo("  Tool list sorted alphabetically — stable prefix on every request.")


@main.command("learn")
@click.option("--dry-run", is_flag=True, default=False, help="Print rules without writing to CLAUDE.md")
def cmd_learn(dry_run: bool) -> None:
    """Mine failed runs and local stats → write corrections to CLAUDE.md."""
    from booster.learner import mine, write_to_claude_md
    root = Path.cwd()
    rules = mine(root)
    if not rules:
        click.echo("Nothing learned yet — run more sessions first.")
        return
    if dry_run:
        click.echo(f"Would write {len(rules)} rule(s) to CLAUDE.md:\n")
        for rule in rules:
            click.echo(f"  - {rule}")
        return
    msg = write_to_claude_md(root, rules)
    click.echo(msg)
    for rule in rules:
        click.echo(f"  - {rule}")


@main.command("verbosity")
@click.argument("mode", type=click.Choice(["lite", "full", "ultra", "off"]))
def cmd_verbosity(mode: str) -> None:
    """Set verbosity mode for AI coding assistants (lite/full/ultra/off)."""
    root = Path.cwd()
    files = _get_instruction_files(root)

    if not files:
        click.echo(
            "No instruction files found (CLAUDE.md, AGENTS.md, .cursorrules, "
            ".windsurfrules, .aider.conf.yml). Create one first."
        )
        raise SystemExit(1)

    verbosity_json = root / ".booster" / "verbosity.json"
    (root / ".booster").mkdir(exist_ok=True)

    if mode == "off":
        for path, label in files:
            _remove_verbosity_block(path)
            click.echo(f"  removed verbosity block from {label}")
        if verbosity_json.exists():
            verbosity_json.unlink()
        click.echo("Verbosity mode disabled.")
        return

    import datetime as _dt
    for path, label in files:
        _append_verbosity_block(path, mode)
        click.echo(f"  updated {label}")

    verbosity_json.write_text(
        json.dumps({"mode": mode, "set_at": _dt.datetime.now(_dt.timezone.utc).isoformat()})
    )
    click.echo(f"Verbosity set to '{mode}' in {len(files)} file(s).")


@main.command("compress")
@click.option("--dry-run", is_flag=True, default=False, help="Show savings without writing files.")
def cmd_compress(dry_run: bool) -> None:
    """Compress memory and instruction files to reduce input context tokens."""
    import anthropic as _anthropic

    root = Path.cwd()
    targets: list[Path] = []

    # memory/*.md in cwd
    mem_dir = root / "memory"
    if mem_dir.is_dir():
        targets.extend(sorted(mem_dir.glob("*.md")))

    # CLAUDE.md in cwd
    claude_md = root / "CLAUDE.md"
    if claude_md.exists():
        targets.append(claude_md)

    # ~/.claude/CLAUDE.md (global)
    global_claude = Path.home() / ".claude" / "CLAUDE.md"
    if global_claude.exists():
        targets.append(global_claude)

    if not targets:
        click.echo("No files found to compress.")
        return

    # Get API key
    api_key = os.environ.get("ANTHROPIC_API_KEY")
    if not api_key:
        config_path = root / ".booster" / "config.json"
        if config_path.exists():
            try:
                cfg = json.loads(config_path.read_text())
                api_key = cfg.get("ANTHROPIC_API_KEY") or cfg.get("api_key")
            except Exception:
                pass
    if not api_key:
        click.echo("ANTHROPIC_API_KEY not set. Export it or add to .booster/config.json.", err=True)
        raise SystemExit(1)

    client = _anthropic.Anthropic(api_key=api_key)

    _COMPRESS_PROMPT = """\
Compress the following instruction/memory file. Rules:
- Remove filler words, redundant phrases, verbose explanations
- Preserve ALL facts, rules, file paths, code patterns, decisions
- Keep code blocks exactly as-is
- Tighten prose: "In order to" → "To", "It is important that" → "Must", etc.
- Target: 40-50% reduction in character count
- Output ONLY the compressed content, no commentary

Content:
{content}"""

    total_orig = 0
    total_comp = 0

    click.echo()
    if dry_run:
        click.echo("Compress — dry run (no files written)")
    else:
        click.echo("Compress — compressing files")
    click.echo("\u2500" * 40)

    for path in targets:
        original = path.read_text()
        if not original.strip():
            click.echo(f"  {path.name:<32} (empty, skipped)")
            continue

        try:
            response = client.messages.create(
                model="claude-haiku-4-5-20251001",
                max_tokens=4096,
                messages=[
                    {
                        "role": "user",
                        "content": _COMPRESS_PROMPT.format(content=original),
                    }
                ],
            )
            compressed = response.content[0].text
        except Exception as exc:
            click.echo(f"  {path.name:<32} ERROR: {exc}")
            continue

        orig_chars = len(original)
        comp_chars = len(compressed)
        reduction = round((1 - comp_chars / orig_chars) * 100, 1) if orig_chars else 0.0

        total_orig += orig_chars
        total_comp += comp_chars

        if dry_run:
            click.echo(
                f"  {path.name:<32} {orig_chars:,} → {comp_chars:,} chars  "
                f"({reduction:.0f}% reduction)"
            )
        else:
            path.write_text(compressed)
            click.echo(
                f"  {path.name:<32} {orig_chars:,} → {comp_chars:,} chars  "
                f"({reduction:.0f}% reduction)  written"
            )

    if total_orig:
        total_reduction = round((1 - total_comp / total_orig) * 100, 1)
        click.echo()
        click.echo(
            f"Total: {total_orig:,} → {total_comp:,} chars  "
            f"({total_reduction:.0f}% reduction)"
        )
        if dry_run:
            click.echo("Run without --dry-run to apply changes.")


def _cmd_gain_team(fmt: str) -> None:
    """Fetch team-wide savings summary from Guard API."""
    import urllib.request as req_lib

    guard_cfg_path = Path.home() / ".conductguard" / "config.json"
    if not guard_cfg_path.exists():
        click.echo("No Guard config found. Run: conduct guard sync", err=True)
        raise SystemExit(1)

    cfg          = json.loads(guard_cfg_path.read_text())
    workspace_id = cfg.get("workspace_id", "")
    api_key      = cfg.get("api_key", "")
    api_url      = cfg.get("api_url", "https://api.conductai.ai").rstrip("/")

    if not workspace_id:
        click.echo("workspace_id missing from Guard config. Run: conduct guard sync", err=True)
        raise SystemExit(1)

    url = f"{api_url}/guard/savings/summary?workspace_id={workspace_id}"
    request = req_lib.Request(url, headers={"Authorization": f"Bearer {api_key}"} if api_key else {})
    try:
        with req_lib.urlopen(request, timeout=10) as resp:
            data = json.loads(resp.read())
    except Exception as exc:
        click.echo(f"Failed to fetch team savings: {exc}", err=True)
        raise SystemExit(1)

    if fmt == "json":
        click.echo(json.dumps(data))
        return

    tt           = data.get("team_total", {})
    by_member    = data.get("by_member", [])
    rtk_tok      = tt.get("rtk_saved_tokens", 0)
    rtk_usd      = tt.get("rtk_saved_usd", 0.0)
    boost_tok    = tt.get("booster_saved_tokens", 0)
    boost_usd    = tt.get("booster_saved_usd", 0.0)
    total_tok    = rtk_tok + boost_tok
    total_usd    = rtk_usd + boost_usd

    def _fmt(n: int) -> str:
        if n >= 1_000_000: return f"{n/1_000_000:.1f}M"
        if n >= 1_000:     return f"{n/1_000:.0f}k"
        return str(n)

    click.echo()
    click.echo("Conduct Guard — Team Savings Report")
    click.echo("\u2500" * 38)
    click.echo(f"Developers reporting: {len(by_member)}")
    click.echo(f"RTK tokens saved:     {_fmt(rtk_tok)}  (${rtk_usd:.2f})")
    click.echo(f"Booster tokens saved: {_fmt(boost_tok)}  (${boost_usd:.2f})")
    click.echo(f"Combined savings:     {_fmt(total_tok)} tokens  ${total_usd:.2f}")

    if by_member:
        click.echo()
        click.echo(f"  {'Developer':<32} {'RTK':>8} {'Booster':>9} {'Total $':>8}")
        click.echo("  " + "\u2500" * 62)
        for m in by_member:
            mt = m.get("rtk_saved_tokens", 0) + m.get("booster_saved_tokens", 0)
            mu = m.get("rtk_saved_usd", 0.0) + m.get("booster_saved_usd", 0.0)
            click.echo(
                f"  {m['member_email']:<32} "
                f"{_fmt(m.get('rtk_saved_tokens', 0)):>8} "
                f"{_fmt(m.get('booster_saved_tokens', 0)):>9} "
                f"${mu:>7.2f}"
            )


# ── booster debt ──────────────────────────────────────────────────────────────

@main.command("debt")
@click.option("--fix", is_flag=True, default=False, help="Suggest fixes for duplicates and no-trigger markers")
def cmd_debt(fix: bool) -> None:
    """Harvest ponytail: shortcuts and detect duplicate files across the codebase."""
    import hashlib
    import re

    root = Path.cwd()
    _EXT = {".py", ".ts", ".tsx", ".js", ".jsx", ".go", ".rs", ".rb", ".java"}
    _SKIP = {"node_modules", ".git", "__pycache__", ".venv", "venv", "dist", "build", ".next"}

    # ── 1. Collect all source files ──────────────────────────────────────────
    files: list[Path] = []
    for p in root.rglob("*"):
        if p.suffix not in _EXT:
            continue
        if any(s in p.parts for s in _SKIP):
            continue
        files.append(p)

    # ── 2. Scan for ponytail: comments ───────────────────────────────────────
    _PT = re.compile(r"#\s*ponytail:\s*(.+)", re.IGNORECASE)
    markers: list[tuple[str, int, str]] = []  # (rel_path, line, text)
    for f in files:
        try:
            for i, line in enumerate(f.read_text(errors="replace").splitlines(), 1):
                m = _PT.search(line)
                if m:
                    markers.append((str(f.relative_to(root)), i, m.group(1).strip()))
        except OSError:
            pass

    # ── 3. Detect duplicate files ─────────────────────────────────────────────
    hashes: dict[str, list[str]] = {}
    for f in files:
        try:
            h = hashlib.sha256(f.read_bytes()).hexdigest()
            hashes.setdefault(h, []).append(str(f.relative_to(root)))
        except OSError:
            pass
    dupes = {h: paths for h, paths in hashes.items() if len(paths) > 1}

    # ── 4. Output ─────────────────────────────────────────────────────────────
    click.echo()
    click.echo("Agent Booster — Debt Ledger")
    click.echo("─" * 60)

    if markers:
        click.echo(f"\n{'LOCATION':<40} {'NOTE'}")
        click.echo("─" * 60)
        for rel, lineno, text in markers:
            loc = f"{rel}:{lineno}"
            # flag entries with no upgrade trigger (no "if", "when", "until", "add when")
            has_trigger = bool(re.search(r"\bif\b|\bwhen\b|\buntil\b|\badd\b", text, re.I))
            flag = "" if has_trigger else "  ⚠ no-trigger"
            click.echo(f"  {loc:<38} {text}{flag}")
    else:
        click.echo("\n  No ponytail: markers found.")

    if dupes:
        click.echo(f"\n{'DUPLICATE FILES':}")
        click.echo("─" * 60)
        for paths in dupes.values():
            click.echo(f"\n  Identical ({len(paths)} copies):")
            for p in paths:
                click.echo(f"    {p}")
            if fix:
                keeper = min(paths, key=len)
                others = [p for p in paths if p != keeper]
                click.echo(f"    → keep: {keeper}")
                for o in others:
                    click.echo(f"    → replace with symlink: ln -sf {Path(keeper).resolve()} {o}")
    else:
        click.echo("\n  No duplicate files detected.")

    no_trigger = sum(1 for _, _, t in markers if not re.search(r"\bif\b|\bwhen\b|\buntil\b|\badd\b", t, re.I))
    click.echo(f"\nSummary: {len(markers)} marker(s) · {no_trigger} no-trigger ⚠ · {len(dupes)} duplicate set(s)")
    click.echo()

# ponytail: telemetry error interceptor (#718)
from .log_util import install_error_interceptor as _ei
main = _ei(main)
