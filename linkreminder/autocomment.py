"""Automatic first-comment workflow.

comment_status on a task:
  off               auto-comment not enabled (normal manual reminder workflow)
  waiting_post      monitoring the task's detection window (default 10 min before → 30 min after the post time)
  needs_selection   several posts appeared in the window; the user picks the right one (never guessed)
  post_needed       no post found in the window, or the platform can't list posts: the user pastes the URL
  awaiting_approval exactly one post identified; waiting for the user to confirm it (Manual Approval, the default)
  queued            confirmed / certain match in Automatic mode; about to publish
  publishing        a publish attempt is in flight (claimed with compare-and-swap)
  retry_scheduled   a temporary error occurred; an automatic retry is scheduled (exponential backoff)
  published         the platform confirmed the comment; the task is completed ("Link Added")
  failed            permanent error, or all automatic retries used: the task stays pending for manual action

Automatic mode only publishes on a certain match: exactly one post from the selected account inside the
task's window, or a post the user identified by URL / selection. Anything else waits for the user.

Duplicate protection: a task only enters `publishing` from `queued` via a CAS update; a stored comment_id
short-circuits; before each attempt we look for our own comment where the API allows it; and when a request
got no response on a platform where we *can't* check for an existing comment, we never retry automatically.
"""
import json
import logging
import random
import sqlite3
from datetime import timedelta

from . import emailer, secure, tasks
from .social import KIND_LABEL, KIND_PROVIDER, ApiError, NotSupported
from .timeutil import fmt_local, iso, parse_iso, to_local, utcnow

log = logging.getLogger("linkreminder.autocomment")

RETRY_DELAYS = (60, 120, 300, 600, 1200)   # seconds before automatic retries 1..5 (±20% jitter)
MAX_AUTO_RETRIES = len(RETRY_DELAYS)
STUCK_AFTER = timedelta(minutes=10)
VERIFIABLE_KINDS = {"facebook_page", "instagram", "linkedin_org"}  # existing comments can be checked via the API

STATUS_LABEL = {
    "off": "Off", "waiting_post": "Watching for post", "needs_selection": "Choose the right post",
    "post_needed": "Post URL needed", "awaiting_approval": "Confirm detected post", "queued": "Publishing…",
    "publishing": "Publishing…", "retry_scheduled": "Retrying automatically", "published": "Link successfully added",
    "failed": "Comment failed",
}


# ------------------------------------------------------------------ accounts

def load_account(conn, user_id, account_id):
    row = conn.execute("SELECT * FROM social_accounts WHERE id = ? AND user_id = ?", (account_id, user_id)).fetchone()
    if not row:
        return None
    a = dict(row)
    a["access_token"] = secure.decrypt(a.pop("access_token_enc"))
    a["refresh_token"] = secure.decrypt(a.pop("refresh_token_enc"))
    return a


def mark_account(conn, account_id, status, error, now):
    conn.execute("UPDATE social_accounts SET status = ?, last_error = ?, last_checked_at = ?, updated_at = ? WHERE id = ?",
                 (status, error, iso(now), iso(now), account_id))


def ensure_fresh(conn, a, now):
    """Refresh short-lived tokens (X, LinkedIn when a refresh token exists) before they expire."""
    exp = parse_iso(a.get("token_expires_at"))
    if not exp or exp > now + timedelta(minutes=5):
        return a
    provider = KIND_PROVIDER[a["kind"]]
    fresh = None
    if hasattr(provider, "refresh") and a.get("refresh_token"):
        try:
            fresh = provider.refresh(a)
        except ApiError as e:
            if e.transient:
                raise
            mark_account(conn, a["id"], "expired", f"Token refresh failed: {e}", now)
            raise ApiError(f"{a['name']}: access expired and couldn't be refreshed.", auth=True)
    if not fresh:
        mark_account(conn, a["id"], "expired", "Access token expired", now)
        raise ApiError(f"{a['name']}: access token expired.", auth=True)
    conn.execute("""UPDATE social_accounts SET access_token_enc = ?, refresh_token_enc = ?, token_expires_at = ?,
                    status = 'connected', last_error = NULL, updated_at = ? WHERE id = ?""",
                 (secure.encrypt(fresh["access_token"]), secure.encrypt(fresh.get("refresh_token")),
                  fresh.get("token_expires_at"), iso(now), a["id"]))
    a.update(fresh)
    return a


