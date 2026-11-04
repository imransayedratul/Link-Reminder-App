// Social media connections: OAuth connect buttons, connected accounts, setup requirements.
import { api } from '../api.js';
import { store, emit } from '../store.js';
import { confirmDialog, esc, fmtDateTime, icons, pfIcon, toast, toastError, withBusy } from '../ui.js';

let root;
let data = null;

const PROVIDER_NOTES = {
  meta: {
    platforms: ['facebook', 'instagram'],
    what: 'Connects the Facebook Pages you pick in the Facebook dialog, plus any Instagram Professional account linked to them.',
    detect: 'Posts are found automatically (Page webhooks speed this up when configured).',
    approval: 'Create a Meta app with Facebook Login for Business. While the app is in Development mode it works for people with a role on the app; for anyone else Meta App Review must approve pages_manage_engagement and instagram_manage_comments.',
  },
  linkedin: {
    platforms: ['linkedin'],
    what: 'Each LinkedIn member signs in separately. To add your three profiles, connect, sign out of LinkedIn, then connect again with the next profile.',
    detect: 'Personal profiles: commenting works, but LinkedIn doesn’t allow apps to list your posts, so you paste the post URL. Company pages: posts are found automatically.',
    approval: 'Add the “Sign In with LinkedIn using OpenID Connect” and “Share on LinkedIn” products to your LinkedIn app. Company pages also need LinkedIn to approve the Community Management API; then set LINKEDIN_ENABLE_ORGANIZATIONS=1.',
  },
  x: {
    platforms: ['x'],
    what: 'The link is posted as a reply to your post (X’s equivalent of a first comment).',
    detect: 'Finding your post needs an X API plan that allows reading your posts; otherwise paste the post URL.',
    approval: 'Create a project and app in the X developer portal, enable OAuth 2.0 (Web App), and check your plan’s posting limits.',
  },
};

const statusBadge = (s) => ({
  connected: '<span class="badge st-completed">Connected</span>',
  expired: '<span class="badge st-overdue">Expired — reconnect</span>',
  error: '<span class="badge st-awaiting">Error</span>',
}[s] || `<span class="badge">${esc(s)}</span>`);

async function load() {
  try {
    data = await api('/social/accounts');
    store.socialAccounts = data.accounts;
    emit();
    if (data.flash?.ok) toast(data.flash.ok, 'success', 7000);
    if (data.flash?.error) toast(data.flash.error, 'error', 9000);
  } catch (err) { toastError(err); }
  draw();
}

function providerCard(p) {
  const n = PROVIDER_NOTES[p.key];
  const accounts = data.accounts.filter((a) => n.platforms.includes(a.platform));
  return `<div class="card">
    <div class="card-head">${n.platforms.map(pfIcon).join('')}<h2>${esc(p.label)}</h2>
      <span style="margin-left:auto">${p.configured ? `<a class="btn sm primary" href="/api/social/connect/${p.key}">${icons.plus}Connect</a>`
        : '<span class="badge st-awaiting">Setup needed</span>'}</span></div>
    ${accounts.map((a) => `<div class="conn-item">${pfIcon(a.platform)}
      <div class="info"><div style="font-weight:600">${esc(a.name)}${a.username ? ` <span class="muted">@${esc(a.username)}</span>` : ''}</div>
        <div class="small muted">${esc(a.kind_label)} · ${a.can_detect ? 'posts detected automatically' : 'paste post URLs'} · ${a.open_tasks} active auto task${a.open_tasks === 1 ? '' : 's'}</div>
        <div class="row" style="margin-top:4px;gap:6px">${statusBadge(a.status)}
          ${a.token_expires_at ? `<span class="small muted">Access until ${fmtDateTime(a.token_expires_at)}</span>` : ''}</div>
        ${a.last_error ? `<div class="small" style="color:#b42318;margin-top:3px">${esc(a.last_error)}</div>` : ''}</div>
      <div class="row" style="gap:4px"><button class="btn sm" data-check="${a.id}">Test</button>
        ${a.status !== 'connected' && p.configured ? `<a class="btn sm" href="/api/social/connect/${p.key}">Reconnect</a>` : ''}
        <button class="icon-btn" data-disconnect="${a.id}" title="Disconnect" aria-label="Disconnect ${esc(a.name)}">${icons.trash}</button></div></div>`).join('')
    || `<div class="card-body small muted">No accounts connected.</div>`}
    <div class="card-body" style="border-top:1px solid var(--border);display:grid;gap:8px">
      <div class="small">${esc(n.what)}</div>
      <div class="small"><strong>Post detection:</strong> ${esc(n.detect)}</div>
      ${p.configured ? '' : `<div class="banner" style="margin:0">${icons.info}<div class="grow small"><strong>Not configured.</strong> Add
        ${p.missing.map((m) => `<span class="code">${esc(m)}</span>`).join(' and ')} to the server <span class="code">.env</span> file.</div></div>`}
      <details class="small"><summary style="cursor:pointer;font-weight:600">Developer setup &amp; permissions</summary>
        <ul class="setup-list"><li>${esc(n.approval)}</li>
          <li>Redirect / callback URL to register: <span class="code">${esc(p.redirect_uri)}</span></li>
          <li>Permissions requested: ${p.scopes.map((s) => `<span class="code">${esc(s)}</span>`).join(' ')}</li></ul></details>
    </div></div>`;
}

function draw() {
  if (!data) { root.innerHTML = '<div class="empty">Loading…</div>'; return; }
  root.innerHTML = `<p class="page-intro">Connect accounts through each platform’s official sign-in. Access tokens are encrypted on the server and never sent to this page.
    Platforms or accounts that can’t comment through their API keep the normal reminder workflow.</p>
    <div class="conn-grid">${data.providers.map(providerCard).join('')}</div>`;
}

export function render(el) {
  root = el;
  draw();
  load();
  el.addEventListener('click', async (e) => {
    const chk = e.target.closest('[data-check]');
    if (chk) {
      return withBusy(chk, async () => {
        try {
          const r = await api(`/social/accounts/${chk.dataset.check}/check`, { method: 'POST' });
          data.accounts = r.accounts; store.socialAccounts = r.accounts;
          toast(r.message, r.ok ? 'success' : 'error', 7000);
          draw();
        } catch (err) { toastError(err); }
      });
    }
    const dis = e.target.closest('[data-disconnect]');
    if (dis) {
      const a = data.accounts.find((x) => x.id === +dis.dataset.disconnect);
      const ok = await confirmDialog({
        title: `Disconnect ${esc(a.name)}?`,
        message: `Its stored access tokens are deleted. ${a.open_tasks ? `${a.open_tasks} task(s) will switch back to normal reminders.` : ''} You can also revoke the app’s access in your ${esc(a.kind_label)} settings.`,
        confirmLabel: 'Disconnect', danger: true,
      });
      if (!ok) return;
      try {
        const r = await api(`/social/accounts/${a.id}`, { method: 'DELETE' });
        data.accounts = r.accounts; store.socialAccounts = r.accounts;
        toast(`${a.name} disconnected.`);
        draw();
      } catch (err) { toastError(err); }
    }
  });
}

export const update = () => {};
