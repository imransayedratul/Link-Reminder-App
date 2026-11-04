"""Tests for the automatic first-comment workflow.

Platform APIs are simulated by replacing the single network function (social._transport) with
scripted responses shaped like the documented Meta / LinkedIn / X responses. This verifies the app's
own logic — OAuth state handling, detection, approval, publishing, duplicate prevention, failure
handling and emails. It does NOT prove the real platforms accept these calls; that needs real
developer apps and accounts (see README → Social connections).
"""
import hashlib
import hmac
import json
import os
import sys
import tempfile
import unittest
import urllib.parse
from datetime import timedelta
from email import message_from_bytes
from email import policy as email_policy
from pathlib import Path

from aiosmtpd.controller import Controller

_TMP = tempfile.mkdtemp(prefix="lr-social-")
for k, v in dict(DATA_DIR=_TMP, ENV_FILE=os.path.join(_TMP, "no.env"), EMAIL_PROVIDER="smtp", SMTP_HOST="127.0.0.1",
                 SMTP_PORT="2526", SMTP_SECURITY="none", EMAIL_FROM="Link Reminder <reminders@test.invalid>",
                 APP_PASSWORD="", APP_BASE_URL="http://localhost:8080").items():
    os.environ.setdefault(k, v)
os.environ.update(META_APP_ID="meta-app", META_APP_SECRET="meta-secret", LINKEDIN_CLIENT_ID="li-id",
                  LINKEDIN_CLIENT_SECRET="li-secret", X_CLIENT_ID="x-id", X_CLIENT_SECRET="x-secret",
                  META_WEBHOOK_VERIFY_TOKEN="verify-me")
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from linkreminder import autocomment, db, scheduler, social  # noqa: E402
from linkreminder.app import create_app  # noqa: E402
from linkreminder.timeutil import iso, parse_iso as datetime_from, to_local, utcnow  # noqa: E402


class Inbox:
    def __init__(self):
        self.messages = []

    async def handle_DATA(self, server, session, envelope):
        self.messages.append(message_from_bytes(envelope.content, policy=email_policy.default))
        return "250 OK"


class FakeAPI:
    """Scripted platform responses. Each route: (METHOD, url substring) -> list of responses (last one repeats)."""

    def __init__(self):
        self.routes, self.calls = {}, []

    def on(self, method, fragment, *responses):
        self.routes[(method, fragment)] = list(responses)

    def __call__(self, method, url, headers, body, timeout):
        self.calls.append((method, url, headers, body))
        for (m, frag), responses in self.routes.items():
            if m == method and frag in url:
                r = responses.pop(0) if len(responses) > 1 else responses[0]
                if isinstance(r, Exception):
                    raise r
                status, payload = r[0], r[1]
                hdrs = r[2] if len(r) > 2 else {}
                return status, hdrs, json.dumps(payload).encode()
        return 404, {}, json.dumps({"error": {"message": f"no fake route for {method} {url}"}}).encode()

    def count(self, method, fragment):
        return sum(1 for m, u, *_ in self.calls if m == method and fragment in u)


class SocialWorkflowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inbox = Inbox()
        cls.smtp = Controller(cls.inbox, hostname="127.0.0.1", port=2527)
        cls.smtp.start()
        cls.old_port = os.environ.get("SMTP_PORT")
        os.environ["SMTP_PORT"] = "2527"
        db.init_db()
        cls.client = create_app().test_client()
        s = cls.client.get("/api/settings").json["settings"]
        s.update(notification_email="manager@test.invalid", weekend_days=s["weekend_days"].split(","), global_paused=False)
        assert cls.client.put("/api/settings", json=s).status_code == 200
        cls.real_transport = social._transport

    @classmethod
    def tearDownClass(cls):
        social._transport = cls.real_transport
        os.environ["SMTP_PORT"] = cls.old_port or "2526"
        cls.smtp.stop()

    def setUp(self):
        self.api = FakeAPI()
        social._transport = self.api
        self.inbox.messages.clear()

    # ---------------------------------------------------------------- helpers
    def account(self, kind, external_id, name, **extra):
        with db.get_db() as conn:
            autocomment.store_accounts(conn, 1, social.KIND_PROVIDER[kind].key,
                                       [{"kind": kind, "external_id": external_id, "name": name, "access_token": f"tok-{external_id}",
                                         **extra}], utcnow())
            return conn.execute("SELECT id FROM social_accounts WHERE external_id = ?", (external_id,)).fetchone()["id"]

    def task(self, platform, account_id, minutes=-5, **extra):
        when = to_local(utcnow() + timedelta(minutes=minutes), "Asia/Dhaka")
        body = {"title": extra.pop("title", "Auto task"), "platform": platform, "profile_name": "Design Monks",
                "post_date": when.strftime("%Y-%m-%d"), "post_time": when.strftime("%H:%M"),
                "link_url": "https://designmonks.co/article", "auto_comment": True, "social_account_id": account_id,
                "auto_mode": "auto", **extra}
        r = self.client.post("/api/tasks", json=body)
        self.assertEqual(r.status_code, 201, r.json)
        return r.json["task"]

    def get(self, tid):
        return self.client.get(f"/api/tasks/{tid}").json

    def tick(self, minutes=0):
        return scheduler.tick(utcnow() + timedelta(minutes=minutes))

    def subjects(self):
        return [m["Subject"] for m in self.inbox.messages]

    def fb_post(self, pid="111_222", minutes_ago=4):
        return {"id": pid, "created_time": iso(utcnow() - timedelta(minutes=minutes_ago)),
                "permalink_url": f"https://www.facebook.com/designmonks/posts/{pid.split('_')[1]}"}

    # ---------------------------------------------------------------- tests
    def test_facebook_automatic_publish_completes_task_once(self):
        acc = self.account("facebook_page", "111", "Design Monks Page")
        t = self.task("facebook", acc, title="FB auto")
        self.api.on("GET", "/111/published_posts", (200, {"data": [self.fb_post()]}))
        self.api.on("GET", "/111_222/comments", (200, {"data": []}))
        self.api.on("POST", "/111_222/comments", (200, {"id": "111_222_c1"}))
        self.tick()
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "published")
        self.assertEqual(task["state"], "completed")
        self.assertEqual(task["completed_by"], "auto")
        self.assertIsNone(task["next_reminder_utc"], "reminders stop")
        sent = [c for c in self.api.calls if c[0] == "POST"][0]
        self.assertIn(b"message=https%3A%2F%2Fdesignmonks.co%2Farticle", sent[3])
        for m in (5, 30, 120):
            self.tick(m)
        self.assertEqual(self.api.count("POST", "/comments"), 1, "never comments twice")
        types = [e["type"] for e in self.get(t["id"])["history"]]
        self.assertIn("post_detected", types)
        self.assertIn("comment_published", types)
        # Success notification: only after the platform confirmed, in the requested format.
        success = [m for m in self.inbox.messages if m["Subject"] == "Success! Your Link Has Been Added"]
        self.assertEqual(len(success), 1)
        text = success[0].get_body(("plain",)).get_content()
        for expected in ("Your link was successfully added to your Facebook post.", "Platform: Facebook",
                         "Profile: Design Monks Page", "Comment Added: https://designmonks.co/article",
                         "Comment ID: 111_222_c1", "Post URL: https://www.facebook.com/designmonks/posts/222"):
            self.assertIn(expected, text)
        self.assertEqual(task["comment_id"], "111_222_c1")
        self.assertIsNotNone(task["comment_published_at"])

    def test_manual_approval_is_default_and_waits(self):
        acc = self.account("facebook_page", "112", "Approval Page")
        t = self.task("facebook", acc, title="FB approval", auto_mode=None)
        self.assertEqual(t["auto_mode"], "approval")
        post = {**self.fb_post("112_9"), "message": "New case study is live!", "full_picture": "https://scontent.example/img.jpg"}
        self.api.on("GET", "/112/published_posts", (200, {"data": [post]}))
        self.api.on("GET", "/112_9/comments", (200, {"data": []}))
        self.api.on("POST", "/112_9/comments", (200, {"id": "c-approved"}))
        self.tick()
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "awaiting_approval")
        self.assertEqual(self.api.count("POST", "/comments"), 0, "nothing posted before approval")
        # Preview shown for verification: platform/account, text, time, URL and image.
        p = task["detected_post_preview"]
        self.assertEqual((p["account"], p["text"], p["image"]), ("Approval Page", "New case study is live!",
                                                                 "https://scontent.example/img.jpg"))
        self.assertEqual(p["url"], "https://www.facebook.com/designmonks/posts/9")
        self.assertTrue(p["created"])
        mail = next(m for m in self.inbox.messages if m["Subject"].startswith("Confirm the detected Facebook post"))
        self.assertIn("New case study is live!", mail.as_string())
        r = self.client.post(f"/api/tasks/{t['id']}/comment/approve", json={})
        self.assertEqual(r.json["comment_status"], "published")
        self.assertEqual(self.client.post(f"/api/tasks/{t['id']}/comment/approve", json={}).status_code, 409)
        self.assertEqual(self.api.count("POST", "/comments"), 1)

    def test_multiple_posts_require_selection_even_in_automatic_mode(self):
        acc = self.account("facebook_page", "113", "Busy Page")
        t = self.task("facebook", acc, title="FB ambiguous")  # automatic mode
        posts = [{**self.fb_post("113_1", 3), "message": "Post one"}, {**self.fb_post("113_2", 6), "message": "Post two"}]
        self.api.on("GET", "/113/published_posts", (200, {"data": posts}))
        self.tick()
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "needs_selection")
        self.assertEqual(sorted(c["text"] for c in task["detected_candidates"]), ["Post one", "Post two"])
        self.assertEqual(self.api.count("POST", "/comments"), 0, "never publishes on an uncertain match")
        self.assertTrue(any(s.startswith("Choose the right Facebook post") for s in self.subjects()))
        bad = self.client.post(f"/api/tasks/{t['id']}/comment/select", json={"post_id": "999_999"})
        self.assertEqual(bad.status_code, 400, "only detected candidates can be chosen")
        self.api.on("GET", "/113_2/comments", (200, {"data": []}))
        self.api.on("POST", "/113_2/comments", (200, {"id": "c-2"}))
        r = self.client.post(f"/api/tasks/{t['id']}/comment/select", json={"post_id": "113_2"})
        self.assertEqual(r.json["comment_status"], "published", r.json)
        self.assertEqual(self.api.count("POST", "/113_2/comments"), 1)
        self.assertEqual(self.api.count("POST", "/113_1/comments"), 0)

    def test_failure_keeps_task_pending_emails_and_allows_retry(self):
        acc = self.account("instagram", "ig1", "Design Monks IG", username="designmonks", parent_id="111")
        t = self.task("instagram", acc, title="IG failing")
        media = {"id": "m1", "timestamp": iso(utcnow() - timedelta(minutes=3)), "permalink": "https://www.instagram.com/p/ABC123/"}
        self.api.on("GET", "/ig1/media", (200, {"data": [media]}))
        self.api.on("GET", "/m1/comments", (200, {"data": []}))
        self.api.on("POST", "/m1/comments", (400, {"error": {"message": "(#100) Comments are disabled", "code": 100}}),
                    (200, {"id": "ig-c1"}))
        self.tick()
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "failed")
        self.assertEqual(task["state"], "active", "task stays pending")
        self.assertIn("Comments are disabled", task["last_attempt_error"])
        self.assertIsNotNone(task["last_attempt_at"])
        self.assertTrue(any(s.startswith("Automatic comment FAILED on Instagram") for s in self.subjects()))
        hist = [e["type"] for e in self.get(t["id"])["history"]]
        self.assertIn("comment_attempt_failed", hist)
        self.assertIn("How to fix", task["last_attempt_error"])
        self.tick(10)
        self.assertEqual(self.api.count("POST", "/m1/comments"), 1, "permanent errors are not retried automatically")
        r = self.client.post(f"/api/tasks/{t['id']}/comment/retry", json={})
        self.assertEqual(r.json["comment_status"], "published")

    def test_timeout_auto_retry_finds_existing_comment_without_reposting(self):
        acc = self.account("facebook_page", "114", "Timeout Page")
        t = self.task("facebook", acc, title="FB timeout")
        self.api.on("GET", "/114/published_posts", (200, {"data": [self.fb_post("114_5")]}))
        self.api.on("GET", "/114_5/comments", (200, {"data": []}),
                    (200, {"data": [{"id": "114_5_c9", "message": "https://designmonks.co/article", "from": {"id": "114"}}]}))
        self.api.on("POST", "/114_5/comments", TimeoutError("timed out"))
        self.tick()
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "retry_scheduled", "Facebook lets us check, so it retries automatically")
        self.assertEqual(task["state"], "active")
        self.tick(3)  # backoff elapsed: the retry checks the post first and finds the comment already there
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "published")
        self.assertEqual(task["comment_id"], "114_5_c9")
        self.assertEqual(self.api.count("POST", "/comments"), 1, "the retry found the comment instead of posting again")

    def test_rate_limit_backoff_respects_retry_after_then_succeeds(self):
        acc = self.account("facebook_page", "120", "Rate Page")
        t = self.task("facebook", acc, title="FB rate limit")
        self.api.on("GET", "/120/published_posts", (200, {"data": [self.fb_post("120_1")]}))
        self.api.on("GET", "/120_1/comments", (200, {"data": []}))
        self.api.on("POST", "/120_1/comments",
                    (429, {"error": {"message": "Too many calls", "code": 4}}, {"Retry-After": "600"}),
                    (503, {"error": {"message": "Service unavailable", "code": 2}}),
                    (200, {"id": "120_1_c1"}))
        self.tick()
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "retry_scheduled")
        wait = (datetime_from(task["comment_next_check"]) - utcnow()).total_seconds()
        self.assertGreaterEqual(wait, 590, "Retry-After: 600 is honoured over the 60s default backoff")
        self.tick(5)
        self.assertEqual(self.api.count("POST", "/120_1/comments"), 1, "no retry before the platform's wait time")
        self.tick(11)  # second attempt -> 503, backoff ~2 min
        self.assertEqual(self.get(t["id"])["task"]["comment_status"], "retry_scheduled")
        self.tick(15)
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "published")
        self.assertEqual(task["comment_attempts"], 3)
        history = self.get(t["id"])["history"]
        self.assertEqual(len([e for e in history if e["type"] == "comment_attempt_failed"]), 2, "every attempt is logged")
        self.assertEqual(len([e for e in history if e["type"] == "comment_retry_scheduled"]), 2)
        self.assertFalse(any(s.startswith("Automatic comment FAILED") and "Rate" in s for s in self.subjects()),
                         "no failure email while retries are still pending")

    def test_all_retries_exhausted_notifies_and_stays_pending(self):
        acc = self.account("facebook_page", "121", "Down Page")
        t = self.task("facebook", acc, title="FB always down")
        self.api.on("GET", "/121/published_posts", (200, {"data": [self.fb_post("121_1")]}))
        self.api.on("GET", "/121_1/comments", (200, {"data": []}))
        self.api.on("POST", "/121_1/comments", (503, {"error": {"message": "Service unavailable", "code": 2}}))
        minute = 0
        for _ in range(12):
            self.tick(minute)
            minute += 30
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "failed")
        self.assertEqual(task["state"], "active", "never marked completed after failures")
        self.assertEqual(self.api.count("POST", "/121_1/comments"), autocomment.MAX_AUTO_RETRIES + 1)
        self.assertIn("All 6 publishing attempts failed", task["last_attempt_error"])
        self.assertEqual(len([s for s in self.subjects() if s.startswith("Automatic comment FAILED")]), 1)
        self.assertEqual(self.client.post(f"/api/tasks/{t['id']}/comment/retry", json={}).status_code, 200,
                         "manual retry stays available")
        self.client.post(f"/api/tasks/{t['id']}/cancel", json={})  # stop the new retry series for later tests

    def test_permanent_permission_error_explains_fix_without_retrying(self):
        acc = self.account("facebook_page", "122", "No Permission Page")
        t = self.task("facebook", acc, title="FB no permission")
        self.api.on("GET", "/122/published_posts", (200, {"data": [self.fb_post("122_1")]}))
        self.api.on("GET", "/122_1/comments", (200, {"data": []}))
        self.api.on("POST", "/122_1/comments", (403, {"error": {"message": "(#200) Requires pages_manage_engagement", "code": 200}}))
        self.tick()
        self.tick(30)
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "failed")
        self.assertEqual(self.api.count("POST", "/122_1/comments"), 1)
        self.assertIn("missing permission", task["last_attempt_error"])
        self.assertIn("Meta App Review", task["last_attempt_error"])

    def test_x_ambiguous_timeout_is_not_retried_automatically(self):
        acc = self.account("x", "77", "X Unverifiable", username="dm")
        t = self.task("x", acc, title="X timeout", post_url="https://x.com/dm/status/555")
        self.api.on("GET", "/2/tweets/555", (200, {"data": {"id": "555", "text": "hello", "author_id": "77"}}))
        self.api.on("POST", "/2/tweets", TimeoutError("timed out"))
        self.tick()
        self.tick(30)
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "failed", "can't check X for an existing reply, so no blind retry")
        self.assertEqual(self.api.count("POST", "/2/tweets"), 1)
        self.assertIn("unknown whether the comment was posted", task["last_attempt_error"])

    def test_detection_window_default_and_custom(self):
        acc = self.account("facebook_page", "130", "Window Page")
        t = self.task("facebook", acc, minutes=20, title="Window default")
        self.assertEqual((t["detect_before_min"], t["detect_after_min"]), (10, 30))
        self.api.on("GET", "/130/published_posts", (200, {"data": []}))
        self.tick(5)  # 15 min before the post: not monitoring yet
        self.assertEqual(self.api.count("GET", "/130/published_posts"), 0)
        self.tick(11)  # 9 min before: inside the window
        self.assertEqual(self.api.count("GET", "/130/published_posts"), 1)
        since = urllib.parse.parse_qs(urllib.parse.urlparse(self.api.calls[-1][1]).query)["since"][0]
        self.assertAlmostEqual(int(since), int(datetime_from(t["post_at_utc"]).timestamp()) - 600, delta=60)
        self.tick(30)
        self.assertEqual(self.get(t["id"])["task"]["comment_status"], "waiting_post")
        self.tick(51)  # window closed (post + 30 min) with no post
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "post_needed")
        self.assertIn("No post was detected", task["comment_note"])
        self.assertTrue(any(s.startswith("Action needed: no Facebook post detected") for s in self.subjects()))
        self.assertEqual(task["state"], "active", "task stays available for manual action")
        custom = self.task("facebook", acc, minutes=60, title="Window custom", detect_before_min=0, detect_after_min=90)
        self.assertEqual((custom["detect_before_min"], custom["detect_after_min"]), (0, 90))
        bad = self.client.post("/api/tasks", json={"title": "x", "platform": "facebook", "profile_name": "P",
                                                   "post_date": "2030-01-01", "post_time": "10:00", "link_url": "https://a.co",
                                                   "detect_after_min": 2})
        self.assertIn("detect_after_min", bad.json["fields"])
        self.client.post(f"/api/tasks/{custom['id']}/cancel", json={})

    def test_monitoring_stops_once_post_identified(self):
        acc = self.account("facebook_page", "131", "Stop Page")
        t = self.task("facebook", acc, title="Stop monitoring", auto_mode="approval")
        self.api.on("GET", "/131/published_posts", (200, {"data": [self.fb_post("131_1")]}))
        self.tick()
        self.tick(2)
        self.tick(4)
        self.assertEqual(self.api.count("GET", "/131/published_posts"), 1, "no more polling after identification")
        self.assertEqual(self.get(t["id"])["task"]["comment_status"], "awaiting_approval")

    def test_linkedin_personal_profile_needs_url_then_comments(self):
        acc = self.account("linkedin_person", "abc123", "Founder", token_expires_at=iso(utcnow() + timedelta(days=50)))
        t = self.task("linkedin", acc, title="LI person", auto_mode="approval")
        self.tick()
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "post_needed")
        self.assertEqual(self.api.calls, [], "no unsupported API calls are attempted")
        r = self.client.post(f"/api/tasks/{t['id']}/comment/post-url",
                             json={"url": "https://www.linkedin.com/posts/founder_design-activity-7390000000000000000-AbCd"})
        self.assertEqual(r.json["comment_status"], "awaiting_approval")
        self.api.on("POST", "/rest/socialActions/", (201, {}, {"x-restli-id": "urn:li:comment:(urn:li:activity:7390000000000000000,1)"}))
        r = self.client.post(f"/api/tasks/{t['id']}/comment/approve", json={})
        self.assertEqual(r.json["comment_status"], "published")
        method, url, headers, body = self.api.calls[-1]
        self.assertIn(urllib.parse.quote("urn:li:activity:7390000000000000000", safe=""), url)
        self.assertEqual(json.loads(body), {"actor": "urn:li:person:abc123", "object": "urn:li:activity:7390000000000000000",
                                            "message": {"text": "https://designmonks.co/article"}})
        self.assertIn("LinkedIn-Version", headers)

    def test_x_without_read_access_asks_for_url_and_refreshes_token(self):
        acc = self.account("x", "42", "Design Monks X", username="designmonks", refresh_token="r1",
                           token_expires_at=iso(utcnow() - timedelta(minutes=1)))
        t = self.task("x", acc, title="X task")
        self.api.on("POST", "/2/oauth2/token", (200, {"access_token": "new", "refresh_token": "r2", "expires_in": 7200}))
        self.api.on("GET", "/2/users/42/tweets", (403, {"title": "Forbidden", "detail": "Your plan doesn't allow this"}))
        self.tick()
        task = self.get(t["id"])["task"]
        self.assertEqual(task["comment_status"], "post_needed")
        self.assertEqual(self.api.count("POST", "/oauth2/token"), 1, "expired token was refreshed first")
        # A post from another account is rejected (never comment on an incorrect match).
        self.api.on("GET", "/2/tweets/111", (200, {"data": {"id": "111", "text": "not mine", "author_id": "99"}}))
        r = self.client.post(f"/api/tasks/{t['id']}/comment/post-url", json={"url": "https://x.com/other/status/111"})
        self.assertEqual(r.json["comment_status"], "post_needed")
        self.assertIn("different X account", r.json["task"]["comment_note"])
        # The plan can't read posts: the URL is accepted, with a note that no preview is available.
        self.api.on("GET", "/2/tweets/1234567890", (403, {"title": "Forbidden"}))
        self.api.on("POST", "/2/tweets", (201, {"data": {"id": "999"}}))
        r = self.client.post(f"/api/tasks/{t['id']}/comment/post-url", json={"url": "https://x.com/designmonks/status/1234567890"})
        self.assertEqual(r.json["comment_status"], "published")
        self.assertIn("no preview", r.json["task"]["detected_post_preview"]["note"])
        body = json.loads(self.api.calls[-1][3])
        self.assertEqual(body["reply"]["in_reply_to_tweet_id"], "1234567890")

    def test_expired_meta_token_fails_and_marks_account(self):
        acc = self.account("facebook_page", "115", "Expired Page")
        t = self.task("facebook", acc, title="FB expired")
        self.api.on("GET", "/115/published_posts", (400, {"error": {"message": "Session has expired", "code": 190}}))
        self.tick()
        self.assertEqual(self.get(t["id"])["task"]["comment_status"], "failed")
        accounts = self.client.get("/api/social/accounts").json["accounts"]
        self.assertEqual(next(a for a in accounts if a["id"] == acc)["status"], "expired")

    def test_validation_and_disconnect(self):
        acc = self.account("facebook_page", "116", "Validation Page")
        r = self.client.post("/api/tasks", json={"title": "x", "platform": "instagram", "profile_name": "P", "post_date": "2030-01-01",
                                                 "post_time": "10:00", "link_url": "https://a.co", "auto_comment": True,
                                                 "social_account_id": acc})
        self.assertIn("social_account_id", r.json["fields"])
        t = self.task("facebook", acc, minutes=600, title="To disconnect")
        r = self.client.delete(f"/api/social/accounts/{acc}", json={})
        self.assertEqual(r.json["tasks_affected"], 1)
        task = self.get(t["id"])["task"]
        self.assertFalse(task["auto_comment"])
        self.assertEqual(task["comment_status"], "off")
        self.assertEqual(task["state"], "active", "falls back to the normal reminder workflow")

    def test_tokens_encrypted_and_never_returned(self):
        self.account("facebook_page", "117", "Secret Page")
        with db.get_db() as conn:
            raw = conn.execute("SELECT access_token_enc FROM social_accounts WHERE external_id = '117'").fetchone()[0]
        self.assertNotIn("tok-117", raw)
        for path in ("/api/social/accounts", "/api/bootstrap"):
            self.assertNotIn("tok-117", self.client.get(path).get_data(as_text=True))
            self.assertNotIn("access_token", self.client.get(path).get_data(as_text=True))

    def test_oauth_state_and_callback(self):
        r = self.client.get("/api/social/connect/linkedin")
        self.assertEqual(r.status_code, 302)
        loc = urllib.parse.urlparse(r.headers["Location"])
        q = urllib.parse.parse_qs(loc.query)
        self.assertEqual(loc.netloc, "www.linkedin.com")
        self.assertIn("w_member_social", q["scope"][0])
        self.assertEqual(q["redirect_uri"][0], "http://localhost:8080/api/social/callback/linkedin")
        bad = self.client.get("/api/social/callback/linkedin?code=c&state=forged")
        self.assertEqual(bad.headers["Location"], "/#/connections")
        self.assertIn("expired or was already used", self.client.get("/api/social/accounts").json["flash"]["error"])
        self.api.on("POST", "/oauth/v2/accessToken", (200, {"access_token": "li-tok", "expires_in": 5184000}))
        self.api.on("GET", "/v2/userinfo", (200, {"sub": "person9", "name": "Second Profile"}))
        ok = self.client.get(f"/api/social/callback/linkedin?code=c&state={q['state'][0]}")
        self.assertEqual(ok.status_code, 302)
        data = self.client.get("/api/social/accounts").json
        self.assertIn("Second Profile", data["flash"]["ok"])
        self.assertTrue(any(a["external_id"] == "person9" for a in data["accounts"]))
        again = self.client.get(f"/api/social/callback/linkedin?code=c&state={q['state'][0]}")
        self.assertEqual(again.headers["Location"], "/#/connections")
        self.assertIn("error", self.client.get("/api/social/accounts").json["flash"], "state is single-use")

    def test_meta_webhook_signature(self):
        self.assertEqual(self.client.get("/api/webhooks/meta?hub.mode=subscribe&hub.verify_token=verify-me&hub.challenge=42")
                         .get_data(as_text=True), "42")
        self.assertEqual(self.client.get("/api/webhooks/meta?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=42").status_code, 403)
        body = json.dumps({"object": "page", "entry": [{"id": "111"}]}).encode()
        sig = "sha256=" + hmac.new(b"meta-secret", body, hashlib.sha256).hexdigest()
        ok = self.client.post("/api/webhooks/meta", data=body, headers={"X-Hub-Signature-256": sig}, content_type="application/json")
        self.assertEqual(ok.status_code, 200)
        bad = self.client.post("/api/webhooks/meta", data=body, headers={"X-Hub-Signature-256": "sha256=00"}, content_type="application/json")
        self.assertEqual(bad.status_code, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
