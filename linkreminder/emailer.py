"""Email integration layer.

Providers:
  smtp   - any SMTP server (Gmail/Google Workspace app password, Outlook, Brevo, SendGrid SMTP, Resend SMTP...)
  resend - Resend HTTP API (https://resend.com). Supports delivery webhooks.

Status honesty: a successful send only means the provider *accepted* the message. "delivered"
is recorded only when the provider reports it (Resend webhooks).
"""
import base64
import hashlib
import hmac
import html
import json
import smtplib
import ssl
import time
import urllib.error
import urllib.request
from dataclasses import dataclass
from email.message import EmailMessage
from email.utils import formatdate, make_msgid, parseaddr

from . import config


@dataclass
class SendResult:
    ok: bool
    provider: str
    status: str  # accepted | failed
    provider_id: str = None
    error: str = None


PLACEHOLDER_MARKERS = ("your_", "your-", "yourdomain", "you@", "@example.", "changeme", "<paste", "xxxx")


def _is_placeholder(value):
    v = (value or "").lower()
    return any(m in v for m in PLACEHOLDER_MARKERS)


def provider_status():
    """Re-read .env and describe what (if anything) is missing, in plain language."""
    config.reload_email_settings()
    p = config.EMAIL_PROVIDER
    env = config.ENV_FILE.name
    issues = []
    if not config.ENV_FILE.exists() and not p:
        issues.append(f"No {env} file found. Copy .env.example to {env} in the project folder ({config.ENV_FILE.parent}) and fill it in.")
    if not p:
        issues.append(f'EMAIL_PROVIDER is not set. Add EMAIL_PROVIDER=smtp (Gmail, Outlook, etc.) or EMAIL_PROVIDER=resend to {env}.')
    elif p not in ("smtp", "resend"):
        issues.append(f'EMAIL_PROVIDER is "{p}". It must be "smtp" or "resend".')

    sender = parseaddr(config.EMAIL_FROM)[1]
    if not config.EMAIL_FROM:
        issues.append("EMAIL_FROM is not set. Add the sender, e.g. EMAIL_FROM=Link Reminder <you@gmail.com>.")
    elif _is_placeholder(config.EMAIL_FROM):
        issues.append(f"EMAIL_FROM still contains a placeholder ({config.EMAIL_FROM}). Replace it with your real sender address.")
    elif "@" not in sender:
        issues.append(f"EMAIL_FROM ({config.EMAIL_FROM}) doesn't contain a valid email address.")

    if p == "smtp":
        if not config.SMTP_HOST:
            issues.append("SMTP_HOST is not set (Gmail: smtp.gmail.com).")
        if not config.SMTP_PORT:
            issues.append(f'SMTP_PORT "{config.SMTP_PORT_RAW}" is not a number (Gmail: 587).')
        if config.SMTP_SECURITY not in ("starttls", "ssl", "none"):
            issues.append("SMTP_SECURITY must be starttls (port 587), ssl (port 465) or none.")
        local_relay = config.SMTP_HOST.lower() in ("localhost", "127.0.0.1", "::1")
        if not config.SMTP_USERNAME and not local_relay:
            issues.append("SMTP_USER is not set. Use your full email login, e.g. you@gmail.com.")
        elif _is_placeholder(config.SMTP_USERNAME):
            issues.append(f"SMTP_USER still contains a placeholder ({config.SMTP_USERNAME}). Replace it with your email login.")
        if config.SMTP_USERNAME and not config.SMTP_PASSWORD:
            issues.append("SMTP_PASS is empty. For Gmail, paste a 16-character Google app password (not your normal password).")
        elif _is_placeholder(config.SMTP_PASSWORD):
            issues.append("SMTP_PASS still contains a placeholder. Paste your real (app) password.")
        elif config.SMTP_HOST.lower() == "smtp.gmail.com" and len(config.SMTP_PASSWORD) != 16:
            issues.append(f"SMTP_PASS is {len(config.SMTP_PASSWORD)} characters, but Gmail app passwords are 16 letters. "
                          "Create one at Google Account → Security → App passwords.")
    if p == "resend":
        if not config.RESEND_API_KEY:
            issues.append("RESEND_API_KEY is not set. Create an API key at resend.com → API Keys.")
        elif not config.RESEND_API_KEY.startswith("re_") or _is_placeholder(config.RESEND_API_KEY):
            issues.append("RESEND_API_KEY doesn't look like a Resend key (they start with re_).")
    return {
        "configured": not issues,
        "provider": p or None,
        "from": config.EMAIL_FROM or None,
        "issues": issues,
        "delivery_tracking": p == "resend" and bool(config.RESEND_WEBHOOK_SECRET),
        "smtp_host": config.SMTP_HOST if p == "smtp" else None,
    }


