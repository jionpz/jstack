class PermissionError extends Error {
  constructor(message) {
    super(message);
    this.name = 'PermissionError';
  }
}

function canEdit(actor, record) {
  if (!actor || typeof actor.id !== 'string' || !actor.id.trim()) return false;
  if (!record || typeof record.owner !== 'string') return false;
  return actor.id === record.owner && !record.frozen;
}

function assertCanEdit(actor, record) {
  if (!actor || typeof actor.id !== 'string' || !actor.id.trim()) {
    throw new PermissionError('Authentication required (--as <user>)');
  }
  if (!record) {
    throw new Error('Record not found');
  }
  if (record.frozen) {
    throw new PermissionError(`Record #${record.id} is frozen and cannot be edited`);
  }
  if (!canEdit(actor, record)) {
    throw new PermissionError(`User ${actor.id} cannot edit record #${record.id}`);
  }
}

module.exports = { PermissionError, canEdit, assertCanEdit };
