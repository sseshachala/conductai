"""Constants for the platform performance baseline (#2678)."""
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
API_ROOT = REPO_ROOT / "apps" / "api"
CLI_SRC = REPO_ROOT / "packages" / "conduct-cli" / "src"
DOC_PATH = REPO_ROOT / "docs" / "architecture" / "performance-baseline.md"

# API process load phase.
HEALTH_PATH = "/health"
LOAD_REQUESTS = 3000
LOAD_CONCURRENCY = 16
STARTUP_TIMEOUT_S = 90
RSS_SAMPLE_INTERVAL_S = 0.05
IDLE_SETTLE_S = 3.0
SERVER_HOST = "127.0.0.1"

# CLI cold start.
CLI_RUNS = 7

# Deployed gateway memory budget (render.yaml: starter plan).
GATEWAY_MEMORY_LIMIT_MB = 512
