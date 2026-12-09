import math
import random
import uuid
from datetime import datetime


def daily_traffic_multiplier(ts: datetime) -> float:
    """Compute a realistic diurnal + weekday traffic multiplier in [0.30, 1.45].

    Traffic troughs around 03:00-04:00 UTC and peaks around 14:00-15:00 UTC,
    with slightly lower volume on Saturday/Sunday.
    """
    hour_float = ts.hour + ts.minute / 60.0
    # Shift cosine so minimum is ~03:30 UTC and maximum is ~15:30 UTC
    phase = ((hour_float - 15.5) / 24.0) * 2.0 * math.pi
    diurnal = 0.85 + 0.48 * math.cos(phase)

    # Secondary lunch-hour / morning bump
    morning_bump = 0.08 * math.exp(-((hour_float - 10.5) ** 2) / 4.5)

    # Weekend modulation (Mon=0 .. Sun=6)
    weekend_factor = 0.78 if ts.weekday() >= 5 else 1.0

    return round(max(0.28, (diurnal + morning_bump) * weekend_factor), 4)


def nightly_batch_multiplier(ts: datetime) -> float:
    """Background job activity has a steady baseline plus nightly batch windows (02:00-04:00 UTC)."""
    hour_float = ts.hour + ts.minute / 60.0
    nightly_peak = 1.8 * math.exp(-((hour_float - 3.0) ** 2) / 1.2)
    return round(0.65 + nightly_peak, 4)


def deterministic_uuid(rng: random.Random) -> uuid.UUID:
    """Generate a reproducible UUID4-variant identifier from a seeded Random instance."""
    return uuid.UUID(int=rng.getrandbits(128), version=4)


def deterministic_hex(rng: random.Random, length: int = 40) -> str:
    """Generate a reproducible lowercase hex string (e.g., commit SHA or trace ID)."""
    return "".join(rng.choice("0123456789abcdef") for _ in range(length))
