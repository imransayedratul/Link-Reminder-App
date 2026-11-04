import { closeDrawer, openDrawer, refreshDrawer } from './actions.js';
import { api } from './api.js';
import { openBulk, openTaskForm } from './forms.js';
import * as activity from './pages/activity.js';
import * as calendar from './pages/calendar.js';
import * as connections from './pages/connections.js';
import * as dashboard from './pages/dashboard.js';
import * as profiles from './pages/profiles.js';
import * as reminders from './pages/reminders.js';
import * as settings from './pages/settings.js';
import { refresh, store, subscribe } from './store.js';
import { closeMenu, esc, icons, toastError } from './ui.js';

const ROUTES = {
  dashboard: { title: 'Dashboard', icon: 'dashboard', page: dashboard },
  reminders: { title: 'All Reminders', icon: 'list', page: reminders },
  calendar: { title: 'Calendar', icon: 'calendar', page: calendar },
  profiles: { title: 'Social Profiles', icon: 'users', page: profiles },
  connections: { title: 'Connections', icon: 'link', page: connections },
  activity: { title: 'Activity History', icon: 'activity', page: activity },
  settings: { title: 'Settings', icon: 'settings', page: settings },
};
let current = null;
const app = document.getElementById('app');

function shell() {
  app.innerHTML = `<div class="shell">
    <aside class="sidebar">
      <div class="brand"><span class="brand-mark">${icons.link}</span>Link Reminder</div>
      <nav class="nav">${Object.entries(ROUTES).map(([k, r]) => `<a href="#/${k}" data-route="${k}">${icons[r.icon]}<span>${r.title}</span>${k === 'dashboard' ? '<span class="count" data-overdue-count hidden></span>' : ''}</a>`).join('')}</nav>
      <div class="sidebar-foot" data-health></div>
    </aside>
    <div class="main">
      <header class="topbar">
        <button class="icon-btn menu-btn" data-menu aria-label="Open navigation">${icons.menu}</button>
        <h1 data-title></h1><div class="spacer"></div>
        <button class="btn hide-sm" data-bulk>${icons.layers}Bulk add</button>
        <button class="btn primary" data-create>${icons.plus}<span>Create Reminder</span></button>
      </header>
      <main class="content" data-content></main>
    </div></div>`;
  app.querySelector('[data-create]').onclick = () => openTaskForm();
  app.querySelector('[data-bulk]').onclick = openBulk;
  app.querySelector('[data-menu]').onclick = () => app.querySelector('.shell').classList.toggle('nav-open');
  app.querySelector('.shell').addEventListener('click', (e) => {
    if (e.target.closest('.nav a') || e.target === e.currentTarget) app.querySelector('.shell').classList.remove('nav-open');
  });
}

function health() {
  const e = store.email || {};
  const s = store.scheduler || {};
  app.querySelector('[data-health]').innerHTML = `
    <div class="status-line"><span class="dot ${s.active ? 'ok' : 'bad'}"></span>${s.active ? 'Scheduler running' : 'Scheduler stopped'}</div>
    <div class="status-line"><span class="dot ${e.configured ? 'ok' : 'warn'}"></span>${e.configured ? `Email via ${esc((e.provider || '').toUpperCase())}` : '<a href="#/settings">Email not configured</a>'}</div>
    ${store.globalPaused ? '<div class="status-line"><span class="dot warn"></span>All reminders paused</div>' : ''}
    <div>Time zone: ${esc(store.settings?.timezone || '')}</div>`;
  const c = app.querySelector('[data-overdue-count]');
  const n = store.summary?.overdue || 0;
  c.hidden = !n;
  c.textContent = n;
}

function route() {
  closeMenu();
  const hash = location.hash.replace(/^#\/?/, '');
  const [name, arg] = hash.split('/');
  if (name === 'task' && arg) {
    if (!current) mount('dashboard');
    openDrawer(arg);
    return;
  }
  closeDrawer();
  mount(ROUTES[name] ? name : 'dashboard');
}

function mount(name) {
  current = name;
  const r = ROUTES[name];
  document.title = `${r.title} · Link Reminder`;
  app.querySelector('[data-title]').textContent = r.title;
  app.querySelectorAll('[data-route]').forEach((a) => a.classList.toggle('active', a.dataset.route === name));
  const content = app.querySelector('[data-content]');
  const fresh = content.cloneNode(false); // drop old listeners
  content.replaceWith(fresh);
  r.page.render(fresh);
  window.scrollTo(0, 0);
}

function loginScreen() {
  app.innerHTML = `<div class="login"><form class="card" novalidate>
    <div class="brand" style="padding:0"><span class="brand-mark">${icons.link}</span>Link Reminder</div>
    <div class="field"><label for="pw">Password</label><input class="input" type="password" id="pw" name="password" autocomplete="current-password" autofocus></div>
    <div class="error" data-err hidden style="color:#b42318"></div>
    <button class="btn primary block lg" type="submit">Sign in</button></form></div>`;
  const form = app.querySelector('form');
  form.addEventListener('submit', async (e) => {
    e.preventDefault();
    try {
      await api('/login', { method: 'POST', body: { password: form.password.value } });
      start();
    } catch (err) {
      const box = app.querySelector('[data-err]');
      box.hidden = false;
      box.textContent = err.message;
    }
  });
  app.querySelector('#pw').focus();
}

let started = false;
async function start() {
  try {
    const sess = await api('/session');
    if (!sess.signed_in) return loginScreen();
    await refresh({ boot: true });
  } catch (err) {
    app.innerHTML = `<div class="login"><div class="card"><h2>Can’t load Link Reminder</h2><p class="muted">${esc(err.message)}</p><button class="btn primary" onclick="location.reload()">Try again</button></div></div>`;
    return;
  }
  shell();
  health();
  route();
  if (started) return;
  started = true;
  window.addEventListener('hashchange', route);
  subscribe(() => {
    if (!current) return;
    health();
    ROUTES[current].page.update?.();
    refreshDrawer();
  });
  // Keep statuses fresh (the server derives them from the current time).
  setInterval(() => { if (!document.hidden) refresh({ boot: true }).catch(() => {}); }, 30000);
  document.addEventListener('visibilitychange', () => { if (!document.hidden) refresh({ boot: true }).catch(toastError); });
}

window.addEventListener('lr:unauthorized', () => loginScreen());
start();
