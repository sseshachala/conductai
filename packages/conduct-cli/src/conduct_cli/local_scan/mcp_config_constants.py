"""Vocabulary for MCP configuration, transport, authentication and execution checks.

Evidence values are drawn from these fixed vocabularies, never from configuration text.
"""

from enum import Enum

from .constants import Rule, Severity


class InlineCode(str, Enum):
    SHELL_COMMAND = "shell_command"
    INTERPRETER_EVAL = "interpreter_eval"
    ENCODED_COMMAND = "encoded_command"


class TlsLocation(str, Enum):
    ENVIRONMENT = "env"
    ARGUMENT = "argument"


# Executables normalised to lower case without directory or Windows suffix.
EXECUTABLE_SUFFIXES = (".exe", ".cmd", ".bat", ".com")
POSIX_SHELLS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "mksh", "fish", "ash"})
WINDOWS_COMMAND_SHELL = "cmd"
WINDOWS_COMMAND_OPTIONS = frozenset({"/c", "/k", "/r"})
# Shell command text with these markers chains, pipes, redirects or substitutes commands.
SHELL_CONTROL_MARKERS = (";", "|", "&", "<", ">", "`", "$(", "\n", "^")
POWERSHELLS = frozenset({"powershell", "pwsh"})
# PowerShell accepts unambiguous prefixes of -Command; -File and others are not inline.
POWERSHELL_COMMAND = "command"
POWERSHELL_ENCODED = frozenset({"e", "ec", "en", "enc", "encodedcommand"})
POWERSHELL_ENCODED_PREFIX = "encodedc"
# Interpreter -> options whose value is inline program text.
INTERPRETER_EVAL_OPTIONS = {
    "python": frozenset({"-c"}),
    "node": frozenset({"-e", "--eval", "-p", "--print"}),
    "bun": frozenset({"-e", "--eval", "-p", "--print"}),
    "ruby": frozenset({"-e"}),
    "perl": frozenset({"-e", "-E"}),
    "php": frozenset({"-r"}),
    "osascript": frozenset({"-e"}),
}
# Interpreters whose first positional subcommand evaluates inline text.
INTERPRETER_EVAL_SUBCOMMANDS = {"deno": frozenset({"eval"}), "bun": frozenset({"eval"})}
PYTHON_EXECUTABLE = r"python[0-9]*(?:\.[0-9]+)*|py"

# Environment switches that disable TLS certificate verification: name -> disabling values.
TLS_DISABLE_ENV = {
    "NODE_TLS_REJECT_UNAUTHORIZED": frozenset({"0"}),
    "PYTHONHTTPSVERIFY": frozenset({"0"}),
}
TLS_DISABLE_ARGUMENTS = frozenset(
    {
        "--insecure",
        "--allow-insecure",
        "--no-verify-ssl",
        "--no-ssl-verify",
        "--ignore-certificate-errors",
        "--tls-skip-verify",
        "--insecure-skip-tls-verify",
        "--skip-tls-verify",
        "--no-check-certificate",
    }
)

# (severity, title, remediation, limitation) for checks owned by this module.
CONFIG_RULE_DETAILS = {
    Rule.REMOTE_WITHOUT_DECLARED_AUTH: (
        Severity.LOW,
        "Remote MCP endpoint has no declared authentication",
        (
            "Configure a header or token from an environment reference or credential store, "
            "or confirm the client completes OAuth sign-in for this server."
        ),
        (
            "Applies to url-configured remote endpoints; loopback endpoints and Conduct-managed "
            "entries are excluded. Client-negotiated OAuth and server-side access control are "
            "not visible in configuration and are not verified."
        ),
    ),
    Rule.UNPINNED_PACKAGE: (
        Severity.MEDIUM,
        "MCP package launcher runs an unpinned package version",
        (
            "Pin an exact reviewed version (for example name@1.2.3 or name==1.2.3) so a new "
            "release is not fetched and run automatically."
        ),
        (
            "Applies to npx, bunx, uvx and pipx launchers. Container image tags, lockfiles "
            "and package integrity are not assessed."
        ),
    ),
    Rule.INLINE_CODE_LAUNCHER: (
        Severity.MEDIUM,
        "MCP server is launched through inline shell or interpreter code",
        (
            "Launch a reviewed executable or script file directly with explicit arguments "
            "instead of a shell command string, eval option or encoded command."
        ),
        (
            "Recognises POSIX shells and cmd with command text that chains, pipes, redirects "
            "or substitutes; PowerShell -Command/-EncodedCommand; and interpreter eval "
            "options. Plain wrappers such as cmd /c npx are not flagged. The inline code is "
            "not reported or executed."
        ),
    ),
    Rule.TLS_VERIFICATION_DISABLED: (
        Severity.HIGH,
        "MCP server configuration disables TLS certificate verification",
        (
            "Remove the verification override and trust the required certificate authority "
            "through a supported CA bundle setting instead."
        ),
        (
            "Recognises NODE_TLS_REJECT_UNAUTHORIZED=0, PYTHONHTTPSVERIFY=0 and common "
            "explicit insecure TLS options. Settings inherited from the shell are not visible."
        ),
    ),
}
