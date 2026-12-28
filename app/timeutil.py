from datetime import datetime, timezone


def utcnow() -> datetime:
    """Naive UTC timestamp for database columns (timezone-aware source, no deprecation warning)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)
