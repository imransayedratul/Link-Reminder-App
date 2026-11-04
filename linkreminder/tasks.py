"""Task service: validation, status rules, reminder scheduling state and the activity log.

Status rules (derived on every read, so they are always current):
  completed / cancelled  -> from the explicit task state
  snoozed                -> snoozed_until is in the future
  scheduled              -> the post time has not arrived yet
  awaiting               -> post time has passed, link not yet confirmed
  overdue                -> still not confirmed `overdue_after` minutes after the post time

The app never assumes a post was published: after the post time it is "awaiting link addition"
until the user explicitly confirms.
"""
import json
import re
from datetime import timedelta
from urllib.parse import urlparse

from .timeutil import (fmt_local, iso, local_to_utc, minutes, parse_iso, parse_local_date,
                       parse_local_time, to_local, valid_tz)

PLATFORMS = {"facebook": "Facebook", "instagram": "Instagram", "linkedin": "LinkedIn", "x": "X"}
ACCOUNT_PLATFORM = {"facebook_page": "facebook", "instagram": "instagram", "linkedin_person": "linkedin",
                    "linkedin_org": "linkedin", "x": "x"}
INTERVALS = (10, 15, 30, 60)
RECURRENCES = ("none", "daily", "weekly")
EMAIL_RE = re.compile(r"^[^@\s,;]+@[^@\s,;]+\.[^@\s,;]+$")

TASK_SELECT = """
SELECT t.*, p.reminders_paused AS profile_paused, p.url AS profile_url,
       (SELECT l.status FROM email_log l WHERE l.task_id = t.id AND l.kind = 'reminder' ORDER BY l.id DESC LIMIT 1) AS last_email_status,
       (SELECT l.error FROM email_log l WHERE l.task_id = t.id AND l.kind = 'reminder' ORDER BY l.id DESC LIMIT 1) AS last_email_error,
       sa.name AS social_account_name, sa.kind AS social_account_kind, sa.status AS social_account_status
FROM tasks t LEFT JOIN profiles p ON p.id = t.profile_id
LEFT JOIN social_accounts sa ON sa.id = t.social_account_id
"""


class ValidationError(Exception):
    def __init__(self, fields, message="Please fix the highlighted fields."):
        super().__init__(message)
        self.fields = fields
        self.message = message


class NotFound(Exception):
    pass


class Conflict(Exception):
    pass


def is_url(value):
    try:
        p = urlparse(value)
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(p.netloc) and (" " not in value)


def is_email(value):
    return bool(EMAIL_RE.match(value or ""))


# ---------------------------------------------------------------- settings & events

def get_settings(conn, user_id):
    row = conn.execute("SELECT * FROM settings WHERE user_id = ?", (user_id,)).fetchone()
    s = dict(row)
    for key in ("email_enabled", "daily_summary_enabled", "global_paused"):
        s[key] = bool(s[key])
    return s


def add_event(conn, user_id, task_id, type_, message, now, meta=None):
    conn.execute(
        "INSERT INTO events (user_id, task_id, type, message, meta, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (user_id, task_id, type_, message, json.dumps(meta) if meta else None, iso(now)),
    )


# ---------------------------------------------------------------- reminder state

def compute_next(t, now):
    """When the next reminder should fire for a task, or None if reminders are stopped."""
    if t["state"] != "active" or not t["reminders_enabled"]:
        return None
    snoozed = parse_iso(t.get("snoozed_until_utc"))
    if snoozed and snoozed > now:
        return iso(snoozed)
    start = parse_iso(t["reminder_start_utc"])
    if start > now:
        return iso(start)
    last = parse_iso(t.get("last_reminder_utc"))
    if last:
        return iso(max(now, last + minutes(t["interval_min"])))
    return iso(now)


def derive_status(t, now, overdue_after):
    if t["state"] == "completed":
        return "completed"
    if t["state"] == "cancelled":
        return "cancelled"
    snoozed = parse_iso(t["snoozed_until_utc"])
    if snoozed and snoozed > now:
        return "snoozed"
    post = parse_iso(t["post_at_utc"])
    if now < post:
        return "scheduled"
    if now >= post + minutes(overdue_after):
        return "overdue"
    return "awaiting"


