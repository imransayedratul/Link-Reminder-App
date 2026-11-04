# Link Reminder

A personal dashboard for social media managers that emails you when a scheduled post needs its
first-comment link — and keeps emailing at your chosen interval until you click **Mark as Completed**.

Built for the Instagram / LinkedIn workflow where the first comment can't be scheduled in advance.

---

## Features

| Area | What it does |
|---|---|
| **Dashboard** | 5 summary cards (Total, Pending links, Overdue, Completed, Due today — click to filter), Quick Add bar, task table with search, filters (platform, profile, status, due date, overdue only) and sorting. Overdue rows are highlighted red. |
| **Reminders** | Create / edit / duplicate / bulk add. Fields: title, platform, profile (saved or custom), post date + time + time zone, link to add, published post URL, reminder start, interval (10/15/30/60, default 15), email, repeat (daily/weekly), notes. Server-side validation with friendly messages. |
| **Reminder engine** | Backend scheduler (independent of the browser). Never sends before the reminder start; first email when due; repeats every interval until **completed, snoozed, paused or cancelled**. One catch-up email after downtime (no bursts). Duplicate protection: compare-and-swap claim + unique `(task, slot)` email log key + Resend idempotency key. |
| **Completion** | "Mark as Completed" → *"Have you successfully added the link to the social media post?"* → **Yes, Link Added** (stops reminders, records time, keeps history) or **Not Yet** (stays pending, opens the task so you can copy the link). Opening the app or clicking links never completes a task. |
| **Quick actions** | Copy link, Open published post, Mark as Completed, Snooze (30m / 1h / 2h / 4h / until a date+time), Pause/Resume, Edit, Duplicate, Cancel (with confirmation), Reopen. |
| **Statuses** | Scheduled → Awaiting Link Addition (post time passed) → Overdue (configurable, default 60 min after post time); Snoozed; Completed; Cancelled. Derived on the server from the current time. |
| **Emails** | Clear subject (`OVERDUE · Action Required: Add Your LinkedIn Comment Link — Design Monks`), platform, profile, scheduled time, the link, overdue banner, "Open task & Mark as Completed" button linking straight to the task, "Open published post" button. Preview any reminder email from the task drawer. |
| **Calendar** | Today / Week / Month / List views, colour-coded by status, click to open, "+" to add on a day. |
| **Social profiles** | Create / edit / delete profiles per platform; pause reminders for one profile. |
| **Activity history** | Every event (created, edited, reminder sent, email failed, snoozed, link copied, "Not Yet", completed, cancelled…) plus an **Email log** showing *queued → accepted → delivered/bounced*. "Delivered" is only shown when the provider reports it. |
| **Settings** | Notification email, send test email (with clear success/failure), default interval / time zone (Asia/Dhaka) / reminder start / snooze / overdue threshold, daily summary email, weekend days + weekend interval/email, unavailable periods (route reminders to another inbox while away — reminders never stop), pause all reminders, CSV import/export, JSON backup & restore. |
| **Other** | Recurring reminders, CSV import/export, optional password sign-in, mobile-friendly layout. |

## Tech stack

- **Backend:** Python 3.10+ · Flask · Waitress (production WSGI server) · SQLite (WAL mode)
- **Scheduler:** background thread in the server process (or a separate worker / cron job) with a DB lease so only one runs
- **Email:** SMTP (any provider) or the Resend HTTP API, behind one integration layer (`linkreminder/emailer.py`)
- **Frontend:** dependency-free JavaScript modules + a small CSS design system (no build step)
- **Data model** carries `user_id` everywhere so multi-user support can be added later

Python was chosen because this machine had no Node.js; the app has no frontend build step, so it runs anywhere Python runs.

## Project layout

```
run.py                     entry point (serve | web | scheduler | tick)
linkreminder/config.py     environment configuration
linkreminder/db.py         SQLite schema
linkreminder/tasks.py      validation, status rules, actions, activity log
linkreminder/scheduler.py  reminder engine
linkreminder/emailer.py    SMTP / Resend + email templates + webhook verification
linkreminder/app.py        HTTP API
static/                    frontend (index.html, css, js)
tests/test_reminders.py    end-to-end tests with a real local SMTP server
```

## Run it locally

```bash
pip install -r requirements.txt
```

```bash
copy .env.example .env
```

Edit `.env` (see email below), then:

```bash
python run.py
```

