"""Runtime settings stored in the database (system_settings) and editable by an administrator.
Each key has a default, a type and a validation rule; unknown keys are rejected."""
from .models import SystemSetting, utcnow


def _int_range(lo, hi):
    def check(v):
        n = int(v)
        if not lo <= n <= hi:
            raise ValueError(f"must be between {lo} and {hi}")
        return str(n)
    return check


def _bool(v):
    if str(v).lower() not in ("true", "false"):
        raise ValueError("must be true or false")
    return str(v).lower()


def _hhmm(v):
    h, m = str(v).split(":")
    if not (0 <= int(h) < 24 and 0 <= int(m) < 60):
        raise ValueError("must be HH:MM")
    return f"{int(h):02d}:{int(m):02d}"


# key: (default, validator, description)
SETTINGS = {
    "payroll.approval_levels": ("1", _int_range(1, 3),
                                "How many different Finance officers (other than the creator) must approve a payroll run"),
    "salary.approval_required": ("true", _bool,
                                 "Salary changes stay PENDING until a second Finance officer approves them"),
    "attendance.work_start": ("09:00", _hhmm, "Start of the working day (HH:MM, local time)"),
    "attendance.standard_hours": ("8", _int_range(1, 12), "Standard working hours per day; time beyond is overtime"),
    "attendance.late_grace_minutes": ("10", _int_range(0, 120), "Minutes after the start before an arrival counts as late"),
    "attendance.self_clock": ("true", _bool, "Employees may clock in / out themselves in the self-service portal"),
    "attendance.timezone": ("Europe/Istanbul", None, "Time zone used for clock-in / clock-out (IANA name)"),
}


def _tz(v):
    from zoneinfo import ZoneInfo
    try:
        ZoneInfo(str(v))
    except Exception:  # ZoneInfoNotFoundError is a KeyError subclass: turn it into a validation error
        raise ValueError("unknown time zone (use an IANA name such as Europe/Istanbul)") from None
    return str(v)


SETTINGS["attendance.timezone"] = ("Europe/Istanbul", _tz, SETTINGS["attendance.timezone"][2])


def register(key, default, validator, description):
    SETTINGS[key] = (default, validator, description)


def get(db, key) -> str:
    row = db.get(SystemSetting, key)
    return row.value if row else SETTINGS[key][0]


def get_int(db, key) -> int:
    return int(get(db, key))


def get_bool(db, key) -> bool:
    return get(db, key) == "true"


def set_value(db, key, value, actor_id) -> str:
    if key not in SETTINGS:
        raise KeyError(key)
    clean = SETTINGS[key][1](value)
    row = db.get(SystemSetting, key)
    if row is None:
        row = SystemSetting(key=key, value=clean)
        db.add(row)
    row.value, row.updated_by, row.updated_at = clean, actor_id, utcnow()
    return clean


def all_settings(db):
    return [{"key": k, "value": get(db, k), "default": d, "description": desc}
            for k, (d, _v, desc) in sorted(SETTINGS.items())]
