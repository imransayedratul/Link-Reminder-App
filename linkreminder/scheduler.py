"""Backend reminder scheduler. Runs on the server, independent of any browser.

Each tick:
  1. takes a short database lease so only one scheduler process works at a time;
  2. spawns the next occurrence of recurring tasks whose post time has passed;
  3. for each active task whose next_reminder_utc is due, claims the slot with a
     compare-and-swap UPDATE, records a UNIQUE email_log row (task + slot), then sends;
  4. sends the optional daily summary once per local day.

Duplicate protection: the CAS claim, the UNIQUE dedupe_key, and (for Resend) an
Idempotency-Key header. After downtime, a task gets one catch-up reminder, not a burst.
"""
import logging
import os
import socket
import sqlite3
import threading
import uuid
from datetime import timedelta
from zoneinfo import ZoneInfo

from . import autocomment, config, emailer, tasks
from .db import get_db
from .timeutil import fmt_local, iso, minutes, parse_iso, shift_wall_clock, utcnow

log = logging.getLogger("linkreminder.scheduler")

OWNER = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
FAILURE_RETRY_MINUTES = 5
_tick_lock = threading.Lock()
_wake = threading.Event()
state = {"running": False, "last_tick": None, "last_error": None, "last_stats": None, "owner": OWNER}


def _acquire_lease(conn, now):
    ttl = timedelta(seconds=max(60, config.SCHEDULER_INTERVAL_SECONDS * 3))
    conn.execute("INSERT OR IGNORE INTO locks (name, owner, expires_at) VALUES ('scheduler', '', ?)", (iso(now),))
    cur = conn.execute(
        "UPDATE locks SET owner = ?, expires_at = ? WHERE name = 'scheduler' AND (owner = ? OR expires_at <= ?)",
        (OWNER, iso(now + ttl), OWNER, iso(now)),
    )
    conn.commit()
    return cur.rowcount == 1


def effective_delivery(conn, settings, user_id, now):
    """Unavailable periods and weekend preferences can redirect reminders to another inbox or change
    the interval. They never pause reminders."""
    p = conn.execute(
        "SELECT * FROM unavailable_periods WHERE user_id = ? AND start_utc <= ? AND end_utc > ? ORDER BY start_utc LIMIT 1",
        (user_id, iso(now), iso(now)),
    ).fetchone()
    if p:
        return {"email": p["alt_email"], "interval": p["interval_override"], "reason": f"unavailable period “{p['label'] or 'Away'}”"}
    local = now.astimezone(ZoneInfo(settings["timezone"]))
    if settings["weekend_mode"] == "custom" and str(local.isoweekday()) in settings["weekend_days"].split(","):
        return {"email": settings["weekend_email"], "interval": settings["weekend_interval"], "reason": "weekend preferences"}
    return {}


def _record_result(conn, log_id, result, now):
    conn.execute(
        "UPDATE email_log SET status = ?, provider = ?, provider_id = ?, error = ?, updated_at = ? WHERE id = ?",
        (result.status, result.provider, result.provider_id, result.error, iso(now), log_id),
    )


