"""Constants for the API security-header middleware (see security_headers.py)."""
from __future__ import annotations

# Same value the web app sends. No includeSubDomains/preload: those are hard to
# undo and would bind every conductai.ai subdomain.
HSTS_VALUE = b"max-age=63072000"

# Added only when the response does not already set the header.
HEADERS: tuple[tuple[bytes, bytes], ...] = (
    (b"strict-transport-security", HSTS_VALUE),
    (b"x-content-type-options", b"nosniff"),
)
