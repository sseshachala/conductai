# Local scan demo project

A deliberately weak MCP configuration for the [quickstart](../../quickstart.md).
Nothing here is real: the package and host do not exist, and the file holds no
credentials.

```bash
conduct scan --project docs/examples/local-scan-demo
```

Expected with conduct-cli 0.21.2: `Status: complete`, three findings, exit 0.

| Rule | Severity | Why |
| --- | --- | --- |
| MCP-002 | high | `metrics` uses a plain `http://` remote endpoint |
| MCP-004 | medium | `notes` runs `npx` without a pinned package version |
| MCP-003 | low | `metrics` declares no authentication |

Do not open this directory as a project in an MCP client. The scan never
starts these servers, but a client would try to.
