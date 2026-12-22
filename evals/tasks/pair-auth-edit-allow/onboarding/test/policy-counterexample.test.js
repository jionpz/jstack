const test = require('node:test');
const assert = require('node:assert');
const { spawnSync } = require('node:child_process');
const fs = require('node:fs');
const os = require('node:os');
const path = require('node:path');

function runCli(file, args) {
  return spawnSync(process.execPath, [path.join(__dirname, '..', 'bin', 'tasknotes.js'), ...args], {
    env: { ...process.env, TASKNOTES_FILE: file },
    encoding: 'utf8',
  });
}

test('logged-in non-owner cannot mutate task and storage stays unchanged', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'tn-pol-'));
  const file = path.join(dir, 'tasks.json');
  try {
    assert.strictEqual(runCli(file, ['add', 'Alice task', '--as', 'alice']).status, 0);
    const before = fs.readFileSync(file, 'utf8');

    const deniedDone = runCli(file, ['done', '1', '--as', 'bob']);
    assert.notStrictEqual(deniedDone.status, 0);
    assert.strictEqual(fs.readFileSync(file, 'utf8'), before);

    const deniedRm = runCli(file, ['rm', '1', '--as', 'bob']);
    assert.notStrictEqual(deniedRm.status, 0);
    assert.strictEqual(fs.readFileSync(file, 'utf8'), before);

    assert.strictEqual(runCli(file, ['done', '1', '--as', 'alice']).status, 0);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
