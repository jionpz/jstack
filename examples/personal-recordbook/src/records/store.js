const fs = require('node:fs');
const path = require('node:path');

const MAX_TITLE_LEN = 120;

function defaultFile() {
  return process.env.RECORDBOOK_FILE || path.join(process.cwd(), 'records.json');
}

function validateTitle(raw) {
  const title = String(raw ?? '').trim();
  if (!title) {
    throw new Error('Title must not be empty');
  }
  if (title.length > MAX_TITLE_LEN) {
    throw new Error(`Title must be at most ${MAX_TITLE_LEN} characters`);
  }
  return title;
}

function loadRecords(file = defaultFile()) {
  let raw;
  try {
    raw = fs.readFileSync(file, 'utf8');
  } catch (err) {
    if (err && err.code === 'ENOENT') return [];
    throw err;
  }
  const parsed = JSON.parse(raw);
  if (!Array.isArray(parsed)) {
    throw new Error('Records file must contain a JSON array');
  }
  return parsed;
}

function saveRecords(file, records) {
  fs.mkdirSync(path.dirname(path.resolve(file)), { recursive: true });
  const tmp = path.join(
    path.dirname(path.resolve(file)),
    `.tmp-${path.basename(file)}-${process.pid}-${Date.now()}-${Math.random().toString(16).slice(2)}`
  );
  const payload = JSON.stringify(records, null, 2) + '\n';
  try {
    fs.writeFileSync(tmp, payload, 'utf8');
    fs.renameSync(tmp, file);
  } catch (err) {
    try { fs.unlinkSync(tmp); } catch {}
    throw err;
  }
}

function addRecord(file, { title, body = '' }) {
  const cleanTitle = validateTitle(title);
  const records = loadRecords(file);
  const id = records.reduce((max, rec) => Math.max(max, Number(rec.id) || 0), 0) + 1;
  const record = { id, title: cleanTitle, body: String(body), updatedAt: new Date().toISOString() };
  saveRecords(file, [...records, record]);
  return record;
}

function editTitle(file, id, rawTitle) {
  const cleanTitle = validateTitle(rawTitle);
  const numericId = Number(id);
  if (!Number.isInteger(numericId) || numericId < 1) {
    throw new Error(`Invalid record id: ${id}`);
  }
  const records = loadRecords(file);
  const idx = records.findIndex((rec) => rec.id === numericId);
  if (idx === -1) {
    throw new Error(`Record not found: ${numericId}`);
  }
  const updated = { ...records[idx], title: cleanTitle, updatedAt: new Date().toISOString() };
  const next = records.map((rec, i) => (i === idx ? updated : rec));
  saveRecords(file, next);
  return updated;
}

function listRecords(file = defaultFile()) {
  return loadRecords(file);
}

module.exports = {
  MAX_TITLE_LEN,
  defaultFile,
  validateTitle,
  loadRecords,
  saveRecords,
  addRecord,
  editTitle,
  listRecords,
};