def store_accounts(conn, user_id, provider_key, accounts, now):
    """Insert or update accounts returned by an OAuth exchange. Returns the account names."""
    names = []
    for acc in accounts:
        conn.execute(
            """INSERT INTO social_accounts (user_id, provider, kind, external_id, name, username, parent_id, access_token_enc,
                   refresh_token_enc, token_expires_at, scopes, status, connected_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,'connected',?,?)
               ON CONFLICT (user_id, kind, external_id) DO UPDATE SET name = excluded.name, username = excluded.username,
                   parent_id = excluded.parent_id, access_token_enc = excluded.access_token_enc,
                   refresh_token_enc = excluded.refresh_token_enc, token_expires_at = excluded.token_expires_at,
                   scopes = excluded.scopes, status = 'connected', last_error = NULL, updated_at = excluded.updated_at""",
            (user_id, provider_key, acc["kind"], acc["external_id"], acc["name"], acc.get("username"), acc.get("parent_id"),
             secure.encrypt(acc["access_token"]), secure.encrypt(acc.get("refresh_token")), acc.get("token_expires_at"),
             acc.get("scopes"), iso(now), iso(now)))
        names.append(f"{acc['name']} ({KIND_LABEL[acc['kind']]})")
    return names


# ------------------------------------------------------------------ email helper

def send_logged_email(conn, user_id, task_id, dedupe_key, recipient, subject, html, text, now):
    """Send once per dedupe_key and record the provider's answer in email_log."""
    if not recipient:
        return None
    try:
        log_id = conn.execute(
            """INSERT INTO email_log (user_id, task_id, kind, dedupe_key, recipient, subject, status, created_at, updated_at)
               VALUES (?, ?, 'social', ?, ?, ?, 'queued', ?, ?)""",
            (user_id, task_id, dedupe_key, recipient, subject, iso(now), iso(now))).lastrowid
    except sqlite3.IntegrityError:
        return None
    conn.commit()
    result = emailer.send_email(recipient, subject, html, text, idempotency_key=dedupe_key)
    conn.execute("UPDATE email_log SET status = ?, provider = ?, provider_id = ?, error = ?, updated_at = ? WHERE id = ?",
                 (result.status, result.provider, result.provider_id, result.error, iso(utcnow()), log_id))
    return log_id


def _notify(conn, user_id, t, kind, detail, now, key_suffix):
    task = tasks.serialize(tasks.load_task(conn, user_id, t["id"]), tasks.get_settings(conn, user_id), now)
    subject, html, text = emailer.social_email(task, kind, detail)
    send_logged_email(conn, user_id, t["id"], f"social:{t['id']}:{kind}:{key_suffix}", task["effective_email"],
                      subject, html, text, now)


# ------------------------------------------------------------------ helpers

def _set(conn, task_id, **cols):
    conn.execute(f"UPDATE tasks SET {', '.join(f'{k} = ?' for k in cols)} WHERE id = ?", (*cols.values(), task_id))


def window(t):
    post_at = parse_iso(t["post_at_utc"])
    return (post_at - timedelta(minutes=t.get("detect_before_min") or 0),
            post_at + timedelta(minutes=t.get("detect_after_min") or 30))


def _window_text(t):
    start, end = window(t)
    tz = t["timezone"]
    return (f"{to_local(start, tz).strftime('%I:%M %p').lstrip('0')}–{to_local(end, tz).strftime('%I:%M %p').lstrip('0')} "
            f"({tz})")


def _preview(post, account):
    return {"id": post["id"], "url": post.get("url"), "created": post.get("created"), "text": post.get("text"),
            "image": post.get("image"), "note": post.get("note"), "account": account["name"],
            "account_kind": KIND_LABEL[account["kind"]]}


