"""Constants for per-run spend caps (#2689)."""
from __future__ import annotations

RUN_CAP_TTL_SECONDS = 7 * 24 * 3600  # a run's counters outlive any realistic run
RUN_KEY_PREFIX = "budget:run"
RUN_ID_MAX_LEN = 256
MICROS_PER_USD = 1_000_000
SCOPE_RUN = "run"

# KEYS: held, res_hash   ARGV: reservation_id, estimated, cap, ttl
# ``held`` is committed actual spend plus every open reservation, so one
# counter bounds the run. Check and increment happen in one script.
RESERVE_SCRIPT = """
local held = tonumber(redis.call('GET', KEYS[1]) or '0')
local estimated = tonumber(ARGV[2])
if held + estimated > tonumber(ARGV[3]) then
    return {0, held}
end
redis.call('HSET', KEYS[2], ARGV[1], estimated)
redis.call('EXPIRE', KEYS[2], tonumber(ARGV[4]))
held = redis.call('INCRBY', KEYS[1], estimated)
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[4]))
return {1, held}
"""

# KEYS: held, res_hash   ARGV: reservation_id, ttl  (idempotent per reservation)
RELEASE_SCRIPT = """
local estimated = redis.call('HGET', KEYS[2], ARGV[1])
if not estimated then return 0 end
redis.call('HDEL', KEYS[2], ARGV[1])
local held = redis.call('DECRBY', KEYS[1], tonumber(estimated))
if held <= 0 then redis.call('DEL', KEYS[1]) end
return 1
"""

# KEYS: held, res_hash   ARGV: reservation_id, actual, ttl  (idempotent)
# Replaces the estimate with the actual cost; an overrun is recorded, not hidden.
COMMIT_SCRIPT = """
local estimated = redis.call('HGET', KEYS[2], ARGV[1])
if not estimated then return 0 end
redis.call('HDEL', KEYS[2], ARGV[1])
local held = redis.call('INCRBY', KEYS[1], tonumber(ARGV[2]) - tonumber(estimated))
if held <= 0 then redis.call('DEL', KEYS[1]) else redis.call('EXPIRE', KEYS[1], tonumber(ARGV[3])) end
return 1
"""
