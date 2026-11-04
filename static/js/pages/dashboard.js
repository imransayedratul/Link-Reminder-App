import { api } from '../api.js';
import { openBulk, openTaskForm } from '../forms.js';
import { setSettings, store, upsertTask } from '../store.js';
import { TaskTable } from '../taskTable.js';
import { esc, formData, icons, localParts, PLATFORM_LABEL, PLATFORM_ORDER, showFieldErrors, toast, toastError, withBusy } from '../ui.js';

const table = new TaskTable({ id: 'dashboard', title: 'Task management', defaults: { status: 'open' } });
let root;

export function banners() {
  const out = [];
  const e = store.email;
  if (e && !e.configured) {
    out.push(`<div class="banner danger">${icons.alert}<div class="grow"><strong>Email delivery is not configured.</strong>
      Reminders are tracked here, but no emails can be sent until the server's email settings are filled in.
      ${e.issues.map((i) => `<div class="small">• ${esc(i)}</div>`).join('')}</div><a class="btn sm" href="#/settings">Open settings</a></div>`);
  }
  if (store.settings && !store.settings.notification_email) {
    out.push(`<div class="banner">${icons.mail}<div class="grow"><strong>Add your notification email.</strong> Set a default address so reminders know where to go.</div><a class="btn sm" href="#/settings">Set email</a></div>`);
  }
  if (store.globalPaused) {
    out.push(`<div class="banner">${icons.pause}<div class="grow"><strong>All reminders are paused.</strong> Tasks are still tracked, but no reminder emails go out.</div><button class="btn sm primary" data-resume-all>Resume all reminders</button></div>`);
  }
  if (store.scheduler && !store.scheduler.active) {
    out.push(`<div class="banner danger">${icons.alert}<div class="grow"><strong>The reminder scheduler isn't running.</strong> Start the server with <span class="mono">python run.py</span> (or run the scheduler worker).</div></div>`);
  }
  return out.join('');
}

export async function resumeAll(btn) {
  await withBusy(btn, async () => {
    try {
      const r = await api('/settings/pause-all', { method: 'POST', body: { paused: false } });
      setSettings(r.settings);
      toast('All reminders resumed.');
    } catch (err) { toastError(err); }
  });
}

function stats() {
  const s = store.summary || {};
  const card = (key, label, value, sub, accent, extra = '') =>
    `<button class="stat ${extra}" data-stat="${key}" style="--accent:${accent}"><div class="k">${label}</div><div class="v">${value ?? 0}</div><div class="s">${sub}</div></button>`;
  return `<div class="stats">
    ${card('total', 'Total scheduled tasks', s.total, `${s.upcoming || 0} upcoming`, '#4f46e5')}
    ${card('pending', 'Pending links', s.pending, 'post time passed, not confirmed', '#f59e0b')}
    ${card('overdue', 'Overdue tasks', s.overdue, s.overdue ? 'need your attention now' : 'nothing overdue', '#dc2626', s.overdue ? 'overdue-hot' : '')}
    ${card('completed', 'Completed', s.completed, 'links confirmed', '#059669')}
    ${card('today', 'Due today', s.due_today, `${s.due_today_open || 0} still open`, '#2563eb')}</div>`;
}

function socialCard() {
  const s = store.summary || {};
  const accts = store.socialAccounts || [];
  const bad = accts.filter((a) => a.status !== 'connected');
  const stat = (key, label, value, color = '') =>
    `<button class="stat" data-comment="${key}" style="--accent:${color || 'var(--primary)'};padding:10px 12px;box-shadow:none"><div class="k">${label}</div><div class="v" style="font-size:22px">${value || 0}</div></button>`;
  return `<div class="card-head"><h2>Social Media Connections</h2>
      <span class="sub">${accts.length ? `${accts.length - bad.length} of ${accts.length} accounts connected` : 'No accounts connected — automatic first comments are off'}</span>
      <a class="btn sm" style="margin-left:auto" href="#/connections">${icons.link}Manage connections</a></div>
    ${bad.length ? `<div class="banner danger" style="margin:12px 18px 0">${icons.alert}<div class="grow small"><strong>Needs attention:</strong> ${bad.map((a) => `${esc(a.name)} (${a.status})`).join(', ')}. Reconnect on the Connections page.</div></div>` : ''}
    <div class="social-stats">
      ${stat('detect', 'Posts awaiting detection', s.awaiting_detection, '#2563eb')}
      ${stat('approval', 'Needs your confirmation', s.awaiting_approval, '#7c3aed')}
      ${stat('published', 'Links successfully added', s.comments_published, '#059669')}
      ${stat('failed', `Failed attempts${s.comments_retrying ? ` (+${s.comments_retrying} retrying)` : ''}`, s.comments_failed, '#dc2626')}
    </div>`;
}