def _account_or_fail(conn, user_id, t, now):
    a = load_account(conn, user_id, t["social_account_id"]) if t.get("social_account_id") else None
    if not a:
        _final_failure(conn, user_id, t, None, "The connected account for this task was removed.",
                       "Edit the task and choose another account, or turn off automatic commenting.", now)
    return a


# ------------------------------------------------------------------ detection

def _post_needed(conn, user_id, t, note, now):
    _set(conn, t["id"], comment_status="post_needed", comment_note=note, comment_next_check=None)
    tasks.add_event(conn, user_id, t["id"], "post_needed", f"Post URL needed for automatic comment: {note}", now)
    conn.commit()
    _notify(conn, user_id, t, "post_needed", note, now, t["post_at_utc"] + (t.get("post_url") or "") + iso(now)[:15])


def _identified(conn, user_id, t, post, account, now, stats, confirmed=False):
    preview = _preview(post, account)
    _set(conn, t["id"], detected_post_id=post["id"], detected_post_url=post.get("url"),
         detected_post_preview=json.dumps(preview), detected_candidates=None, comment_note=None,
         comment_next_check=None, last_attempt_error=None)
    tasks.add_event(conn, user_id, t["id"], "post_detected",
                    f"Post identified on {account['name']}: {post.get('url') or post['id']}", now)
    if confirmed or t["auto_mode"] == "auto":
        _set(conn, t["id"], comment_status="queued")
        conn.commit()
        publish(conn, user_id, t["id"], now, stats)
    else:
        _set(conn, t["id"], comment_status="awaiting_approval")
        conn.commit()
        _notify(conn, user_id, t, "approval", post.get("url") or post["id"], now, post["id"])


def detect(conn, user_id, t, now, stats, manual=False):
    """Look for this task's post. `manual` (user pressed Retry) searches from the window start until now."""
    a = _account_or_fail(conn, user_id, t, now)
    if not a:
        return
    provider = KIND_PROVIDER[a["kind"]]
    start, end = window(t)
    try:
        ensure_fresh(conn, a, now)
        if t.get("post_url"):
            try:
                post = provider.resolve_url(a, t["post_url"])
            except ApiError as e:
                if e.auth or e.transient:
                    raise
                return _post_needed(conn, user_id, t, f"The post URL couldn't be verified for {a['name']}: {e}", now)
            return _identified(conn, user_id, t, post, a, now, stats)
        if not provider.can_detect(a):
            return _post_needed(conn, user_id, t, f"{KIND_LABEL[a['kind']]}s can't be searched through the official API. "
                                "Paste the post's URL and the comment will continue from there.", now)
        try:
            posts = provider.recent_posts(a, start, now if manual else min(now, end))
        except ApiError as e:
            if e.unsupported:
                return _post_needed(conn, user_id, t, f"Your API access doesn't allow listing posts ({e}). Paste the post URL.", now)
            raise
        if len(posts) == 1:
            return _identified(conn, user_id, t, posts[0], a, now, stats)
        if len(posts) > 1:
            candidates = [_preview(p, a) for p in sorted(posts, key=lambda p: p.get("created") or "")]
            _set(conn, t["id"], comment_status="needs_selection", detected_candidates=json.dumps(candidates),
                 comment_next_check=None, comment_note=f"{len(posts)} posts were published on {a['name']} during {_window_text(t)}.")
            tasks.add_event(conn, user_id, t["id"], "needs_selection",
                            f"{len(posts)} posts found in the detection window — waiting for you to choose. Nothing was published.", now)
            conn.commit()
            return _notify(conn, user_id, t, "choose", f"{len(posts)} posts found during {_window_text(t)}", now,
                           ",".join(p["id"] for p in posts))
        if manual or now >= end:
            span = f"{_window_text(t)}" if not manual else f"{fmt_local(start, t['timezone'])} and now"
            return _post_needed(conn, user_id, t, f"No post was detected on {a['name']} during {span}. If it was "
                                "published, paste its URL — or add the link manually and mark the task completed.", now)
        _set(conn, t["id"], comment_next_check=iso(now + timedelta(seconds=provider.poll_seconds)), last_attempt_error=None)
    except ApiError as e:
        if e.transient and not e.auth:  # rate limit / outage while looking: keep watching, honouring Retry-After
            if t.get("last_attempt_error") != str(e):
                tasks.add_event(conn, user_id, t["id"], "detect_error", f"Post detection error (will keep trying): {e}", now)
            wait = max(provider.poll_seconds, e.retry_after or 0)
            _set(conn, t["id"], last_attempt_error=str(e), comment_next_check=iso(now + timedelta(seconds=wait)))
            return
        msg, fix = explain(e, a)
        _final_failure(conn, user_id, t, a if e.auth else None, msg, fix, now)


