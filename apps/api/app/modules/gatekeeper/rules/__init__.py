"""Gatekeeper rule modules. Import each module here so it registers.

Phase 1: signup.py, signup_mx.py, usage.py, errors.py.
Phase 2: auth_http.py, auth_db.py. Phase 3: anomaly.py (see ../baseline.py).
Response: trial_egress.py.
"""
from app.modules.gatekeeper.rules import (  # noqa: F401 - registers rules
    anomaly,
    auth_db,
    auth_http,
    errors,
    signup,
    signup_mx,
    trial_egress,
    usage,
)
