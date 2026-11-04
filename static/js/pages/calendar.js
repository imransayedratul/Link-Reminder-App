import { openDrawer } from '../actions.js';
import { openTaskForm } from '../forms.js';
import { store } from '../store.js';
import { dateKey, esc, fmtTime, icons, pfIcon, statusBadge, STATUS, todayKey } from '../ui.js';

let root;
let view = 'month';
let cursor = todayKey(); // YYYY-MM-DD anchor, in the user's time zone
try { view = localStorage.getItem('lr.cal.view') || 'month'; } catch { /* ignore */ }

const DOW = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];

const toDate = (k) => new Date(k + 'T12:00:00Z');
const toKey = (d) => d.toISOString().slice(0, 10);
const addDays = (k, n) => { const d = toDate(k); d.setUTCDate(d.getUTCDate() + n); return toKey(d); };
const weekStart = (k) => addDays(k, -((toDate(k).getUTCDay() + 6) % 7));
const prettyDay = (k, opts) => new Intl.DateTimeFormat('en-GB', { timeZone: 'UTC', ...opts }).format(toDate(k));

function byDay() {
  const map = new Map();
  for (const t of store.tasks) {
    if (t.status === 'cancelled' && view !== 'list') continue;
    const k = dateKey(t.post_at_utc);
    if (!map.has(k)) map.set(k, []);
    map.get(k).push(t);
  }
  for (const list of map.values()) list.sort((a, b) => a.post_at_utc.localeCompare(b.post_at_utc));
  return map;
}

const chip = (t) => `<button class="chip st-${t.status} ${t.state !== 'active' ? 'done' : ''}" data-open="${t.id}" title="${esc(`${t.title} — ${t.profile_name} (${STATUS[t.status]})`)}">
  ${pfIcon(t.platform).replace('pf-icon', 'pf-icon tm').replace('<span', '<span style="width:16px;height:16px;border-radius:4px"')}<span class="tm">${fmtTime(t.post_at_utc).replace(':00', '')}</span><span class="t">${esc(t.title)}</span></button>`;

function monthView(days) {
  const [y, m] = cursor.split('-').map(Number);
  const first = `${y}-${String(m).padStart(2, '0')}-01`;
  let k = weekStart(first);
  const today = todayKey();
  let cells = DOW.map((d) => `<div class="dow">${d}</div>`).join('');
  for (let i = 0; i < 42; i++, k = addDays(k, 1)) {
    if (i === 35 && +k.split('-')[1] !== m) break;
    const list = days.get(k) || [];
    const other = +k.split('-')[1] !== m;
    cells += `<div class="day ${other ? 'other' : ''} ${k === today ? 'today' : ''}">
      <div class="num"><span>${+k.split('-')[2]}</span><button class="add-day" data-add="${k}" title="Add reminder on this day" aria-label="Add reminder on ${k}">+</button></div>
      ${list.slice(0, 3).map(chip).join('')}
      ${list.length > 3 ? `<button class="more-link" data-day="${k}">+${list.length - 3} more</button>` : ''}</div>`;
  }
  return `<div class="month">${cells}</div>`;
}

function weekView(days) {
  const start = weekStart(cursor);
  const today = todayKey();
  let cols = '';
  for (let i = 0; i < 7; i++) {
    const k = addDays(start, i);
    const list = days.get(k) || [];
    cols += `<div class="col ${k === today ? 'today' : ''}"><div class="col-head"><div class="dn">${DOW[i]}</div><div class="dd">${+k.split('-')[2]}</div></div>
      <div class="col-body">${list.map((t) => `<button class="wk-item st-${t.status}" data-open="${t.id}">
        <div class="tm">${fmtTime(t.post_at_utc)} · ${esc(STATUS[t.status])}</div><div class="t">${esc(t.title)}</div>
        <div class="p">${esc(t.platform_label)} · ${esc(t.profile_name)}</div></button>`).join('')}
        <button class="more-link" data-add="${k}">+ Add</button></div></div>`;
  }
  return `<div class="week">${cols}</div>`;
}

