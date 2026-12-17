"""Secret-free MCP client configuration and credential-command protocol."""

MCP_REMOTE_PACKAGE = "mcp-remote@0.18.1"
MCP_HEADER_MODULE = "conduct_cli.mcp_headers"
MCP_HEADER_PYTHON_ARGS = ("-E", "-m", MCP_HEADER_MODULE)
MCP_SERVER_URL_ENV = "MCP_REMOTE_SERVER_URL"
AGENT_TOKEN_PREFIX = "cond_agt_"
AGENT_TOKEN_PATTERN = r"cond_agt_[A-Za-z0-9._-]+"
AUTHORIZATION_HEADER = "Authorization"
PRIVATE_FILE_MODE = 0o600
PRIVATE_FILE_PUBLIC_BITS = 0o077
MCP_CREDENTIAL_FAILURE_EVENT = "mcp_credential_command_failed"
MCP_CREDENTIAL_ERROR = (
    "Conduct MCP authentication unavailable; check your login and selected deployment."
)
TRANSPORT_FIELDS = frozenset(
    {
        "command",
        "args",
        "url",
        "serverUrl",
        "type",
        "headers",
        "http_headers",
        "httpHeaders",
    }
)
HARDENING_FAILED_EVENT = "mcp_hardening_failed"
HARDENING_SIGN_IN_REQUIRED = (
    "conduct mcp harden needs a Conduct sign-in to find the Conduct MCP endpoint. "
    "Run: conduct login"
)
