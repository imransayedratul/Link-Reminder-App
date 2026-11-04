// Shared UI helpers: escaping, icons, formatting, badges, toasts, modals, menus.
import { store } from './store.js';

export const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));

const svg = (d, extra = '') => `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" ${extra}>${d}</svg>`;
export const icons = {
  dashboard: svg('<rect x="3" y="3" width="7" height="9" rx="1.5"/><rect x="14" y="3" width="7" height="5" rx="1.5"/><rect x="14" y="12" width="7" height="9" rx="1.5"/><rect x="3" y="16" width="7" height="5" rx="1.5"/>'),
  list: svg('<path d="M8 6h13M8 12h13M8 18h13M3 6h.01M3 12h.01M3 18h.01"/>'),
  calendar: svg('<rect x="3" y="4" width="18" height="18" rx="2"/><path d="M16 2v4M8 2v4M3 10h18"/>'),
  users: svg('<path d="M17 21v-2a4 4 0 00-4-4H5a4 4 0 00-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 00-3-3.87M16 3.13a4 4 0 010 7.75"/>'),
  activity: svg('<path d="M22 12h-4l-3 9L9 3l-3 9H2"/>'),
  settings: svg('<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 11-2.83 2.83l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00-1 1.51V21a2 2 0 11-4 0v-.09A1.65 1.65 0 009 19.4a1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 11-2.83-2.83l.06-.06A1.65 1.65 0 004.68 15a1.65 1.65 0 00-1.51-1H3a2 2 0 110-4h.09A1.65 1.65 0 004.6 9a1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 112.83-2.83l.06.06A1.65 1.65 0 009 4.68a1.65 1.65 0 001-1.51V3a2 2 0 114 0v.09a1.65 1.65 0 001 1.51 1.65 1.65 0 001.82-.33l.06-.06a2 2 0 112.83 2.83l-.06.06A1.65 1.65 0 0019.4 9a1.65 1.65 0 001.51 1H21a2 2 0 110 4h-.09a1.65 1.65 0 00-1.51 1z"/>'),
  plus: svg('<path d="M12 5v14M5 12h14"/>'),
  copy: svg('<rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 01-2-2V4a2 2 0 012-2h9a2 2 0 012 2v1"/>'),
  external: svg('<path d="M18 13v6a2 2 0 01-2 2H5a2 2 0 01-2-2V8a2 2 0 012-2h6M15 3h6v6M10 14L21 3"/>'),
  check: svg('<path d="M20 6L9 17l-5-5"/>'),
  checkCircle: svg('<path d="M22 11.08V12a10 10 0 11-5.93-9.14"/><path d="M22 4L12 14.01l-3-3"/>'),
  clock: svg('<circle cx="12" cy="12" r="10"/><path d="M12 6v6l4 2"/>'),
  edit: svg('<path d="M12 20h9M16.5 3.5a2.12 2.12 0 013 3L7 19l-4 1 1-4L16.5 3.5z"/>'),
  x: svg('<path d="M18 6L6 18M6 6l12 12"/>'),
  xCircle: svg('<circle cx="12" cy="12" r="10"/><path d="M15 9l-6 6M9 9l6 6"/>'),
  more: svg('<circle cx="12" cy="12" r="1"/><circle cx="19" cy="12" r="1"/><circle cx="5" cy="12" r="1"/>'),
  pause: svg('<rect x="6" y="4" width="4" height="16" rx="1"/><rect x="14" y="4" width="4" height="16" rx="1"/>'),
  play: svg('<path d="M5 3l14 9-14 9V3z"/>'),
  search: svg('<circle cx="11" cy="11" r="8"/><path d="M21 21l-4.35-4.35"/>'),
  mail: svg('<path d="M4 4h16c1.1 0 2 .9 2 2v12c0 1.1-.9 2-2 2H4c-1.1 0-2-.9-2-2V6c0-1.1.9-2 2-2z"/><path d="M22 6l-10 7L2 6"/>'),
  link: svg('<path d="M10 13a5 5 0 007.54.54l3-3a5 5 0 00-7.07-7.07l-1.72 1.71"/><path d="M14 11a5 5 0 00-7.54-.54l-3 3a5 5 0 007.07 7.07l1.71-1.71"/>'),
  alert: svg('<path d="M10.29 3.86L1.82 18a2 2 0 001.71 3h16.94a2 2 0 001.71-3L13.71 3.86a2 2 0 00-3.42 0z"/><path d="M12 9v4M12 17h.01"/>'),
  duplicate: svg('<rect x="8" y="8" width="13" height="13" rx="2"/><path d="M4 16V5a2 2 0 012-2h11"/><path d="M14.5 11.5v6M11.5 14.5h6"/>'),
  upload: svg('<path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4M17 8l-5-5-5 5M12 3v12"/>'),
  download: svg('<path d="M21 15v4a2 2 0 01-2 2H5a2 2 0 01-2-2v-4M7 10l5 5 5-5M12 15V3"/>'),
  refresh: svg('<path d="M23 4v6h-6M1 20v-6h6"/><path d="M3.51 9a9 9 0 0114.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0020.49 15"/>'),
  menu: svg('<path d="M3 12h18M3 6h18M3 18h18"/>'),
  trash: svg('<path d="M3 6h18M19 6l-1 14a2 2 0 01-2 2H8a2 2 0 01-2-2L5 6M10 11v6M14 11v6M9 6V4a1 1 0 011-1h4a1 1 0 011 1v2"/>'),
  info: svg('<circle cx="12" cy="12" r="10"/><path d="M12 16v-4M12 8h.01"/>'),
  bell: svg('<path d="M18 8A6 6 0 006 8c0 7-3 9-3 9h18s-3-2-3-9M13.73 21a2 2 0 01-3.46 0"/>'),
  bellOff: svg('<path d="M13.73 21a2 2 0 01-3.46 0M18.63 13A17.89 17.89 0 0118 8M6.26 6.26A5.86 5.86 0 006 8c0 7-3 9-3 9h14M18 8a6 6 0 00-9.33-5M1 1l22 22"/>'),
  eye: svg('<path d="M1 12s4-8 11-8 11 8 11 8-4 8-11 8-11-8-11-8z"/><circle cx="12" cy="12" r="3"/>'),
  zap: svg('<path d="M13 2L3 14h9l-1 8 10-12h-9l1-8z"/>'),
  logout: svg('<path d="M9 21H5a2 2 0 01-2-2V5a2 2 0 012-2h4M16 17l5-5-5-5M21 12H9"/>'),
  rotate: svg('<path d="M1 4v6h6"/><path d="M3.51 15a9 9 0 102.13-9.36L1 10"/>'),
  chevL: svg('<path d="M15 18l-6-6 6-6"/>'),
  chevR: svg('<path d="M9 18l6-6-6-6"/>'),
  layers: svg('<path d="M12 2L2 7l10 5 10-5-10-5zM2 17l10 5 10-5M2 12l10 5 10-5"/>'),
};