def send_email(to, subject, html_body, text_body, idempotency_key=None):
    st = provider_status()
    provider = st["provider"] or "none"
    if not st["configured"]:
        return SendResult(False, provider, "failed", error="Email is not configured: " + " ".join(st["issues"]))
    try:
        if provider == "smtp":
            return _send_smtp(to, subject, html_body, text_body)
        return _send_resend(to, subject, html_body, text_body, idempotency_key)
    except smtplib.SMTPAuthenticationError as exc:
        hint = (" Gmail needs SMTP_USER = your full Gmail address and SMTP_PASS = a 16-character app password "
                "(Google Account → Security → App passwords), not your normal password."
                if "gmail" in config.SMTP_HOST.lower() else " Check SMTP_USER and SMTP_PASS.")
        return SendResult(False, provider, "failed", error=f"The SMTP server rejected the login ({exc.smtp_code}).{hint}")
    except (OSError, smtplib.SMTPException) as exc:
        hint = ""
        if isinstance(exc, (ConnectionRefusedError, TimeoutError, OSError)) and not isinstance(exc, smtplib.SMTPException):
            hint = f" Could not reach {config.SMTP_HOST}:{config.SMTP_PORT}. Check SMTP_HOST/SMTP_PORT and that your network allows outgoing SMTP."
        return SendResult(False, provider, "failed", error=f"{type(exc).__name__}: {exc}"[:400] + hint)
    except Exception as exc:  # anything unexpected
        return SendResult(False, provider, "failed", error=f"{type(exc).__name__}: {exc}"[:500])


def _send_smtp(to, subject, html_body, text_body):
    msg = EmailMessage()
    msg["From"] = config.EMAIL_FROM
    msg["To"] = to
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=False)
    domain = parseaddr(config.EMAIL_FROM)[1].rpartition("@")[2] or None
    msg_id = make_msgid(domain=domain)
    msg["Message-ID"] = msg_id
    msg.set_content(text_body)
    msg.add_alternative(html_body, subtype="html")
    ctx = ssl.create_default_context()
    if config.SMTP_SECURITY == "ssl":
        server = smtplib.SMTP_SSL(config.SMTP_HOST, config.SMTP_PORT, timeout=20, context=ctx)
    else:
        server = smtplib.SMTP(config.SMTP_HOST, config.SMTP_PORT, timeout=20)
    with server:
        if config.SMTP_SECURITY == "starttls":
            server.starttls(context=ctx)
        if config.SMTP_USERNAME:
            server.login(config.SMTP_USERNAME, config.SMTP_PASSWORD)
        refused = server.send_message(msg)
    if refused:
        return SendResult(False, "smtp", "failed", error=f"Recipient refused by SMTP server: {refused}")
    return SendResult(True, "smtp", "accepted", provider_id=msg_id)


def _send_resend(to, subject, html_body, text_body, idempotency_key):
    payload = {"from": config.EMAIL_FROM, "to": [to], "subject": subject, "html": html_body, "text": text_body}
    headers = {"Authorization": f"Bearer {config.RESEND_API_KEY}", "Content-Type": "application/json",
               "User-Agent": "LinkReminder/1.0"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key[:256]
    req = urllib.request.Request("https://api.resend.com/emails", data=json.dumps(payload).encode(),
                                 headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read() or b"{}")
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:400]
        return SendResult(False, "resend", "failed", error=f"Resend API error {exc.code}: {detail}")
    return SendResult(True, "resend", "accepted", provider_id=body.get("id"))


