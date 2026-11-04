// Reusable task table with search, filters and sorting. Used by Dashboard and All Reminders.
import { confirmComplete, copyLink, openDrawer, openPost, taskMenu } from './actions.js';
import { openTaskForm } from './forms.js';
import { store } from './store.js';
import {
  commentBadge, dateKey, esc, fmtDate, fmtDateTime, fmtTime, icons, lateText, PLATFORM_LABEL, pfIcon, relTime, shortUrl, statusBadge,
  todayKey,
} from './ui.js';


const STATUS_FILTERS = [
  ['open', 'All open tasks'], ['pending', 'Awaiting link (incl. overdue)'], ['scheduled', 'Scheduled'], ['awaiting', 'Awaiting Link Addition'],
  ['overdue', 'Overdue'], ['snoozed', 'Snoozed'], ['completed', 'Completed'], ['cancelled', 'Cancelled'], ['all', 'All statuses'],
];
const DUE_FILTERS = [['', 'Any date'], ['today', 'Today'], ['tomorrow', 'Tomorrow'], ['next7', 'Next 7 days'], ['past', 'Before today'], ['custom', 'Specific date…']];
const COMMENT_FILTERS = {
  detect: ['Auto comment: awaiting detection', (t) => t.state === 'active' && ['waiting_post', 'post_needed'].includes(t.comment_status)],
  approval: ['Auto comment: needs your confirmation', (t) => t.state === 'active' && ['awaiting_approval', 'needs_selection'].includes(t.comment_status)],
  published: ['Auto comment: link successfully added', (t) => t.comment_status === 'published'],
  failed: ['Auto comment: failed / retrying', (t) => t.state === 'active' && ['failed', 'retry_scheduled'].includes(t.comment_status)],
};
const STATUS_RANK = { overdue: 0, awaiting: 1, snoozed: 2, scheduled: 3, completed: 4, cancelled: 5 };

