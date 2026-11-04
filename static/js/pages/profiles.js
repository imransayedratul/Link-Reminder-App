import { api } from '../api.js';
import { openProfileForm, openTaskForm } from '../forms.js';
import { refresh, setProfiles, store } from '../store.js';
import { confirmDialog, esc, icons, openMenu, PLATFORM_LABEL, PLATFORM_ORDER, pfIcon, toast, toastError } from '../ui.js';

let root;

function draw() {
  const groups = PLATFORM_ORDER.map((pf) => {
    const list = store.profiles.filter((p) => p.platform === pf);
    return `<div class="card"><div class="card-head">${pfIcon(pf)}<h2>${PLATFORM_LABEL[pf]}</h2><span class="sub">${list.length} profile${list.length === 1 ? '' : 's'}</span>
      <button class="btn sm ghost" style="margin-left:auto" data-add="${pf}">${icons.plus}Add</button></div>
      ${list.map((p) => `<div class="profile-item">
        <div class="info"><div class="name">${esc(p.name)} ${p.reminders_paused ? '<span class="badge st-cancelled">Reminders paused</span>' : ''}</div>
          ${p.url ? `<a class="small truncate" style="display:block" href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.url)}</a>` : ''}
          ${p.notes ? `<div class="small muted">${esc(p.notes)}</div>` : ''}
          <div class="small muted">${p.open_tasks} open task${p.open_tasks === 1 ? '' : 's'}</div></div>
        <button class="btn sm" data-new="${p.id}" title="New reminder for this profile">${icons.plus}Reminder</button>
        <button class="icon-btn bordered" data-menu="${p.id}" aria-label="Profile actions">${icons.more}</button></div>`).join('')
      || `<div class="empty" style="padding:28px 16px"><p>No ${PLATFORM_LABEL[pf]} profiles yet.</p><button class="btn sm" data-add="${pf}">${icons.plus}Add ${PLATFORM_LABEL[pf]} profile</button></div>`}</div>`;
  }).join('');
  root.querySelector('[data-groups]').innerHTML = groups;
}

async function togglePause(p) {
  try {
    const r = await api(`/profiles/${p.id}`, { method: 'PUT', body: { reminders_paused: !p.reminders_paused } });
    setProfiles(r.profiles);
    await refresh();
    toast(p.reminders_paused ? `Reminders resumed for ${p.name}.` : `Reminders paused for ${p.name}. Tasks stay open.`);
  } catch (err) { toastError(err); }
}

async function remove(p) {
  const ok = await confirmDialog({
    title: `Delete “${p.name}”?`,
    message: `The profile is removed from the list. ${p.open_tasks ? `Its ${p.open_tasks} open task(s) keep the name and keep reminding you.` : ''}`,
    confirmLabel: 'Delete profile', danger: true,
  });
  if (!ok) return;
  try {
    const r = await api(`/profiles/${p.id}`, { method: 'DELETE' });
    setProfiles(r.profiles);
    await refresh();
    toast('Profile deleted.');
  } catch (err) { toastError(err); }
}

export function render(el) {
  root = el;
  el.innerHTML = `<div class="row between" style="margin-bottom:16px"><p class="page-intro" style="margin:0">Save the pages and profiles you manage so reminders take seconds to create.</p>
    <button class="btn primary" data-add="linkedin">${icons.plus}Add profile</button></div><div class="profile-groups" data-groups></div>`;
  el.addEventListener('click', (e) => {
    const add = e.target.closest('[data-add]');
    if (add) return openProfileForm(null, add.dataset.add);
    const nw = e.target.closest('[data-new]');
    if (nw) {
      const p = store.profiles.find((x) => x.id === +nw.dataset.new);
      return openTaskForm({ preset: { platform: p.platform, profile_id: p.id } });
    }
    const m = e.target.closest('[data-menu]');
    if (m) {
      const p = store.profiles.find((x) => x.id === +m.dataset.menu);
      openMenu(m, [
        { label: 'Edit profile', icon: 'edit', onClick: () => openProfileForm(p) },
        p.reminders_paused ? { label: 'Resume reminders for this profile', icon: 'play', onClick: () => togglePause(p) }
          : { label: 'Pause reminders for this profile', icon: 'pause', onClick: () => togglePause(p) },
        '-',
        { label: 'Delete profile', icon: 'trash', danger: true, onClick: () => remove(p) },
      ]);
    }
  });
  draw();
}

export const update = () => root && draw();