const pfSvg = {
  facebook: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M14 8h3V4h-3c-2.8 0-4 1.7-4 4.3V10H7v4h3v8h4v-8h3l1-4h-4V8.6c0-.4.3-.6.7-.6z"/></svg>',
  instagram: '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.2"><rect x="3" y="3" width="18" height="18" rx="5"/><circle cx="12" cy="12" r="4"/><circle cx="17.5" cy="6.5" r=".8" fill="currentColor"/></svg>',
  linkedin: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M4 9h3.6v11H4zM5.8 3.5a2 2 0 110 4.1 2 2 0 010-4.1zM9.8 9h3.4v1.6c.5-.9 1.7-1.9 3.5-1.9 3.7 0 4.3 2.4 4.3 5.5V20h-3.6v-5.1c0-1.2 0-2.8-1.7-2.8s-2 1.3-2 2.7V20H9.8z"/></svg>',
  x: '<svg viewBox="0 0 24 24" fill="currentColor"><path d="M17.5 3h3.1l-6.8 7.8L21.8 21h-6.3l-4.9-6.4L5 21H1.9l7.3-8.3L1.6 3H8l4.4 5.9L17.5 3zm-1.1 16.2h1.7L7.1 4.7H5.3l11.1 14.5z"/></svg>',
};
export const PLATFORM_LABEL = { facebook: 'Facebook', instagram: 'Instagram', linkedin: 'LinkedIn', x: 'X' };
export const PLATFORM_ORDER = ['linkedin', 'instagram', 'facebook', 'x'];