def verify_resend_webhook(headers, body):
    """Verify a Resend (Svix-signed) webhook. Returns True when the signature is valid."""
    secret = config.RESEND_WEBHOOK_SECRET
    msg_id, ts, sigs = headers.get("svix-id"), headers.get("svix-timestamp"), headers.get("svix-signature")
    if not (secret and msg_id and ts and sigs):
        return False
    try:
        if abs(time.time() - int(ts)) > 300:
            return False
        key = base64.b64decode(secret.split("_", 1)[1] if secret.startswith("whsec_") else secret)
    except (ValueError, TypeError):
        return False
    expected = base64.b64encode(hmac.new(key, f"{msg_id}.{ts}.".encode() + body, hashlib.sha256).digest()).decode()
    for part in sigs.split():
        version, _, sig = part.partition(",")
        if version == "v1" and hmac.compare_digest(sig, expected):
            return True
    return False


# ---------------------------------------------------------------- templates

def _e(value):
    return html.escape(str(value or ""))


def _layout(inner, preheader=""):
    return f"""<!doctype html><html><body style="margin:0;background:#f4f5f7;font-family:Segoe UI,Helvetica,Arial,sans-serif;color:#111827">
<span style="display:none;max-height:0;overflow:hidden">{_e(preheader)}</span>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f5f7;padding:24px 12px">
<tr><td align="center"><table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border:1px solid #e5e7eb;border-radius:12px">
<tr><td style="padding:20px 28px;border-bottom:1px solid #eef0f3;font-weight:700;font-size:15px;color:#4338ca">&#128279; Link Reminder</td></tr>
<tr><td style="padding:24px 28px;font-size:15px;line-height:1.55">{inner}</td></tr>
<tr><td style="padding:16px 28px;border-top:1px solid #eef0f3;font-size:12px;color:#6b7280">
Link Reminder cannot see your social accounts. Reminders stop only when you click &ldquo;Mark as Completed&rdquo;, snooze, pause or cancel the task.
</td></tr></table></td></tr></table></body></html>"""


def _button(url, label, primary=True):
    bg, fg = ("#4f46e5", "#ffffff") if primary else ("#ffffff", "#374151")
    return (f'<a href="{_e(url)}" style="display:inline-block;background:{bg};color:{fg};text-decoration:none;'
            f'padding:11px 18px;border-radius:8px;font-weight:600;font-size:14px;border:1px solid #4f46e5;margin:4px 6px 4px 0">{_e(label)}</a>')


def task_url(task_id):
    return f"{config.APP_BASE_URL}/t/{task_id}"


def reminder_email(task, reminder_number, next_reminder_text):
    platform, profile = task["platform_label"], task["profile_name"]
    overdue = task["is_overdue"]
    subject = f"Action Required: Add Your {platform} Comment Link — {profile}"
    if overdue:
        subject = "OVERDUE · " + subject
    late = task["minutes_late"]
    late_text = f"{late // 60}h {late % 60}m" if late >= 60 else f"{late} min"
    if overdue:
        state_line = f"OVERDUE — the post was scheduled {late_text} ago and the link has not been confirmed."
    elif task["is_pending"]:
        state_line = "Awaiting link addition — the post's scheduled time has passed."
    else:
        state_line = "Upcoming — the post is scheduled but its time has not arrived yet."
    rows = [("Platform", platform), ("Profile", profile), ("Scheduled time", task["post_display"]),
            ("Task", task["title"]), ("Status", state_line)]
    if task.get("notes"):
        rows.append(("Notes", task["notes"]))
    if task.get("auto_comment"):
        from .autocomment import STATUS_LABEL
        rows.append(("Automatic comment", f"{STATUS_LABEL.get(task.get('comment_status'), '')} "
                                          f"({task.get('social_account_name') or 'no account'})"))
    banner = ""
    if overdue:
        banner = (f'<div style="background:#fef2f2;border:1px solid #fecaca;color:#991b1b;border-radius:8px;'
                  f'padding:10px 14px;margin-bottom:16px;font-weight:600">&#9888; This task is overdue ({_e(late_text)} past the scheduled time).</div>')
    table = "".join(
        f'<tr><td style="padding:6px 12px 6px 0;color:#6b7280;white-space:nowrap;vertical-align:top">{_e(k)}</td>'
        f'<td style="padding:6px 0;font-weight:600">{_e(v)}</td></tr>' for k, v in rows)
    buttons = _button(task_url(task["id"]), "Open task & Mark as Completed")
    if task.get("post_url"):
        buttons += _button(task["post_url"], "Open published post", primary=False)
    inner = f"""{banner}<p style="margin:0 0 12px">Hi,</p>
<p style="margin:0 0 16px">A social media post requires your attention.</p>
<table role="presentation" cellpadding="0" cellspacing="0" style="font-size:14px;margin-bottom:16px">{table}</table>
<div style="font-size:13px;color:#6b7280;margin-bottom:4px">Link to add in the comment:</div>
<div style="background:#eef2ff;border:1px solid #c7d2fe;border-radius:8px;padding:12px 14px;font-family:Consolas,monospace;font-size:14px;word-break:break-all;margin-bottom:16px">
<a href="{_e(task['link_url'])}" style="color:#3730a3">{_e(task['link_url'])}</a></div>
<p style="margin:0 0 16px">Please open the published post and add the link to the comment section.
After completing the task, return to Link Reminder and click <strong>&ldquo;Mark as Completed&rdquo;</strong> to stop future reminders.</p>
<div style="margin-bottom:16px">{buttons}</div>
<p style="margin:0;font-size:13px;color:#6b7280">This is reminder #{reminder_number}. If the task remains incomplete, the next reminder will be sent {_e(next_reminder_text)}.</p>"""
    text = "\n".join([
        "Hi,", "", "A social media post requires your attention.", "",
        *[f"{k}: {v}" for k, v in rows], "",
        "Link to add:", task["link_url"], "",
        "Please open the published post and add the link to the comment section.",
        'After completing the task, return to Link Reminder and click "Mark as Completed" to stop future reminders.', "",
        f"Open the task: {task_url(task['id'])}",
        *([f"Published post: {task['post_url']}"] if task.get("post_url") else []), "",
        f"This is reminder #{reminder_number}. If the task remains incomplete, the next reminder will be sent {next_reminder_text}.",
    ])
    return subject, _layout(inner, f"{platform} · {profile}: add {task['link_url']}"), text


