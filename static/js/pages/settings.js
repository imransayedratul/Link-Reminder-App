import { api } from '../api.js';
import { tzOptions } from '../forms.js';
import { refresh, setSettings, store } from '../store.js';
import {
  confirmDialog, download, esc, formData, icons, localParts, pickFile, showFieldErrors, toast, toastError, withBusy,
} from '../ui.js';
import { importCsv } from './reminders.js';

let root;
const DAYS = [['1', 'Mon'], ['2', 'Tue'], ['3', 'Wed'], ['4', 'Thu'], ['5', 'Fri'], ['6', 'Sat'], ['7', 'Sun']];
const opt = (pairs, v) => pairs.map(([k, l]) => `<option value="${k}" ${String(k) === String(v ?? '') ? 'selected' : ''}>${l}</option>`).join('');
const minsLabel = (n) => (n === 0 ? 'At the post time' : n < 60 ? `${n} min after` : `${n / 60} h after`);

function providerBox() {
  const e = store.email;
  const sch = store.scheduler;
  return `<div class="provider-box">
    <div class="status-line"><span class="dot ${e.configured ? 'ok' : 'bad'}"></span><strong>${e.configured ? `Email provider configured: ${esc(e.provider.toUpperCase())}` : 'Email provider not configured'}</strong></div>
    ${e.configured ? `<div>Sender: <span class="mono">${esc(e.from)}</span>${e.smtp_host ? ` via <span class="mono">${esc(e.smtp_host)}</span>` : ''}</div>
      <div class="muted">${e.delivery_tracking ? 'Delivery tracking is on (Resend webhooks) — “Delivered” statuses will appear in the activity log.' : 'Delivery can’t be tracked with this setup; the log shows when the provider accepted each email.'}</div>`
    : `${e.issues.map((i) => `<div>• ${esc(i)}</div>`).join('')}<div class="muted">Email credentials are server settings (the <span class="mono">.env</span> file), never stored in the browser. See README → “Configure email”.</div>`}
    <div class="status-line"><span class="dot ${sch?.active ? 'ok' : 'bad'}"></span>${sch?.active ? `Reminder scheduler running (checks every ${sch.interval_seconds}s)` : 'Reminder scheduler is not running'}</div></div>`;
}

function periodList() {
  if (!store.periods.length) return '<div class="muted small">No unavailable periods. Add one before a weekend or trip to route reminders differently while you’re away.</div>';
  return store.periods.map((p) => `<div class="period"><div class="grow"><strong>${esc(p.label || 'Away')}</strong>
    <div class="small muted">${esc(p.start_display)} → ${esc(p.end_display)} (${esc(p.timezone)})</div>
    <div class="small">${p.alt_email ? `Send to ${esc(p.alt_email)}` : 'Same email'}${p.interval_override ? ` · every ${p.interval_override} min` : ''} · reminders continue</div></div>
    <button class="icon-btn" data-del-period="${p.id}" aria-label="Remove period">${icons.trash}</button></div>`).join('');
}