Open http://localhost:8080. Data is stored in `data/link_reminder.db`; logs in `data/app.log`.

> **Important:** reminders are sent by the server, so they keep working with the browser closed — but **not** if the
> computer running the server is asleep or off. To be reminded over a weekend away, deploy to an always-on host (below).

## Configure email

Email credentials are server environment variables only. They are never sent to the browser.

### Option A — Gmail / Google Workspace (SMTP, quickest)
1. Turn on 2-Step Verification for the Google account.
2. Create an **App password** (Google Account → Security → App passwords).
3. In `.env`:
   ```
   EMAIL_PROVIDER=smtp
   EMAIL_FROM=Link Reminder <you@gmail.com>
   SMTP_HOST=smtp.gmail.com
   SMTP_PORT=587
   SMTP_SECURITY=starttls
   SMTP_USER=you@gmail.com
   SMTP_PASS=<16-character app password>
   ```
   (`SMTP_USERNAME` / `SMTP_PASSWORD` are accepted as older aliases.)
Other SMTP providers work the same way (Outlook: `smtp.office365.com:587`; Brevo, SendGrid (`apikey` as the username), Resend SMTP (`smtp.resend.com:465`, `SMTP_SECURITY=ssl`, username `resend`)).

### Option B — Resend API (adds delivery tracking)
1. Create an account at resend.com, verify your sending domain, create an API key.
2. In `.env`:
   ```
   EMAIL_PROVIDER=resend
   EMAIL_FROM=Link Reminder <reminders@yourdomain.com>
   RESEND_API_KEY=re_...
   ```
3. Optional delivery tracking: in Resend → Webhooks, add `https://YOUR-APP/api/webhooks/resend` for
   `email.delivered`, `email.bounced`, `email.delivery_delayed`, `email.complained`, and put the signing secret in
   `RESEND_WEBHOOK_SECRET`. The activity log will then show **Delivered** / **Bounced**.

Email settings are re-read from `.env` automatically, so no restart is needed after editing them. Settings
shows exactly what is still missing (placeholders, empty password, wrong key format). Then go to **Settings → Send test email**. The app reports exactly what the provider said;
"accepted" means the provider took the message — check your inbox (and spam folder) to confirm it arrived.

## Social connections & automatic first comments (optional)

Connect accounts on the **Connections** page; then, in a reminder, tick **"Automatically add link as the first
comment"** and pick the account. Flow: at the post time the app finds the post → **Manual approval** (default: you get
an email and click *Approve & publish*) or **Automatic publishing** → comment posted → task marked completed
("link added automatically") → reminders stop. Reminder emails keep running until then as a safety net.

**Detection window.** Each task is monitored only inside its window: by default 10 minutes before to 30 minutes after
the scheduled time (both editable per task). Inside the window the app checks as often as each API comfortably allows
(Facebook/Instagram every minute, plus instant Page webhooks if configured; LinkedIn every 2 minutes; X every 3 minutes),
honouring any `Retry-After` the platform sends. Monitoring stops as soon as the post is identified. If nothing appears
in the window you get an email and the task stays open for a pasted URL or the manual workflow.

**Preview & verification.** The detected post is shown with platform, account, text/caption, publish time, URL and
image (when the API provides one) in the task panel and the email. **Automatic** mode publishes only on a certain match:
exactly one post from the chosen account in the window, or a post you identified. If several posts appear, nothing is
published; you pick the right one from the previews (only posts the API returned can be chosen). **Manual approval**
(default) always waits for you to confirm the preview. X post URLs are checked to belong to the connected account.
LinkedIn personal posts and some X plans can't be read via the API, so those show the URL without a preview.

**Success email.** "Success! Your Link Has Been Added" is sent only after the platform confirms the comment, with the
platform, profile, post time, the link, the comment ID and an *Open Published Post* button. The dashboard shows
"Link successfully added", the publish time, the comment ID and the post URL.

**Failure recovery.** Temporary errors (network problems, HTTP 429/5xx, Meta rate-limit codes) are retried automatically
up to 5 times with exponential backoff (about 1, 2, 5, 10, 20 minutes, with jitter, never sooner than the platform's
`Retry-After`). Every attempt is recorded in Activity History. Before every retry the app checks whether the comment is
already there (Facebook, Instagram, LinkedIn company pages). Where that check is impossible (LinkedIn personal
profiles, X) a request that got *no response* is **not** retried automatically, because it might have succeeded.
Permanent errors (expired authorization, missing permission, deleted post, comments disabled) are not retried. You get
one email explaining how to fix it. In every failure case the task stays pending with a **Retry** button and is never
marked completed.