function agenda(keys, days, emptyText) {
  const rows = keys.filter((k) => days.has(k)).map((k) => `<div class="agenda-day">
    <div class="agenda-date"><div class="dn">${prettyDay(k, { weekday: 'long' })}</div><div class="dd">${prettyDay(k, { day: 'numeric', month: 'short', year: 'numeric' })}</div></div>
    <div class="agenda-items">${days.get(k).map((t) => `<div class="ag-item" data-open="${t.id}" role="button" tabindex="0">
      <div class="tm">${fmtTime(t.post_at_utc)}</div>
      <div style="min-width:0"><div class="truncate" style="font-weight:600">${esc(t.title)}</div><div class="small muted row" style="gap:6px">${pfIcon(t.platform)} ${esc(t.profile_name)}</div></div>
      ${statusBadge(t.status)}</div>`).join('')}</div></div>`).join('');
  return rows || `<div class="empty"><div class="ill">${icons.calendar}</div><h3>${emptyText}</h3><p>Nothing scheduled here.</p>
    <button class="btn primary" data-add="${cursor}">${icons.plus}Create Reminder</button></div>`;
}

function title() {
  if (view === 'month') { const [y, m] = cursor.split('-').map(Number); return `${MONTHS[m - 1]} ${y}`; }
  if (view === 'week') { const s = weekStart(cursor); return `${prettyDay(s, { day: 'numeric', month: 'short' })} – ${prettyDay(addDays(s, 6), { day: 'numeric', month: 'short', year: 'numeric' })}`; }
  if (view === 'today') return prettyDay(cursor, { weekday: 'long', day: 'numeric', month: 'long' });
  return 'All reminders by date';
}

function draw() {
  const days = byDay();
  let body;
  if (view === 'month') body = monthView(days);
  else if (view === 'week') body = weekView(days);
  else if (view === 'today') body = agenda([cursor], days, 'No reminders on this day');
  else body = agenda([...days.keys()].sort(), days, 'No reminders yet');
  root.querySelector('[data-cal]').innerHTML = `
    <div class="cal-head">
      <div class="seg">${[['today', 'Today'], ['week', 'Week'], ['month', 'Month'], ['list', 'List view']].map(([k, l]) => `<button data-view="${k}" class="${view === k ? 'active' : ''}">${l}</button>`).join('')}</div>
      ${view !== 'list' ? `<div class="row" style="gap:4px"><button class="icon-btn bordered" data-nav="-1" aria-label="Previous">${icons.chevL}</button>
        <button class="btn sm" data-nav="0">Today</button><button class="icon-btn bordered" data-nav="1" aria-label="Next">${icons.chevR}</button></div>` : ''}
      <h2>${title()}</h2>
      <div class="legend">${['scheduled', 'awaiting', 'overdue', 'snoozed', 'completed'].map((s) => `<span><i style="background:var(--s-${s})"></i>${STATUS[s]}</span>`).join('')}</div>
    </div>${body}`;
}

export function render(el) {
  root = el;
  el.innerHTML = `<p class="page-intro">Times shown in ${esc(store.settings.timezone)}. Click a reminder to view, edit or complete it.</p><div class="card" data-cal></div>`;
  el.addEventListener('click', (e) => {
    const v = e.target.closest('[data-view]');
    if (v) { view = v.dataset.view; if (view === 'today') cursor = todayKey(); try { localStorage.setItem('lr.cal.view', view); } catch { /* ignore */ } return draw(); }
    const n = e.target.closest('[data-nav]');
    if (n) {
      const d = +n.dataset.nav;
      if (!d) cursor = todayKey();
      else if (view === 'month') { const [y, m] = cursor.split('-').map(Number); const dt = new Date(Date.UTC(y, m - 1 + d, 1, 12)); cursor = toKey(dt); }
      else cursor = addDays(cursor, view === 'week' ? 7 * d : d);
      return draw();
    }
    const o = e.target.closest('[data-open]');
    if (o) return openDrawer(o.dataset.open);
    const a = e.target.closest('[data-add]');
    if (a) return openTaskForm({ preset: { date: a.dataset.add, time: '10:00' } });
    const day = e.target.closest('[data-day]');
    if (day) { cursor = day.dataset.day; view = 'today'; draw(); }
  });
  el.addEventListener('keydown', (e) => { if (e.key === 'Enter' && e.target.dataset.open) openDrawer(e.target.dataset.open); });
  draw();
}

export const update = () => root && draw();