function draw() {
  const s = store.settings;
  const tomorrow = localParts(new Date(Date.now() + 86400000)).date;
  root.innerHTML = `<div class="settings-grid">
    <nav class="settings-nav"><a href="#s-email">Email notifications</a><a href="#s-defaults">Reminder defaults</a><a href="#s-weekend">Weekends & availability</a>
      <a href="#s-pause">Pause reminders</a><a href="#s-profiles">Social profiles</a><a href="#s-data">Data & backup</a></nav>
    <div class="settings-sections">
    <form id="settings-form" novalidate class="settings-sections">
      <section class="card" id="s-email"><div class="card-head"><h2>Email notifications</h2></div><div class="card-body">
        ${providerBox()}
        <div class="field"><label for="s-mail">Notification email address</label>
          <input class="input" type="email" id="s-mail" name="notification_email" value="${esc(s.notification_email)}" placeholder="you@agency.com">
          <span class="hint">Default inbox for every reminder. You can override it per task.</span></div>
        <label class="switch"><input type="checkbox" name="email_enabled" ${s.email_enabled ? 'checked' : ''}><span class="track"></span><span>Send reminder emails</span></label>
        <div class="row"><input class="input" style="max-width:300px" type="email" id="test-to" placeholder="${esc(s.notification_email || 'you@agency.com')}" aria-label="Test email recipient">
          <button type="button" class="btn" data-test>${icons.mail}Send test email</button></div>
        <div data-test-result></div>
        <div class="grid-2">
          <label class="switch"><input type="checkbox" name="daily_summary_enabled" ${s.daily_summary_enabled ? 'checked' : ''}><span class="track"></span><span>Daily summary email</span></label>
          <div class="field"><label for="s-sum">Summary time (${esc(s.timezone)})</label><input class="input" type="time" id="s-sum" name="daily_summary_time" value="${esc(s.daily_summary_time)}"></div>
        </div></div></section>

      <section class="card" id="s-defaults"><div class="card-head"><h2>Reminder defaults</h2></div><div class="card-body">
        <div class="grid-2">
          <div class="field"><label for="s-int">Default reminder interval</label>
            <select class="input" id="s-int" name="default_interval">${opt(store.intervals.map((n) => [n, `Every ${n} minutes`]), s.default_interval)}</select></div>
          <div class="field"><label for="s-tz">Default time zone</label><select class="input" id="s-tz" name="timezone">${tzOptions(s.timezone)}</select></div>
          <div class="field"><label for="s-off">Default reminder start</label>
            <select class="input" id="s-off" name="default_start_offset">${opt([0, 5, 10, 15, 30, 60, 120].map((n) => [n, minsLabel(n)]), s.default_start_offset)}</select>
            <span class="hint">Pre-filled in the reminder form; you can change it per task.</span></div>
          <div class="field"><label for="s-snz">Default snooze duration</label>
            <select class="input" id="s-snz" name="default_snooze">${opt([[15, '15 minutes'], [30, '30 minutes'], [60, '1 hour'], [120, '2 hours'], [240, '4 hours']], s.default_snooze)}</select></div>
          <div class="field"><label for="s-ovd">Mark as overdue</label>
            <select class="input" id="s-ovd" name="overdue_after">${opt([[0, 'Right at the post time'], [15, '15 min after post time'], [30, '30 min after'], [60, '1 hour after'], [120, '2 hours after'], [240, '4 hours after']], s.overdue_after)}</select>
            <span class="hint">Before this, a passed post is “Awaiting Link Addition”.</span></div>
        </div></div></section>

      <section class="card" id="s-weekend"><div class="card-head"><h2>Weekends & availability</h2><span class="sub">Reminders never stop because you’re away — they keep going until you confirm.</span></div><div class="card-body">
        <div class="field"><span class="label">Your weekend days</span>
          <div class="days">${DAYS.map(([k, l]) => `<label><input type="checkbox" name="weekend_days" data-multi value="${k}" ${s.weekend_days.split(',').includes(k) ? 'checked' : ''}><span>${l}</span></label>`).join('')}</div></div>
        <div class="field"><span class="label">Weekend reminders</span>
          <label class="check"><input type="radio" name="weekend_mode" value="same" ${s.weekend_mode === 'same' ? 'checked' : ''}> Same as weekdays</label>
          <label class="check"><input type="radio" name="weekend_mode" value="custom" ${s.weekend_mode === 'custom' ? 'checked' : ''}> Use a different interval or email on weekends</label></div>
        <div class="grid-2" data-weekend-custom ${s.weekend_mode === 'custom' ? '' : 'hidden'}>
          <div class="field"><label>Weekend interval</label><select class="input" name="weekend_interval">${opt([['', 'Same as each task'], ...store.intervals.map((n) => [n, `Every ${n} minutes`])], s.weekend_interval)}</select></div>
          <div class="field"><label>Weekend email</label><input class="input" type="email" name="weekend_email" value="${esc(s.weekend_email || '')}" placeholder="Same as usual"></div>
        </div>
      </div></section>
      <input type="hidden" name="global_paused" value="">
    </form>

    <section class="card"><div class="card-head"><h2>Unavailable periods</h2><span class="sub">e.g. Friday evening → Sunday afternoon</span></div><div class="card-body">
      <div class="stack" style="gap:8px">${periodList()}</div>
      <form id="period-form" class="stack" novalidate style="gap:10px;border-top:1px solid var(--border);padding-top:14px">
        <div class="grid-3">
          <div class="field"><label>Label</label><input class="input" name="label" placeholder="Weekend away"></div>
          <div class="field" data-field="start_time"><label>From</label><div class="input-group"><input class="input" type="date" name="start_date" value="${tomorrow}"><input class="input" type="time" name="start_time" value="18:00"></div></div>
          <div class="field" data-field="end_time"><label>Until</label><div class="input-group"><input class="input" type="date" name="end_date" value="${tomorrow}"><input class="input" type="time" name="end_time" value="23:00"></div></div>
          <div class="field"><label>Send reminders to <span class="muted">(optional)</span></label><input class="input" type="email" name="alt_email" placeholder="e.g. personal email"></div>
          <div class="field"><label>Interval while away</label><select class="input" name="interval_override">${opt([['', 'Same as each task'], ...store.intervals.map((n) => [n, `Every ${n} minutes`])], '')}</select></div>
          <div class="field" style="align-self:end"><button class="btn" type="submit">${icons.plus}Add period</button></div>
        </div></form></div></section>

    <section class="card" id="s-pause"><div class="card-head"><h2>Pause reminders</h2></div><div class="card-body">
      <label class="switch"><input type="checkbox" data-pause-all ${store.globalPaused ? 'checked' : ''}><span class="track"></span>
        <span><strong>Pause all reminders</strong><br><span class="small muted">Stops every reminder email until you turn this off. Tasks stay open. You can also pause single tasks or single profiles.</span></span></label>
    </div></section>

    <section class="card" id="s-profiles"><div class="card-head"><h2>Social profiles</h2></div><div class="card-body">
      <div class="row between"><span>${store.profiles.length} saved profile${store.profiles.length === 1 ? '' : 's'}</span><a class="btn" href="#/profiles">${icons.users}Manage social profiles</a></div>
    </div></section>

    <section class="card" id="s-data"><div class="card-head"><h2>Data & backup</h2></div><div class="card-body">
      <div class="row"><button class="btn" data-dl="/api/export.csv">${icons.download}Export CSV</button><button class="btn" data-import-csv>${icons.upload}Import CSV</button>
        <button class="btn" data-dl="/api/backup.json">${icons.download}Download full backup</button><button class="btn" data-restore>${icons.upload}Restore from backup</button></div>
      <span class="hint">Data is stored on the server in <span class="mono">data/link_reminder.db</span>. Restoring adds missing profiles and tasks; it never deletes anything.</span>
      ${store.authRequired ? `<div><button class="btn" data-logout>${icons.logout}Sign out</button></div>` : ''}
    </div></section>
    <div class="save-bar"><span class="muted small" data-dirty hidden>Unsaved changes</span><button class="btn primary lg" data-save>${icons.check}Save settings</button></div>
    </div></div>`;
}

