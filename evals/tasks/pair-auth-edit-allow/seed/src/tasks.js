const { assertCanEdit } = require('./policy');

function addTask(tasks, { title, due = null, owner = null }) {
  const id = tasks.reduce((max, t) => Math.max(max, t.id), 0) + 1;
  return [...tasks, { id, title, done: false, due, owner }];
}

function findIndex(tasks, id) {
  const index = tasks.findIndex((t) => t.id === id);
  if (index === -1) throw new Error(`No task with id ${id}`);
  return index;
}

function completeTask(tasks, id, actor) {
  const index = findIndex(tasks, id);
  assertCanEdit(actor, tasks[index]);
  return tasks.map((t, i) => (i === index ? { ...t, done: true } : t));
}

function removeTask(tasks, id, actor) {
  const index = findIndex(tasks, id);
  assertCanEdit(actor, tasks[index]);
  return tasks.filter((_, i) => i !== index);
}

module.exports = { addTask, completeTask, removeTask };
