"""Gatekeeper rule modules. Import each module here so it registers.

Phase 1: signup.py, usage.py, errors.py. Phase 2: auth.py.
Phase 3: baseline-driven rules (see ../baseline.py).
"""
from app.modules.gatekeeper.rules import anomaly  # noqa: F401 - Phase 3
from app.modules.gatekeeper.rules import (  # noqa: F401 - Phase 2 auth.*
    auth_db,
    auth_http,
)
from app.modules.gatekeeper.rules import errors, signup, usage  # noqa: F401 - Phase 1
