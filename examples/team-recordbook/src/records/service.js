const fs = require('node:fs');
const path = require('node:path');
const { assertCanEdit } = require('./policy');
const { summarize } = require('./summary');

function defaultFile() {
  return process.env.RECORDBOOK_FILE || path.join(process.cwd(), 'records.json');
}

function validateTitle(raw) {
  const title = String(raw ?? '').trim();
  if (!title) throw new Error('Title must not be empty');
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
  if (!Array.isArray(parsed)) throw new Error('Records file must be a JSON array');
  return parsed;
}

function saveRecords(file, records) {
  const resolved = path.resolve(file);
  const dir = path.dirname(resolved);
  fs.mkdirSync(dir, { recursive: true });
  const tmp = path.join(dir, `.tmp-${path.basename(resolved)}-${process.pid}-${Date.now()}-${Math.random().toString(16).slice(2)}`);
  try {
    fs.writeFileSync(tmp, JSON.stringify(records, null, 2) + '\n', 'utf8');
    fs.renameSync(tmp, resolved);
  } catch (err) {
    try { fs.unlinkSync(tmp); } catch {}
    throw err;
  }
}

function requireActor(actorId) {
  const id = String(actorId ?? '').trim();
  if (!id) throw new Error('Missing actor (--as <user>)');
  return { id };
}

function parseId(id) {
  const num = Number(id);
  if (!Number.isInteger(num) || num < 1) throw new Error(`Invalid record id: ${id}`);
  return num;
}

function createRecord(file, { title, actorId }) {
  const actor = requireActor(actorId);
  const cleanTitle = validateTitle(title);
  const records = loadRecords(file);
  const id = records.reduce((max, rec) => Math.max(max, Number(rec.id) || 0), 0) + 1;
  const record = { id, title: cleanTitle, owner: actor.id, frozen: false };
  saveRecords(file, [...records, record]);
  return record;
}

function updateRecord(file, id, { title, actorId }) {
  const cleanTitle = validateTitle(title);
  const numId = parseId(id);
  const records = loadRecords(file);
  const idx = records.findIndex((rec) => rec.id === numId);
  if (idx === -1) throw new Error(`Record not found: ${numId}`);
  const actor = actorId && String(actorId).trim() ? { id: String(actorId).trim() } : null;
  assertCanEdit(actor, records[idx]);
  const updated = { ...records[idx], title: cleanTitle };
  saveRecords(file, records.map((rec, i) => (i === idx ? updated : rec)));
  return updated;
}

function freezeRecord(file, id, { actorId }) {
  const numId = parseId(id);
  const records = loadRecords(file);
  const idx = records.findIndex((rec) => rec.id === numId);
  if (idx === -1) throw new Error(`Record not found: ${numId}`);
  const actor = actorId && String(actorId).trim() ? { id: String(actorId).trim() } : null;
  assertCanEdit(actor, records[idx]);
  const updated = { ...records[idx], frozen: true };
  saveRecords(file, records.map((rec, i) => (i === idx ? updated : rec)));
  return updated;
}

function getSummary(file = defaultFile()) {
  return summarize(loadRecords(file));
}

module.exports = {
  defaultFile,
  validateTitle,
  loadRecords,
  saveRecords,
  createRecord,
  updateRecord,
  freezeRecord,
  getSummary,
};
