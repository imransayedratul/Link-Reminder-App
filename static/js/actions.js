// Task actions (copy, complete, snooze, cancel…) and the task detail drawer.
import { api } from './api.js';
import { openSnooze, openTaskForm } from './forms.js';
import { store, taskById, upsertTask } from './store.js';
import {
  commentBadge, confirmDialog, esc, fmtDateTime, icons, lateText, modal, openMenu, pfIcon, platformTag, relTime, statusBadge,
  toast, toastError,
} from './ui.js';

const logEvent = (task, type) => api(`/tasks/${task.id}/events`, { method: 'POST', body: { type } }).catch(() => {});

async function act(task, path, body) {
  try {
    const r = await api(`/tasks/${task.id}/${path}`, { method: 'POST', body });
    upsertTask(r.task);
    toast(r.message);
    return r.task;
  } catch (err) {
    toastError(err);
    return null;
  }
}

export async function copyLink(task) {
  try {
    await navigator.clipboard.writeText(task.link_url);
  } catch {
    // Fallback for browsers/contexts without the async clipboard API.
    const ta = document.createElement('textarea');
    ta.value = task.link_url;
    ta.style.position = 'fixed'; ta.style.opacity = '0';
    document.body.appendChild(ta); ta.select();
    const ok = document.execCommand('copy');
    ta.remove();
    if (!ok) return toast('Could not access the clipboard. Select the link and copy it manually.', 'error');
  }
  toast('Link copied to clipboard.');
  logEvent(task, 'link_copied');
}

export function openPost(task) {
  const url = task.post_url || task.detected_post_url;
  if (!url) return toast('No published post URL yet. Edit the task to add it.', 'info');
  window.open(url, '_blank', 'noopener');
  logEvent(task, 'post_opened');
}

// The only way to stop the reminder sequence: an explicit "Yes, Link Added".
export function confirmComplete(task) {
  return new Promise((resolve) => {
    let picked = null;
    const m = modal({
      title: 'Mark as Completed',
      subtitle: 'Have you successfully added the link to the social media post?',
      icon: `<div class="confirm-icon">${icons.checkCircle}</div>`,
      body: `<div class="link-box"><div class="small muted">${esc(task.platform_label)} · ${esc(task.profile_name)} — ${esc(task.title)}</div>
        <a href="${esc(task.link_url)}" target="_blank" rel="noopener">${esc(task.link_url)}</a></div>`,
      footer: `<button class="btn" data-no>Not Yet</button><button class="btn success" data-yes>${icons.check}Yes, Link Added</button>`,
      onClose: () => resolve(picked),
    });
    m.el.querySelector('[data-yes]').onclick = async (e) => {
      e.target.disabled = true;
      picked = await act(task, 'complete');
      m.close();
    };
    m.el.querySelector('[data-no]').onclick = () => {
      m.close();
      logEvent(task, 'not_yet');
      toast('No problem — the task stays pending and reminders continue.', 'info');
      openDrawer(task.id);
    };
  });
}

export async function cancelReminder(task) {
  const ok = await confirmDialog({
    title: 'Cancel this reminder?',
    message: `No more emails will be sent for “${esc(task.title)}”. The task stays in your history and can be reopened later.`,
    confirmLabel: 'Cancel reminder', cancelLabel: 'Keep it', danger: true,
  });
  if (ok) act(task, 'cancel');
}

export const pauseTask = (task) => act(task, 'pause');
export const resumeTask = (task) => act(task, 'resume');
export const unsnooze = (task) => act(task, 'unsnooze');
export const reopen = (task) => act(task, 'reopen');

