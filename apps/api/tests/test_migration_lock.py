from unittest.mock import MagicMock, patch

import pytest

from app.core.migration_lock import migration_lock


def test_lock_is_released_on_migration_failure():
    connection = MagicMock()
    connection.execute.return_value.scalar_one.return_value = True
    with pytest.raises(ValueError):
        with migration_lock(connection):
            raise ValueError("migration failed")
    statements = [str(call.args[0]) for call in connection.execute.call_args_list]
    assert "pg_try_advisory_lock" in statements[0]
    assert "pg_advisory_unlock" in statements[-1]
    connection.rollback.assert_called_once()


def test_busy_migration_fails_without_running_or_unlocking_another_owner():
    connection = MagicMock()
    connection.execute.return_value.scalar_one.return_value = False
    with pytest.raises(RuntimeError, match="Another Conduct schema migration"):
        with migration_lock(connection, timeout_seconds=0):
            pytest.fail("Should never run migration")
    assert connection.execute.call_count == 1


def test_contending_startup_waits_then_acquires():
    connection = MagicMock()
    connection.execute.return_value.scalar_one.side_effect = [False, True]
    with patch("app.core.migration_lock.time.sleep") as sleep:
        with migration_lock(connection):
            pass
    sleep.assert_called_once_with(0.1)
    assert connection.execute.call_count == 3


def test_wait_uses_exponential_backoff_capped():
    connection = MagicMock()
    connection.execute.return_value.scalar_one.side_effect = [False] * 8 + [True]
    with patch("app.core.migration_lock.time.sleep") as sleep:
        with migration_lock(connection, timeout_seconds=600):
            pass
    delays = [c.args[0] for c in sleep.call_args_list]
    assert delays == [0.1, 0.2, 0.4, 0.8, 1.6, 3.2, 5.0, 5.0]


def test_timeout_after_waiting_raises_and_never_unlocks():
    connection = MagicMock()
    connection.execute.return_value.scalar_one.return_value = False
    clock = iter([0.0, 0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0])
    with patch("app.core.migration_lock.time.sleep"), patch(
        "app.core.migration_lock.time.monotonic", side_effect=lambda: next(clock)
    ):
        with pytest.raises(RuntimeError, match="gave up after 3s"):
            with migration_lock(connection, timeout_seconds=3):
                pytest.fail("Should never run migration")
    statements = [str(c.args[0]) for c in connection.execute.call_args_list]
    assert all("pg_try_advisory_lock" in s for s in statements)


def test_default_wait_is_ten_minutes_and_env_overrides(monkeypatch):
    from app.core.migration_lock import resolve_wait_seconds

    monkeypatch.delenv("MIGRATION_LOCK_WAIT_SECONDS", raising=False)
    assert resolve_wait_seconds() == 600
    monkeypatch.setenv("MIGRATION_LOCK_WAIT_SECONDS", "42")
    assert resolve_wait_seconds() == 42
    monkeypatch.setenv("MIGRATION_LOCK_WAIT_SECONDS", "garbage")
    assert resolve_wait_seconds() == 600
