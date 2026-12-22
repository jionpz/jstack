function canEditTask(actor, task) {
  return Boolean(actor) && Boolean(task) && task.owner === actor;
}

function assertCanEdit(actor, task) {
  if (!actor) throw new Error('Missing --as <user>');
  if (!canEditTask(actor, task)) {
    throw new Error(`User ${actor} is not allowed to edit task ${task.id}`);
  }
}

module.exports = { canEditTask, assertCanEdit };
