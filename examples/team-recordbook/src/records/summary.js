function summarize(records) {
  const list = Array.isArray(records) ? records : [];
  let frozenCount = 0;
  let editableCount = 0;
  for (const record of list) {
    if (record && record.frozen) frozenCount += 1;
    else editableCount += 1;
  }
  return {
    totalCount: list.length,
    editableCount,
    frozenCount,
  };
}

module.exports = { summarize };