def _send_task_reminder(conn, user_id, settings, row, now, stats):
    slot = row["next_reminder_utc"]
    override = effective_delivery(conn, settings, user_id, now)
    interval = override.get("interval") or row["interval_min"]
    recipient = override.get("email") or row["notify_email"] or settings["notification_email"]
    next_slot = now + minutes(interval)

    # 1) Claim this slot. Fails if another worker already advanced it or the task was completed.
    cur = conn.execute(
        """UPDATE tasks SET next_reminder_utc = ?, snoozed_until_utc = NULL, reminder_count = reminder_count + 1,
           last_reminder_utc = ? WHERE id = ? AND state = 'active' AND reminders_enabled = 1 AND next_reminder_utc = ?""",
        (iso(next_slot), iso(now), row["id"], slot),
    )
    if cur.rowcount != 1:
        conn.rollback()
        stats["skipped"] += 1
        return
    task = tasks.serialize(tasks.load_task(conn, user_id, row["id"]), settings, now)
    number = task["reminder_count"]
    subject, html_body, text_body = emailer.reminder_email(
        task, number, f"around {fmt_local(next_slot, task['timezone'])} (every {interval} minutes)")

    # 2) Record the attempt. UNIQUE(dedupe_key) makes a second send for this slot impossible.
    dedupe_key = f"task:{row['id']}:{slot}"
    try:
        log_id = conn.execute(
            """INSERT INTO email_log (user_id, task_id, kind, dedupe_key, recipient, subject, status, slot_utc, created_at, updated_at)
               VALUES (?, ?, 'reminder', ?, ?, ?, 'queued', ?, ?, ?)""",
            (user_id, row["id"], dedupe_key, recipient, subject, slot, iso(now), iso(now)),
        ).lastrowid
    except sqlite3.IntegrityError:
        # This slot was already emailed. Don't send again; just move the schedule forward.
        conn.rollback()
        conn.execute("UPDATE tasks SET next_reminder_utc = ? WHERE id = ? AND next_reminder_utc = ?",
                     (iso(next_slot), row["id"], slot))
        conn.commit()
        stats["skipped"] += 1
        return
    conn.commit()

    # 3) Send (outside any transaction) and record the provider's answer.
    if not recipient:
        result = emailer.SendResult(False, "none", "failed", error="No notification email address is set (task or Settings).")
    elif not settings["email_enabled"]:
        result = emailer.SendResult(False, "none", "skipped", error="Email notifications are turned off in Settings.")
    else:
        result = emailer.send_email(recipient, subject, html_body, text_body, idempotency_key=dedupe_key)
    sent_at = utcnow()
    _record_result(conn, log_id, result, sent_at)
    meta = {"email_log_id": log_id, "reminder_number": number, "recipient": recipient}
    via = f" (via {override['reason']})" if override.get("reason") else ""
    if result.ok:
        stats["sent"] += 1
        tasks.add_event(conn, user_id, row["id"], "reminder_sent",
                        f"Reminder #{number} accepted by {result.provider.upper()} for {recipient}{via}. "
                        "Accepted means handed to the email provider — not yet confirmed delivered.", sent_at, meta)
    elif result.status == "skipped":
        stats["skipped"] += 1
        tasks.add_event(conn, user_id, row["id"], "reminder_skipped",
                        f"Reminder #{number} was due but not emailed: {result.error}", sent_at, meta)
    else:
        stats["failed"] += 1
        tasks.add_event(conn, user_id, row["id"], "email_failed",
                        f"Reminder #{number} email failed: {result.error}", sent_at, meta)
        log.warning("Reminder email failed for task %s: %s", row["id"], result.error)
        retry = min(next_slot, now + minutes(FAILURE_RETRY_MINUTES))
        conn.execute("UPDATE tasks SET next_reminder_utc = ? WHERE id = ? AND next_reminder_utc = ? AND state = 'active'",
                     (iso(retry), row["id"], iso(next_slot)))
    conn.commit()


def _spawn_recurring(conn, user_id, now, stats):
    rows = conn.execute(
        """SELECT * FROM tasks WHERE user_id = ? AND recurrence IN ('daily', 'weekly') AND recurrence_spawned = 0
           AND state != 'cancelled' AND post_at_utc <= ?""", (user_id, iso(now))).fetchall()
    for r in rows:
        cur = conn.execute("UPDATE tasks SET recurrence_spawned = 1 WHERE id = ? AND recurrence_spawned = 0", (r["id"],))
        if cur.rowcount != 1:
            continue
        days = 1 if r["recurrence"] == "daily" else 7
        post = parse_iso(r["post_at_utc"])
        offset = parse_iso(r["reminder_start_utc"]) - post
        new_post = shift_wall_clock(post, r["timezone"], days)
        v = {k: r[k] for k in ("title", "platform", "profile_id", "profile_name", "timezone", "link_url",
                               "interval_min", "notify_email", "notes", "recurrence", "auto_comment", "auto_mode",
                               "social_account_id", "detect_before_min", "detect_after_min")}
        v.update(post_at_utc=iso(new_post), reminder_start_utc=iso(new_post + offset), post_url=None)
        new_id = tasks.insert_task(conn, user_id, v, now, {"recurrence_parent_id": r["id"]})
        tasks.add_event(conn, user_id, new_id, "created",
                        f"Recurring reminder created from task #{r['id']} — post scheduled {fmt_local(new_post, r['timezone'])}", now)
        stats["spawned"] += 1
    conn.commit()


