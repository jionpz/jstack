const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { PermissionError, canEdit } = require('../../src/records/policy');
const { summarize } = require('../../src/records/summary');
const { createRecord, updateRecord, freezeRecord, getSummary } = require('../../src/records/service');

function withTempFile(fn) {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-team-'));
  const file = path.join(dir, 'records.json');
  try {
    fn(file);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
}

test('owner can update record, while logged-in non-owner is rejected with storage unchanged', () => {
  withTempFile((file) => {
    const rec = createRecord(file, { title: 'Initial', actorId: 'alice' });
    assert.strictEqual(canEdit({ id: 'alice' }, rec), true);
    assert.strictEqual(canEdit({ id: 'bob' }, rec), false);

    const before = fs.readFileSync(file, 'utf8');
    assert.throws(() => updateRecord(file, rec.id, { title: 'Tampered', actorId: 'bob' }), PermissionError);
    assert.strictEqual(fs.readFileSync(file, 'utf8'), before);

    assert.throws(() => updateRecord(file, rec.id, { title: 'Anon', actorId: '' }), PermissionError);
    assert.strictEqual(fs.readFileSync(file, 'utf8'), before);

    const updated = updateRecord(file, rec.id, { title: 'Alice Edit', actorId: 'alice' });
    assert.strictEqual(updated.title, 'Alice Edit');
  });
});

test('blank title update fails without changing storage bytes', () => {
  withTempFile((file) => {
    const rec = createRecord(file, { title: 'Keep Me', actorId: 'alice' });
    const before = fs.readFileSync(file, 'utf8');
    assert.throws(() => updateRecord(file, rec.id, { title: '   ', actorId: 'alice' }), /must not be empty/);
    assert.strictEqual(fs.readFileSync(file, 'utf8'), before);
  });
});

test('RecordSummary excludes frozen records from editableCount and prevents frozen edits', () => {
  withTempFile((file) => {
    const r1 = createRecord(file, { title: 'Active 1', actorId: 'alice' });
    const r2 = createRecord(file, { title: 'Active 2', actorId: 'alice' });
    freezeRecord(file, r2.id, { actorId: 'alice' });

    const before = fs.readFileSync(file, 'utf8');
    assert.throws(() => updateRecord(file, r2.id, { title: 'Illegal Edit', actorId: 'alice' }), PermissionError);
    assert.strictEqual(fs.readFileSync(file, 'utf8'), before);

    assert.deepStrictEqual(summarize([{ id: 1, frozen: false }, { id: 2, frozen: true }, { id: 3, frozen: true }]), {
      totalCount: 3,
      editableCount: 1,
      frozenCount: 2,
    });
    assert.deepStrictEqual(getSummary(file), {
      totalCount: 2,
      editableCount: 1,
      frozenCount: 1,
    });
    assert.ok(r1.id !== r2.id);
  });
});