def summary_email(tasks, local_date_text):
    overdue = [t for t in tasks if t["is_overdue"]]
    pending = [t for t in tasks if t["is_pending"] and not t["is_overdue"]]
    upcoming = [t for t in tasks if t["status"] == "scheduled"][:15]

    def section(title, items, color):
        if not items:
            return ""
        lis = "".join(
            f'<li style="margin-bottom:8px"><a href="{_e(task_url(t["id"]))}" style="color:#111827;font-weight:600">{_e(t["title"])}</a>'
            f'<br><span style="color:#6b7280;font-size:13px">{_e(t["platform_label"])} · {_e(t["profile_name"])} · {_e(t["post_display"])}</span></li>'
            for t in items)
        return f'<h3 style="font-size:15px;color:{color};margin:18px 0 8px">{_e(title)} ({len(items)})</h3><ul style="padding-left:18px;margin:0">{lis}</ul>'

    body = (section("Overdue", overdue, "#b91c1c") + section("Awaiting link addition", pending, "#b45309")
            + section("Upcoming", upcoming, "#1d4ed8")) or "<p>Nothing pending. Nice work!</p>"
    inner = (f'<p style="margin:0 0 8px">Here is your Link Reminder summary for {_e(local_date_text)}.</p>{body}'
             f'<div style="margin-top:20px">{_button(config.APP_BASE_URL + "/#/dashboard", "Open dashboard")}</div>')
    subject = f"Link Reminder daily summary: {len(overdue)} overdue, {len(pending)} awaiting, {len(upcoming)} upcoming"
    lines = [f"Link Reminder summary for {local_date_text}", ""]
    for title, items in (("Overdue", overdue), ("Awaiting link addition", pending), ("Upcoming", upcoming)):
        if items:
            lines.append(f"{title}:")
            lines += [f"- {t['title']} ({t['platform_label']} · {t['profile_name']} · {t['post_display']}) {task_url(t['id'])}" for t in items]
            lines.append("")
    lines.append(f"Dashboard: {config.APP_BASE_URL}/#/dashboard")
    return subject, _layout(inner, subject), "\n".join(lines)


