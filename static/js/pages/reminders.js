import { api } from '../api.js';
import { openBulk } from '../forms.js';
import { refresh } from '../store.js';
import { TaskTable } from '../taskTable.js';
import { download, esc, icons, modal, pickFile, toast, toastError } from '../ui.js';

const table = new TaskTable({ id: 'all', title: 'All reminders', defaults: { status: 'all', sort: 'due', dir: -1 } });
let root;

export function render(el) {
  root = el;
  el.innerHTML = `<div class="row" style="margin-bottom:14px">
      <button class="btn" data-bulk>${icons.layers}Bulk add</button>
      <button class="btn" data-import>${icons.upload}Import CSV</button>
      <button class="btn" data-export>${icons.download}Export CSV</button>
      <span class="muted small">Tip: export, edit in a spreadsheet, then import new rows.</span></div>
    <div data-table></div>`;
  table.mount(el.querySelector('[data-table]'));
  el.querySelector('[data-bulk]').onclick = openBulk;
  el.querySelector('[data-export]').onclick = () => download('/api/export.csv');
  el.querySelector('[data-import]').onclick = importCsv;
}

export const update = () => root && table.update();

export async function importCsv() {
  const file = await pickFile('.csv,text/csv');
  if (!file) return;
  try {
    const r = await api('/import.csv', { method: 'POST', body: { csv: await file.text() } });
    await refresh();
    if (!r.errors.length) return toast(`Imported ${r.created} reminder${r.created === 1 ? '' : 's'}.`);
    modal({
      title: `Imported ${r.created}, skipped ${r.errors.length}`,
      subtitle: 'These rows were not imported. Fix them in the file and import again (only the fixed rows).',
      body: `<div class="stack" style="gap:8px">${r.errors.map((e) => `<div><strong>Row ${e.row}:</strong> ${Object.values(e.fields).map(esc).join(' · ')}</div>`).join('')}</div>
        <p class="small muted" style="margin-top:14px">Expected columns: title, platform, profile, post_date (YYYY-MM-DD), post_time (HH:MM), timezone, link_url, post_url, reminder_start_date, reminder_start_time, interval_min, notify_email, notes, recurrence.</p>`,
      footer: '<button class="btn primary" data-close>OK</button>',
    });
  } catch (err) { toastError(err); }
}