| Platform | Detects the post | Comments | What you must set up |
|---|---|---|---|
| Facebook Page | ✅ automatically (+ optional webhook) | ✅ | Meta app with Facebook Login for Business; permissions `pages_show_list`, `pages_read_engagement`, `pages_manage_engagement`, `pages_read_user_content`, `business_management`. Works in Development mode for app admins/testers; **App Review** for anyone else. |
| Instagram Professional | ✅ automatically | ✅ | Same Meta app; account must be linked to one of your Pages; `instagram_basic`, `instagram_manage_comments`. |
| LinkedIn personal profile | ❌ you paste the post URL | ✅ (`w_member_social`) | LinkedIn app with *Sign In with LinkedIn using OpenID Connect* + *Share on LinkedIn*. Each person signs in separately: connect, sign out of LinkedIn, connect the next profile. Listing a member's posts needs `r_member_social`, which LinkedIn restricts to approved partners. |
| LinkedIn company page | ✅ automatically | ✅ | LinkedIn must approve the **Community Management API**; then set `LINKEDIN_ENABLE_ORGANIZATIONS=1`. |
| X | Only if your API plan allows reading your posts; otherwise paste the URL | ✅ as a reply | X developer project + OAuth 2.0 app; posting limits depend on your plan. |

Setup steps:
1. Create the developer app(s) and register the redirect URL `APP_BASE_URL/api/social/callback/meta` (or `linkedin`, `x`).
   Meta and X generally require HTTPS redirect URLs outside local testing, so plan to use your deployed URL.
2. Put the IDs/secrets in `.env` (see `.env.example`) and set `TOKEN_ENCRYPTION_KEY`.
3. Open **Connections** → **Connect**, approve in the platform's own window. Use **Test** to verify an account.

