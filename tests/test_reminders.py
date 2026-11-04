"""End-to-end tests of the reminder workflow against a real (local) SMTP server.

Run:  python -m unittest discover -s tests -v

Time is simulated by passing `now` to scheduler.tick(), so the tests don't wait for real minutes.
"""
import os
import sys
import tempfile
import unittest
from datetime import timedelta
from email import message_from_bytes
from pathlib import Path

from aiosmtpd.controller import Controller

TMP = tempfile.mkdtemp(prefix="lr-test-")
os.environ.update(DATA_DIR=TMP, ENV_FILE=os.path.join(TMP, "no.env"),  # never read the real .env
                  EMAIL_PROVIDER="smtp", SMTP_HOST="127.0.0.1", SMTP_PORT="2526", SMTP_SECURITY="none",
                  SMTP_USER="", SMTP_PASS="", EMAIL_FROM="Link Reminder <reminders@test.invalid>", APP_PASSWORD="",
                  APP_BASE_URL="http://localhost:8080")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from linkreminder import config, db, scheduler  # noqa: E402
from linkreminder.app import create_app  # noqa: E402
from linkreminder.timeutil import iso, parse_iso, to_local, utcnow  # noqa: E402


class Inbox:
    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):
        self.messages.append(message_from_bytes(envelope.content))
        return "250 OK"


class ReminderWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inbox = Inbox()
        cls.smtp = Controller(cls.inbox, hostname="127.0.0.1", port=2526)
        cls.smtp.start()
        db.init_db()
        cls.client = create_app().test_client()
        r = cls.client.put("/api/settings", json={
            "notification_email": "manager@example.test", "timezone": "Asia/Dhaka", "default_interval": 15,
            "default_start_offset": 0, "default_snooze": 30, "overdue_after": 60, "email_enabled": True,
            "daily_summary_enabled": False, "daily_summary_time": "09:00", "weekend_days": ["6", "7"],
            "weekend_mode": "same", "global_paused": False})
        assert r.status_code == 200, r.json

    @classmethod
    def tearDownClass(cls):
        cls.smtp.stop()

    def setUp(self):
        self.inbox.messages.clear()

    # helpers
    def make_task(self, minutes_from_now=-5, **extra):
        when = to_local(utcnow() + timedelta(minutes=minutes_from_now), extra.pop("timezone", "Asia/Dhaka"))
        body = {"title": "Case study launch", "platform": "linkedin", "profile_name": "Design Monks",
                "post_date": when.strftime("%Y-%m-%d"), "post_time": when.strftime("%H:%M"), "timezone": str(when.tzinfo),
                "link_url": "https://example.com/article", "interval_min": 10, **extra}
        r = self.client.post("/api/tasks", json=body)
        self.assertEqual(r.status_code, 201, r.json)
        return r.json["task"]

    def task(self, tid):
        return self.client.get(f"/api/tasks/{tid}").json["task"]

    def tick(self, offset_minutes=0):
        return scheduler.tick(utcnow() + timedelta(minutes=offset_minutes))

    def mails_for(self, title):
        return [m for m in self.inbox.messages if title in m.as_string()]

    # tests
    def test_full_cycle_repeat_snooze_complete(self):
        t = self.make_task(-5, title="Cycle task")
        self.assertEqual(t["status"], "awaiting")
        self.tick(0)
        self.assertEqual(len(self.mails_for("Cycle task")), 1, "first reminder sent when due")
        msg = self.mails_for("Cycle task")[0]
        self.assertIn("Action Required: Add Your LinkedIn Comment Link", msg["Subject"])
        body = msg.as_string()
        self.assertIn("https://example.com/article", body)
        self.assertIn(f"/t/{t['id']}", body)

        self.tick(0)
        self.tick(5)
        self.assertEqual(len(self.mails_for("Cycle task")), 1, "no duplicate before the interval passes")
        self.tick(10.5)
        self.assertEqual(len(self.mails_for("Cycle task")), 2, "second reminder after the 10-minute interval")

        r = self.client.post(f"/api/tasks/{t['id']}/snooze", json={"minutes": 30})
        self.assertEqual(r.json["task"]["status"], "snoozed")
        self.tick(25)
        self.assertEqual(len(self.mails_for("Cycle task")), 2, "no reminder while snoozed")
        self.tick(31)
        self.assertEqual(len(self.mails_for("Cycle task")), 3, "reminder resumes after the snooze")

        r = self.client.post(f"/api/tasks/{t['id']}/complete", json={})
        self.assertEqual(r.json["task"]["status"], "completed")
        self.assertIsNotNone(r.json["task"]["completed_at"])
        for m in (45, 60, 120, 600):
            self.tick(m)
        self.assertEqual(len(self.mails_for("Cycle task")), 3, "no reminders after completion")
        self.assertEqual(self.client.post(f"/api/tasks/{t['id']}/complete", json={}).status_code, 409)

        history = self.client.get(f"/api/tasks/{t['id']}").json["history"]
        types = [e["type"] for e in history]
        for expected in ("created", "reminder_sent", "snoozed", "completed"):
            self.assertIn(expected, types)
        sent = [e for e in history if e["type"] == "reminder_sent"]
        self.assertTrue(all(e["email"]["status"] == "accepted" for e in sent), "accepted, never claimed delivered")

    def test_not_before_start_time(self):
        t = self.make_task(60, title="Future task")
        self.assertEqual(t["status"], "scheduled")
        self.tick(30)
        self.assertEqual(self.mails_for("Future task"), [])
        self.tick(61)
        self.assertEqual(len(self.mails_for("Future task")), 1)

    def test_custom_reminder_start_and_validation(self):
        when = to_local(utcnow() + timedelta(minutes=60), "Asia/Dhaka")
        early = when - timedelta(minutes=30)
        r = self.client.post("/api/tasks", json={
            "title": "Bad start", "platform": "linkedin", "profile_name": "X", "post_date": when.strftime("%Y-%m-%d"),
            "post_time": when.strftime("%H:%M"), "link_url": "https://example.com", "reminder_start_date": early.strftime("%Y-%m-%d"),
            "reminder_start_time": early.strftime("%H:%M")})
        self.assertEqual(r.status_code, 400)
        self.assertIn("reminder_start_time", r.json["fields"])
        r = self.client.post("/api/tasks", json={"title": "x", "platform": "tiktok", "profile_name": "X", "post_date": "2026-13-40",
                                                 "post_time": "25:00", "link_url": "not a url", "interval_min": 7})
        self.assertEqual(set(r.json["fields"]) >= {"platform", "post_date", "post_time", "link_url", "interval_min"}, True)

    def test_overdue_email_and_status(self):
        t = self.make_task(-120, title="Late task")
        self.assertEqual(t["status"], "overdue")
        self.assertTrue(t["is_overdue"])
        self.tick(0)
        msg = self.mails_for("Late task")[0]
        self.assertTrue(msg["Subject"].startswith("OVERDUE"))
        self.assertIn("overdue", msg.as_string().lower())

    def test_pause_resume_cancel(self):
        t = self.make_task(-1, title="Pause task")
        self.client.post(f"/api/tasks/{t['id']}/pause", json={})
        self.tick(0)
        self.assertEqual(self.mails_for("Pause task"), [])
        self.client.post(f"/api/tasks/{t['id']}/resume", json={})
        self.tick(0)
        self.assertEqual(len(self.mails_for("Pause task")), 1)
        self.client.post(f"/api/tasks/{t['id']}/cancel", json={})
        self.tick(60)
        self.assertEqual(len(self.mails_for("Pause task")), 1)
        self.assertEqual(self.task(t["id"])["status"], "cancelled")

    def test_global_and_profile_pause(self):
        r = self.client.post("/api/profiles", json={"name": "Founder Profile", "platform": "linkedin"})
        pid = next(p["id"] for p in r.json["profiles"] if p["name"] == "Founder Profile")
        t = self.make_task(-1, title="Profile pause task", profile_id=pid)
        self.client.put(f"/api/profiles/{pid}", json={"reminders_paused": True})
        self.tick(0)
        self.assertEqual(self.mails_for("Profile pause task"), [])
        self.client.put(f"/api/profiles/{pid}", json={"reminders_paused": False})
        self.client.post("/api/settings/pause-all", json={"paused": True})
        self.tick(0)
        self.assertEqual(self.mails_for("Profile pause task"), [])
        self.client.post("/api/settings/pause-all", json={"paused": False})
        self.tick(0)
        self.assertEqual(len(self.mails_for("Profile pause task")), 1)
        self.client.post(f"/api/tasks/{t['id']}/complete", json={})

    def test_duplicate_slot_cannot_send_twice(self):
        t = self.make_task(-1, title="Race task")
        from linkreminder import tasks as svc
        now = utcnow()
        with db.get_db() as conn:
            row = svc.load_task(conn, 1, t["id"])
            settings = svc.get_settings(conn, 1)
            stats = {"sent": 0, "failed": 0, "skipped": 0}
            scheduler._send_task_reminder(conn, 1, settings, row, now, stats)
            scheduler._send_task_reminder(conn, 1, settings, row, now, stats)  # same stale row = same slot
        self.assertEqual(stats["sent"], 1)
        self.assertEqual(stats["skipped"], 1)
        self.assertEqual(len(self.mails_for("Race task")), 1)
        self.client.post(f"/api/tasks/{t['id']}/complete", json={})

    def test_email_failure_is_logged_and_retried(self):
        t = self.make_task(-1, title="Failing task")
        os.environ["SMTP_PORT"] = "2599"  # nothing listens here
        try:
            self.tick(0)
        finally:
            os.environ["SMTP_PORT"] = "2526"
        history = self.client.get(f"/api/tasks/{t['id']}").json["history"]
        failed = [e for e in history if e["type"] == "email_failed"]
        self.assertEqual(len(failed), 1)
        self.assertEqual(failed[0]["email"]["status"], "failed")
        nxt = parse_iso(self.task(t["id"])["next_reminder_utc"])
        self.assertLessEqual(nxt, utcnow() + timedelta(minutes=5, seconds=5), "retries within 5 minutes")
        self.tick(6)
        self.assertEqual(len(self.mails_for("Failing task")), 1, "retry succeeds once SMTP is back")
        self.client.post(f"/api/tasks/{t['id']}/complete", json={})

    def test_time_zones(self):
        t = self.make_task(30, title="NY task", timezone="America/New_York")
        local = to_local(parse_iso(t["post_at_utc"]), "America/New_York")
        self.assertEqual(local.strftime("%H:%M"), t["post_local_time"])
        self.assertIn("America/New_York", t["post_display"])
        self.client.post(f"/api/tasks/{t['id']}/cancel", json={})

    def test_recurring_spawns_next_week(self):
        t = self.make_task(-1, title="Weekly task", recurrence="weekly")
        self.tick(0)
        tasks = [x for x in self.client.get("/api/tasks").json["tasks"] if x["title"] == "Weekly task"]
        self.assertEqual(len(tasks), 2)
        nxt = next(x for x in tasks if x["id"] != t["id"])
        self.assertEqual(parse_iso(nxt["post_at_utc"]) - parse_iso(t["post_at_utc"]), timedelta(days=7))
        self.tick(0)
        self.assertEqual(len([x for x in self.client.get("/api/tasks").json["tasks"] if x["title"] == "Weekly task"]), 2)
        for x in tasks:
            self.client.post(f"/api/tasks/{x['id']}/cancel", json={})

    def test_unavailable_period_redirects_email(self):
        start = to_local(utcnow() - timedelta(hours=1), "Asia/Dhaka")
        end = to_local(utcnow() + timedelta(hours=1), "Asia/Dhaka")
        r = self.client.post("/api/unavailable", json={
            "label": "Weekend", "start_date": start.strftime("%Y-%m-%d"), "start_time": start.strftime("%H:%M"),
            "end_date": end.strftime("%Y-%m-%d"), "end_time": end.strftime("%H:%M"), "alt_email": "phone@example.test"})
        self.assertEqual(r.status_code, 201, r.json)
        t = self.make_task(-1, title="Away task")
        self.tick(0)
        msgs = self.mails_for("Away task")
        self.assertEqual(len(msgs), 1, "reminders continue while away")
        self.assertEqual(msgs[0]["To"], "phone@example.test")
        for p in r.json["unavailable_periods"]:
            self.client.delete(f"/api/unavailable/{p['id']}", json={})
        self.client.post(f"/api/tasks/{t['id']}/complete", json={})

    def test_daily_summary_once_per_day(self):
        s = self.client.get("/api/settings").json["settings"]
        s.update(daily_summary_enabled=True, daily_summary_time="00:00", weekend_days=s["weekend_days"].split(","))
        self.assertEqual(self.client.put("/api/settings", json=s).status_code, 200)
        self.tick(0)
        self.tick(0)
        summaries = [m for m in self.inbox.messages if "daily summary" in m["Subject"]]
        self.assertEqual(len(summaries), 1)
        s.update(daily_summary_enabled=False)
        self.client.put("/api/settings", json=s)

    def test_test_email_and_csv_roundtrip(self):
        r = self.client.post("/api/settings/test-email", json={"to": "manager@example.test"})
        self.assertTrue(r.json["ok"])
        self.assertEqual(len([m for m in self.inbox.messages if m["Subject"] == "Link Reminder test email"]), 1)
        csv_text = self.client.get("/api/export.csv").get_data(as_text=True)
        self.assertIn("title,platform,profile", csv_text.lstrip("﻿"))
        new = "title,platform,profile,post_date,post_time,timezone,link_url\nImported,instagram,Design Monks Instagram,2030-01-04,10:00,Asia/Dhaka,https://example.com/x\nBroken,instagram,,2030-01-04,10:00,Asia/Dhaka,nope\n"
        r = self.client.post("/api/import.csv", json={"csv": new})
        self.assertEqual(r.json["created"], 1)
        self.assertEqual(r.json["errors"][0]["row"], 3)

    def test_persistence_after_restart(self):
        t = self.make_task(120, title="Persisted task")
        fresh = create_app().test_client()  # new app instance, same database file
        titles = [x["title"] for x in fresh.get("/api/tasks").json["tasks"]]
        self.assertIn("Persisted task", titles)
        self.client.post(f"/api/tasks/{t['id']}/cancel", json={})

    def test_not_configured_reports_failure_honestly(self):
        os.environ["EMAIL_PROVIDER"] = ""
        try:
            r = self.client.post("/api/settings/test-email", json={"to": "manager@example.test"})
        finally:
            os.environ["EMAIL_PROVIDER"] = "smtp"
        self.assertEqual(r.status_code, 502)
        self.assertFalse(r.json["ok"])
        self.assertIn("EMAIL_PROVIDER is not set", r.json["error"])

    def _issues(self, **env):
        saved = {k: os.environ.get(k, "") for k in env}
        os.environ.update(env)
        try:
            return " | ".join(self.client.get("/api/health").json["email"]["issues"])
        finally:
            os.environ.update(saved)
            config.reload_email_settings()

    def test_validation_messages_are_specific(self):
        gmail = dict(SMTP_HOST="smtp.gmail.com", SMTP_PORT="587", SMTP_SECURITY="starttls")
        self.assertIn("placeholder", self._issues(EMAIL_FROM="Link Reminder <your_address@gmail.com>"))
        self.assertIn("SMTP_USER is not set", self._issues(**gmail, SMTP_USER=""))
        self.assertIn("SMTP_PASS is empty", self._issues(**gmail, SMTP_USER="me@gmail.com", SMTP_PASS=""))
        self.assertIn("16 letters", self._issues(**gmail, SMTP_USER="me@gmail.com", SMTP_PASS="short"))
        self.assertEqual("", self._issues(**gmail, SMTP_USER="me@gmail.com", SMTP_PASS="abcd efgh ijkl mnop",
                                          EMAIL_FROM="Me <me@gmail.com>"))
        self.assertIn("start with re_", self._issues(EMAIL_PROVIDER="resend", RESEND_API_KEY="nope"))
        # SMTP_USERNAME / SMTP_PASSWORD still work as aliases
        self.assertEqual("", self._issues(**gmail, SMTP_USER="", SMTP_PASS="", SMTP_USERNAME="me@gmail.com",
                                          SMTP_PASSWORD="abcdefghijklmnop", EMAIL_FROM="Me <me@gmail.com>"))
        os.environ.pop("SMTP_USERNAME", None)
        os.environ.pop("SMTP_PASSWORD", None)
        config.reload_email_settings()

    def test_login_rejected_message(self):
        import smtplib
        from unittest import mock
        from linkreminder import emailer
        os.environ.update(SMTP_HOST="smtp.gmail.com", SMTP_USER="me@gmail.com", SMTP_PASS="abcdefghijklmnop",
                          EMAIL_FROM="Me <me@gmail.com>")
        try:
            with mock.patch.object(emailer, "_send_smtp", side_effect=smtplib.SMTPAuthenticationError(535, b"bad")):
                r = emailer.send_email("x@test.invalid", "s", "<p>h</p>", "t")
        finally:
            os.environ.update(SMTP_HOST="127.0.0.1", SMTP_USER="", SMTP_PASS="",
                              EMAIL_FROM="Link Reminder <reminders@test.invalid>")
        self.assertFalse(r.ok)
        self.assertIn("rejected the login (535)", r.error)
        self.assertIn("app password", r.error)


if __name__ == "__main__":
    unittest.main(verbosity=2)