def reminder_state(t, now, settings):
    if t["state"] != "active":
        return "stopped", "Stopped"
    if not t["reminders_enabled"]:
        return "paused", "Paused"
    if t.get("profile_paused"):
        return "paused", "Profile paused"
    if settings["global_paused"]:
        return "paused", "All reminders paused"
    snoozed = parse_iso(t["snoozed_until_utc"])
    if snoozed and snoozed > now:
        return "snoozed", "Snoozed"
    count = t["reminder_count"]
    if count == 0:
        nxt = parse_iso(t["next_reminder_utc"])
        return ("waiting", "Not started") if nxt and nxt > now else ("due", "Due now")
    return "active", f"Active · {count} reminder{'s' if count != 1 else ''}"


def serialize(row, settings, now):
    t = dict(row)
    tz = t["timezone"]
    post = parse_iso(t["post_at_utc"])
    start = parse_iso(t["reminder_start_utc"])
    post_local = to_local(post, tz)
    start_local = to_local(start, tz)
    status = derive_status(t, now, settings["overdue_after"])
    rstate, rlabel = reminder_state(t, now, settings)
    is_open = t["state"] == "active"
    overdue_at = post + minutes(settings["overdue_after"])
    t.update(
        platform_label=PLATFORMS.get(t["platform"], t["platform"]),
        post_local_date=post_local.strftime("%Y-%m-%d"),
        post_local_time=post_local.strftime("%H:%M"),
        post_display=fmt_local(post, tz),
        reminder_start_local_date=start_local.strftime("%Y-%m-%d"),
        reminder_start_local_time=start_local.strftime("%H:%M"),
        status=status,
        reminder_status=rstate,
        reminder_status_label=rlabel,
        is_overdue=is_open and now >= overdue_at,
        is_pending=is_open and now >= post,
        minutes_late=max(0, int((now - post).total_seconds() // 60)) if is_open else 0,
        effective_email=t["notify_email"] or settings["notification_email"] or None,
        next_reminder_utc=t["next_reminder_utc"] if rstate not in ("stopped", "paused") else None,
        reminders_enabled=bool(t["reminders_enabled"]),
        profile_paused=bool(t.get("profile_paused")),
        auto_comment=bool(t.get("auto_comment")),
        detected_post_preview=_json(t.get("detected_post_preview")),
        detected_candidates=_json(t.get("detected_candidates")) or [],
        watch_start_utc=iso(post - minutes(t.get("detect_before_min") or 0)),
        watch_end_utc=iso(post + minutes(t.get("detect_after_min") or 30)),
    )
    return t


def _json(value):
    try:
        return json.loads(value) if value else None
    except ValueError:
        return None


def load_task(conn, user_id, task_id):
    row = conn.execute(TASK_SELECT + " WHERE t.id = ? AND t.user_id = ?", (task_id, user_id)).fetchone()
    if not row:
        raise NotFound("Task not found")
    return row


def summarize(tasks, settings, now):
    tz = settings["timezone"]
    today = to_local(now, tz).strftime("%Y-%m-%d")
    live = [t for t in tasks if t["state"] != "cancelled"]
    due_today = [t for t in live if to_local(parse_iso(t["post_at_utc"]), tz).strftime("%Y-%m-%d") == today]
    return {
        "total": len(live),
        "upcoming": sum(1 for t in tasks if t["status"] == "scheduled"),
        "pending": sum(1 for t in tasks if t["is_pending"]),
        "overdue": sum(1 for t in tasks if t["is_overdue"]),
        "completed": sum(1 for t in tasks if t["state"] == "completed"),
        "cancelled": sum(1 for t in tasks if t["state"] == "cancelled"),
        "due_today": len(due_today),
        "due_today_open": sum(1 for t in due_today if t["state"] == "active"),
        "snoozed": sum(1 for t in tasks if t["status"] == "snoozed"),
        "today": today,
        "awaiting_detection": sum(1 for t in tasks if t["state"] == "active" and t.get("comment_status") in ("waiting_post", "post_needed")),
        "awaiting_approval": sum(1 for t in tasks if t["state"] == "active"
                                 and t.get("comment_status") in ("awaiting_approval", "needs_selection")),
        "comments_published": sum(1 for t in tasks if t.get("comment_status") == "published"),
        "comments_failed": sum(1 for t in tasks if t["state"] == "active" and t.get("comment_status") == "failed"),
        "comments_retrying": sum(1 for t in tasks if t["state"] == "active" and t.get("comment_status") == "retry_scheduled"),
    }


# ---------------------------------------------------------------- validation

def _local_dt(data, date_key, time_key, tz, fields, label):
    d, t = (data.get(date_key) or "").strip(), (data.get(time_key) or "").strip()
    ok = True
    try:
        parse_local_date(d)
    except ValueError:
        fields[date_key] = f"Choose the {label} date."
        ok = False
    try:
        parse_local_time(t)
    except ValueError:
        fields[time_key] = f"Choose the {label} time."
        ok = False
    if ok and tz:
        return local_to_utc(d, t, tz)
    return None


def validate_task(conn, user_id, data, settings):
    f = {}
    title = (data.get("title") or "").strip()
    if not title:
        f["title"] = "Give this reminder a short title."
    elif len(title) > 200:
        f["title"] = "Keep the title under 200 characters."

    platform = (data.get("platform") or "").strip().lower()
    if platform not in PLATFORMS:
        f["platform"] = "Choose Facebook, Instagram, LinkedIn or X."

    profile_id = data.get("profile_id") or None
    profile_name = (data.get("profile_name") or "").strip()
    if profile_id:
        p = conn.execute("SELECT * FROM profiles WHERE id = ? AND user_id = ?", (profile_id, user_id)).fetchone()
        if not p:
            f["profile_id"] = "That profile no longer exists. Pick another one."
            profile_id = None
        else:
            profile_id, profile_name = p["id"], p["name"]
            if platform in PLATFORMS and p["platform"] != platform:
                f["profile_id"] = f"This profile is a {PLATFORMS[p['platform']]} profile. Pick a {PLATFORMS[platform]} profile."
    elif not profile_name:
        f["profile_id"] = "Select a profile or type a custom profile name."
    elif len(profile_name) > 120:
        f["profile_name"] = "Keep the profile name under 120 characters."

    tz = (data.get("timezone") or settings["timezone"]).strip()
    if not valid_tz(tz):
        f["timezone"] = "Choose a valid time zone."
        tz = None

    post_at = _local_dt(data, "post_date", "post_time", tz, f, "post")

    link = (data.get("link_url") or "").strip()
    if not link:
        f["link_url"] = "Paste the link that needs to go in the first comment."
    elif not is_url(link):
        f["link_url"] = "Enter a full URL starting with https://"

    post_url = (data.get("post_url") or "").strip()
    if post_url and not is_url(post_url):
        f["post_url"] = "Enter a full URL starting with https://, or leave it empty."

    start = None
    if (data.get("reminder_start_date") or "").strip() or (data.get("reminder_start_time") or "").strip():
        start = _local_dt(data, "reminder_start_date", "reminder_start_time", tz, f, "reminder start")
    elif post_at:
        start = post_at + minutes(settings["default_start_offset"])
    if start and post_at and start < post_at:
        f["reminder_start_time"] = "Reminders can't start before the post is scheduled to go live."

    try:
        interval = int(data.get("interval_min") or settings["default_interval"])
    except (TypeError, ValueError):
        interval = 0
    if interval not in INTERVALS:
        f["interval_min"] = "Choose 10, 15, 30 or 60 minutes."

    notify = (data.get("notify_email") or "").strip()
    if notify and not is_email(notify):
        f["notify_email"] = "Enter a valid email address, e.g. you@agency.com"
    elif not notify and not settings["notification_email"]:
        f["notify_email"] = "Add an email address here, or set a default one in Settings."

    notes = (data.get("notes") or "").strip()
    if len(notes) > 2000:
        f["notes"] = "Keep notes under 2000 characters."

    recurrence = (data.get("recurrence") or "none").strip().lower()
    if recurrence not in RECURRENCES:
        f["recurrence"] = "Choose none, daily or weekly."

    auto_comment = bool(data.get("auto_comment"))
    auto_mode = (data.get("auto_mode") or "approval").strip().lower()
    social_account_id = None
    if auto_comment:
        if auto_mode not in ("approval", "auto"):
            f["auto_mode"] = "Choose Manual approval or Automatic publishing."
        acc = None
        if data.get("social_account_id"):
            acc = conn.execute("SELECT * FROM social_accounts WHERE id = ? AND user_id = ?",
                               (data.get("social_account_id"), user_id)).fetchone()
        if not acc:
            f["social_account_id"] = "Choose the connected account that publishes this post."
        elif platform in PLATFORMS and ACCOUNT_PLATFORM[acc["kind"]] != platform:
            f["social_account_id"] = f"That account isn't a {PLATFORMS[platform]} account."
        elif acc["status"] != "connected":
            f["social_account_id"] = "That account needs to be reconnected first (Connections page)."
        else:
            social_account_id = acc["id"]

    def minutes_field(key, default, lo, hi, label):
        raw = data.get(key)
        try:
            value = int(raw) if str(raw if raw is not None else "").strip() != "" else default
        except (TypeError, ValueError):
            value = None
        if value is None or not lo <= value <= hi:
            f[key] = f"{label} must be between {lo} and {hi} minutes."
        return value

    detect_before = minutes_field("detect_before_min", 10, 0, 120, "Start watching")
    detect_after = minutes_field("detect_after_min", 30, 5, 720, "Keep watching")

    if f:
        raise ValidationError(f)
    return {
        "title": title, "platform": platform, "profile_id": profile_id, "profile_name": profile_name,
        "post_at_utc": iso(post_at), "timezone": tz, "link_url": link, "post_url": post_url or None,
        "reminder_start_utc": iso(start), "interval_min": interval, "notify_email": notify or None,
        "notes": notes or None, "recurrence": recurrence,
        "auto_comment": int(auto_comment), "auto_mode": auto_mode if auto_comment else "approval",
        "social_account_id": social_account_id,
        "detect_before_min": detect_before, "detect_after_min": detect_after,
    }


def validate_profile(conn, user_id, data, profile_id=None):
    f = {}
    name = (data.get("name") or "").strip()
    platform = (data.get("platform") or "").strip().lower()
    url = (data.get("url") or "").strip()
    notes = (data.get("notes") or "").strip()
    if not name:
        f["name"] = "Enter the profile or page name."
    elif len(name) > 120:
        f["name"] = "Keep the name under 120 characters."
    if platform not in PLATFORMS:
        f["platform"] = "Choose Facebook, Instagram or LinkedIn."
    if url and not is_url(url):
        f["url"] = "Enter a full URL starting with https://, or leave it empty."
    if name and platform in PLATFORMS:
        dup = conn.execute(
            "SELECT id FROM profiles WHERE user_id = ? AND platform = ? AND lower(name) = lower(?) AND id IS NOT ?",
            (user_id, platform, name, profile_id),
        ).fetchone()
        if dup:
            f["name"] = f"You already have a {PLATFORMS[platform]} profile with this name."
    if f:
        raise ValidationError(f)
    return {"name": name, "platform": platform, "url": url or None, "notes": notes or None}


# ---------------------------------------------------------------- mutations

def _ensure_profile(conn, user_id, v, now):
    """Save a custom profile name as a reusable profile (used by the 'save as profile' option)."""
    existing = conn.execute(
        "SELECT id FROM profiles WHERE user_id = ? AND platform = ? AND lower(name) = lower(?)",
        (user_id, v["platform"], v["profile_name"]),
    ).fetchone()
    if existing:
        return existing["id"]
    cur = conn.execute(
        "INSERT INTO profiles (user_id, name, platform, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, v["profile_name"], v["platform"], iso(now), iso(now)),
    )
    add_event(conn, user_id, None, "profile_created", f"Profile created: {v['profile_name']} ({PLATFORMS[v['platform']]})", now)
    return cur.lastrowid


def insert_task(conn, user_id, v, now, extra=None):
    row = dict(v)
    row.update(user_id=user_id, state="active", reminders_enabled=1, reminder_count=0,
               created_at=iso(now), updated_at=iso(now))
    if extra:
        row.update(extra)
    row.setdefault("snoozed_until_utc", None)
    row.setdefault("last_reminder_utc", None)
    row["comment_status"] = "waiting_post" if row.get("auto_comment") else "off"
    row["next_reminder_utc"] = compute_next(row, now)
    cols = ", ".join(row)
    cur = conn.execute(f"INSERT INTO tasks ({cols}) VALUES ({', '.join('?' * len(row))})", tuple(row.values()))
    return cur.lastrowid


def create_task(conn, user_id, data, now, source="created"):
    settings = get_settings(conn, user_id)
    v = validate_task(conn, user_id, data, settings)
    if not v["profile_id"] and data.get("save_profile"):
        v["profile_id"] = _ensure_profile(conn, user_id, v, now)
    task_id = insert_task(conn, user_id, v, now)
    when = fmt_local(parse_iso(v["post_at_utc"]), v["timezone"])
    verb = {"created": "Reminder created", "duplicated": "Reminder created (duplicated)",
            "bulk": "Reminder created (bulk add)", "imported": "Reminder imported from CSV"}[source]
    add_event(conn, user_id, task_id, "created",
              f"{verb}: {PLATFORMS[v['platform']]} · {v['profile_name']} — post scheduled {when}", now)
    return task_id


FIELD_LABELS = {
    "title": "title", "platform": "platform", "profile_name": "profile", "post_at_utc": "post time",
    "timezone": "time zone", "link_url": "link", "post_url": "published post URL",
    "reminder_start_utc": "reminder start", "interval_min": "interval", "notify_email": "email",
    "notes": "notes", "recurrence": "repeat", "auto_comment": "automatic comment",
    "social_account_id": "connected account", "auto_mode": "publishing mode",
    "detect_before_min": "detection window", "detect_after_min": "detection window",
}


def update_task(conn, user_id, task_id, data, now):
    old = dict(load_task(conn, user_id, task_id))
    settings = get_settings(conn, user_id)
    v = validate_task(conn, user_id, data, settings)
    if not v["profile_id"] and data.get("save_profile"):
        v["profile_id"] = _ensure_profile(conn, user_id, v, now)
    changed = [FIELD_LABELS[k] for k in FIELD_LABELS if str(old.get(k) or "") != str(v.get(k) or "")]
    merged = {**old, **v}
    merged["next_reminder_utc"] = compute_next(merged, now)
    if old["recurrence"] != v["recurrence"]:
        merged["recurrence_spawned"] = 0
    extra = ["next_reminder_utc", "recurrence_spawned"]
    comment_keys = ("auto_comment", "social_account_id", "post_url", "post_at_utc", "link_url")
    if old["comment_status"] not in ("published", "publishing") and any(
            str(old.get(k) or "") != str(v.get(k) or "") for k in comment_keys):
        # Auto-comment settings changed: start detection over (a published comment is never redone).
        merged.update(comment_status="waiting_post" if v["auto_comment"] else "off", detected_post_id=None,
                      detected_post_url=None, detected_post_preview=None, detected_candidates=None, comment_note=None,
                      comment_next_check=None, last_attempt_error=None, retry_count=0)
        extra += ["comment_status", "detected_post_id", "detected_post_url", "detected_post_preview", "detected_candidates",
                  "comment_note", "comment_next_check", "last_attempt_error", "retry_count"]
    sets = {k: merged[k] for k in list(v) + extra}
    sets["updated_at"] = iso(now)
    conn.execute(
        f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in sets)} WHERE id = ? AND user_id = ?",
        (*sets.values(), task_id, user_id),
    )
    msg = "Task edited: " + (", ".join(changed) + " changed" if changed else "no changes")
    add_event(conn, user_id, task_id, "edited", msg, now, {"changed": changed})


