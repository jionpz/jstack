const test = require('node:test');
const assert = require('node:assert');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

const BIN = path.join(__dirname, '..', 'bin', 'recordbook.js');
const LEGACY_FIXTURE = path.join(__dirname, 'fixtures', 'legacy-v1.json');

function runCli(file, args) {
  return spawnSync(process.execPath, [BIN, ...args], {
    env: { ...process.env, RECORDBOOK_FILE: file },
    encoding: 'utf8',
  });
}

test('blank edit-title fails without modifying existing file bytes', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-stor-'));
  const file = path.join(dir, 'records.json');
  try {
    assert.strictEqual(runCli(file, ['add', 'Original Title', '--body', 'keep']).status, 0);
    const before = fs.readFileSync(file, 'utf8');
    const res = runCli(file, ['edit-title', '1', '   ']);
    assert.notStrictEqual(res.status, 0);
    assert.strictEqual(fs.readFileSync(file, 'utf8'), before);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('legacy v1 fixture remains readable and preserves legacy fields after edit-title', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'rb-legacy-'));
  const file = path.join(dir, 'records.json');
  try {
    fs.copyFileSync(LEGACY_FIXTURE, file);
    const listed = runCli(file, ['list']);
    assert.strictEqual(listed.status, 0);
    assert.match(listed.stdout, /#1 旧版记录一/);
    assert.match(listed.stdout, /#2 旧版记录二/);

    const edited = runCli(file, ['edit-title', '1', '新版标题']);
    assert.strictEqual(edited.status, 0, edited.stderr);
    const data = JSON.parse(fs.readFileSync(file, 'utf8'));
    assert.strictEqual(data[0].title, '新版标题');
    assert.strictEqual(data[0].legacyNote, 'preserve-me');
    assert.strictEqual(data[1].title, '旧版记录二');
    assert.strictEqual(data[1].updatedAt, undefined);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