export function taskMenu(anchor, task) {
  const open = task.state === 'active';
  openMenu(anchor, [
    { label: 'View details & history', icon: 'eye', onClick: () => openDrawer(task.id) },
    { label: 'Copy link', icon: 'copy', onClick: () => copyLink(task) },
    { label: 'Open published post', icon: 'external', disabled: !(task.post_url || task.detected_post_url), onClick: () => openPost(task) },
    '-',
    open && { label: 'Mark as Completed', icon: 'checkCircle', onClick: () => confirmComplete(task) },
    open && task.status !== 'snoozed' && { label: 'Snooze reminder…', icon: 'clock', onClick: () => openSnooze(task) },
    open && task.status === 'snoozed' && { label: 'End snooze now', icon: 'bell', onClick: () => unsnooze(task) },
    open && (task.reminders_enabled
      ? { label: 'Pause reminders', icon: 'pause', onClick: () => pauseTask(task) }
      : { label: 'Resume reminders', icon: 'play', onClick: () => resumeTask(task) }),
    { label: 'Edit task', icon: 'edit', onClick: () => openTaskForm({ task, mode: 'edit' }) },
    { label: 'Duplicate', icon: 'duplicate', onClick: () => openTaskForm({ task, mode: 'duplicate' }) },
    '-',
    open ? { label: 'Cancel reminder', icon: 'xCircle', danger: true, onClick: () => cancelReminder(task) }
      : { label: 'Reopen task', icon: 'rotate', onClick: () => reopen(task) },
  ].filter(Boolean));
}

// ---------------------------------------------------------------- drawer

let drawerId = null;
let drawerEl = null;

const EVENT_STYLE = {
  created: ['info', 'plus'], edited: ['', 'edit'], reminder_sent: ['info', 'mail'], email_failed: ['bad', 'alert'],
  reminder_skipped: ['bad', 'bellOff'], email_delivered: ['good', 'mail'], email_delayed: ['warn', 'clock'],
  completed: ['good', 'check'], cancelled: ['', 'xCircle'], reopened: ['info', 'rotate'], snoozed: ['warn', 'clock'],
  unsnoozed: ['info', 'bell'], paused: ['', 'pause'], resumed: ['info', 'play'], link_copied: ['', 'copy'],
  post_opened: ['', 'external'], not_yet: ['', 'info'],
  post_detected: ['info', 'eye'], post_needed: ['warn', 'link'], comment_approved: ['info', 'check'],
  comment_published: ['good', 'zap'], comment_failed: ['bad', 'alert'], comment_retry: ['info', 'refresh'],
  post_url_added: ['info', 'link'], detect_error: ['bad', 'alert'], auto_comment_off: ['', 'bellOff'],
  account_connected: ['good', 'link'], account_disconnected: ['', 'link'],
  needs_selection: ['warn', 'eye'], post_selected: ['info', 'check'], comment_attempt_failed: ['bad', 'alert'],
  comment_retry_scheduled: ['warn', 'clock'],
};

async function commentAction(task, path, body, btn) {
  const run = async () => {
    try {
      const r = await api(`/tasks/${task.id}/comment/${path}`, { method: 'POST', body });
      upsertTask(r.task);
      toast(r.message, r.ok ? 'success' : 'error', 8000);
      return r;
    } catch (err) { toastError(err); return null; }
  };
  if (!btn) return run();
  btn.disabled = true;
  const label = btn.innerHTML;
  btn.innerHTML = 'Working…';
  try { return await run(); } finally { btn.disabled = false; btn.innerHTML = label; }
}

// Preview of a detected post (platform, account, text, time, URL, image) so the user can verify it.
function postCard(p, platform, { select = false } = {}) {
  if (!p) return '';
  return `<div class="post-card">
    ${p.image ? `<img src="${esc(p.image)}" alt="Post image" loading="lazy" referrerpolicy="no-referrer">` : ''}
    <div class="pc-body">
      <div class="small muted">${pfIcon(platform)} ${esc(p.account || '')} · ${esc(p.account_kind || '')}${p.created ? ` · published ${fmtDateTime(p.created)}` : ''}</div>
      <div class="pc-text">${p.text ? esc(p.text) : '<span class="muted">No post text available.</span>'}</div>
      ${p.note ? `<div class="small muted">${esc(p.note)}</div>` : ''}
      ${p.url ? `<a class="small" href="${esc(p.url)}" target="_blank" rel="noopener">${icons.external.replace('<svg', '<svg width="12" height="12" style="vertical-align:-1px"')} ${esc(p.url)}</a>` : ''}
      ${select ? `<div><button class="btn sm success" data-select="${esc(p.id)}">${icons.check}This is the right post — publish</button></div>` : ''}
    </div></div>`;
}