def _set_state(conn, user_id, task_id, new_state, now):
    stamp_col = "completed_at" if new_state == "completed" else "cancelled_at"
    cur = conn.execute(
        f"""UPDATE tasks SET state = ?, {stamp_col} = ?, next_reminder_utc = NULL, snoozed_until_utc = NULL,
            updated_at = ? WHERE id = ? AND user_id = ? AND state = 'active'""",
        (new_state, iso(now), iso(now), task_id, user_id),
    )
    if cur.rowcount != 1:
        t = load_task(conn, user_id, task_id)
        raise Conflict(f"This task is already {t['state']}.")


def complete_task(conn, user_id, task_id, now):
    _set_state(conn, user_id, task_id, "completed", now)
    add_event(conn, user_id, task_id, "completed",
              "Marked as completed — you confirmed the link was added. All future reminders stopped.", now)


def cancel_task(conn, user_id, task_id, now):
    _set_state(conn, user_id, task_id, "cancelled", now)
    add_event(conn, user_id, task_id, "cancelled", "Reminder cancelled. No further reminders will be sent.", now)


def reopen_task(conn, user_id, task_id, now):
    t = dict(load_task(conn, user_id, task_id))
    if t["state"] == "active":
        raise Conflict("This task is already open.")
    t.update(state="active", snoozed_until_utc=None, reminders_enabled=1)
    nxt = compute_next(t, now)
    conn.execute(
        """UPDATE tasks SET state = 'active', completed_at = NULL, cancelled_at = NULL, reminders_enabled = 1,
           snoozed_until_utc = NULL, next_reminder_utc = ?, updated_at = ? WHERE id = ?""",
        (nxt, iso(now), task_id),
    )
    add_event(conn, user_id, task_id, "reopened", f"Task reopened (was {t_prev_state(t)}). Reminders restarted.", now)


