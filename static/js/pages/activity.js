import { emailBadge, eventIcon, openDrawer } from '../actions.js';
import { api } from '../api.js';
import { esc, fmtDateTime, icons, PLATFORM_LABEL, relTime, toastError } from '../ui.js';

let root;
let tab = 'events';
let type = '';
let q = '';
let events = [];
let emails = [];

const TYPES = [
  ['', 'All activity'], ['created', 'Reminder created'], ['reminder_sent', 'Reminder sent'], ['email_failed', 'Email failed'],
  ['email_delivered', 'Email delivered'], ['snoozed', 'Snoozed'], ['edited', 'Task edited'], ['link_copied', 'Link copied'],
  ['completed', 'Completed'], ['cancelled', 'Cancelled'], ['not_yet', '“Not Yet” answers'],
];

async function load() {
  try {
    if (tab === 'events') events = (await api(`/activity?limit=500${type ? `&type=${type}` : ''}`)).events;
    else emails = (await api('/email-log')).emails;
  } catch (err) { toastError(err); }
  draw();
}

function draw() {
  const body = root.querySelector('[data-list]');
  const needle = q.toLowerCase();
  if (tab === 'events') {
    const list = events.filter((e) => !needle || [e.message, e.task_title, e.task_profile].some((x) => (x || '').toLowerCase().includes(needle)));
    body.innerHTML = list.length ? `<div class="activity-list">${list.map((e) => `<div class="act">${eventIcon(e.type)}
      <div><div>${esc(e.message)}</div><div class="meta">
        ${e.task_id ? `<a href="#" data-task="${e.task_id}">${esc(e.task_title || `Task #${e.task_id}`)}</a> · ${esc(PLATFORM_LABEL[e.task_platform] || '')} · ${esc(e.task_profile || '')}` : '<span>General</span>'}
        ${e.email ? emailBadge(e.email.status) : ''}${e.email?.error && e.type !== 'email_failed' ? `<span>${esc(e.email.error)}</span>` : ''}</div></div>
      <div class="time">${fmtDateTime(e.created_at)}<br>${relTime(e.created_at)}</div></div>`).join('')}</div>`
      : `<div class="empty"><div class="ill">${icons.activity}</div><h3>No activity yet</h3><p>Events appear here as you create reminders and emails are sent.</p></div>`;
  } else {
    body.innerHTML = emails.length ? `<div class="table-wrap"><table class="tasks"><thead><tr><th>Time</th><th>Type</th><th>Task</th><th>Recipient</th><th>Status</th><th>Details</th></tr></thead><tbody>
      ${emails.filter((m) => !needle || [m.subject, m.recipient, m.task_title, m.error].some((x) => (x || '').toLowerCase().includes(needle))).map((m) => `<tr>
        <td data-label="Time" class="nowrap">${fmtDateTime(m.created_at)}</td>
        <td data-label="Type">${esc({ reminder: 'Reminder', summary: 'Daily summary', test: 'Test email' }[m.kind] || m.kind)}</td>
        <td data-label="Task">${m.task_id ? `<a href="#" data-task="${m.task_id}">${esc(m.task_title || `#${m.task_id}`)}</a>` : '—'}</td>
        <td data-label="Recipient">${esc(m.recipient || '—')}</td>
        <td data-label="Status">${emailBadge(m.status)}${m.provider && m.provider !== 'none' ? `<div class="small muted">${esc(m.provider)}</div>` : ''}</td>
        <td data-label="Details" class="small" style="max-width:380px">${m.error ? `<span style="color:#b42318">${esc(m.error)}</span>` : esc(m.subject || '')}</td></tr>`).join('')}
      </tbody></table></div>`
      : `<div class="empty"><div class="ill">${icons.mail}</div><h3>No emails yet</h3><p>Every reminder email attempt is logged here with its provider status.</p></div>`;
  }
}

export function render(el) {
  root = el;
  el.innerHTML = `<p class="page-intro">A record of everything that happened to your reminders. “Accepted” means the email provider took the message; “Delivered” appears only when the provider confirms it.</p>
    <div class="card"><div class="toolbar">
      <div class="seg"><button data-tab="events" class="${tab === 'events' ? 'active' : ''}">Activity</button><button data-tab="emails" class="${tab === 'emails' ? 'active' : ''}">Email log</button></div>
      <label class="search"><span class="sr-only">Search</span>${icons.search}<input class="input" type="search" data-q placeholder="Search activity…"></label>
      <select class="input" data-type ${tab === 'events' ? '' : 'hidden'} aria-label="Event type">${TYPES.map(([k, l]) => `<option value="${k}" ${k === type ? 'selected' : ''}>${l}</option>`).join('')}</select>
      <button class="btn" data-reload>${icons.refresh}Refresh</button></div>
      <div data-list><div class="empty">Loading…</div></div></div>`;
  el.querySelector('[data-q]').addEventListener('input', (e) => { q = e.target.value; draw(); });
  el.querySelector('[data-type]').addEventListener('change', (e) => { type = e.target.value; load(); });
  el.addEventListener('click', (e) => {
    const t = e.target.closest('[data-tab]');
    if (t) {
      tab = t.dataset.tab;
      el.querySelectorAll('[data-tab]').forEach((b) => b.classList.toggle('active', b === t));
      el.querySelector('[data-type]').hidden = tab !== 'events';
      return load();
    }
    if (e.target.closest('[data-reload]')) return load();
    const task = e.target.closest('[data-task]');
    if (task) { e.preventDefault(); openDrawer(task.dataset.task); }
  });
  load();
}

export const update = () => { /* activity refreshes on demand to avoid jumping while reading */ };