Security: OAuth 2.0 with a one-time `state` (and PKCE for X); tokens are encrypted with Fernet on the server, never sent
to the browser; Meta webhooks are verified with `X-Hub-Signature-256`. No scraping, browser automation or passwords.
Disconnecting deletes the stored tokens (also revoke the app in the platform's settings).

## Environment variables

| Variable | Required | Purpose |
|---|---|---|
| `APP_BASE_URL` | yes (deployed) | Public URL, used for the "Open task" link in emails |
| `HOST`, `PORT` | no | Bind address (default `localhost:8080`; use `0.0.0.0` when deployed) |
| `APP_PASSWORD` | yes (deployed) | Password for the sign-in screen. Empty = no sign-in (local use only) |
| `SECRET_KEY` | no | Session signing key (auto-generated into `data/secret_key`) |
| `DEFAULT_TIMEZONE` | no | Initial time zone (default `Asia/Dhaka`) |
| `DATA_DIR` / `DATABASE_PATH` | no | Where the SQLite database and logs live (use a persistent disk when deployed) |
| `EMAIL_PROVIDER` | yes | `smtp` or `resend` |
| `EMAIL_FROM` | yes | Sender, e.g. `Link Reminder <reminders@yourdomain.com>` |
| `SMTP_HOST`, `SMTP_PORT`, `SMTP_SECURITY`, `SMTP_USER`, `SMTP_PASS` | for SMTP | SMTP server settings (`SMTP_SECURITY` defaults to `starttls`, or `ssl` on port 465) |
| `RESEND_API_KEY`, `RESEND_WEBHOOK_SECRET` | for Resend | API key; optional webhook signing secret |
| `RUN_SCHEDULER` | no | `1` (default) runs the scheduler inside the web process |
| `SCHEDULER_INTERVAL_SECONDS` | no | How often due reminders are checked (default 20) |

## Deploy (always-on)

The app needs one always-on process and a persistent disk for SQLite.

**Small Linux VPS (recommended, ~$4–6/month):**
```bash
git clone <your repo> link-reminder && cd link-reminder
pip install -r requirements.txt
cp .env.example .env   # set APP_BASE_URL=https://reminders.yourdomain.com, HOST=127.0.0.1, APP_PASSWORD, email settings
```
Create `/etc/systemd/system/link-reminder.service`:
```ini
[Unit]
Description=Link Reminder
After=network-online.target
[Service]
WorkingDirectory=/opt/link-reminder
ExecStart=/usr/bin/python3 run.py
Restart=always
User=www-data
[Install]
WantedBy=multi-user.target
```
`sudo systemctl enable --now link-reminder`, then put Caddy or nginx in front for HTTPS
(Caddy: `reminders.yourdomain.com { reverse_proxy 127.0.0.1:8080 }`).

**Render (easiest — `render.yaml` is included):** in Render choose **New → Blueprint**, connect this GitHub repository,
and fill in the secret values it asks for (`APP_PASSWORD`, `EMAIL_FROM`, `SMTP_USER`, `SMTP_PASS`). The blueprint creates
an always-on *Starter* web service with a 1 GB persistent disk at `/var/data`, generates `SECRET_KEY` and
`TOKEN_ENCRYPTION_KEY`, and uses Render's own URL as `APP_BASE_URL`. Every push to the deployed branch redeploys.
The app refuses to start on a public address without `APP_PASSWORD`.

**Railway / Fly.io / others:** start command `python run.py`, set `HOST=0.0.0.0`, `PORT` as the platform requires,
`APP_BASE_URL`, `APP_PASSWORD`, attach a persistent volume and set `DATA_DIR` to it. Use a plan that **does not sleep**:
a sleeping instance stops reminders.

**Alternative scheduler setups:** run `python run.py web` for the site and `python run.py scheduler` as a worker, or
call `python run.py tick` from cron every minute. The database lease and unique email keys make this safe even if two
schedulers overlap.

## Automated tests

```bash
python -m unittest discover -s tests -v
```
35 tests (`test_reminders.py` + `test_social.py`). The social tests replace the network layer with scripted
platform responses: they verify the app's workflow, not that the real platforms accept the calls. The reminder tests run against a real local SMTP server (aiosmtpd) with simulated time: first reminder when due,
nothing before start time, repeat after the interval, no duplicates, snooze, completion stops reminders, pause/resume,
cancel, global + profile pause, overdue subject, failure logging + retry, time zones, recurring tasks, unavailable-period
redirect, daily summary once per day, CSV import/export, test email, persistence across restarts, honest "not configured" errors.

## Manual test checklist

1. **Settings:** set your notification email, Save. Click **Send test email** → success message → email arrives.
2. **Profiles:** add your three LinkedIn profiles, Instagram and Facebook pages.
3. **Create** a LinkedIn reminder with post time = 2 minutes from now, interval 10 min.
   Status shows **Scheduled**, "Next reminder" shows the post time.
4. Wait for the post time: status becomes **Awaiting Link Addition**; within ~20 s an email arrives with the platform,
   profile, link and an **Open task** button. Activity History shows "Reminder #1 accepted by …".
5. **Close the browser**. Wait 10 minutes → a second email arrives (reminders don't depend on the browser).
6. Click the email's **Open task** button → the task opens. Click **Copy link** → "Link copied".
7. Click **Mark as Completed → Not Yet** → task stays pending; next email still arrives.
8. **Snooze 30 minutes** → no email for 30 minutes, then reminders resume.
9. **Mark as Completed → Yes, Link Added** → status Completed, no further emails; it stays in history.
10. Create a task with a post time 2 hours ago → shows **Overdue** (red) and the email subject starts with "OVERDUE".
11. **Cancel reminder** on a task → confirmation dialog → no further emails.
12. Stop the server for 30 minutes, start it again → exactly **one** catch-up email per due task (no flood).
13. Refresh the browser / restart the server → all tasks are still there.
14. Change the email provider password to something wrong, restart → Activity shows **Email failed** with the provider's
    error and the dashboard row shows "Last email failed"; it retries within 5 minutes.
15. Open the app on your phone → dashboard cards and task cards fit the screen.

## Limitations (honest)

- **Social integrations are untested against the real platforms** until you create developer apps and connect accounts.
  Without a connected account a task uses the manual workflow: a passed post time means *awaiting confirmation*, never "published".
- **Delivery confirmation** requires Resend webhooks; with SMTP the log shows "accepted by provider" only.
- **Always-on hosting is needed** for reminders while your computer is off.
- **Single user.** Optional password sign-in; the schema is ready for multiple users but there are no user accounts yet.
- The sign-in has no rate limiting — use a strong `APP_PASSWORD` and HTTPS when deployed.
- No push/SMS notifications (email only).
