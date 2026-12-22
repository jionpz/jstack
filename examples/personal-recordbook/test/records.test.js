const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');
const { addRecord, editTitle, listRecords, validateTitle } = require('../src/records/store');

test('validateTitle trims valid input and rejects blank or oversized titles', () => {
  assert.strictEqual(validateTitle('  买牛奶  '), '买牛奶');
  assert.throws(() => validateTitle('   '), /must not be empty/);
  assert.throws(() => validateTitle('a'.repeat(121)), /at most 120/);
});

test('addRecord and editTitle persist updates cleanly', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-personal-'));
  const file = path.join(dir, 'records.json');
  try {
    const added = addRecord(file, { title: '草稿', body: '内容' });
    assert.strictEqual(added.id, 1);
    const updated = editTitle(file, 1, '正式标题');
    assert.strictEqual(updated.title, '正式标题');
    const loaded = listRecords(file);
    assert.strictEqual(loaded.length, 1);
    assert.strictEqual(loaded[0].title, '正式标题');
    assert.strictEqual(loaded[0].body, '内容');
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
