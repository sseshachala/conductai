"""Repository source-size policy; changes require maintainer review."""

from dataclasses import dataclass

TARGET_LINES = 500
MAXIMUM_LINES = 1_000
DEFAULT_HEAD = "HEAD"
DEFAULT_BASE = "HEAD^"
EMPTY_OBJECT_ID = "0" * 40
EVENT_COMPLETED = "source_size_check_completed"
EVENT_FAILED = "source_size_check_failed"

# All tracked paths with these suffixes are maintained source unless an exact,
# documented exclusion below applies. Tests, constants and migrations count.
SOURCE_SUFFIXES = frozenset({
    ".py", ".pyi", ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx",
    ".rs", ".go", ".sh", ".bash", ".zsh", ".ps1", ".bat", ".cmd",
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".cs", ".java",
    ".kt", ".kts", ".scala", ".rb", ".php", ".swift", ".lua",
    ".r", ".R", ".sql", ".pl", ".ex", ".exs", ".vue", ".svelte",
})
SOURCE_NAMES = frozenset({"Dockerfile", "Makefile", "Justfile", "Rakefile"})
SHEBANG_MARKER = b"#!"
REGULAR_FILE_MODES = frozenset({"100644", "100755"})
CHANGED_STATUSES = frozenset({"A", "C", "M", "R", "T"})
ADDED_STATUSES = frozenset({"A", "C"})

# Path classification. Categories other than maintained source are reported in
# the "excluded" list so reviewers can see what the gate skipped and why.
CATEGORY_SOURCE = "maintained_source"
CATEGORY_GENERATED = "generated"
CATEGORY_VENDORED = "vendored"
CATEGORY_LOCKFILE = "lockfile"
CATEGORY_FIXTURE = "fixture"
CATEGORY_MIGRATION = "migration"
CATEGORY_NON_SOURCE = "non_source"

VENDORED_DIRECTORIES = frozenset({"node_modules", "vendor", "third_party", "third-party"})
GENERATED_DIRECTORIES = frozenset({"generated", "__generated__"})
GENERATED_NAME_MARKERS = (".generated.", ".min.js", ".min.mjs", "_pb2.py", "_pb2_grpc.py", "_pb2.pyi")
FIXTURE_DIRECTORIES = frozenset({"fixtures", "__fixtures__", "__snapshots__", "testdata"})
# Deployed migration history is never rewritten to satisfy a count: new
# migrations are enforced; an edit to an existing oversized one is flagged for
# scoped review instead of failing the gate.
MIGRATION_DIRECTORIES = (("alembic", "versions"), ("migrations",))
LOCKFILE_NAMES = frozenset({
    "package-lock.json", "npm-shrinkwrap.json", "pnpm-lock.yaml", "yarn.lock",
    "bun.lockb", "poetry.lock", "uv.lock", "Pipfile.lock", "Cargo.lock",
    "go.sum", "Gemfile.lock", "composer.lock",
})

# GitHub workflow-command escaping for annotation properties and messages.
GITHUB_ACTIONS_ENV = "GITHUB_ACTIONS"
ANNOTATION_MESSAGE_ESCAPES = (("%", "%25"), ("\r", "%0D"), ("\n", "%0A"))
ANNOTATION_PROPERTY_ESCAPES = ANNOTATION_MESSAGE_ESCAPES + ((":", "%3A"), (",", "%2C"))


@dataclass(frozen=True)
class Exclusion:
    """An exact path, never a blanket generated/vendor/debt exemption."""

    path: str
    reason: str
    owner: str
    provenance: str


# No code exclusions have been approved. A future entry must identify its
# generator/provenance and owner here, with a corresponding classification test.
EXCLUSIONS: tuple[Exclusion, ...] = ()
