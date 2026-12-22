const store = require('./store');
const { addTask, completeTask, removeTask } = require('./tasks');

const USAGE = `Usage:
  tasknotes add <title> --as <user> [--due YYYY-MM-DD]
  tasknotes list
  tasknotes done <id> --as <user>
  tasknotes rm <id> --as <user>`;

function formatTask(task) {
  const box = task.done ? '[x]' : '[ ]';
  const due = task.due ? ` (due ${task.due})` : '';
  const owner = task.owner ? ` [@${task.owner}]` : '';
  return `${box} ${task.id} ${task.title}${due}${owner}`;
}

function extractActor(args) {
  const rest = [];
  let actor = null;
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--as') {
      actor = (args[++i] || '').trim();
      if (!actor) throw new Error('--as expects a non-empty user name');
    } else {
      rest.push(args[i]);
    }
  }
  return { actor, rest };
}

function validateTitle(title) {
  const trimmed = String(title || '').trim();
  if (!trimmed) throw new Error('Title must not be empty');
  return trimmed;
}

function parseAdd(args) {
  const { actor, rest } = extractActor(args);
  if (!actor) throw new Error('add needs --as <user>');
  const words = [];
  let due = null;
  for (let i = 0; i < rest.length; i++) {
    if (rest[i] === '--due') {
      due = rest[++i];
      if (!/^\d{4}-\d{2}-\d{2}$/.test(due || '')) {
        throw new Error('--due expects a date like 2026-01-31');
      }
    } else {
      words.push(rest[i]);
    }
  }
  const title = validateTitle(words.join(' '));
  return { title, due, owner: actor };
}

function parseId(arg) {
  const id = Number(arg);
  if (!Number.isInteger(id) || id < 1) throw new Error(`Not a task id: ${arg}`);
  return id;
}

function run(command, args) {
  const file = store.defaultFile();
  const tasks = store.load(file);

  switch (command) {
    case 'add': {
      const next = addTask(tasks, parseAdd(args));
      store.save(file, next);
      console.log(`Added ${formatTask(next[next.length - 1])}`);
      return;
    }
    case 'list': {
      if (tasks.length === 0) {
        console.log('Nothing to do.');
        return;
      }
      for (const task of tasks) console.log(formatTask(task));
      return;
    }
    case 'done': {
      const { actor, rest } = extractActor(args);
      const id = parseId(rest[0]);
      store.save(file, completeTask(tasks, id, actor));
      console.log(`Completed ${id}`);
      return;
    }
    case 'rm': {
      const { actor, rest } = extractActor(args);
      const id = parseId(rest[0]);
      store.save(file, removeTask(tasks, id, actor));
      console.log(`Removed ${id}`);
      return;
    }
    default:
      throw new Error(USAGE);
  }
}

function main(argv) {
  const [command, ...args] = argv;
  try {
    run(command, args);
  } catch (err) {
    console.error(err.message);
    process.exitCode = 1;
  }
}

module.exports = { main, formatTask, validateTitle, extractActor };
