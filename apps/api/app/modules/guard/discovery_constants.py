"""Limits for opt-in inventory sync (#2697)."""
from datetime import timedelta

# Device-linked inventory that stops reporting is removed after this window.
INVENTORY_RETENTION = timedelta(days=90)
DEVICE_DELETE_PERMISSION = "guard.activity.view_own"
TRIGGER_FORGET = "forget"
STATUS_DELETED = "deleted"
MAX_DRIFT_COUNT = 1000