# ------------------------------------------------------------------ publishing

def explain(e, a):
    """Plain-language message + how to fix it, for permanent problems."""
    name = a["name"] if a else "the account"
    if e.auth:
        return (f"{name}'s authorization has expired or was revoked ({e}).",
                f"Open Connections, click Reconnect for {name}, then press Retry on this task.")
    if e.status == 404:
        return (f"The post wasn't found ({e}). It may have been deleted, or it isn't visible to {name}.",
                "Paste the correct post URL in this task, then press Retry.")
    if e.unsupported:
        return (f"The platform refused the request: missing permission or API access ({e}).",
                "Check the developer app has the required permission approved (Meta App Review, LinkedIn product approval "
                "or your X plan), reconnect the account so the permission is granted, then press Retry.")
    if e.ambiguous:
        return ("The platform didn't respond, so it's unknown whether the comment was posted, and this platform doesn't "
                "let the app check.", "Open the post: if the link is there, mark the task completed; if not, press Retry.")
    if e.transient:
        return (f"The platform kept failing temporarily ({e}).", "Press Retry later, or add the link manually.")
    return (f"The platform rejected the comment ({e}).",
            "Fix the cause (for example comments turned off on the post), then press Retry — or add the link manually.")


def _final_failure(conn, user_id, t, account, msg, fix, now, attempts_note=""):
    if account:
        mark_account(conn, account["id"], "expired", msg, now)
    full = f"{msg} How to fix: {fix}"
    _set(conn, t["id"], comment_status="failed", last_attempt_error=full, comment_next_check=None)
    tasks.add_event(conn, user_id, t["id"], "comment_failed", f"Automatic comment stopped{attempts_note}: {full}", now)
    conn.commit()
    _notify(conn, user_id, t, "failed", full, now, iso(now) + str(t.get("comment_attempts") or 0))
    log.warning("Auto-comment failed for task %s: %s", t["id"], full)


def _publish_error(conn, user_id, t, a, e, now, stats):
    attempt = t["comment_attempts"]
    can_verify = a["kind"] in VERIFIABLE_KINDS
    retries_used = t.get("retry_count") or 0
    tasks.add_event(conn, user_id, t["id"], "comment_attempt_failed", f"Publishing attempt {attempt} failed: {e}", now)
    retryable = e.transient and not e.auth and (not e.ambiguous or can_verify)
    if retryable and retries_used < MAX_AUTO_RETRIES:
        delay = RETRY_DELAYS[retries_used] * random.uniform(0.8, 1.2)
        if e.retry_after:
            delay = max(delay, e.retry_after + 1)  # honour the platform's own retry instructions
        at = now + timedelta(seconds=delay)
        _set(conn, t["id"], comment_status="retry_scheduled", retry_count=retries_used + 1,
             comment_next_check=iso(at), last_attempt_error=str(e))
        tasks.add_event(conn, user_id, t["id"], "comment_retry_scheduled",
                        f"Automatic retry {retries_used + 1} of {MAX_AUTO_RETRIES} scheduled for {fmt_local(at, t['timezone'])}"
                        f"{' (platform asked to wait ' + str(e.retry_after) + 's)' if e.retry_after else ''}.", now)
        conn.commit()
        return "retry_scheduled"
    if retryable:  # temporary error, but every automatic retry has been used
        msg, fix = (f"All {MAX_AUTO_RETRIES + 1} publishing attempts failed with temporary errors. Last error: {e}.",
                    "Press Retry later, or add the link manually.")
    else:
        msg, fix = explain(e, a)
    _final_failure(conn, user_id, t, a if e.auth else None, msg, fix, now)
    if stats is not None:
        stats["comment_failed"] = stats.get("comment_failed", 0) + 1
    return "failed"