async function save(btn) {
  const form = root.querySelector('#settings-form');
  const d = formData(form);
  d.weekend_days ||= [];
  d.global_paused = store.globalPaused;
  await withBusy(btn, async () => {
    try {
      const r = await api('/settings', { method: 'PUT', body: d });
      setSettings(r.settings);
      showFieldErrors(form, {});
      await refresh();
      root.querySelector('[data-dirty]').hidden = true;
      toast('Settings saved.');
    } catch (err) {
      if (err.data?.fields) { showFieldErrors(form, err.data.fields); toast(err.message, 'error'); } else toastError(err);
    }
  });
}

export function render(el) {
  root = el;
  draw();
  el.addEventListener('input', (e) => { if (e.target.closest('#settings-form')) el.querySelector('[data-dirty]').hidden = false; });
  el.addEventListener('change', async (e) => {
    if (e.target.name === 'weekend_mode') el.querySelector('[data-weekend-custom]').hidden = e.target.value !== 'custom';
    if (e.target.matches('[data-pause-all]')) {
      try {
        const r = await api('/settings/pause-all', { method: 'POST', body: { paused: e.target.checked } });
        setSettings(r.settings);
        await refresh();
        toast(e.target.checked ? 'All reminders paused.' : 'All reminders resumed.');
      } catch (err) { e.target.checked = !e.target.checked; toastError(err); }
    }
  });
  el.addEventListener('click', async (e) => {
    const t = e.target;
    if (t.closest('[data-save]')) return save(t.closest('[data-save]'));
    if (t.closest('[data-test]')) {
      const btn = t.closest('[data-test]');
      const out = el.querySelector('[data-test-result]');
      await withBusy(btn, async () => {
        try {
          const r = await api('/settings/test-email', { method: 'POST', body: { to: el.querySelector('#test-to').value } });
          out.innerHTML = `<div class="banner info" style="margin:0">${icons.checkCircle}<div>${esc(r.message)}</div></div>`;
        } catch (err) {
          out.innerHTML = `<div class="banner danger" style="margin:0">${icons.alert}<div><strong>Test email failed.</strong> ${esc(err.data?.error || err.message)}</div></div>`;
        }
      });
      return;
    }
    const dl = t.closest('[data-dl]');
    if (dl) return download(dl.dataset.dl);
    if (t.closest('[data-import-csv]')) return importCsv();
    if (t.closest('[data-restore]')) {
      const file = await pickFile('.json,application/json');
      if (!file) return;
      try {
        const backup = JSON.parse(await file.text());
        const r = await api('/restore', { method: 'POST', body: { backup } });
        await refresh({ boot: true });
        toast(`Restore complete: ${r.tasks_added} tasks and ${r.profiles_added} profiles added.`);
      } catch (err) { toastError(err instanceof SyntaxError ? new Error('That file is not valid JSON.') : err); }
      return;
    }
    const del = t.closest('[data-del-period]');
    if (del) {
      if (!(await confirmDialog({ title: 'Remove this unavailable period?', confirmLabel: 'Remove', danger: true }))) return;
      try {
        store.periods = (await api(`/unavailable/${del.dataset.delPeriod}`, { method: 'DELETE' })).unavailable_periods;
        draw();
      } catch (err) { toastError(err); }
      return;
    }
    if (t.closest('[data-logout]')) { await api('/logout', { method: 'POST' }); location.reload(); }
  });
  el.addEventListener('submit', async (e) => {
    if (e.target.id !== 'period-form') return;
    e.preventDefault();
    const f = e.target;
    await withBusy(f.querySelector('button'), async () => {
      try {
        store.periods = (await api('/unavailable', { method: 'POST', body: formData(f) })).unavailable_periods;
        draw();
        toast('Unavailable period added. Reminders will keep going while you’re away.');
      } catch (err) {
        if (err.data?.fields) showFieldErrors(f, err.data.fields); else toastError(err);
      }
    });
  });
}

// Settings are edited in place; don't redraw over unsaved input on background refreshes.
export const update = () => {
  if (!root) return;
  const pause = root.querySelector('[data-pause-all]');
  if (pause) pause.checked = store.globalPaused;
};