def t_prev_state(t):
    return "completed" if t.get("completed_at") else "cancelled"


def _require_active(conn, user_id, task_id):
    t = dict(load_task(conn, user_id, task_id))
    if t["state"] != "active":
        raise Conflict(f"This task is {t['state']}; reopen it first.")
    return t


def snooze_task(conn, user_id, task_id, data, now):
    t = _require_active(conn, user_id, task_id)
    if data.get("minutes"):
        try:
            mins = int(data["minutes"])
        except (TypeError, ValueError):
            mins = 0
        if not 1 <= mins <= 60 * 24 * 14:
            raise ValidationError({"minutes": "Choose a snooze length between 1 minute and 14 days."})
        until = now + minutes(mins)
    else:
        f = {}
        until = _local_dt(data, "until_date", "until_time", t["timezone"], f, "snooze")
        if f:
            raise ValidationError(f)
        if until <= now:
            raise ValidationError({"until_time": "Pick a time in the future."})
    conn.execute(
        "UPDATE tasks SET snoozed_until_utc = ?, next_reminder_utc = ?, updated_at = ? WHERE id = ?",
        (iso(until), iso(until) if t["reminders_enabled"] else None, iso(now), task_id),
    )
    add_event(conn, user_id, task_id, "snoozed",
              f"Reminders snoozed until {fmt_local(until, t['timezone'])}", now, {"until": iso(until)})