function quickAdd() {
  if (!store.profiles.length) {
    return `<div class="card-body row between"><div><strong>Quick add</strong> <span class="muted">— add your social profiles once, then create reminders in seconds.</span></div>
      <a class="btn sm" href="#/profiles">${icons.users}Add profiles</a></div>`;
  }
  const t = localParts(new Date(Date.now() + 3600000));
  const groups = PLATFORM_ORDER.map((pf) => {
    const ps = store.profiles.filter((p) => p.platform === pf);
    return ps.length ? `<optgroup label="${PLATFORM_LABEL[pf]}">${ps.map((p) => `<option value="${p.id}">${esc(p.name)}</option>`).join('')}</optgroup>` : '';
  }).join('');
  return `<form class="quick-add" novalidate>
    <div class="field qa-title"><input class="input" name="title" placeholder="Quick add: task title" aria-label="Task title"></div>
    <div class="field"><select class="input" name="profile_id" aria-label="Profile">${groups}</select></div>
    <div class="field"><input class="input" type="date" name="post_date" value="${t.date}" aria-label="Post date"></div>
    <div class="field"><input class="input" type="time" name="post_time" value="${t.time.slice(0, 3)}00" aria-label="Post time"></div>
    <div class="field qa-link"><input class="input mono" name="link_url" placeholder="Link to add, https://…" aria-label="Link to add"></div>
    <button class="btn primary qa-btn" type="submit">${icons.zap}Add</button></form>`;
}

export function render(el) {
  root = el;
  el.innerHTML = `<div data-banners></div><div data-stats></div>
    <div class="card" style="margin-bottom:18px" data-social></div>
    <div class="card" style="margin-bottom:18px" data-quick></div><div data-table></div>`;
  table.mount(el.querySelector('[data-table]'));
  el.addEventListener('click', (e) => {
    const st = e.target.closest('[data-stat]');
    if (st) {
      const map = {
        total: { status: 'all' }, pending: { status: 'pending' }, overdue: { status: 'all', overdue: true },
        completed: { status: 'completed' }, today: { status: 'all', due: 'today' },
      };
      table.setFilters(map[st.dataset.stat]);
      el.querySelectorAll('.stat').forEach((x) => x.classList.toggle('active', x === st));
      el.querySelector('[data-table]').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    const c = e.target.closest('[data-comment]');
    if (c) {
      table.setFilters({ status: 'all', comment: c.dataset.comment });
      el.querySelector('[data-table]').scrollIntoView({ behavior: 'smooth', block: 'start' });
    }
    const r = e.target.closest('[data-resume-all]');
    if (r) resumeAll(r);
  });
  el.addEventListener('submit', async (e) => {
    const form = e.target.closest('.quick-add');
    if (!form) return;
    e.preventDefault();
    const d = formData(form);
    const p = store.profiles.find((x) => x.id === +d.profile_id);
    await withBusy(form.querySelector('button'), async () => {
      try {
        const r = await api('/tasks', { method: 'POST', body: { ...d, platform: p?.platform } });
        upsertTask(r.task);
        form.querySelector('[name=title]').value = '';
        form.querySelector('[name=link_url]').value = '';
        showFieldErrors(form, {});
        toast(`Reminder created for ${r.task.platform_label} · ${r.task.profile_name}.`);
      } catch (err) {
        if (err.data?.fields) {
          const f = err.data.fields;
          const shown = ['title', 'post_date', 'post_time', 'link_url', 'profile_id'].filter((k) => f[k]);
          showFieldErrors(form, Object.fromEntries(shown.map((k) => [k, f[k]])));
          const rest = Object.entries(f).filter(([k]) => !shown.includes(k)).map(([, v]) => v);
          toast(rest[0] || err.message, 'error');
        } else toastError(err);
      }
    });
  });
  update();
}

export function update() {
  if (!root) return;
  root.querySelector('[data-banners]').innerHTML = banners();
  root.querySelector('[data-stats]').innerHTML = stats();
  root.querySelector('[data-social]').innerHTML = socialCard();
  const q = root.querySelector('[data-quick]');
  if (!q.contains(document.activeElement) && q.dataset.profiles !== String(store.profiles.length)) {
    q.innerHTML = quickAdd();
    q.dataset.profiles = store.profiles.length;
  }
  table.update();
}

export const headerActions = () => `<button class="btn hide-sm" data-bulk>${icons.layers}Bulk add</button>`;
export { openBulk, openTaskForm };
