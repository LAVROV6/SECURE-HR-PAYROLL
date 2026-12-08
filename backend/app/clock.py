"""UTC 'now' for timestamps stored in the database.

The DateTime columns hold naive UTC values, so this returns a naive datetime in UTC: the same value that the
deprecated `datetime.utcnow` gave, without its deprecation warning (Python 3.12+). Comparisons with values
read from the database stay naive-vs-naive."""
from datetime import datetime, timezone


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)
