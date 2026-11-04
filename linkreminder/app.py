"""HTTP API + static frontend."""
import csv
import hashlib
import hmac
import io
import json
import logging
import uuid
from datetime import timedelta

from flask import Flask, Response, jsonify, redirect, request, send_from_directory, session

from . import autocomment, config, emailer, scheduler, social, tasks
from .db import DEFAULT_USER_ID, get_db
from .tasks import INTERVALS, PLATFORMS, Conflict, NotFound, ValidationError, add_event, is_email
from .timeutil import all_timezones, fmt_local, iso, local_to_utc, parse_iso, to_local, utcnow, valid_tz

log = logging.getLogger("linkreminder.api")
STATIC_DIR = config.BASE_DIR / "static"

CSV_FIELDS = ["title", "platform", "profile", "post_date", "post_time", "timezone", "link_url", "post_url",
              "reminder_start_date", "reminder_start_time", "interval_min", "notify_email", "notes", "recurrence",
              "status", "completed_at_utc"]


def current_user_id():
    # Single-user for now; swap for the signed-in user's id when adding multi-user support.
    return DEFAULT_USER_ID


def body():
    return request.get_json(silent=True) or {}


def create_app():
    app = Flask(__name__, static_folder=None)
    app.secret_key = config.SECRET_KEY
    app.config.update(
        SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=config.APP_BASE_URL.startswith("https://"),
        PERMANENT_SESSION_LIFETIME=timedelta(days=30), MAX_CONTENT_LENGTH=5 * 1024 * 1024,
    )

    # ------------------------------------------------------------ guards & errors

    @app.before_request
    def guard():
        path = request.path
        if not path.startswith("/api/") or path.startswith("/api/webhooks/"):
            return None
        # JSON-only mutations: blocks cross-site form posts (basic CSRF protection).
        if request.method in ("POST", "PUT", "PATCH", "DELETE") and request.mimetype != "application/json":
            return jsonify(error="Requests must be sent as JSON."), 415
        if config.APP_PASSWORD and path not in ("/api/login", "/api/session") and not session.get("auth"):
            return jsonify(error="Please sign in."), 401
        return None

    @app.errorhandler(ValidationError)
    def _validation(err):
        return jsonify(error=err.message, fields=err.fields), 400

    @app.errorhandler(NotFound)
    def _not_found(err):
        return jsonify(error=str(err)), 404

    @app.errorhandler(Conflict)
    def _conflict(err):
        return jsonify(error=str(err)), 409

    @app.errorhandler(Exception)
    def _unexpected(err):
        from werkzeug.exceptions import HTTPException
        if isinstance(err, HTTPException):
            if request.path.startswith("/api/"):
                return jsonify(error=err.description), err.code
            return err
        log.exception("Unhandled error on %s %s", request.method, request.path)
        return jsonify(error="Something went wrong on the server. The error was logged (data/app.log)."), 500

    # ------------------------------------------------------------ frontend

    @app.get("/")
    def index():
        resp = send_from_directory(STATIC_DIR, "index.html")
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.get("/static/<path:filename>")
    def static_files(filename):
        resp = send_from_directory(STATIC_DIR, filename)
        resp.headers["Cache-Control"] = "no-cache"
        return resp

    @app.get("/t/<int:task_id>")
    def task_link(task_id):
        return redirect(f"/#/task/{task_id}")

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        return resp

    # ------------------------------------------------------------ auth

    @app.get("/api/session")
    def session_info():
        return jsonify(auth_required=bool(config.APP_PASSWORD), signed_in=bool(session.get("auth")) or not config.APP_PASSWORD)

    @app.post("/api/login")
    def login():
        pw = str(body().get("password") or "")
        if config.APP_PASSWORD and hmac.compare_digest(pw.encode(), config.APP_PASSWORD.encode()):
            session.permanent = True
            session["auth"] = True
            return jsonify(ok=True)
        return jsonify(error="Incorrect password."), 401

    @app.post("/api/logout")
    def logout():
        session.clear()
        return jsonify(ok=True)

    # ------------------------------------------------------------ bootstrap & health

    @app.get("/api/bootstrap")
    def bootstrap():
        uid = current_user_id()
        with get_db() as conn:
            settings = tasks.get_settings(conn, uid)
            profiles = _profiles(conn, uid)
            periods = _periods(conn, uid)
            accounts = _accounts(conn, uid)
        return jsonify(settings=settings, profiles=profiles, unavailable_periods=periods, social_accounts=accounts,
                       email=emailer.provider_status(), scheduler=scheduler.health(), timezones=all_timezones(),
                       platforms=PLATFORMS, intervals=INTERVALS, app_base_url=config.APP_BASE_URL,
                       auth_required=bool(config.APP_PASSWORD), now=iso(utcnow()))

    @app.get("/api/health")
    def health():
        return jsonify(ok=True, scheduler=scheduler.health(), email=emailer.provider_status(), now=iso(utcnow()))

    @app.post("/api/scheduler/run")
    def run_scheduler_now():
        return jsonify(scheduler.tick())

    # ------------------------------------------------------------ tasks

    def _all_tasks(conn, uid, now):
        settings = tasks.get_settings(conn, uid)
        rows = conn.execute(tasks.TASK_SELECT + " WHERE t.user_id = ? ORDER BY t.post_at_utc", (uid,)).fetchall()
        items = [tasks.serialize(r, settings, now) for r in rows]
        return items, settings

    @app.get("/api/tasks")
    def list_tasks():
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            items, settings = _all_tasks(conn, uid, now)
        return jsonify(tasks=items, summary=tasks.summarize(items, settings, now), now=iso(now),
                       global_paused=settings["global_paused"])

    def _task_payload(conn, uid, task_id, now):
        settings = tasks.get_settings(conn, uid)
        return tasks.serialize(tasks.load_task(conn, uid, task_id), settings, now)

    @app.post("/api/tasks")
    def create_task():
        uid, now = current_user_id(), utcnow()
        data = body()
        with get_db() as conn:
            task_id = tasks.create_task(conn, uid, data, now, source="duplicated" if data.get("duplicated_from") else "created")
            task = _task_payload(conn, uid, task_id, now)
        scheduler._wake.set()
        return jsonify(task=task), 201

    @app.post("/api/tasks/bulk")
    def bulk_create():
        uid, now = current_user_id(), utcnow()
        rows = body().get("tasks") or []
        if not isinstance(rows, list) or not rows:
            raise ValidationError({"tasks": "Add at least one row."}, "Add at least one row.")
        if len(rows) > 100:
            raise ValidationError({"tasks": "Add at most 100 rows at a time."}, "Too many rows.")
        errors = []
        with get_db() as conn:
            settings = tasks.get_settings(conn, uid)
            for i, r in enumerate(rows):
                try:
                    tasks.validate_task(conn, uid, r, settings)
                except ValidationError as e:
                    errors.append({"row": i, "fields": e.fields})
            if errors:
                return jsonify(error="Some rows need attention. Nothing was saved yet.", rows=errors), 400
            ids = [tasks.create_task(conn, uid, r, now, source="bulk") for r in rows]
        scheduler._wake.set()
        return jsonify(created=len(ids), ids=ids), 201

    @app.get("/api/tasks/<int:task_id>")
    def get_task(task_id):
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            task = _task_payload(conn, uid, task_id, now)
            history = _events(conn, uid, task_id=task_id, limit=200)
        return jsonify(task=task, history=history)

    @app.put("/api/tasks/<int:task_id>")
    def update_task(task_id):
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            tasks.update_task(conn, uid, task_id, body(), now)
            task = _task_payload(conn, uid, task_id, now)
        scheduler._wake.set()
        return jsonify(task=task)

    def _action(task_id, fn, *args, message):
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            fn(conn, uid, task_id, *args, now)
            task = _task_payload(conn, uid, task_id, now)
        return jsonify(task=task, message=message)

    @app.post("/api/tasks/<int:task_id>/complete")
    def complete(task_id):
        return _action(task_id, tasks.complete_task, message="Marked as completed. Future reminders have stopped.")

    @app.post("/api/tasks/<int:task_id>/cancel")
    def cancel(task_id):
        return _action(task_id, tasks.cancel_task, message="Reminder cancelled. No more reminders will be sent.")

    @app.post("/api/tasks/<int:task_id>/reopen")
    def reopen(task_id):
        return _action(task_id, tasks.reopen_task, message="Task reopened and reminders restarted.")

    @app.post("/api/tasks/<int:task_id>/snooze")
    def snooze(task_id):
        return _action(task_id, tasks.snooze_task, body(), message="Reminder snoozed.")

    @app.post("/api/tasks/<int:task_id>/unsnooze")
    def unsnooze(task_id):
        return _action(task_id, tasks.unsnooze_task, message="Snooze ended. Reminders resumed.")

    @app.post("/api/tasks/<int:task_id>/pause")
    def pause(task_id):
        return _action(task_id, tasks.set_task_paused, True, message="Reminders paused for this task.")

    @app.post("/api/tasks/<int:task_id>/resume")
    def resume(task_id):
        resp = _action(task_id, tasks.set_task_paused, False, message="Reminders resumed.")
        scheduler._wake.set()
        return resp

    @app.post("/api/tasks/<int:task_id>/events")
    def client_event(task_id):
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            tasks.log_client_event(conn, uid, task_id, body().get("type"), now)
        return jsonify(ok=True)

    @app.get("/api/tasks/<int:task_id>/email-preview")
    def email_preview(task_id):
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            task = _task_payload(conn, uid, task_id, now)
        subject, html_body, _ = emailer.reminder_email(task, task["reminder_count"] + 1,
                                                       f"in {task['interval_min']} minutes")
        banner = (f'<div style="font-family:Segoe UI,Arial;background:#fffbeb;border-bottom:1px solid #fde68a;padding:10px 16px;font-size:13px">'
                  f'<strong>Preview only</strong> — nothing was sent. Subject: {emailer._e(subject)}</div>')
        return Response(banner + html_body, mimetype="text/html")

    # ------------------------------------------------------------ profiles

    def _profiles(conn, uid):
        rows = conn.execute(
            """SELECT p.*, (SELECT COUNT(*) FROM tasks t WHERE t.profile_id = p.id AND t.state = 'active') AS open_tasks
               FROM profiles p WHERE p.user_id = ? ORDER BY p.platform, lower(p.name)""", (uid,)).fetchall()
        return [{**dict(r), "reminders_paused": bool(r["reminders_paused"])} for r in rows]

    @app.get("/api/profiles")
    def list_profiles():
        with get_db() as conn:
            return jsonify(profiles=_profiles(conn, current_user_id()))

    @app.post("/api/profiles")
    def create_profile():
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            v = tasks.validate_profile(conn, uid, body())
            conn.execute("INSERT INTO profiles (user_id, name, platform, url, notes, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                         (uid, v["name"], v["platform"], v["url"], v["notes"], iso(now), iso(now)))
            add_event(conn, uid, None, "profile_created", f"Profile created: {v['name']} ({PLATFORMS[v['platform']]})", now)
            return jsonify(profiles=_profiles(conn, uid)), 201

    @app.put("/api/profiles/<int:pid>")
    def update_profile(pid):
        uid, now = current_user_id(), utcnow()
        data = body()
        with get_db() as conn:
            old = conn.execute("SELECT * FROM profiles WHERE id = ? AND user_id = ?", (pid, uid)).fetchone()
            if not old:
                raise NotFound("Profile not found")
            if set(data) == {"reminders_paused"}:
                paused = 1 if data["reminders_paused"] else 0
                conn.execute("UPDATE profiles SET reminders_paused = ?, updated_at = ? WHERE id = ?", (paused, iso(now), pid))
                add_event(conn, uid, None, "profile_paused" if paused else "profile_resumed",
                          f"Reminders {'paused' if paused else 'resumed'} for profile {old['name']} ({PLATFORMS[old['platform']]})", now)
            else:
                v = tasks.validate_profile(conn, uid, data, pid)
                if v["platform"] != old["platform"] and conn.execute(
                        "SELECT 1 FROM tasks WHERE profile_id = ? LIMIT 1", (pid,)).fetchone():
                    raise ValidationError({"platform": "This profile already has tasks, so its platform can't change. Create a new profile instead."})
                conn.execute("UPDATE profiles SET name = ?, platform = ?, url = ?, notes = ?, updated_at = ? WHERE id = ?",
                             (v["name"], v["platform"], v["url"], v["notes"], iso(now), pid))
                conn.execute("UPDATE tasks SET profile_name = ? WHERE profile_id = ?", (v["name"], pid))
                add_event(conn, uid, None, "profile_edited", f"Profile edited: {v['name']} ({PLATFORMS[v['platform']]})", now)
            return jsonify(profiles=_profiles(conn, uid))

    @app.delete("/api/profiles/<int:pid>")
    def delete_profile(pid):
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            old = conn.execute("SELECT * FROM profiles WHERE id = ? AND user_id = ?", (pid, uid)).fetchone()
            if not old:
                raise NotFound("Profile not found")
            conn.execute("DELETE FROM profiles WHERE id = ?", (pid,))
            add_event(conn, uid, None, "profile_deleted",
                      f"Profile deleted: {old['name']} ({PLATFORMS[old['platform']]}). Its tasks keep the profile name.", now)
            return jsonify(profiles=_profiles(conn, uid))

    # ------------------------------------------------------------ activity

    def _events(conn, uid, task_id=None, type_=None, limit=300):
        sql = """SELECT e.*, t.title AS task_title, t.platform AS task_platform, t.profile_name AS task_profile
                 FROM events e LEFT JOIN tasks t ON t.id = e.task_id WHERE e.user_id = ?"""
        args = [uid]
        if task_id:
            sql += " AND e.task_id = ?"
            args.append(task_id)
        if type_:
            sql += " AND e.type = ?"
            args.append(type_)
        sql += " ORDER BY e.created_at DESC, e.id DESC LIMIT ?"
        args.append(min(int(limit), 1000))
        out, log_ids = [], []
        for r in conn.execute(sql, args).fetchall():
            e = dict(r)
            e["meta"] = json.loads(e["meta"]) if e["meta"] else None
            if e["meta"] and e["meta"].get("email_log_id"):
                log_ids.append(e["meta"]["email_log_id"])
            out.append(e)
        if log_ids:
            marks = ",".join("?" * len(log_ids))
            logs = {r["id"]: dict(r) for r in conn.execute(
                f"SELECT id, status, provider, error, updated_at FROM email_log WHERE id IN ({marks})", log_ids)}
            for e in out:
                lid = (e["meta"] or {}).get("email_log_id")
                if lid in logs:
                    e["email"] = logs[lid]
        return out

    @app.get("/api/activity")
    def activity():
        uid = current_user_id()
        with get_db() as conn:
            return jsonify(events=_events(conn, uid, request.args.get("task_id", type=int),
                                          request.args.get("type") or None, request.args.get("limit", 300, type=int)))

    @app.get("/api/email-log")
    def email_log():
        uid = current_user_id()
        with get_db() as conn:
            rows = conn.execute(
                """SELECT l.*, t.title AS task_title FROM email_log l LEFT JOIN tasks t ON t.id = l.task_id
                   WHERE l.user_id = ? ORDER BY l.created_at DESC, l.id DESC LIMIT 300""", (uid,)).fetchall()
        return jsonify(emails=[dict(r) for r in rows])

    # ------------------------------------------------------------ settings

    @app.get("/api/settings")
    def get_settings():
        with get_db() as conn:
            return jsonify(settings=tasks.get_settings(conn, current_user_id()))

    @app.put("/api/settings")
    def put_settings():
        uid, now = current_user_id(), utcnow()
        d = body()
        f = {}
        email = (d.get("notification_email") or "").strip()
        if email and not is_email(email):
            f["notification_email"] = "Enter a valid email address."
        tz = (d.get("timezone") or "").strip()
        if not valid_tz(tz):
            f["timezone"] = "Choose a valid time zone."

        def int_in(key, lo, hi, msg):
            try:
                v = int(d.get(key))
                if lo <= v <= hi:
                    return v
            except (TypeError, ValueError):
                pass
            f[key] = msg
            return None

        interval = int_in("default_interval", 10, 60, "Choose 10, 15, 30 or 60 minutes.")
        if interval is not None and interval not in INTERVALS:
            f["default_interval"] = "Choose 10, 15, 30 or 60 minutes."
        offset = int_in("default_start_offset", 0, 1440, "Use 0–1440 minutes.")
        snooze = int_in("default_snooze", 5, 1440, "Use 5–1440 minutes.")
        overdue = int_in("overdue_after", 0, 1440, "Use 0–1440 minutes.")
        summary_time = str(d.get("daily_summary_time") or "09:00")[:5]
        try:
            local_to_utc("2026-01-01", summary_time, "UTC")
        except ValueError:
            f["daily_summary_time"] = "Choose a time."
        days = d.get("weekend_days") or []
        if not isinstance(days, list) or any(str(x) not in "1234567" or len(str(x)) != 1 for x in days):
            f["weekend_days"] = "Pick weekend days."
        mode = d.get("weekend_mode") or "same"
        if mode not in ("same", "custom"):
            f["weekend_mode"] = "Choose a weekend option."
        w_interval = d.get("weekend_interval") or None
        if w_interval is not None:
            try:
                w_interval = int(w_interval)
            except (TypeError, ValueError):
                w_interval = -1
            if w_interval not in INTERVALS:
                f["weekend_interval"] = "Choose 10, 15, 30 or 60 minutes."
        w_email = (d.get("weekend_email") or "").strip()
        if w_email and not is_email(w_email):
            f["weekend_email"] = "Enter a valid email address."
        if f:
            raise ValidationError(f)
        with get_db() as conn:
            old = tasks.get_settings(conn, uid)
            paused = bool(d.get("global_paused"))
            conn.execute(
                """UPDATE settings SET notification_email=?, timezone=?, default_interval=?, default_start_offset=?, default_snooze=?,
                   overdue_after=?, email_enabled=?, daily_summary_enabled=?, daily_summary_time=?, weekend_days=?, weekend_mode=?,
                   weekend_interval=?, weekend_email=?, global_paused=?, updated_at=? WHERE user_id=?""",
                (email, tz, interval, offset, snooze, overdue, int(bool(d.get("email_enabled"))),
                 int(bool(d.get("daily_summary_enabled"))), summary_time, ",".join(sorted({str(x) for x in days})), mode,
                 w_interval, w_email or None, int(paused), iso(now), uid))
            if paused != old["global_paused"]:
                add_event(conn, uid, None, "all_paused" if paused else "all_resumed",
                          "All reminders paused" if paused else "All reminders resumed", now)
            else:
                add_event(conn, uid, None, "settings_updated", "Settings updated", now)
            settings = tasks.get_settings(conn, uid)
        scheduler._wake.set()
        return jsonify(settings=settings)

    @app.post("/api/settings/pause-all")
    def pause_all():
        uid, now = current_user_id(), utcnow()
        paused = bool(body().get("paused"))
        with get_db() as conn:
            conn.execute("UPDATE settings SET global_paused = ?, updated_at = ? WHERE user_id = ?", (int(paused), iso(now), uid))
            add_event(conn, uid, None, "all_paused" if paused else "all_resumed",
                      "All reminders paused" if paused else "All reminders resumed", now)
            settings = tasks.get_settings(conn, uid)
        scheduler._wake.set()
        return jsonify(settings=settings)

    @app.post("/api/settings/test-email")
    def send_test_email():
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            settings = tasks.get_settings(conn, uid)
        to = (body().get("to") or settings["notification_email"] or "").strip()
        if not is_email(to):
            raise ValidationError({"to": "Enter a valid email address first."}, "Enter a valid email address first.")
        subject, html_body, text_body = emailer.test_email()
        with get_db() as conn:
            log_id = conn.execute(
                """INSERT INTO email_log (user_id, kind, dedupe_key, recipient, subject, status, created_at, updated_at)
                   VALUES (?, 'test', ?, ?, ?, 'queued', ?, ?)""", (uid, f"test:{uuid.uuid4()}", to, subject, iso(now), iso(now))).lastrowid
        result = emailer.send_email(to, subject, html_body, text_body)
        with get_db() as conn:
            scheduler._record_result(conn, log_id, result, utcnow())
            if result.ok:
                add_event(conn, uid, None, "test_email", f"Test email accepted by {result.provider.upper()} for {to}", now,
                          {"email_log_id": log_id})
            else:
                add_event(conn, uid, None, "email_failed", f"Test email failed: {result.error}", now, {"email_log_id": log_id})
        if result.ok:
            return jsonify(ok=True, provider=result.provider, message=(
                f"Test email accepted by {result.provider.upper()} for {to}. Check the inbox (and spam folder) to confirm it arrived."))
        return jsonify(ok=False, provider=result.provider, error=result.error), 502

    # ------------------------------------------------------------ unavailable periods

    def _periods(conn, uid):
        rows = conn.execute("SELECT * FROM unavailable_periods WHERE user_id = ? ORDER BY start_utc", (uid,)).fetchall()
        out = []
        for r in rows:
            p = dict(r)
            p["start_display"] = fmt_local(parse_iso(p["start_utc"]), p["timezone"], with_zone=False)
            p["end_display"] = fmt_local(parse_iso(p["end_utc"]), p["timezone"], with_zone=False)
            out.append(p)
        return out

    @app.post("/api/unavailable")
    def add_period():
        uid, now = current_user_id(), utcnow()
        d = body()
        f = {}
        with get_db() as conn:
            settings = tasks.get_settings(conn, uid)
            tz = d.get("timezone") or settings["timezone"]
            start = tasks._local_dt(d, "start_date", "start_time", tz if valid_tz(tz) else None, f, "start")
            end = tasks._local_dt(d, "end_date", "end_time", tz if valid_tz(tz) else None, f, "end")
            if start and end and end <= start:
                f["end_time"] = "The end must be after the start."
            alt = (d.get("alt_email") or "").strip()
            if alt and not is_email(alt):
                f["alt_email"] = "Enter a valid email address, or leave it empty."
            interval = d.get("interval_override") or None
            if interval is not None and int(interval) not in INTERVALS:
                f["interval_override"] = "Choose 10, 15, 30 or 60 minutes."
            if f:
                raise ValidationError(f)
            label = (d.get("label") or "Away").strip()[:80]
            conn.execute(
                """INSERT INTO unavailable_periods (user_id, label, start_utc, end_utc, timezone, alt_email, interval_override, created_at)
                   VALUES (?,?,?,?,?,?,?,?)""", (uid, label, iso(start), iso(end), tz, alt or None, interval and int(interval), iso(now)))
            add_event(conn, uid, None, "unavailable_added",
                      f"Unavailable period added: {label} ({fmt_local(start, tz)} → {fmt_local(end, tz)}). Reminders continue.", now)
            return jsonify(unavailable_periods=_periods(conn, uid)), 201

    @app.delete("/api/unavailable/<int:pid>")
    def delete_period(pid):
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            conn.execute("DELETE FROM unavailable_periods WHERE id = ? AND user_id = ?", (pid, uid))
            add_event(conn, uid, None, "unavailable_removed", "Unavailable period removed", now)
            return jsonify(unavailable_periods=_periods(conn, uid))

    # ------------------------------------------------------------ CSV & backup

    @app.get("/api/export.csv")
    def export_csv():
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            items, _ = _all_tasks(conn, uid, now)
        buf = io.StringIO()
        w = csv.DictWriter(buf, fieldnames=CSV_FIELDS)
        w.writeheader()
        for t in items:
            w.writerow({
                "title": t["title"], "platform": t["platform"], "profile": t["profile_name"],
                "post_date": t["post_local_date"], "post_time": t["post_local_time"], "timezone": t["timezone"],
                "link_url": t["link_url"], "post_url": t["post_url"] or "",
                "reminder_start_date": t["reminder_start_local_date"], "reminder_start_time": t["reminder_start_local_time"],
                "interval_min": t["interval_min"], "notify_email": t["notify_email"] or "", "notes": t["notes"] or "",
                "recurrence": t["recurrence"], "status": t["status"], "completed_at_utc": t["completed_at"] or "",
            })
        name = f"link-reminders-{to_local(now, 'UTC').strftime('%Y%m%d-%H%M')}.csv"
        return Response("﻿" + buf.getvalue(), mimetype="text/csv",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/api/import.csv")
    def import_csv():
        uid, now = current_user_id(), utcnow()
        text = body().get("csv") or ""
        reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
        if not reader.fieldnames or not {"title", "platform", "link_url"} <= {h.strip() for h in reader.fieldnames}:
            raise ValidationError({"csv": "The CSV needs a header row with at least: title, platform, profile, post_date, post_time, link_url."},
                                  "That file doesn't look like a Link Reminder CSV.")
        created, errors = 0, []
        with get_db() as conn:
            profiles = {(p["platform"], p["name"].lower()): p["id"] for p in _profiles(conn, uid)}
            for n, raw in enumerate(reader, start=2):
                r = {(k or "").strip(): (v or "").strip() for k, v in raw.items()}
                if not any(r.values()):
                    continue
                platform = r.get("platform", "").lower()
                data = {**r, "platform": platform, "profile_name": r.get("profile", ""),
                        "profile_id": profiles.get((platform, r.get("profile", "").lower()))}
                try:
                    tasks.create_task(conn, uid, data, now, source="imported")
                    created += 1
                except ValidationError as e:
                    errors.append({"row": n, "fields": e.fields})
        scheduler._wake.set()
        return jsonify(created=created, errors=errors)

    @app.get("/api/backup.json")
    def backup():
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            data = {
                "app": "link-reminder", "version": 1, "exported_at": iso(now),
                "settings": tasks.get_settings(conn, uid),
                "profiles": [dict(r) for r in conn.execute("SELECT * FROM profiles WHERE user_id = ?", (uid,))],
                "tasks": [dict(r) for r in conn.execute("SELECT * FROM tasks WHERE user_id = ?", (uid,))],
                "unavailable_periods": [dict(r) for r in conn.execute("SELECT * FROM unavailable_periods WHERE user_id = ?", (uid,))],
            }
        name = f"link-reminder-backup-{now.strftime('%Y%m%d-%H%M')}.json"
        return Response(json.dumps(data, indent=2), mimetype="application/json",
                        headers={"Content-Disposition": f'attachment; filename="{name}"'})

    @app.post("/api/restore")
    def restore():
        """Additive restore: adds profiles and tasks from a backup that aren't already present."""
        uid, now = current_user_id(), utcnow()
        data = body().get("backup") or {}
        if data.get("app") != "link-reminder":
            raise ValidationError({"backup": "This isn't a Link Reminder backup file."}, "This isn't a Link Reminder backup file.")
        added_p = added_t = 0
        with get_db() as conn:
            pid_map = {}
            for p in data.get("profiles", []):
                if p.get("platform") not in PLATFORMS or not p.get("name"):
                    continue
                row = conn.execute("SELECT id FROM profiles WHERE user_id = ? AND platform = ? AND lower(name) = lower(?)",
                                   (uid, p["platform"], p["name"])).fetchone()
                if row:
                    pid_map[p["id"]] = row["id"]
                    continue
                pid_map[p["id"]] = conn.execute(
                    "INSERT INTO profiles (user_id, name, platform, url, notes, created_at, updated_at) VALUES (?,?,?,?,?,?,?)",
                    (uid, p["name"], p["platform"], p.get("url"), p.get("notes"), p.get("created_at") or iso(now), iso(now))).lastrowid
                added_p += 1
            cols = ["title", "platform", "profile_name", "post_at_utc", "timezone", "link_url", "post_url", "reminder_start_utc",
                    "interval_min", "notify_email", "notes", "recurrence", "recurrence_spawned", "state", "reminders_enabled",
                    "snoozed_until_utc", "last_reminder_utc", "reminder_count", "completed_at", "cancelled_at", "created_at"]
            for t in data.get("tasks", []):
                try:
                    if t["platform"] not in PLATFORMS or not valid_tz(t["timezone"]):
                        continue
                    parse_iso(t["post_at_utc"]), parse_iso(t["reminder_start_utc"])
                except (KeyError, ValueError, TypeError):
                    continue
                exists = conn.execute(
                    "SELECT 1 FROM tasks WHERE user_id = ? AND title = ? AND post_at_utc = ? AND profile_name = ? AND link_url = ?",
                    (uid, t["title"], t["post_at_utc"], t["profile_name"], t["link_url"])).fetchone()
                if exists:
                    continue
                row = {c: t.get(c) for c in cols}
                defaults = {"state": "active", "reminders_enabled": 1, "reminder_count": 0, "recurrence": "none",
                            "recurrence_spawned": 0, "interval_min": 15, "created_at": iso(now)}
                row.update({k: v for k, v in defaults.items() if row.get(k) is None})
                row.update(user_id=uid, profile_id=pid_map.get(t.get("profile_id")), updated_at=iso(now))
                row["next_reminder_utc"] = tasks.compute_next(row, now)
                new_id = conn.execute(f"INSERT INTO tasks ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",
                                      tuple(row.values())).lastrowid
                add_event(conn, uid, new_id, "created", "Task restored from backup", now)
                added_t += 1
        scheduler._wake.set()
        return jsonify(profiles_added=added_p, tasks_added=added_t)

    # ------------------------------------------------------------ social connections (OAuth)

    def _accounts(conn, uid):
        rows = conn.execute(
            """SELECT a.id, a.provider, a.kind, a.external_id, a.name, a.username, a.status, a.last_error, a.token_expires_at,
                      a.last_checked_at, a.connected_at, a.scopes,
                      (SELECT COUNT(*) FROM tasks t WHERE t.social_account_id = a.id AND t.state = 'active' AND t.auto_comment = 1) AS open_tasks
               FROM social_accounts a WHERE a.user_id = ? ORDER BY a.kind, lower(a.name)""", (uid,)).fetchall()
        now = utcnow()
        out = []
        for r in rows:  # tokens are deliberately not selected: they never leave the server
            a = dict(r)
            exp = parse_iso(a["token_expires_at"])
            if a["status"] == "connected" and exp and exp < now and a["kind"] not in ("x",):
                a["status"] = "expired"
            a.update(kind_label=social.KIND_LABEL[a["kind"]], platform=social.KIND_PLATFORM[a["kind"]],
                     can_detect=social.KIND_PROVIDER[a["kind"]].can_detect(a))
            out.append(a)
        return out

    @app.get("/api/social/accounts")
    def social_accounts():
        with get_db() as conn:
            accounts = _accounts(conn, current_user_id())
        return jsonify(accounts=accounts, providers=social.provider_info(config.APP_BASE_URL),
                       flash=session.pop("social_flash", None))

    @app.get("/api/social/connect/<provider>")
    def social_connect(provider):
        p = social.PROVIDERS.get(provider)
        if not p:
            raise NotFound("Unknown provider")
        missing = [v for v in p.env_vars if not config.env(v)]
        if missing:
            session["social_flash"] = {"error": f"{p.label} isn't set up yet: add {', '.join(missing)} to .env (see README)."}
            return redirect("/#/connections")
        state, verifier = social.new_state()
        with get_db() as conn:
            conn.execute("DELETE FROM oauth_states WHERE created_at < ?", (iso(utcnow() - timedelta(minutes=15)),))
            conn.execute("INSERT INTO oauth_states (state, user_id, provider, code_verifier, created_at) VALUES (?,?,?,?,?)",
                         (state, current_user_id(), provider, verifier, iso(utcnow())))
        return redirect(p.authorize_url(state, verifier, f"{config.APP_BASE_URL}/api/social/callback/{provider}"))

    @app.get("/api/social/callback/<provider>")
    def social_callback(provider):
        p = social.PROVIDERS.get(provider)
        state = request.args.get("state", "")
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            row = conn.execute("SELECT * FROM oauth_states WHERE state = ? AND provider = ?", (state, provider)).fetchone()
            conn.execute("DELETE FROM oauth_states WHERE state = ?", (state,))  # one-time use
        if not p or not row or row["user_id"] != uid or parse_iso(row["created_at"]) < now - timedelta(minutes=15):
            session["social_flash"] = {"error": "That sign-in link expired or was already used. Please click Connect again."}
            return redirect("/#/connections")
        if request.args.get("error"):
            desc = request.args.get("error_description") or request.args.get("error")
            session["social_flash"] = {"error": f"{p.label} connection was cancelled or refused: {desc}"}
            return redirect("/#/connections")
        try:
            accounts = p.exchange(request.args.get("code", ""), row["code_verifier"],
                                  f"{config.APP_BASE_URL}/api/social/callback/{provider}")
            with get_db() as conn:
                names = autocomment.store_accounts(conn, uid, provider, accounts, now)
                add_event(conn, uid, None, "account_connected", f"Connected: {', '.join(names)}", now)
            session["social_flash"] = {"ok": f"Connected {len(names)} account(s): {', '.join(names)}"}
        except social.ApiError as e:
            log.warning("OAuth exchange failed for %s: %s", provider, e)
            session["social_flash"] = {"error": f"{p.label} connection failed: {e}"}
        return redirect("/#/connections")

    @app.post("/api/social/accounts/<int:aid>/check")
    def social_check(aid):
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            a = autocomment.load_account(conn, uid, aid)
            if not a:
                raise NotFound("Account not found")
            try:
                autocomment.ensure_fresh(conn, a, now)
                social.KIND_PROVIDER[a["kind"]].check(a)
                autocomment.mark_account(conn, aid, "connected", None, now)
                msg, ok = f"{a['name']}: connection works.", True
            except social.ApiError as e:
                autocomment.mark_account(conn, aid, "expired" if e.auth else "error", str(e), now)
                msg, ok = f"{a['name']}: {e}", False
            conn.commit()
            return jsonify(ok=ok, message=msg, accounts=_accounts(conn, uid))

    @app.delete("/api/social/accounts/<int:aid>")
    def social_disconnect(aid):
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            a = conn.execute("SELECT * FROM social_accounts WHERE id = ? AND user_id = ?", (aid, uid)).fetchone()
            if not a:
                raise NotFound("Account not found")
            affected = conn.execute(
                """SELECT id FROM tasks WHERE social_account_id = ? AND comment_status NOT IN ('published', 'off')""", (aid,)).fetchall()
            for t in affected:
                conn.execute("UPDATE tasks SET auto_comment = 0, comment_status = 'off', social_account_id = NULL WHERE id = ?", (t["id"],))
                add_event(conn, uid, t["id"], "auto_comment_off",
                          f"Automatic comment turned off: {a['name']} was disconnected. Reminders continue as normal.", now)
            conn.execute("DELETE FROM social_accounts WHERE id = ?", (aid,))
            add_event(conn, uid, None, "account_disconnected",
                      f"Disconnected {a['name']} ({social.KIND_LABEL[a['kind']]}). Its stored tokens were deleted.", now)
            return jsonify(accounts=_accounts(conn, uid), tasks_affected=len(affected))

    def _comment_action(task_id, fn, *args):
        uid, now = current_user_id(), utcnow()
        with get_db() as conn:
            status = fn(conn, uid, task_id, *args, now)
            task = _task_payload(conn, uid, task_id, now)
        messages = {
            "published": "Success! The link was added and the platform confirmed the comment. Reminders have stopped.",
            "failed": f"Comment failed: {task.get('last_attempt_error')}",
            "awaiting_approval": "Post found. Check the preview, then click Approve & publish.",
            "needs_selection": "Several posts match. Choose the correct one.",
            "post_needed": f"Still can't identify the post: {task.get('comment_note')}",
            "waiting_post": "Watching for the post during its detection window.",
            "retry_scheduled": f"Temporary problem — an automatic retry is scheduled. ({task.get('last_attempt_error')})",
        }
        return jsonify(task=task, comment_status=status, message=messages.get(status, "Updated."),
                       ok=status not in ("failed", "post_needed", "retry_scheduled"))

    @app.post("/api/tasks/<int:task_id>/comment/select")
    def comment_select(task_id):
        return _comment_action(task_id, autocomment.select_post, str(body().get("post_id", "")))

    @app.post("/api/tasks/<int:task_id>/comment/approve")
    def comment_approve(task_id):
        return _comment_action(task_id, autocomment.approve)

    @app.post("/api/tasks/<int:task_id>/comment/retry")
    def comment_retry(task_id):
        return _comment_action(task_id, autocomment.retry)

    @app.post("/api/tasks/<int:task_id>/comment/post-url")
    def comment_post_url(task_id):
        return _comment_action(task_id, autocomment.set_post_url, body().get("url", ""))

    @app.route("/api/webhooks/meta", methods=["GET", "POST"])
    def meta_webhook():
        if request.method == "GET":  # subscription verification handshake
            token = config.env("META_WEBHOOK_VERIFY_TOKEN")
            if token and request.args.get("hub.mode") == "subscribe" and hmac.compare_digest(
                    request.args.get("hub.verify_token", ""), token):
                return Response(request.args.get("hub.challenge", ""), mimetype="text/plain")
            return jsonify(error="Verification failed"), 403
        raw = request.get_data()
        secret = config.env("META_APP_SECRET")
        sig = request.headers.get("X-Hub-Signature-256", "")
        expected = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest() if secret else ""
        if not secret or not hmac.compare_digest(sig, expected):
            return jsonify(error="Invalid signature"), 401
        page_ids = {e.get("id") for e in (json.loads(raw or b"{}").get("entry") or [])}
        with get_db() as conn:
            for pid in page_ids:  # a page published something: check waiting tasks right away
                conn.execute("""UPDATE tasks SET comment_next_check = NULL WHERE comment_status = 'waiting_post'
                                AND social_account_id IN (SELECT id FROM social_accounts WHERE external_id = ?)""", (pid,))
        scheduler._wake.set()
        return jsonify(ok=True)

    # ------------------------------------------------------------ provider webhooks

    @app.post("/api/webhooks/resend")
    def resend_webhook():
        raw = request.get_data()
        if not emailer.verify_resend_webhook(request.headers, raw):
            return jsonify(error="Invalid signature"), 401
        event = json.loads(raw or b"{}")
        mapping = {"email.delivered": "delivered", "email.bounced": "bounced",
                   "email.delivery_delayed": "delayed", "email.complained": "complained"}
        status = mapping.get(event.get("type"))
        email_id = (event.get("data") or {}).get("email_id")
        if status and email_id:
            now = utcnow()
            with get_db() as conn:
                row = conn.execute("SELECT * FROM email_log WHERE provider = 'resend' AND provider_id = ?", (email_id,)).fetchone()
                if row:
                    conn.execute("UPDATE email_log SET status = ?, updated_at = ? WHERE id = ?", (status, iso(now), row["id"]))
                    kind = "email_delivered" if status == "delivered" else "email_failed" if status in ("bounced", "complained") else "email_delayed"
                    add_event(conn, row["user_id"], row["task_id"], kind,
                              f"Resend reports the email to {row['recipient']} was {status}.", now, {"email_log_id": row["id"]})
        return jsonify(ok=True)

    return app