SOCIAL_COPY = {
    "approval": ("Confirm the detected {platform} post — {profile}",
                 "Your post was detected. Check the preview below, then confirm it in Link Reminder to add the link as "
                 "the first comment. Nothing is published until you confirm.",
                 "Review post & approve"),
    "choose": ("Choose the right {platform} post — {profile}",
               "More than one post was published during the detection window, so Link Reminder won't guess. Open the "
               "task, compare the previews and select the correct post.",
               "Choose the post"),
    "post_needed": ("Action needed: no {platform} post detected — {profile}",
                    "Link Reminder couldn't identify the post, so it hasn't commented. Open the task and paste the "
                    "published post's URL — or add the link manually and mark the task completed.",
                    "Open task & add post URL"),
    "failed": ("Automatic comment FAILED on {platform} — {profile}",
               "The link could not be added automatically. The task is still pending and reminders continue.",
               "Open task & retry"),
    "published": ("Success! Your Link Has Been Added",
                  "Your link was successfully added to your {platform} post.",
                  "Open Published Post"),
}


def _rows_table(rows, error_key=None):
    return "".join(
        f'<tr><td style="padding:6px 12px 6px 0;color:#6b7280;white-space:nowrap;vertical-align:top">{_e(k)}</td>'
        f'<td style="padding:6px 0;font-weight:600;color:{"#b91c1c" if k == error_key else "#111827"};word-break:break-word">{_e(v)}</td></tr>'
        for k, v in rows if v)


def _post_card(p):
    if not p:
        return ""
    img = (f'<img src="{_e(p["image"])}" alt="" width="96" style="width:96px;height:96px;object-fit:cover;border-radius:8px;'
           f'margin-right:12px;float:left">' if p.get("image") else "")
    text = (p.get("text") or "")[:280] + ("…" if len(p.get("text") or "") > 280 else "")
    note = f'<div style="font-size:12px;color:#6b7280">{_e(p["note"])}</div>' if p.get("note") else ""
    return (f'<div style="border:1px solid #e5e7eb;border-radius:10px;padding:12px;margin-bottom:16px;overflow:hidden">{img}'
            f'<div style="font-size:13px;color:#6b7280">{_e(p.get("account"))} · {_e(p.get("created") or "")}</div>'
            f'<div style="font-size:14px;margin:4px 0">{_e(text) or "<em>(no text available)</em>"}</div>{note}'
            f'<a href="{_e(p.get("url"))}" style="font-size:13px;color:#4338ca;word-break:break-all">{_e(p.get("url"))}</a></div>')


def social_email(task, kind, detail):
    subject_t, intro_t, button = SOCIAL_COPY[kind]
    platform, profile = task["platform_label"], task.get("social_account_name") or task["profile_name"]
    subject = subject_t.format(platform=platform, profile=profile)
    intro = intro_t.format(platform=platform)
    preview = task.get("detected_post_preview")
    post_url = task.get("detected_post_url") or task.get("post_url")
    if kind == "published":
        rows = [("Platform", platform), ("Profile", profile), ("Post Time", task["post_display"]),
                ("Comment Added", task["link_url"]), ("Comment ID", task.get("comment_id")), ("Post URL", post_url)]
        target = post_url or task_url(task["id"])
    else:
        rows = [("Task", task["title"]), ("Platform", platform), ("Account", profile), ("Scheduled time", task["post_display"]),
                ("Link", task["link_url"]), ({"failed": "Error", "post_needed": "Reason", "choose": "Found"}.get(kind, "Post"), detail)]
        target = task_url(task["id"])
    card = _post_card(preview) if kind in ("approval", "published") else ""
    if kind == "choose":
        card = "".join(_post_card(c) for c in (task.get("detected_candidates") or [])[:5])
    inner = (f'<p style="margin:0 0 16px">{_e(intro)}</p>{card}<table role="presentation" cellpadding="0" cellspacing="0" '
             f'style="font-size:14px;margin-bottom:16px">{_rows_table(rows, "Error")}</table><div>{_button(target, button)}'
             f'{_button(task_url(task["id"]), "View task", primary=False) if kind == "published" else ""}</div>')
    text = "\n".join([intro, "", *[f"{k}: {v}" for k, v in rows if v], "",
                      f"{button}: {target}", *([f"Task: {task_url(task['id'])}"] if kind == "published" else [])])
    return subject, _layout(inner, subject), text


def test_email():
    inner = ("<p style='margin:0 0 12px'>This is a test email from <strong>Link Reminder</strong>.</p>"
             "<p style='margin:0'>If you can read this, reminder emails can reach this inbox. "
             "Check your spam folder settings if future reminders don't appear.</p>")
    text = "This is a test email from Link Reminder. If you can read this, reminder emails can reach this inbox."
    return "Link Reminder test email", _layout(inner, "Test email"), text
