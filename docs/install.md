# Install, upgrade and remove

How to install, upgrade and fully remove the `conduct-cli` package. Checked
against conduct-cli 0.21.2.

## Supported versions

| Item | Supported |
| --- | --- |
| Python | 3.9 or later (`requires-python >=3.9`). CI runs the CLI tests on 3.9, 3.11 and 3.12. Newer versions install, but CI does not test them. |
| Operating systems | Linux, macOS and Windows (CI matrix: Ubuntu 24.04, latest macOS, latest Windows) |
| Clients for `conduct guard tool` | Claude Code, Codex, Cursor, Windsurf, Copilot CLI |
| Clients read by `conduct scan` | The same five clients |
| Node.js | Needed only for the Conduct MCP bridge (`npx -y mcp-remote@0.18.1`) that Guard setup writes into MCP client configuration. Node 18 or later. |
| CLI release line | Security fixes go to the latest release. See [SECURITY.md](../SECURITY.md#supported-versions). |

Release notes: [packages/conduct-cli/CHANGELOG.md](../packages/conduct-cli/CHANGELOG.md).

## Install

```bash
python -m pip install conduct-cli
python -m pip show conduct-cli | head -2
conduct --help
```

`conduct` has no `--version` flag. `python -m pip show conduct-cli` prints the
installed version.

Use a virtual environment or `pipx install conduct-cli` if you don't want the
CLI in your system Python. Guard hooks run under the interpreter that runs
`conduct`. If you later move the CLI to a different interpreter, run
`conduct guard sync` again so the hooks point at it.

The package installs two commands: `conduct` and `conductguard-post` (a hook
entry point). The older `conduct-mcp` and `conductguard-mcp` commands no longer
exist. MCP clients use the hosted server through `mcp-remote` instead.

## Upgrade

```bash
python -m pip install --upgrade conduct-cli
conduct guard sync      # only if you use Guard: rewrites hook entries for the new version
```

Then restart Claude Code, Codex, Cursor, Windsurf or Copilot CLI so they reload
their hooks. Upgrading the package alone does not update hooks that are already
installed. `conduct guard status` prints `Hook runtime: MISMATCH` when a hook
still runs an older copy of the CLI.

Some releases require a newer API. Check the release's **Upgrade** or
**Server** notes in the [CHANGELOG](../packages/conduct-cli/CHANGELOG.md)
before upgrading against a self-hosted API.

### Automatic updates

Against the hosted service (`https://api.conductai.ai`), most `conduct`
commands check PyPI at most once every 24 hours. If a newer version exists,
they run `pip install --upgrade conduct-cli` and re-run the command. The check
records its result in `~/.conduct/update_check.json`.

- `conduct scan` and `conduct mcp harden` never check.
- The check is skipped when `CI` or `CONDUCT_NO_AUTOUPDATE` is set, when
  `--server` is passed, or when the configured API is not the hosted service.

To pin a version, set `CONDUCT_NO_AUTOUPDATE=1` in your shell profile and
install it explicitly with `python -m pip install conduct-cli==<version>`.

## Remove

Remove in this order. Uninstalling the package first leaves hook entries in
your AI tools that can no longer run. Depending on the client and the hook, every
tool call then shows a hook error or is blocked.

1. **Remove Conduct from each configured tool.** Preview, then apply:

   ```bash
   conduct guard tool remove --tool claude-code --dry-run
   conduct guard tool remove --tool claude-code
   ```

   Repeat for `codex`, `cursor`, `windsurf` and `copilot-cli` as needed. Remove
   deletes only Conduct-owned hooks, MCP entries and the Codex Gateway
   provider. It restores the previous Codex `model_provider` when it was saved.
   It also stops automatic reinstallation for that tool until you run setup
   again. Backups of changed files are kept in
   `~/.conduct/backups/tool-<tool>-<UTC time>/`.

   To temporarily stop Guard on a tool without forgetting it, use `disable`
   instead of `remove`.

2. **Remove Guard text from instruction files** (if `guard sync` added any):

   ```bash
   conduct guard sync --reset-instructions
   ```

3. **Stop the background watcher** if you started it:

   ```bash
   conduct guard watch --stop
   ```

4. **Remove the shell hook.** `guard sync` appends these two lines to
   `~/.zshrc` or `~/.bashrc`. Delete them:

   ```bash
   # Conduct Guard Proxy — managed by `conduct guard sync`
   [ -f ~/.conduct/env ] && . ~/.conduct/env
   ```

   On macOS, `guard sync` also sets `CONDUCT_GATEWAY_TOKEN` for apps launched
   in the current login session. It is cleared at the next logout, or now with
   `launchctl unsetenv CONDUCT_GATEWAY_TOKEN`.

5. **Uninstall the package:**

   ```bash
   python -m pip uninstall conduct-cli
   ```

6. **Delete local state** (optional). `~/.conduct/` holds your sign-in
   credentials, the synced policy, the hook script, backups and verification
   records. Move it aside or delete it only after the steps above:

   ```bash
   mv ~/.conduct ~/.conduct.removed-$(date +%Y%m%d)
   ```

Restart your AI tools and open a new shell afterwards. To confirm nothing
remains, run `conduct scan --format json` before step 5:
`assessment.clients[].conduct_entry_configured` should be `false` for every
client. You can also check the files listed in
[Integrations](integrations/README.md#where-conduct-writes).