export const COMMENT_STATUS = {
  waiting_post: ['Watching for post', 'st-scheduled'], post_needed: ['Post URL needed', 'st-awaiting'],
  needs_selection: ['Choose the right post', 'st-awaiting'], awaiting_approval: ['Confirm detected post', 'st-snoozed'],
  queued: ['Publishing…', 'st-scheduled'], publishing: ['Publishing…', 'st-scheduled'],
  retry_scheduled: ['Retrying automatically', 'st-awaiting'], published: ['Link successfully added', 'st-completed'],
  failed: ['Comment failed', 'st-overdue'],
};
export const commentBadge = (s) => COMMENT_STATUS[s] ? `<span class="badge ${COMMENT_STATUS[s][1]}">${icons.zap.replace('<svg', '<svg width="11" height="11"')} ${esc(COMMENT_STATUS[s][0])}</span>` : '';
export const pfIcon = (p) => `<span class="pf-icon pf-${esc(p)}" aria-hidden="true">${pfSvg[p] || ''}</span>`;
export const platformTag = (p) => `<span class="platform">${pfIcon(p)}${esc(PLATFORM_LABEL[p] || p)}</span>`;

export const STATUS = {
  scheduled: 'Scheduled',
  awaiting: 'Awaiting Link Addition',
  overdue: 'Overdue',
  completed: 'Completed',
  snoozed: 'Snoozed',
  cancelled: 'Cancelled',
};
export const statusBadge = (s) => `<span class="badge st-${esc(s)}">${esc(STATUS[s] || s)}</span>`;

