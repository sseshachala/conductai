"""Gatekeeper rule modules. Import each module here so it registers.

Phase 1: signup.py, usage.py, errors.py. Phase 2: auth.py.
Phase 3: baseline-driven rules (see ../baseline.py).
"""
from app.modules.gatekeeper.rules import (  # noqa: F401 - Phase 1
    errors,
    signup,
    signup_mx,
    usage,
)
