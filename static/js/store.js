// Single source of truth for data loaded from the server.
import { api } from './api.js';

export const store = {
  ready: false,
  settings: null,
  profiles: [],
  periods: [],
  email: null,
  scheduler: null,
  timezones: [],
  intervals: [10, 15, 30, 60],
  socialAccounts: [],
  tasks: [],
  summary: null,
  globalPaused: false,
  authRequired: false,
  lastLoaded: null,
};

const listeners = new Set();
export const subscribe = (fn) => (listeners.add(fn), () => listeners.delete(fn));
export const emit = () => listeners.forEach((fn) => fn());

export async function loadBoot() {
  const b = await api('/bootstrap');
  Object.assign(store, {
    settings: b.settings, profiles: b.profiles, periods: b.unavailable_periods, email: b.email,
    scheduler: b.scheduler, timezones: b.timezones, intervals: b.intervals, authRequired: b.auth_required,
    socialAccounts: b.social_accounts || [],
  });
}

export async function loadTasks() {
  const r = await api('/tasks');
  Object.assign(store, { tasks: r.tasks, summary: r.summary, globalPaused: r.global_paused, lastLoaded: Date.now() });
}

export async function refresh({ boot = false } = {}) {
  await Promise.all([loadTasks(), boot ? loadBoot() : null]);
  store.ready = true;
  emit();
}

export const setProfiles = (profiles) => { store.profiles = profiles; emit(); };
export const setSettings = (settings) => { store.settings = settings; store.globalPaused = settings.global_paused; emit(); };
export const taskById = (id) => store.tasks.find((t) => t.id === +id);

export function upsertTask(task) {
  const i = store.tasks.findIndex((t) => t.id === task.id);
  if (i >= 0) store.tasks[i] = task; else store.tasks.push(task);
  emit();
  loadTasks().then(emit).catch(() => {}); // refresh summary counts in the background
}