// ---------- time formatting (always in an explicit IANA zone) ----------
const fmtCache = new Map();
function fmt(tz, opts) {
  const key = tz + JSON.stringify(opts);
  if (!fmtCache.has(key)) fmtCache.set(key, new Intl.DateTimeFormat('en-GB', { timeZone: tz, ...opts }));
  return fmtCache.get(key);
}
export const userTz = () => store.settings?.timezone || 'Asia/Dhaka';
export const fmtDate = (iso, tz = userTz()) => iso ? fmt(tz, { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' }).format(new Date(iso)) : '—';
export const fmtShortDate = (iso, tz = userTz()) => iso ? fmt(tz, { weekday: 'short', day: 'numeric', month: 'short' }).format(new Date(iso)) : '—';
export const fmtTime = (iso, tz = userTz()) => iso ? fmt(tz, { hour: 'numeric', minute: '2-digit', hour12: true }).format(new Date(iso)).toUpperCase() : '—';
export const fmtDateTime = (iso, tz = userTz()) => iso ? `${fmtShortDate(iso, tz)}, ${fmtTime(iso, tz)}` : '—';
export function dateKey(iso, tz = userTz()) {
  const parts = fmt(tz, { year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(new Date(iso));
  const g = (t) => parts.find((p) => p.type === t).value;
  return `${g('year')}-${g('month')}-${g('day')}`;
}
export const todayKey = () => dateKey(new Date().toISOString());
export function relTime(iso) {
  if (!iso) return '';
  const diff = Math.round((new Date(iso) - Date.now()) / 60000);
  const abs = Math.abs(diff);
  const txt = abs < 1 ? 'now' : abs < 60 ? `${abs} min` : abs < 1440 ? `${Math.floor(abs / 60)}h ${abs % 60 ? (abs % 60) + 'm' : ''}`.trim() : `${Math.round(abs / 1440)} d`;
  if (txt === 'now') return 'now';
  return diff > 0 ? `in ${txt}` : `${txt} ago`;
}
export const lateText = (mins) => mins >= 1440 ? `${Math.floor(mins / 1440)}d ${Math.floor((mins % 1440) / 60)}h late` : mins >= 60 ? `${Math.floor(mins / 60)}h ${mins % 60}m late` : `${mins} min late`;
export const shortUrl = (u) => { try { const x = new URL(u); return (x.host + x.pathname + x.search).replace(/\/$/, ''); } catch { return u; } };

// Local date/time strings for <input type=date/time> in a zone.
export function localParts(date, tz = userTz()) {
  const parts = fmt(tz, { year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit', hour12: false }).formatToParts(date);
  const g = (t) => parts.find((p) => p.type === t)?.value;
  return { date: `${g('year')}-${g('month')}-${g('day')}`, time: `${g('hour') === '24' ? '00' : g('hour')}:${g('minute')}` };
}

// ---------- toasts ----------
export function toast(message, type = 'success', ms = 4200) {
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.setAttribute('role', type === 'error' ? 'alert' : 'status');
  el.innerHTML = `${type === 'error' ? icons.alert : type === 'info' ? icons.info : icons.checkCircle}<div>${esc(message)}</div><button class="t-close" aria-label="Dismiss">✕</button>`;
  document.getElementById('toasts').appendChild(el);
  const close = () => el.remove();
  el.querySelector('.t-close').onclick = close;
  setTimeout(close, ms);
}
export const toastError = (err) => toast(err?.message || String(err), 'error', 6500);

// ---------- modal ----------
// Returns { el, close }. onClose runs once when dismissed.
export function modal({ title, subtitle = '', body = '', footer = '', size = '', icon = '', onClose } = {}) {
  const root = document.getElementById('overlay-root');
  const wrap = document.createElement('div');
  wrap.className = 'backdrop';
  wrap.innerHTML = `<div class="modal ${size}" role="dialog" aria-modal="true" aria-label="${esc(title)}">
    <div class="modal-head">${icon}<div><h2>${esc(title)}</h2>${subtitle ? `<p>${subtitle}</p>` : ''}</div>
      <button class="icon-btn" data-close aria-label="Close">${icons.x}</button></div>
    <div class="modal-body">${body}</div>${footer ? `<div class="modal-foot">${footer}</div>` : ''}</div>`;
  root.appendChild(wrap);
  let closed = false;
  const prevFocus = document.activeElement;
  const close = (result) => {
    if (closed) return;
    closed = true;
    wrap.remove();
    document.removeEventListener('keydown', onKey, true);
    prevFocus?.focus?.();
    onClose?.(result);
  };
  const onKey = (e) => { if (e.key === 'Escape' && wrap === root.lastElementChild) { e.stopPropagation(); close(); } };
  document.addEventListener('keydown', onKey, true);
  wrap.addEventListener('mousedown', (e) => { if (e.target === wrap) close(); });
  // Enter in a field submits via the footer's primary button (forms here keep their buttons in the footer).
  wrap.addEventListener('keydown', (e) => {
    const form = e.target.closest?.('form');
    if (e.key !== 'Enter' || !form || form.querySelector('[type=submit]') || !e.target.matches('input:not([type=checkbox]):not([type=radio])')) return;
    e.preventDefault();
    wrap.querySelector('.modal-foot .btn.primary')?.click();
  });
  wrap.querySelectorAll('[data-close]').forEach((b) => b.addEventListener('click', () => close()));
  setTimeout(() => (wrap.querySelector('[autofocus]') || wrap.querySelector('input,select,textarea,button.primary,button.success'))?.focus(), 30);
  return { el: wrap.querySelector('.modal'), close };
}

// Generic confirm. Resolves true/false.
export function confirmDialog({ title, message = '', confirmLabel = 'Confirm', cancelLabel = 'Cancel', danger = false }) {
  return new Promise((resolve) => {
    let result = false;
    const m = modal({
      title,
      subtitle: message,
      icon: `<div class="confirm-icon ${danger ? 'warn' : ''}">${danger ? icons.alert : icons.info}</div>`,
      footer: `<button class="btn" data-close>${esc(cancelLabel)}</button><button class="btn ${danger ? 'danger-solid' : 'primary'}" data-ok>${esc(confirmLabel)}</button>`,
      onClose: () => resolve(result),
    });
    m.el.querySelector('[data-ok]').onclick = () => { result = true; m.close(); };
    m.el.querySelector('.modal-body').remove();
    m.el.querySelector('[data-ok]').focus();
  });
}

// ---------- popover menu ----------
let openMenuEl = null;
export function closeMenu() { openMenuEl?.remove(); openMenuEl = null; }
export function openMenu(anchor, items) {
  closeMenu();
  const el = document.createElement('div');
  el.className = 'menu';
  el.setAttribute('role', 'menu');
  el.innerHTML = items.map((it, i) => it === '-' ? '<hr>' :
    `<button role="menuitem" data-i="${i}" class="${it.danger ? 'danger' : ''}" ${it.disabled ? 'disabled' : ''}>${icons[it.icon] || ''}<span>${esc(it.label)}</span></button>`).join('');
  document.body.appendChild(el);
  const r = anchor.getBoundingClientRect();
  const w = el.offsetWidth, h = el.offsetHeight;
  let left = Math.min(r.right - w, window.innerWidth - w - 8);
  left = Math.max(8, left);
  let top = r.bottom + 4;
  if (top + h > window.innerHeight - 8) top = Math.max(8, r.top - h - 4);
  el.style.left = left + 'px';
  el.style.top = top + 'px';
  el.addEventListener('click', (e) => {
    const b = e.target.closest('button[data-i]');
    if (!b) return;
    closeMenu();
    items[+b.dataset.i].onClick?.();
  });
  openMenuEl = el;
  el.querySelector('button:not([disabled])')?.focus();
}
document.addEventListener('mousedown', (e) => { if (openMenuEl && !openMenuEl.contains(e.target)) closeMenu(); });
document.addEventListener('keydown', (e) => { if (e.key === 'Escape') closeMenu(); });
window.addEventListener('scroll', closeMenu, true);
window.addEventListener('resize', closeMenu);

// ---------- form helpers ----------
export function showFieldErrors(root, fields = {}) {
  root.querySelectorAll('.field .error').forEach((e) => e.remove());
  root.querySelectorAll('.invalid').forEach((e) => e.classList.remove('invalid'));
  let first = null;
  for (const [name, msg] of Object.entries(fields)) {
    const input = root.querySelector(`[name="${name}"]`);
    const field = input?.closest('.field') || root.querySelector(`[data-field="${name}"]`);
    if (input) { input.classList.add('invalid'); first ||= input; }
    if (field) field.insertAdjacentHTML('beforeend', `<div class="error">${esc(msg)}</div>`);
  }
  first?.focus();
  return !!Object.keys(fields).length;
}
export function formData(form) {
  const out = {};
  for (const el of form.elements) {
    if (!el.name) continue;
    if (el.type === 'checkbox') {
      if ('multi' in el.dataset) { (out[el.name] ||= []); if (el.checked) out[el.name].push(el.value); } else out[el.name] = el.checked;
    } else if (el.type === 'radio') { if (el.checked) out[el.name] = el.value; } else out[el.name] = el.value;
  }
  return out;
}
export async function withBusy(btn, fn) {
  const label = btn?.innerHTML;
  if (btn) { btn.disabled = true; btn.innerHTML = 'Working…'; }
  try { return await fn(); } finally { if (btn) { btn.disabled = false; btn.innerHTML = label; } }
}
export function download(url) {
  const a = document.createElement('a');
  a.href = url; a.download = '';
  document.body.appendChild(a); a.click(); a.remove();
}
export function pickFile(accept) {
  return new Promise((resolve) => {
    const input = document.createElement('input');
    input.type = 'file'; input.accept = accept;
    input.onchange = () => resolve(input.files[0] || null);
    input.click();
  });
}
