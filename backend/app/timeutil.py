"""Local time in the configured time zone. Tests replace `now_local` to control the clock."""
from datetime import datetime
from zoneinfo import ZoneInfo

from . import settings_store


def now_local(db) -> datetime:
    tz = ZoneInfo(settings_store.get(db, "attendance.timezone"))
    return datetime.now(tz).replace(tzinfo=None, microsecond=0)