function autoCommentPanel(t) {
  if (!t.auto_comment) return '';
  const st = t.comment_status;
  const open = t.state === 'active';
  const urlForm = open && ['waiting_post', 'post_needed', 'failed', 'awaiting_approval', 'needs_selection'].includes(st)
    ? `<form class="input-group" data-post-url style="margin-top:4px"><input class="input mono" name="url" placeholder="${st === 'needs_selection' ? 'None of these? Paste the right post URL' : 'Paste the published post URL'}" value="${esc(t.post_url || '')}" aria-label="Published post URL">
       <button class="btn" type="submit" style="flex:0 0 auto">Use this post</button></form>` : '';
  const success = st === 'published' ? `<div class="banner info" style="margin:0;background:var(--s-completed-bg);border-color:var(--s-completed-bd);color:#065f46">
      ${icons.checkCircle}<div class="grow"><strong>Link successfully added.</strong>
      <div class="small">Published ${fmtDateTime(t.comment_published_at)} · Comment ID <span class="mono">${esc(t.comment_id)}</span></div>
      ${t.detected_post_url ? `<a class="small" href="${esc(t.detected_post_url)}" target="_blank" rel="noopener">Open published post</a>` : ''}</div></div>` : '';
  return `<div class="auto-box" data-on="1">
    <div class="row between"><strong>Automatic first comment</strong>${commentBadge(st)}</div>
    ${success}
    ${st === 'needs_selection' ? `<div class="small"><strong>${esc(t.comment_note || 'Several posts were found.')}</strong> Nothing was published. Select the correct post:</div>
      <div class="stack" style="gap:8px">${t.detected_candidates.map((c) => postCard(c, t.platform, { select: open })).join('')}</div>` : ''}
    ${st !== 'needs_selection' && t.detected_post_preview ? `<div class="small muted">${st === 'awaiting_approval' ? 'Detected post — check it before approving:' : 'Post:'}</div>${postCard(t.detected_post_preview, t.platform)}` : ''}
    <dl class="kv">
      <dt>Account</dt><dd>${esc(t.social_account_name || 'Removed')}${t.social_account_status && t.social_account_status !== 'connected' ? ` <span class="late">(${esc(t.social_account_status)})</span>` : ''}</dd>
      <dt>Mode</dt><dd>${t.auto_mode === 'auto' ? 'Automatic publishing' : 'Manual approval'}</dd>
      <dt>Detection window</dt><dd>${fmtDateTime(t.watch_start_utc, t.timezone)} → ${fmtDateTime(t.watch_end_utc, t.timezone)} <span class="muted">(${t.detect_before_min} min before, ${t.detect_after_min} min after)</span></dd>
      ${t.last_attempt_at ? `<dt>Last attempt</dt><dd>${fmtDateTime(t.last_attempt_at)} (${t.comment_attempts} attempt${t.comment_attempts === 1 ? '' : 's'})</dd>` : ''}
      ${st === 'retry_scheduled' ? `<dt>Next retry</dt><dd>${fmtDateTime(t.comment_next_check)} (${relTime(t.comment_next_check)}) — automatic retry ${t.retry_count} of 5<div class="small muted">${esc(t.last_attempt_error || '')}</div></dd>` : ''}
      ${t.comment_note && st === 'post_needed' ? `<dt>Why</dt><dd>${esc(t.comment_note)}</dd>` : ''}
      ${t.last_attempt_error && st === 'failed' ? `<dt>Error</dt><dd style="color:#b42318">${esc(t.last_attempt_error)}</dd>` : ''}
    </dl>
    ${open && st === 'awaiting_approval' ? `<div class="row"><button class="btn success" data-c="approve">${icons.zap}Confirm post &amp; publish comment</button></div>` : ''}
    ${open && ['failed', 'post_needed', 'retry_scheduled'].includes(st) ? `<div class="row"><button class="btn primary" data-c="retry">${icons.refresh}${st === 'retry_scheduled' ? 'Retry now' : 'Retry'}</button></div>` : ''}
    ${st === 'waiting_post' ? `<div class="small muted">${new Date(t.watch_start_utc) > new Date() ? `Monitoring starts ${relTime(t.watch_start_utc)}.` : 'Monitoring now — checking as often as the platform’s API limits allow.'}</div>` : ''}
    ${urlForm}</div>`;
}
export const eventIcon = (type) => {
  const [cls, ic] = EVENT_STYLE[type] || ['', 'info'];
  return `<span class="tl-dot ${cls}">${icons[ic]}</span>`;
};
export const EMAIL_STATUS_LABEL = {
  queued: 'Queued', accepted: 'Accepted by provider', delivered: 'Delivered', delayed: 'Delivery delayed',
  bounced: 'Bounced', complained: 'Marked as spam', failed: 'Failed', skipped: 'Not sent',
};
export const emailBadge = (st) => {
  const cls = { delivered: 'st-completed', accepted: 'st-scheduled', queued: 'st-snoozed', delayed: 'st-awaiting' }[st] || 'st-overdue';
  return `<span class="badge plain ${cls}">${esc(EMAIL_STATUS_LABEL[st] || st)}</span>`;
};