def unsnooze_task(conn, user_id, task_id, now):
    t = _require_active(conn, user_id, task_id)
    t["snoozed_until_utc"] = None
    conn.execute("UPDATE tasks SET snoozed_until_utc = NULL, next_reminder_utc = ?, updated_at = ? WHERE id = ?",
                 (compute_next(t, now), iso(now), task_id))
    add_event(conn, user_id, task_id, "unsnoozed", "Snooze ended early. Reminders resumed.", now)


def set_task_paused(conn, user_id, task_id, paused, now):
    t = _require_active(conn, user_id, task_id)
    t["reminders_enabled"] = 0 if paused else 1
    conn.execute("UPDATE tasks SET reminders_enabled = ?, next_reminder_utc = ?, updated_at = ? WHERE id = ?",
                 (t["reminders_enabled"], compute_next(t, now), iso(now), task_id))
    if paused:
        add_event(conn, user_id, task_id, "paused", "Reminders paused for this task. The task stays open.", now)
    else:
        add_event(conn, user_id, task_id, "resumed", "Reminders resumed for this task.", now)


CLIENT_EVENTS = {
    "link_copied": "Link copied to clipboard",
    "post_opened": "Published post opened",
    "not_yet": "Completion not confirmed (\"Not Yet\") — task stays pending, reminders continue",
}


def log_client_event(conn, user_id, task_id, type_, now):
    if type_ not in CLIENT_EVENTS:
        raise ValidationError({"type": "Unknown event type."})
    load_task(conn, user_id, task_id)
    add_event(conn, user_id, task_id, type_, CLIENT_EVENTS[type_], now)
