"""Time helpers. All instants are stored in the database as UTC strings: YYYY-MM-DDTHH:MM:SSZ
(sortable as text). Each task also stores its IANA time zone for display and input."""
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, available_timezones

UTC = timezone.utc


def utcnow():
    return datetime.now(UTC).replace(microsecond=0)


def iso(dt):
    if dt is None:
        return None
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value):
    if not value:
        return None
    if isinstance(value, datetime):
        return value.astimezone(UTC)
    dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).replace(microsecond=0)


@lru_cache(maxsize=1)
def all_timezones():
    zones = [z for z in available_timezones() if "/" in z and not z.startswith(("Etc/", "SystemV/", "posix/", "right/"))]
    return sorted(zones + ["UTC"])


def valid_tz(name):
    return bool(name) and name in set(all_timezones())


def parse_local_date(value):
    return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()


def parse_local_time(value):
    return datetime.strptime(str(value).strip()[:5], "%H:%M").time()


def local_to_utc(date_str, time_str, tz):
    naive = datetime.combine(parse_local_date(date_str), parse_local_time(time_str))
    return naive.replace(tzinfo=ZoneInfo(tz)).astimezone(UTC)


def to_local(dt, tz):
    return dt.astimezone(ZoneInfo(tz))


def shift_wall_clock(dt, tz, days):
    """Add calendar days in the given zone, keeping the same local wall-clock time across DST."""
    local = to_local(dt, tz).replace(tzinfo=None) + timedelta(days=days)
    return local.replace(tzinfo=ZoneInfo(tz)).astimezone(UTC)


def fmt_local(dt, tz, with_zone=True):
    local = to_local(dt, tz)
    text = local.strftime("%a, %d %b %Y, %I:%M %p").replace(" 0", " ")
    return f"{text} ({tz})" if with_zone else text


def minutes(n):
    return timedelta(minutes=n)
