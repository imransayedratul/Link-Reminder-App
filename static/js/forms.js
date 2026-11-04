// Create / edit / duplicate reminder, snooze, bulk add and profile forms.
import { api } from './api.js';
import { setProfiles, store, upsertTask, refresh } from './store.js';
import {
  esc, formData, icons, localParts, modal, PLATFORM_LABEL, PLATFORM_ORDER, pfIcon, showFieldErrors, toast, toastError, userTz, withBusy,
} from './ui.js';

const PLATFORMS = PLATFORM_ORDER;

function addMinutesLocal(date, time, mins) {
  if (!date || !time) return null;
  const [y, m, d] = date.split('-').map(Number);
  const [hh, mm] = time.split(':').map(Number);
  const t = new Date(Date.UTC(y, m - 1, d, hh, mm) + mins * 60000);
  const p = (n) => String(n).padStart(2, '0');
  return { date: `${t.getUTCFullYear()}-${p(t.getUTCMonth() + 1)}-${p(t.getUTCDate())}`, time: `${p(t.getUTCHours())}:${p(t.getUTCMinutes())}` };
}

export function profileOptions(platform, selectedId) {
  const list = store.profiles.filter((p) => p.platform === platform);
  return list.map((p) => `<option value="${p.id}" ${+selectedId === p.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')
    + `<option value="__custom" ${selectedId === '__custom' ? 'selected' : ''}>＋ Type a custom profile name…</option>`;
}

export function tzOptions(selected) {
  return store.timezones.map((z) => `<option ${z === selected ? 'selected' : ''}>${esc(z)}</option>`).join('');
}

const intervalSeg = (name, value) => `<div class="seg" role="radiogroup">${store.intervals.map((n) =>
  `<button type="button" role="radio" aria-checked="${+value === n}" data-seg="${name}" data-v="${n}" class="${+value === n ? 'active' : ''}">${n} min</button>`).join('')}
  <input type="hidden" name="${name}" value="${value}"></div>`;

function wireSegs(root) {
  root.addEventListener('click', (e) => {
    const b = e.target.closest('[data-seg]');
    if (!b) return;
    const group = b.parentElement;
    group.querySelectorAll('button').forEach((x) => { x.classList.toggle('active', x === b); x.setAttribute('aria-checked', x === b); });
    group.querySelector(`input[name="${b.dataset.seg}"]`).value = b.dataset.v;
    group.querySelector('input').dispatchEvent(new Event('change', { bubbles: true }));
  });
}

/**
 * mode: 'create' | 'edit' | 'duplicate'.  preset: optional starting values (e.g. date from calendar).
 */
export function openTaskForm({ task = null, mode = 'create', preset = {} } = {}) {
  const s = store.settings;
  const now = localParts(new Date(Date.now() + 60 * 60000), s.timezone);
  const src = task || {};
  const v = {
    title: src.title || '',
    platform: src.platform || preset.platform || 'linkedin',
    profile_id: src.profile_id || (src.profile_name ? '__custom' : preset.profile_id || ''),
    profile_name: src.profile_id ? '' : (src.profile_name || ''),
    post_date: src.post_local_date || preset.date || now.date,
    post_time: src.post_local_time || preset.time || now.time.replace(/:\d\d$/, ':00'),
    timezone: src.timezone || s.timezone,
    link_url: src.link_url || '',
    post_url: mode === 'duplicate' ? '' : (src.post_url || ''),
    reminder_start_date: src.reminder_start_local_date || '',
    reminder_start_time: src.reminder_start_local_time || '',
    interval_min: src.interval_min || s.default_interval,
    notify_email: src.notify_email || '',
    notes: src.notes || '',
    recurrence: src.recurrence || 'none',
    auto_comment: !!src.auto_comment,
    social_account_id: src.social_account_id || '',
    auto_mode: src.auto_mode || 'approval',
    detect_before_min: src.detect_before_min ?? 10,
    detect_after_min: src.detect_after_min ?? 30,
  };
  if (!task && !v.profile_id) {
    const first = store.profiles.find((p) => p.platform === v.platform);
    v.profile_id = first ? first.id : '__custom';
  }
  const auto = addMinutesLocal(v.post_date, v.post_time, s.default_start_offset);
  let startTouched = !!task && !(auto && auto.date === v.reminder_start_date && auto.time === v.reminder_start_time);
  if (!v.reminder_start_date && auto) Object.assign(v, { reminder_start_date: auto.date, reminder_start_time: auto.time });

  const titles = { create: 'Create Reminder', edit: 'Edit Reminder', duplicate: 'Duplicate Reminder' };
  const subs = {
    create: 'You will be emailed when it is time to add the link, and every interval until you confirm.',
    edit: 'Changes apply to future reminders right away.',
    duplicate: 'Copy of an existing reminder — change the profile, date or link as needed.',
  };
  const offsetText = s.default_start_offset ? `${s.default_start_offset} min after the post time` : 'at the post time';
  const m = modal({
    title: titles[mode],
    subtitle: subs[mode],
    size: 'wide',
    body: `<form class="stack" novalidate id="task-form">
      <div class="field"><label for="f-title">Task title <span class="req">*</span></label>
        <input class="input" id="f-title" name="title" maxlength="200" value="${esc(v.title)}" placeholder="e.g. Case study launch — blog link" autofocus></div>

      <div class="field" data-field="platform"><span class="label">Platform <span class="req">*</span></span>
        <div class="seg" id="pf-seg" style="flex-wrap:wrap">${PLATFORMS.map((p) => `<button type="button" data-pf="${p}" class="${v.platform === p ? 'active' : ''}">${pfIcon(p)} ${PLATFORM_LABEL[p]}</button>`).join('')}</div>
        <input type="hidden" name="platform" value="${v.platform}"></div>
      <div>
        <div class="field"><label for="f-profile">Account / profile <span class="req">*</span></label>
          <select class="input" id="f-profile" name="profile_id">${profileOptions(v.platform, v.profile_id)}</select>
          <div id="custom-profile" ${v.profile_id === '__custom' ? '' : 'hidden'} class="stack" style="gap:6px;margin-top:4px">
            <input class="input" name="profile_name" maxlength="120" placeholder="Profile or page name" value="${esc(v.profile_name)}">
            <label class="check small"><input type="checkbox" name="save_profile" checked> Save as a profile for next time</label>
          </div></div>
      </div>

      <div class="grid-3">
        <div class="field"><label for="f-date">Scheduled post date <span class="req">*</span></label>
          <input class="input" type="date" id="f-date" name="post_date" value="${v.post_date}"></div>
        <div class="field"><label for="f-time">Scheduled post time <span class="req">*</span></label>
          <input class="input" type="time" id="f-time" name="post_time" value="${v.post_time}"></div>
        <div class="field"><label for="f-tz">Time zone</label>
          <select class="input" id="f-tz" name="timezone">${tzOptions(v.timezone)}</select></div>
      </div>

      <div class="field"><label for="f-link">Link to add in the comment <span class="req">*</span></label>
        <input class="input mono" type="url" id="f-link" name="link_url" value="${esc(v.link_url)}" placeholder="https://"></div>
      <div class="field"><label for="f-post">Published post URL <span class="muted">(optional)</span></label>
        <input class="input mono" type="url" id="f-post" name="post_url" value="${esc(v.post_url)}" placeholder="Add it now or after the post goes live">
        <span class="hint">Lets you jump straight to the post from the dashboard and the email. With automatic commenting, this identifies the post exactly.</span></div>

      <div class="section-title">Automatic first comment</div>
      <div class="auto-box" id="auto-box" data-on="${v.auto_comment ? 1 : 0}">
        <label class="check"><input type="checkbox" name="auto_comment" ${v.auto_comment ? 'checked' : ''}> <strong>Automatically add link as the first comment</strong></label>
        <div id="auto-fields" class="grid-2" ${v.auto_comment ? '' : 'hidden'}>
          <div class="field"><label for="f-acc">Connected account</label>
            <select class="input" id="f-acc" name="social_account_id"></select><span class="hint" id="acc-hint"></span></div>
          <div class="field" data-field="auto_mode"><span class="label">When the post is found</span>
            <label class="check"><input type="radio" name="auto_mode" value="approval" ${v.auto_mode !== 'auto' ? 'checked' : ''}> Manual approval — email me to approve first</label>
            <label class="check"><input type="radio" name="auto_mode" value="auto" ${v.auto_mode === 'auto' ? 'checked' : ''}> Automatic publishing — comment as soon as it's found</label>
            <span class="hint">Automatic only publishes on a certain match: exactly one post in the window. Otherwise you’ll be asked to choose.</span></div>
          <div class="field span-2" data-field="detect_after_min"><span class="label">Detection window</span>
            <div class="row" style="gap:6px">Start watching
              <input class="input" type="number" name="detect_before_min" min="0" max="120" value="${v.detect_before_min}" style="width:76px" aria-label="Minutes before">
              min before and keep watching
              <input class="input" type="number" name="detect_after_min" min="5" max="720" value="${v.detect_after_min}" style="width:76px" aria-label="Minutes after">
              min after the scheduled time.</div>
            <span class="hint" id="window-hint"></span></div>
        </div>
        <div class="hint" id="auto-empty" hidden></div>
        <div class="hint">Reminder emails continue as a safety net until the comment is confirmed published.</div>
      </div>

      <div class="section-title">Reminders</div>
      <div class="grid-2">
        <div class="field" data-field="reminder_start_time"><label for="f-rsd">Reminder start time</label>
          <div class="input-group"><input class="input" type="date" id="f-rsd" name="reminder_start_date" value="${v.reminder_start_date}">
          <input class="input" type="time" name="reminder_start_time" value="${v.reminder_start_time}" aria-label="Reminder start time"></div>
          <span class="hint" id="start-hint">${startTouched ? 'Custom start time.' : `Follows the post time (${offsetText}).`}</span></div>
        <div class="field" data-field="interval_min"><span class="label">Reminder frequency</span>${intervalSeg('interval_min', v.interval_min)}
          <span class="hint">Repeats until you mark it completed, snooze or cancel.</span></div>
      </div>
      <div class="grid-2">
        <div class="field"><label for="f-email">Notification email</label>
          <input class="input" type="email" id="f-email" name="notify_email" value="${esc(v.notify_email)}" placeholder="${esc(s.notification_email || 'you@agency.com')}">
          <span class="hint">${s.notification_email ? `Leave empty to use your default (${esc(s.notification_email)}).` : 'No default email set in Settings yet.'}</span></div>
        <div class="field"><label for="f-rec">Repeat</label>
          <select class="input" id="f-rec" name="recurrence">
            ${[['none', 'Does not repeat'], ['daily', 'Every day'], ['weekly', 'Every week']].map(([k, l]) => `<option value="${k}" ${v.recurrence === k ? 'selected' : ''}>${l}</option>`).join('')}
          </select><span class="hint">Creates the next reminder automatically once this post time passes.</span></div>
      </div>
      <div class="field"><label for="f-notes">Additional notes</label>
        <textarea class="input" id="f-notes" name="notes" maxlength="2000" placeholder="Anything to remember, e.g. tag the client in the comment">${esc(v.notes)}</textarea></div>
    </form>`,
    footer: `<button class="btn" data-close>Cancel</button><button class="btn primary" id="save-task">${icons.check}${mode === 'edit' ? 'Save changes' : 'Create Reminder'}</button>`,
  });
  const form = m.el.querySelector('form');
  wireSegs(form);
  const sel = form.querySelector('[name=profile_id]');
  const custom = form.querySelector('#custom-profile');
  form.querySelector('#pf-seg').addEventListener('click', (e) => {
    const b = e.target.closest('[data-pf]');
    if (!b) return;
    form.querySelectorAll('[data-pf]').forEach((x) => x.classList.toggle('active', x === b));
    form.platform.value = b.dataset.pf;
    const first = store.profiles.find((p) => p.platform === b.dataset.pf);
    sel.innerHTML = profileOptions(b.dataset.pf, first ? first.id : '__custom');
    custom.hidden = sel.value !== '__custom';
    syncAccounts();
  });

  // Automatic first comment: only connected accounts for the chosen platform are offered.
  const autoBox = form.querySelector('#auto-box');
  const autoCb = form.querySelector('[name=auto_comment]');
  const accSel = form.querySelector('[name=social_account_id]');
  function syncAccounts() {
    const pf = form.querySelector('[name=platform]').value;
    const list = store.socialAccounts.filter((a) => a.platform === pf && a.status === 'connected');
    const keep = accSel.value || v.social_account_id;
    accSel.innerHTML = list.map((a) => `<option value="${a.id}" ${+keep === a.id ? 'selected' : ''}>${esc(a.name)} · ${esc(a.kind_label)}</option>`).join('');
    const empty = form.querySelector('#auto-empty');
    empty.hidden = !!list.length;
    empty.innerHTML = list.length ? '' : `No connected ${PLATFORM_LABEL[pf]} account yet. <a href="#/connections">Connect one on the Connections page</a> to use this.`;
    autoCb.disabled = !list.length;
    if (!list.length) autoCb.checked = false;
    const acc = list.find((a) => a.id === +accSel.value);
    form.querySelector('#acc-hint').textContent = acc && !acc.can_detect
      ? 'This account type can’t be searched via the API — paste the post URL above (or later) so the comment can be placed.'
      : 'The app finds the post published around the scheduled time.';
    form.querySelector('#auto-fields').hidden = !autoCb.checked;
    autoBox.dataset.on = autoCb.checked ? 1 : 0;
    syncWindow();
  }
  // Show the actual clock times of the detection window, e.g. "Watching 9:50 AM → 10:30 AM".
  function syncWindow() {
    const before = +form.querySelector('[name=detect_before_min]').value || 0;
    const after = +form.querySelector('[name=detect_after_min]').value || 0;
    const fmt = (d, t, m) => { const x = addMinutesLocal(d, t, m); if (!x) return '—'; const [h, mm] = x.time.split(':').map(Number); return `${(h % 12) || 12}:${String(mm).padStart(2, '0')} ${h < 12 ? 'AM' : 'PM'}`; };
    const d = form.post_date.value, t = form.post_time.value;
    form.querySelector('#window-hint').textContent = d && t
      ? `Watching ${fmt(d, t, -before)} → ${fmt(d, t, after)}. If no post appears, you’ll get an email and the task stays open.` : '';
  }
  autoCb.addEventListener('change', syncAccounts);
  accSel.addEventListener('change', syncAccounts);
  form.querySelectorAll('[name=detect_before_min],[name=detect_after_min],[name=post_date],[name=post_time]')
    .forEach((el) => el.addEventListener('input', syncWindow));
  syncAccounts();
  sel.addEventListener('change', () => { custom.hidden = sel.value !== '__custom'; if (!custom.hidden) custom.querySelector('input').focus(); });

  const syncStart = () => {
    if (startTouched) return;
    const a = addMinutesLocal(form.post_date.value, form.post_time.value, s.default_start_offset);
    if (a) { form.reminder_start_date.value = a.date; form.reminder_start_time.value = a.time; }
  };
  form.post_date.addEventListener('change', syncStart);
  form.post_time.addEventListener('change', syncStart);
  const touch = () => { startTouched = true; form.querySelector('#start-hint').textContent = 'Custom start time.'; };
  form.reminder_start_date.addEventListener('change', touch);
  form.reminder_start_time.addEventListener('change', touch);

  const save = m.el.querySelector('#save-task');
  const submit = () => withBusy(save, async () => {
    const d = formData(form);
    if (d.profile_id === '__custom') d.profile_id = null; else d.profile_name = '';
    if (mode === 'duplicate') d.duplicated_from = task.id;
    if (!d.auto_comment) delete d.social_account_id;
    try {
      const r = mode === 'edit' ? await api(`/tasks/${task.id}`, { method: 'PUT', body: d }) : await api('/tasks', { method: 'POST', body: d });
      if (d.save_profile && !d.profile_id) store.profiles = (await api('/profiles')).profiles;
      m.close();
      upsertTask(r.task);
      toast(mode === 'edit' ? 'Changes saved.' : `Reminder created for ${r.task.platform_label} · ${r.task.profile_name}.`);
    } catch (err) {
      if (err.data?.fields) {
        if (err.data.fields.profile_name && !err.data.fields.profile_id) err.data.fields.profile_id = err.data.fields.profile_name;
        showFieldErrors(form, err.data.fields);
        toast(err.message, 'error');
      } else toastError(err);
    }
  });
  save.onclick = submit;
  form.addEventListener('submit', (e) => { e.preventDefault(); submit(); });
}

export function openSnooze(task) {
  const def = store.settings.default_snooze;
  const opts = [[30, '30 minutes'], [60, '1 hour'], [120, '2 hours'], [240, '4 hours']];
  if (!opts.some(([n]) => n === def)) opts.unshift([def, `${def} minutes (default)`]);
  const tomorrow = localParts(new Date(Date.now() + 86400000), task.timezone).date;
  const m = modal({
    title: 'Snooze reminder',
    subtitle: `Pause emails for “${esc(task.title)}” for a while. The task stays pending.`,
    body: `<div class="stack">
      <div class="grid-2">${opts.map(([n, l]) => `<button class="btn ${n === def ? 'primary' : ''}" data-min="${n}">${icons.clock}${l}</button>`).join('')}</div>
      <div class="section-title">Until a specific time (${esc(task.timezone)})</div>
      <form class="input-group" id="snooze-form">
        <div class="field"><input class="input" type="date" name="until_date" value="${tomorrow}" aria-label="Date"></div>
        <div class="field"><input class="input" type="time" name="until_time" value="09:00" aria-label="Time"></div>
        <button class="btn" style="flex:0 0 auto" type="submit">Snooze until</button>
      </form></div>`,
  });
  const go = async (body, btn) => withBusy(btn, async () => {
    try {
      const r = await api(`/tasks/${task.id}/snooze`, { method: 'POST', body });
      m.close();
      upsertTask(r.task);
      toast(`Snoozed — next reminder ${new Intl.DateTimeFormat('en-GB', { timeZone: userTz(), weekday: 'short', hour: 'numeric', minute: '2-digit', hour12: true }).format(new Date(r.task.snoozed_until_utc))}.`);
    } catch (err) {
      if (err.data?.fields) showFieldErrors(m.el, err.data.fields); else toastError(err);
    }
  });
  m.el.querySelectorAll('[data-min]').forEach((b) => (b.onclick = () => go({ minutes: +b.dataset.min }, b)));
  const f = m.el.querySelector('#snooze-form');
  f.addEventListener('submit', (e) => { e.preventDefault(); go(formData(f), f.querySelector('button')); });
}

export function openProfileForm(profile = null, platform = 'linkedin') {
  const p = profile || { platform };
  const m = modal({
    title: profile ? 'Edit profile' : 'Add social profile',
    subtitle: 'Profiles appear in the reminder form so you don’t have to type names each time.',
    body: `<form class="stack" novalidate>
      <div class="field"><label>Profile / page name <span class="req">*</span></label>
        <input class="input" name="name" maxlength="120" value="${esc(p.name || '')}" placeholder="e.g. Design Monks" autofocus></div>
      <div class="field"><label>Platform <span class="req">*</span></label>
        <select class="input" name="platform">${PLATFORMS.map((x) => `<option value="${x}" ${p.platform === x ? 'selected' : ''}>${PLATFORM_LABEL[x]}</option>`).join('')}</select></div>
      <div class="field"><label>Profile URL <span class="muted">(optional)</span></label>
        <input class="input mono" type="url" name="url" value="${esc(p.url || '')}" placeholder="https://www.linkedin.com/company/…"></div>
      <div class="field"><label>Notes <span class="muted">(optional)</span></label>
        <textarea class="input" name="notes" maxlength="1000">${esc(p.notes || '')}</textarea></div>
    </form>`,
    footer: `<button class="btn" data-close>Cancel</button><button class="btn primary" id="save-profile">${profile ? 'Save changes' : 'Add profile'}</button>`,
  });
  const form = m.el.querySelector('form');
  const btn = m.el.querySelector('#save-profile');
  const submit = () => withBusy(btn, async () => {
    try {
      const r = profile ? await api(`/profiles/${profile.id}`, { method: 'PUT', body: formData(form) })
        : await api('/profiles', { method: 'POST', body: formData(form) });
      m.close();
      setProfiles(r.profiles);
      if (profile) refresh();
      toast(profile ? 'Profile updated.' : 'Profile added.');
    } catch (err) {
      if (err.data?.fields) showFieldErrors(form, err.data.fields); else toastError(err);
    }
  });
  btn.onclick = submit;
  form.addEventListener('submit', (e) => { e.preventDefault(); submit(); });
}

export function openBulk() {
  const s = store.settings;
  if (!store.profiles.length) {
    toast('Add your social profiles first (Social Profiles page) — bulk add picks from them.', 'info', 6000);
    location.hash = '#/profiles';
    return;
  }
  const base = localParts(new Date(Date.now() + 86400000), s.timezone);
  const profOpts = (sel) => PLATFORM_ORDER.map((pf) => {
    const ps = store.profiles.filter((p) => p.platform === pf);
    return ps.length ? `<optgroup label="${PLATFORM_LABEL[pf]}">${ps.map((p) => `<option value="${p.id}" ${+sel === p.id ? 'selected' : ''}>${esc(p.name)}</option>`).join('')}</optgroup>` : '';
  }).join('');
  const rowHtml = (r = {}) => `<tr>
    <td><input class="input" name="title" value="${esc(r.title || '')}" placeholder="Task title"></td>
    <td><select class="input" name="profile_id">${profOpts(r.profile_id)}</select></td>
    <td><input class="input" type="date" name="post_date" value="${r.post_date || base.date}"></td>
    <td><input class="input" type="time" name="post_time" value="${r.post_time || '10:00'}"></td>
    <td><input class="input mono" name="link_url" value="${esc(r.link_url || '')}" placeholder="https://"></td>
    <td class="nowrap"><button class="icon-btn" data-dup title="Duplicate row">${icons.duplicate}</button><button class="icon-btn" data-del title="Remove row">${icons.trash}</button></td></tr>`;
  const m = modal({
    title: 'Bulk add reminders',
    subtitle: 'Plan the week in one go. Each row becomes its own reminder.',
    size: 'xwide',
    body: `<div class="stack">
      <div class="grid-3">
        <div class="field"><label>Time zone</label><select class="input" name="b_tz">${tzOptions(s.timezone)}</select></div>
        <div class="field"><span class="label">Reminder frequency</span>${intervalSeg('b_interval', s.default_interval)}</div>
        <div class="field"><label>Notification email</label><input class="input" type="email" name="b_email" placeholder="${esc(s.notification_email || 'you@agency.com')}"></div>
      </div>
      <div class="table-wrap"><table class="bulk-table"><thead><tr><th style="width:22%">Title</th><th style="width:18%">Profile</th><th>Post date</th><th>Time</th><th style="width:28%">Link to add</th><th></th></tr></thead>
      <tbody>${rowHtml()}${rowHtml()}${rowHtml()}</tbody></table></div>
      <div><button class="btn sm" id="add-row">${icons.plus}Add row</button></div></div>`,
    footer: `<span class="left muted small">Reminders start at each post time.</span><button class="btn" data-close>Cancel</button><button class="btn primary" id="save-bulk">${icons.check}Create reminders</button>`,
  });
  wireSegs(m.el);
  const tbody = m.el.querySelector('tbody');
  m.el.querySelector('#add-row').onclick = () => tbody.insertAdjacentHTML('beforeend', rowHtml());
  tbody.addEventListener('click', (e) => {
    const tr = e.target.closest('tr');
    if (e.target.closest('[data-del]')) { if (tbody.rows.length > 1) tr.remove(); }
    if (e.target.closest('[data-dup]')) {
      const vals = Object.fromEntries([...tr.querySelectorAll('[name]')].map((i) => [i.name, i.value]));
      tr.insertAdjacentHTML('afterend', rowHtml(vals));
    }
  });
  const btn = m.el.querySelector('#save-bulk');
  btn.onclick = () => withBusy(btn, async () => {
    tbody.querySelectorAll('.error').forEach((e) => e.remove());
    tbody.querySelectorAll('.invalid').forEach((e) => e.classList.remove('invalid'));
    const rows = [...tbody.rows].map((tr) => Object.fromEntries([...tr.querySelectorAll('[name]')].map((i) => [i.name, i.value.trim()])))
      .filter((r) => r.title || r.link_url);
    if (!rows.length) return toast('Fill in at least one row.', 'error');
    const tasks = rows.map((r) => ({
      ...r, platform: store.profiles.find((p) => p.id === +r.profile_id)?.platform,
      timezone: m.el.querySelector('[name=b_tz]').value, interval_min: m.el.querySelector('[name=b_interval]').value,
      notify_email: m.el.querySelector('[name=b_email]').value,
    }));
    try {
      const r = await api('/tasks/bulk', { method: 'POST', body: { tasks } });
      m.close();
      await refresh();
      toast(`${r.created} reminders created.`);
    } catch (err) {
      const filled = [...tbody.rows].filter((tr) => tr.querySelector('[name=title]').value.trim() || tr.querySelector('[name=link_url]').value.trim());
      for (const { row, fields } of err.data?.rows || []) {
        const tr = filled[row];
        for (const [k, msg] of Object.entries(fields)) {
          const input = tr?.querySelector(`[name="${k}"]`) || tr?.querySelector('[name=title]');
          if (!input) continue;
          if (k === 'notify_email') { toast(msg, 'error'); continue; }
          input.classList.add('invalid');
          input.insertAdjacentHTML('afterend', `<div class="error">${esc(msg)}</div>`);
        }
      }
      toastError(err);
    }
  });
}