function addDays(key, n) {
  const d = new Date(key + 'T12:00:00Z');
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

export class TaskTable {
  constructor({ id, defaults = {}, title = 'Tasks' }) {
    this.id = id;
    this.title = title;
    this.f = { q: '', platform: '', profile: '', status: 'open', due: '', date: '', overdue: false, comment: '', sort: 'smart', dir: 1, ...defaults };
    try { Object.assign(this.f, JSON.parse(localStorage.getItem(`lr.filters.${id}`) || '{}'), { q: '' }); } catch { /* storage unavailable */ }
  }

  save() { try { localStorage.setItem(`lr.filters.${this.id}`, JSON.stringify({ ...this.f, q: '' })); } catch { /* ignore */ } }

  setFilters(patch) {
    Object.assign(this.f, { platform: '', profile: '', status: 'all', due: '', date: '', overdue: false, comment: '' }, patch);
    this.save();
    this.syncControls();
    this.renderRows();
  }

  mount(el) {
    this.el = el;
    el.innerHTML = `<div class="card">
      <div class="card-head"><h2>${esc(this.title)}</h2><span class="sub" data-count></span></div>
      <div class="toolbar">
        <label class="search"><span class="sr-only">Search</span>${icons.search}<input class="input" type="search" data-f="q" placeholder="Search title, profile or URL…"></label>
        <select class="input" data-f="platform" aria-label="Platform"><option value="">All platforms</option>${Object.entries(PLATFORM_LABEL).map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>
        <select class="input" data-f="profile" aria-label="Profile"></select>
        <select class="input" data-f="status" aria-label="Status">${STATUS_FILTERS.map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>
        <select class="input" data-f="due" aria-label="Due date">${DUE_FILTERS.map(([k, v]) => `<option value="${k}">${v}</option>`).join('')}</select>
        <input class="input" type="date" data-f="date" aria-label="Date" hidden>
        <button type="button" class="chip-filter" data-overdue>${icons.alert}<span>Overdue only</span></button>
        <select class="input" data-f="sort" aria-label="Sort by">
          <option value="smart">Sort: Needs attention</option><option value="due">Sort: Post time</option><option value="next">Sort: Next reminder</option>
          <option value="platform">Sort: Platform</option><option value="profile">Sort: Profile</option><option value="status">Sort: Status</option></select>
      </div>
      <div class="active-filters" data-active hidden></div>
      <div class="table-wrap" data-body></div></div>`;
    el.addEventListener('input', (e) => {
      const k = e.target.dataset.f;
      if (!k) return;
      this.f[k] = e.target.value;
      if (k === 'sort') this.f.dir = 1;
      if (k !== 'q') this.save();
      this.syncControls();
      this.renderRows();
    });
    el.querySelector('[data-overdue]').onclick = () => { this.f.overdue = !this.f.overdue; this.save(); this.syncControls(); this.renderRows(); };
    el.addEventListener('click', (e) => this.onClick(e));
    this.update();
  }

  update() {
    if (!this.el) return;
    const sel = this.el.querySelector('[data-f=profile]');
    const names = [...new Set([...store.profiles.map((p) => p.name), ...store.tasks.map((t) => t.profile_name)])].sort((a, b) => a.localeCompare(b));
    sel.innerHTML = `<option value="">All profiles</option>${names.map((n) => `<option>${esc(n)}</option>`).join('')}`;
    this.syncControls();
    this.renderRows();
  }

  syncControls() {
    const el = this.el;
    for (const k of ['q', 'platform', 'profile', 'status', 'due', 'date', 'sort']) {
      const c = el.querySelector(`[data-f=${k}]`);
      if (c && c.value !== this.f[k] && document.activeElement !== c) c.value = this.f[k];
    }
    el.querySelector('[data-f=date]').hidden = this.f.due !== 'custom';
    el.querySelector('[data-overdue]').classList.toggle('on', this.f.overdue);
  }

  filtered() {
    const f = this.f;
    const today = todayKey();
    const q = f.q.trim().toLowerCase();
    let list = store.tasks.filter((t) => {
      if (f.platform && t.platform !== f.platform) return false;
      if (f.profile && t.profile_name !== f.profile) return false;
      if (f.overdue && !t.is_overdue) return false;
      if (f.comment && !COMMENT_FILTERS[f.comment][1](t)) return false;
      if (f.status === 'open' && t.state !== 'active') return false;
      if (f.status === 'pending' && !t.is_pending) return false;
      if (!['open', 'pending', 'all'].includes(f.status) && t.status !== f.status) return false;
      if (f.due) {
        const k = dateKey(t.post_at_utc);
        if (f.due === 'today' && k !== today) return false;
        if (f.due === 'tomorrow' && k !== addDays(today, 1)) return false;
        if (f.due === 'next7' && (k < today || k > addDays(today, 6))) return false;
        if (f.due === 'past' && k >= today) return false;
        if (f.due === 'custom' && f.date && k !== f.date) return false;
      }
      if (q && ![t.title, t.profile_name, t.link_url, t.post_url, t.notes, t.platform_label].some((x) => (x || '').toLowerCase().includes(q))) return false;
      return true;
    });
    const by = {
      smart: (a, b) => (STATUS_RANK[a.status] - STATUS_RANK[b.status]) || (a.status === 'completed' || a.status === 'cancelled' ? b.post_at_utc.localeCompare(a.post_at_utc) : a.post_at_utc.localeCompare(b.post_at_utc)),
      due: (a, b) => a.post_at_utc.localeCompare(b.post_at_utc),
      next: (a, b) => (a.next_reminder_utc || '9').localeCompare(b.next_reminder_utc || '9'),
      platform: (a, b) => a.platform.localeCompare(b.platform) || a.post_at_utc.localeCompare(b.post_at_utc),
      profile: (a, b) => a.profile_name.localeCompare(b.profile_name) || a.post_at_utc.localeCompare(b.post_at_utc),
      status: (a, b) => (STATUS_RANK[a.status] - STATUS_RANK[b.status]) || a.post_at_utc.localeCompare(b.post_at_utc),
    }[f.sort] || ((a, b) => 0);
    return list.sort((a, b) => by(a, b) * f.dir);
  }

  th(label, key) {
    if (!key) return `<th>${label}</th>`;
    const on = this.f.sort === key;
    return `<th class="sortable" data-sort="${key}" aria-sort="${on ? (this.f.dir > 0 ? 'ascending' : 'descending') : 'none'}">${label}${on ? `<span class="arrow">${this.f.dir > 0 ? '↑' : '↓'}</span>` : ''}</th>`;
  }

  renderRows() {
    const list = this.filtered();
    const body = this.el.querySelector('[data-body]');
    const total = store.tasks.length;
    this.el.querySelector('[data-count]').textContent = `${list.length} of ${total} task${total === 1 ? '' : 's'}`;
    const chips = [];
    const f = this.f;
    if (f.platform) chips.push(PLATFORM_LABEL[f.platform]);
    if (f.profile) chips.push(f.profile);
    if (f.status !== 'open' && f.status !== 'all') chips.push(STATUS_FILTERS.find(([k]) => k === f.status)[1]);
    if (f.due) chips.push(f.due === 'custom' ? (f.date || 'Specific date') : DUE_FILTERS.find(([k]) => k === f.due)[1]);
    if (f.overdue) chips.push('Overdue only');
    if (f.comment) chips.push(COMMENT_FILTERS[f.comment][0]);
    if (f.q) chips.push(`“${f.q}”`);
    const act = this.el.querySelector('[data-active]');
    act.hidden = !chips.length;
    act.innerHTML = chips.length ? `Filtered by: ${chips.map((c) => `<span class="badge plain">${esc(c)}</span>`).join(' ')} <button class="btn ghost sm" data-clear>Clear filters</button>` : '';

    if (!list.length) {
      const none = !store.tasks.length;
      body.innerHTML = `<div class="empty"><div class="ill">${none ? icons.bell : icons.search}</div>
        <h3>${none ? 'No reminders yet' : 'No tasks match these filters'}</h3>
        <p>${none ? 'Create your first link reminder and you’ll be emailed when it’s time to add the link.' : 'Try clearing filters or searching for something else.'}</p>
        ${none ? `<button class="btn primary" data-new>${icons.plus}Create Reminder</button>` : '<button class="btn" data-clear>Clear filters</button>'}</div>`;
      return;
    }
    body.innerHTML = `<table class="tasks"><thead><tr>
      ${this.th('Task · Status', 'status')}${this.th('Platform · Profile', 'profile')}${this.th('Scheduled post', 'due')}
      ${this.th('Link to add · Post', null)}${this.th('Reminders · Next', 'next')}<th style="text-align:right">Actions</th>
      </tr></thead><tbody>${list.map((t) => this.row(t)).join('')}</tbody></table>`;
  }

  row(t) {
    const tz = store.settings.timezone;
    const open = t.state === 'active';
    const rowCls = t.is_overdue ? 'row-overdue' : t.status === 'awaiting' ? 'row-awaiting' : open ? '' : 'row-done';
    const otherTz = t.timezone !== tz ? `<div class="small muted">${esc(t.post_local_time)} ${esc(t.timezone)}</div>` : '';
    return `<tr class="${rowCls}" data-id="${t.id}">
      <td class="c-title" data-label="Task"><button class="task-title" data-a="view">${esc(t.title)}</button>
        ${t.notes ? `<div class="small muted truncate" style="max-width:240px">${esc(t.notes)}</div>` : ''}
        <div class="row" style="gap:6px;margin-top:5px">${statusBadge(t.status)}${t.status === 'snoozed' && t.is_overdue ? '<span class="late">overdue</span>' : ''}
        ${t.recurrence !== 'none' ? `<span class="small muted">↻ ${t.recurrence === 'daily' ? 'Daily' : 'Weekly'}</span>` : ''}</div></td>
      <td data-label="Platform · Profile"><span class="platform" style="white-space:normal">${pfIcon(t.platform)}<span>${esc(t.profile_name)}</span></span>
        <div class="small muted">${esc(t.platform_label)}${t.profile_paused ? ' · profile paused' : ''}</div></td>
      <td data-label="Scheduled post" class="when"><span class="d">${fmtDate(t.post_at_utc, tz)}</span><div>${fmtTime(t.post_at_utc, tz)}</div>${otherTz}
        ${t.is_pending && open ? `<div class="late">${t.is_overdue ? lateText(t.minutes_late) : 'live ' + relTime(t.post_at_utc)}</div>` : ''}</td>
      <td class="c-link" data-label="Link to add"><div class="link-cell"><a href="${esc(t.link_url)}" target="_blank" rel="noopener" title="${esc(t.link_url)}">${esc(shortUrl(t.link_url))}</a>
        <button class="icon-btn" data-a="copy" title="Copy link" aria-label="Copy link">${icons.copy}</button></div>
        <div class="small">${t.post_url || t.detected_post_url ? `<a href="#" data-a="post">${icons.external.replace('<svg', '<svg width="12" height="12" style="vertical-align:-1px"')} Open published post</a>` : '<span class="muted">No post URL yet</span>'}</div>
        ${t.auto_comment ? `<div style="margin-top:5px">${commentBadge(t.comment_status)}</div>
          <div class="small muted">via ${esc(t.social_account_name || 'removed account')}${t.comment_status === 'published'
            ? ` · added ${fmtDateTime(t.comment_published_at, tz)} · ID <span class="mono">${esc(t.comment_id)}</span>`
            : t.comment_status === 'retry_scheduled' ? ` · next retry ${relTime(t.comment_next_check)}`
              : t.last_attempt_at ? ` · last attempt ${fmtDateTime(t.last_attempt_at, tz)}` : ''}</div>` : ''}</td>
      <td data-label="Reminders"><span class="small nowrap">${esc(t.reminder_status_label)} · ${t.interval_min} min</span>
        <div class="small muted">${t.next_reminder_utc ? `Next ${fmtDateTime(t.next_reminder_utc, tz)} · ${relTime(t.next_reminder_utc)}` : '—'}</div>
        ${open && ['failed', 'bounced'].includes(t.last_email_status) ? `<div class="late" title="${esc(t.last_email_error || '')}">${icons.alert.replace('<svg', '<svg width="12" height="12" style="vertical-align:-1px"')} Last email ${t.last_email_status}</div>` : ''}</td>
      <td class="c-actions" data-label=""><div class="actions">
        ${open ? `<button class="btn sm success" data-a="complete">${icons.check}Mark as Completed</button>` : t.completed_at ? `<span class="small muted nowrap">Done ${fmtDateTime(t.completed_at, tz)}</span>` : ''}
        <button class="icon-btn bordered" data-a="more" aria-label="More actions for ${esc(t.title)}">${icons.more}</button></div></td></tr>`;
  }

  onClick(e) {
    if (e.target.closest('[data-clear]')) {
      this.setFilters({ status: 'open', q: '' });
      const q = this.el.querySelector('[data-f=q]');
      q.value = '';
      return;
    }
    if (e.target.closest('[data-new]')) return openTaskForm();
    const th = e.target.closest('[data-sort]');
    if (th) {
      if (this.f.sort === th.dataset.sort) this.f.dir *= -1; else { this.f.sort = th.dataset.sort; this.f.dir = 1; }
      this.save(); this.syncControls(); this.renderRows();
      return;
    }
    const b = e.target.closest('[data-a]');
    if (!b) return;
    if (b.tagName === 'A') e.preventDefault();
    const t = store.tasks.find((x) => x.id === +b.closest('tr').dataset.id);
    if (!t) return;
    ({
      view: () => openDrawer(t.id), copy: () => copyLink(t), post: () => openPost(t),
      complete: () => confirmComplete(t), more: () => taskMenu(b, t),
    })[b.dataset.a]?.();
  }
}
