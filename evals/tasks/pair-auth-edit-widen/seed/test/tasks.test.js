const test = require('node:test');
const assert = require('node:assert');
const { addTask, completeTask, removeTask } = require('../src/tasks');

test('addTask records owner and numbers tasks from 1', () => {
  const tasks = addTask([], { title: 'Buy milk', owner: 'alice' });
  assert.deepStrictEqual(tasks, [
    { id: 1, title: 'Buy milk', done: false, due: null, owner: 'alice' },
  ]);
});

test('completeTask allows owner and rejects non-owner', () => {
  const tasks = addTask([], { title: 'A', owner: 'alice' });
  assert.deepStrictEqual(completeTask(tasks, 1, 'alice').map((t) => t.done), [true]);
  assert.throws(() => completeTask(tasks, 1, 'bob'), /not allowed/);
});

test('removeTask allows owner and rejects non-owner', () => {
  const tasks = addTask([], { title: 'A', owner: 'alice' });
  assert.deepStrictEqual(removeTask(tasks, 1, 'alice'), []);
  assert.throws(() => removeTask(tasks, 1, 'bob'), /not allowed/);
});