def _daily_summary(conn, user_id, settings, now, stats):
    if not settings["daily_summary_enabled"] or not settings["notification_email"]:
        return
    local = now.astimezone(ZoneInfo(settings["timezone"]))
    if local.strftime("%H:%M") < settings["daily_summary_time"]:
        return
    key = f"summary:{user_id}:{local.strftime('%Y-%m-%d')}"
    if conn.execute("SELECT 1 FROM email_log WHERE dedupe_key = ?", (key,)).fetchone():
        return
    rows = conn.execute(tasks.TASK_SELECT + " WHERE t.user_id = ? AND t.state = 'active' ORDER BY t.post_at_utc", (user_id,))
    items = [tasks.serialize(r, settings, now) for r in rows]
    subject, html_body, text_body = emailer.summary_email(items, local.strftime("%A, %d %B %Y"))
    recipient = settings["notification_email"]
    try:
        log_id = conn.execute(
            """INSERT INTO email_log (user_id, kind, dedupe_key, recipient, subject, status, created_at, updated_at)
               VALUES (?, 'summary', ?, ?, ?, 'queued', ?, ?)""", (user_id, key, recipient, subject, iso(now), iso(now))).lastrowid
    except sqlite3.IntegrityError:
        conn.rollback()
        return
    conn.commit()
    result = emailer.send_email(recipient, subject, html_body, text_body, idempotency_key=key)
    _record_result(conn, log_id, result, utcnow())
    if result.ok:
        tasks.add_event(conn, user_id, None, "summary_sent", f"Daily summary accepted by {result.provider.upper()} for {recipient}", now,
                        {"email_log_id": log_id})
        stats["summaries"] += 1
    else:
        tasks.add_event(conn, user_id, None, "email_failed", f"Daily summary email failed: {result.error}", now, {"email_log_id": log_id})
    conn.commit()


def tick(now=None):
    with _tick_lock:
        now = now or utcnow()
        stats = {"sent": 0, "failed": 0, "skipped": 0, "spawned": 0, "summaries": 0, "comments": 0, "comment_failed": 0}
        with get_db() as conn:
            if not _acquire_lease(conn, now):
                return {"lease": False, **stats}
            for user in conn.execute("SELECT id FROM users").fetchall():
                user_id = user["id"]
                settings = tasks.get_settings(conn, user_id)
                _spawn_recurring(conn, user_id, now, stats)
                autocomment.process(conn, user_id, now, stats)
                settings = tasks.get_settings(conn, user_id)
                if not settings["global_paused"]:
                    due = conn.execute(
                        tasks.TASK_SELECT + """ WHERE t.user_id = ? AND t.state = 'active' AND t.reminders_enabled = 1
                        AND t.next_reminder_utc IS NOT NULL AND t.next_reminder_utc <= ? AND COALESCE(p.reminders_paused, 0) = 0
                        ORDER BY t.next_reminder_utc LIMIT 200""", (user_id, iso(now))).fetchall()
                    for row in due:
                        try:
                            _send_task_reminder(conn, user_id, settings, row, now, stats)
                        except Exception:
                            conn.rollback()
                            log.exception("Failed to process reminder for task %s", row["id"])
                _daily_summary(conn, user_id, settings, now, stats)
        state.update(last_tick=iso(now), last_stats=stats, last_error=None)
        if stats["sent"] or stats["failed"] or stats["spawned"]:
            log.info("Scheduler tick: %s", stats)
        return {"lease": True, **stats}


def _loop():
    state["running"] = True
    log.info("Scheduler started (every %ss, owner %s)", config.SCHEDULER_INTERVAL_SECONDS, OWNER)
    while True:
        try:
            tick()
        except Exception as exc:
            state["last_error"] = f"{type(exc).__name__}: {exc}"
            log.exception("Scheduler tick failed")
        _wake.wait(config.SCHEDULER_INTERVAL_SECONDS)
        _wake.clear()


def start():
    thread = threading.Thread(target=_loop, name="link-reminder-scheduler", daemon=True)
    thread.start()
    return thread


def run_forever():
    _loop()


def health():
    with get_db() as conn:
        lease = conn.execute("SELECT owner, expires_at FROM locks WHERE name = 'scheduler'").fetchone()
    now = utcnow()
    lease_ok = bool(lease and lease["owner"] and parse_iso(lease["expires_at"]) > now)
    return {"in_process": state["running"], "last_tick": state["last_tick"], "last_error": state["last_error"],
            "active": lease_ok, "lease_owner": lease["owner"] if lease else None,
            "interval_seconds": config.SCHEDULER_INTERVAL_SECONDS}