def publish(conn, user_id, task_id, now, stats=None):
    """Publish the comment for a `queued` task. Returns the task's resulting comment_status."""
    cur = conn.execute(
        """UPDATE tasks SET comment_status = 'publishing', comment_attempts = comment_attempts + 1, last_attempt_at = ?
           WHERE id = ? AND user_id = ? AND comment_status = 'queued'""", (iso(now), task_id, user_id))
    if cur.rowcount != 1:
        conn.commit()
        return dict(tasks.load_task(conn, user_id, task_id))["comment_status"]
    conn.commit()  # other workers now see 'publishing' and leave this task alone
    t = dict(tasks.load_task(conn, user_id, task_id))
    a = _account_or_fail(conn, user_id, t, now)
    if not a:
        return "failed"
    provider = KIND_PROVIDER[a["kind"]]
    try:
        ensure_fresh(conn, a, now)
        comment_id, note = t.get("comment_id"), ""
        if not comment_id:
            try:
                comment_id = provider.find_existing_comment(a, t["detected_post_id"], t["link_url"])
                note = " (it was already on the post, so it wasn't posted twice)" if comment_id else ""
            except NotSupported:
                pass
        if not comment_id:
            comment_id = provider.comment(a, t["detected_post_id"], t["link_url"])
    except ApiError as e:
        return _publish_error(conn, user_id, t, a, e, now, stats)
    # Only reached when the platform confirmed the comment (or we found it already there).
    _set(conn, task_id, comment_status="published", comment_id=str(comment_id), comment_published_at=iso(now),
         last_attempt_error=None, comment_next_check=None, state="completed", completed_at=iso(now), completed_by="auto",
         next_reminder_utc=None, snoozed_until_utc=None, updated_at=iso(now))
    tasks.add_event(conn, user_id, task_id, "comment_published",
                    f"Link successfully added as a comment by {a['name']} ({KIND_LABEL[a['kind']]}) on attempt "
                    f"{t['comment_attempts']}{note}. Comment ID {comment_id}. Task completed — reminders stopped.", now)
    conn.commit()
    _notify(conn, user_id, t, "published", t.get("detected_post_url") or t["detected_post_id"], now, str(comment_id))
    if stats is not None:
        stats["comments"] = stats.get("comments", 0) + 1
    return "published"


# ------------------------------------------------------------------ scheduler entry point

def process(conn, user_id, now, stats):
    # Attempts interrupted by a crash/restart: the request may or may not have reached the platform.
    for r in conn.execute("SELECT * FROM tasks WHERE user_id = ? AND comment_status = 'publishing' AND last_attempt_at < ?",
                          (user_id, iso(now - STUCK_AFTER))).fetchall():
        t = dict(r)
        a = load_account(conn, user_id, t["social_account_id"]) if t.get("social_account_id") else None
        if a:
            _publish_error(conn, user_id, t, a, ApiError("interrupted before the platform answered", ambiguous=True), now, stats)
        else:
            _final_failure(conn, user_id, t, None, "Publishing was interrupted.", "Check the post, then press Retry.", now)
    waiting = conn.execute(
        """SELECT * FROM tasks WHERE user_id = ? AND state = 'active' AND auto_comment = 1 AND comment_status = 'waiting_post'
           AND (comment_next_check IS NULL OR comment_next_check <= ?)""", (user_id, iso(now))).fetchall()
    for r in waiting:
        t = dict(r)
        if window(t)[0] > now:
            continue  # monitoring hasn't started yet
        try:
            detect(conn, user_id, t, now, stats)
            conn.commit()
        except Exception:
            conn.rollback()
            log.exception("Auto-comment detection crashed for task %s", r["id"])
    conn.execute("""UPDATE tasks SET comment_status = 'queued' WHERE user_id = ? AND comment_status = 'retry_scheduled'
                    AND state = 'active' AND comment_next_check <= ?""", (user_id, iso(now)))
    conn.commit()
    for r in conn.execute("SELECT id FROM tasks WHERE user_id = ? AND comment_status = 'queued'", (user_id,)).fetchall():
        try:
            publish(conn, user_id, r["id"], now, stats)
        except Exception:
            conn.rollback()
            log.exception("Auto-comment publish crashed for task %s", r["id"])