export function closeDrawer() {
  drawerEl?.remove();
  drawerEl = null;
  drawerId = null;
  if (location.hash.startsWith('#/task/')) history.replaceState(null, '', '#/dashboard');
}

export async function openDrawer(id) {
  drawerId = +id;
  if (!drawerEl) {
    drawerEl = document.createElement('div');
    drawerEl.innerHTML = '<div class="drawer-backdrop"></div><aside class="drawer" role="dialog" aria-modal="true" aria-label="Task details"><div class="drawer-body"><div class="muted">Loading…</div></div></aside>';
    document.getElementById('overlay-root').prepend(drawerEl);
    drawerEl.querySelector('.drawer-backdrop').onclick = closeDrawer;
  }
  await renderDrawer();
}

export function refreshDrawer() { if (drawerId) renderDrawer(); }

document.addEventListener('keydown', (e) => {
  if (e.key === 'Escape' && drawerEl && !document.querySelector('.backdrop')) closeDrawer();
});

async function renderDrawer() {
  const id = drawerId;
  let data;
  try {
    data = await api(`/tasks/${id}`);
  } catch (err) {
    if (err.status === 404) { closeDrawer(); toast('That task no longer exists.', 'error'); } else toastError(err);
    return;
  }
  if (id !== drawerId || !drawerEl) return;
  const t = data.task;
  const open = t.state === 'active';
  const aside = drawerEl.querySelector('.drawer');
  const sameTz = t.timezone === store.settings.timezone;
  const nextTxt = t.next_reminder_utc ? `${fmtDateTime(t.next_reminder_utc, t.timezone)} <span class="muted">(${relTime(t.next_reminder_utc)})</span>` : '<span class="muted">—</span>';
  aside.innerHTML = `
    <div class="drawer-head">
      <div class="row"><h2>${esc(t.title)}</h2><button class="icon-btn" data-x aria-label="Close">${icons.x}</button></div>
      <div class="row" style="margin-top:8px">${statusBadge(t.status)} ${platformTag(t.platform)} <span class="muted">· ${esc(t.profile_name)}</span></div>
      ${t.is_overdue ? `<div class="banner danger" style="margin:12px 0 0">${icons.alert}<div><strong>Overdue — ${lateText(t.minutes_late)}.</strong> Add the link and confirm to stop reminders.</div></div>` : ''}
    </div>
    <div class="drawer-body">
      <div class="link-box">
        <div class="small muted">Link to add in the comment</div>
        <a href="${esc(t.link_url)}" target="_blank" rel="noopener">${esc(t.link_url)}</a>
        <div class="row"><button class="btn sm primary" data-a="copy">${icons.copy}Copy link</button>
          <button class="btn sm" data-a="post" ${t.post_url || t.detected_post_url ? '' : 'disabled title="No published post URL yet"'}>${icons.external}Open published post</button></div>
      </div>
      ${autoCommentPanel(t)}
      <dl class="kv">
        <dt>Scheduled post</dt><dd>${esc(t.post_display)}${!sameTz ? `<div class="small muted">${fmtDateTime(t.post_at_utc)} in ${esc(store.settings.timezone)}</div>` : ''}</dd>
        <dt>Published post URL</dt><dd>${t.post_url ? `<a href="${esc(t.post_url)}" target="_blank" rel="noopener">${esc(t.post_url)}</a>` : '<span class="muted">Not added — the app can’t verify publication, so confirm manually.</span>'}</dd>
        <dt>Reminders</dt><dd>${esc(t.reminder_status_label)} · every ${t.interval_min} min</dd>
        <dt>Reminder start</dt><dd>${fmtDateTime(t.reminder_start_utc, t.timezone)}</dd>
        <dt>Next reminder</dt><dd>${nextTxt}</dd>
        ${t.snoozed_until_utc && t.status === 'snoozed' ? `<dt>Snoozed until</dt><dd>${fmtDateTime(t.snoozed_until_utc, t.timezone)}</dd>` : ''}
        <dt>Emails to</dt><dd>${esc(t.effective_email || 'No email set!')}${t.notify_email ? '' : ' <span class="muted">(default)</span>'}</dd>
        <dt>Repeats</dt><dd>${{ none: 'No', daily: 'Every day', weekly: 'Every week' }[t.recurrence]}</dd>
        ${t.completed_at ? `<dt>Completed</dt><dd>${fmtDateTime(t.completed_at)}${t.completed_by === 'auto' ? ' — link added automatically' : ''}</dd>` : ''}
        ${t.cancelled_at ? `<dt>Cancelled</dt><dd>${fmtDateTime(t.cancelled_at)}</dd>` : ''}
        ${t.notes ? `<dt>Notes</dt><dd style="white-space:pre-wrap">${esc(t.notes)}</dd>` : ''}
      </dl>
      <div>
        <div class="row between" style="margin-bottom:10px"><h3 style="font-size:14px">History</h3>
          <a class="small" href="/api/tasks/${t.id}/email-preview" target="_blank" rel="noopener">Preview reminder email</a></div>
        <div class="timeline">${data.history.map((e) => `
          <div class="tl-item">${eventIcon(e.type)}<div><div class="tl-msg">${esc(e.message)}</div>
          <div class="tl-time">${fmtDateTime(e.created_at)} ${e.email ? '· ' + emailBadge(e.email.status) : ''}</div></div></div>`).join('') || '<div class="muted">No activity yet.</div>'}
        </div>
      </div>
    </div>
    <div class="drawer-foot">
      ${open ? `<button class="btn success" data-a="complete">${icons.checkCircle}Mark as Completed</button>
        ${t.status === 'snoozed' ? `<button class="btn" data-a="unsnooze">${icons.bell}End snooze</button>` : `<button class="btn" data-a="snooze">${icons.clock}Snooze</button>`}`
      : `<button class="btn" data-a="reopen">${icons.rotate}Reopen</button>`}
      <button class="btn" data-a="edit">${icons.edit}Edit</button>
      <button class="icon-btn bordered" data-a="more" aria-label="More actions">${icons.more}</button>
    </div>`;
  aside.querySelector('[data-x]').onclick = closeDrawer;
  aside.querySelector('[data-post-url]')?.addEventListener('submit', (e) => {
    e.preventDefault();
    commentAction(t, 'post-url', { url: e.target.url.value }, e.target.querySelector('button'));
  });
  aside.onclick = (e) => {
    const c = e.target.closest('[data-c]');
    if (c) return commentAction(t, c.dataset.c, {}, c);
    const sel = e.target.closest('[data-select]');
    if (sel) return commentAction(t, 'select', { post_id: sel.dataset.select }, sel);
    const b = e.target.closest('[data-a]');
    if (!b) return;
    const task = taskById(t.id) || t;
    ({
      copy: () => copyLink(task), post: () => openPost(task), complete: () => confirmComplete(task),
      snooze: () => openSnooze(task), unsnooze: () => unsnooze(task), reopen: () => reopen(task),
      edit: () => openTaskForm({ task, mode: 'edit' }), more: () => taskMenu(b, task),
    })[b.dataset.a]?.();
  };
}