# ------------------------------------------------------------------ user actions

def _require(conn, user_id, task_id, allowed):
    t = dict(tasks.load_task(conn, user_id, task_id))
    if not t["auto_comment"]:
        raise tasks.Conflict("Automatic commenting isn't enabled for this task.")
    if t["comment_status"] not in allowed:
        raise tasks.Conflict(f"This task's comment is “{STATUS_LABEL.get(t['comment_status'])}”, so that action isn't available.")
    if t["state"] != "active":
        raise tasks.Conflict(f"This task is {t['state']}.")
    return t


def approve(conn, user_id, task_id, now):
    """The user confirmed the detected post (after seeing its preview)."""
    _require(conn, user_id, task_id, ("awaiting_approval",))
    tasks.add_event(conn, user_id, task_id, "comment_approved", "You confirmed the detected post and approved publishing.", now)
    _set(conn, task_id, comment_status="queued", retry_count=0)
    conn.commit()
    return publish(conn, user_id, task_id, now)


def select_post(conn, user_id, task_id, post_id, now):
    """The user picked one of the candidate posts. Only posts the API returned for this task can be chosen."""
    t = _require(conn, user_id, task_id, ("needs_selection",))
    candidates = json.loads(t.get("detected_candidates") or "[]")
    chosen = next((c for c in candidates if c["id"] == post_id), None)
    if not chosen:
        raise tasks.ValidationError({"post_id": "That post isn't one of the detected candidates."},
                                    "That post isn't one of the detected candidates.")
    a = _account_or_fail(conn, user_id, t, now)
    if not a:
        return "failed"
    tasks.add_event(conn, user_id, task_id, "post_selected", f"You selected the post {chosen.get('url') or post_id}.", now)
    _set(conn, task_id, retry_count=0)
    _identified(conn, user_id, t, chosen, a, now, {}, confirmed=True)
    return dict(tasks.load_task(conn, user_id, task_id))["comment_status"]


def retry(conn, user_id, task_id, now):
    t = _require(conn, user_id, task_id, ("failed", "post_needed", "retry_scheduled"))
    tasks.add_event(conn, user_id, task_id, "comment_retry", "Manual retry of the automatic comment.", now)
    if t["detected_post_id"] and t["comment_status"] in ("failed", "retry_scheduled"):
        _set(conn, task_id, comment_status="queued", retry_count=0, comment_next_check=None)
        conn.commit()
        return publish(conn, user_id, task_id, now)
    _set(conn, task_id, comment_status="waiting_post", comment_next_check=None, last_attempt_error=None, retry_count=0)
    conn.commit()
    detect(conn, user_id, dict(tasks.load_task(conn, user_id, task_id)), now, {}, manual=True)
    return dict(tasks.load_task(conn, user_id, task_id))["comment_status"]


def set_post_url(conn, user_id, task_id, url, now):
    _require(conn, user_id, task_id, ("waiting_post", "post_needed", "failed", "awaiting_approval", "needs_selection"))
    if not tasks.is_url(url or ""):
        raise tasks.ValidationError({"post_url": "Paste the full post URL, starting with https://"})
    _set(conn, task_id, post_url=url.strip(), comment_status="waiting_post", detected_post_id=None, detected_post_url=None,
         detected_post_preview=None, detected_candidates=None, comment_next_check=None, last_attempt_error=None,
         retry_count=0, updated_at=iso(now))
    tasks.add_event(conn, user_id, task_id, "post_url_added", f"Published post URL added: {url.strip()}", now)
    conn.commit()
    detect(conn, user_id, dict(tasks.load_task(conn, user_id, task_id)), now, {})
    return dict(tasks.load_task(conn, user_id, task_id))["comment_status"]
