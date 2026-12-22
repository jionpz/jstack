#!/usr/bin/env node
const {
  defaultFile,
  loadRecords,
  createRecord,
  freezeRecord,
  getSummary,
} = require('../src/records/service');

const USAGE = `Usage:
  recordbook-team create <title> --as <user>
  recordbook-team freeze <id> --as <user>
  recordbook-team list
  recordbook-team summary`;

function extractActor(args) {
  let actorId = null;
  const rest = [];
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--as') {
      if (i + 1 >= args.length) throw new Error('--as expects a user id');
      actorId = args[++i];
    } else {
      rest.push(args[i]);
    }
  }
  return { actorId, rest };
}

function main(argv) {
  const [command, ...args] = argv;
  const file = defaultFile();
  switch (command) {
    case 'create': {
      const { actorId, rest } = extractActor(args);
      const rec = createRecord(file, { title: rest.join(' '), actorId });
      console.log(`Created #${rec.id} ${rec.title} (@${rec.owner})`);
      return;
    }
    case 'freeze': {
      const { actorId, rest } = extractActor(args);
      const rec = freezeRecord(file, rest[0], { actorId });
      console.log(`Frozen #${rec.id}`);
      return;
    }
    case 'list': {
      const records = loadRecords(file);
      if (records.length === 0) {
        console.log('No records.');
        return;
      }
      for (const rec of records) {
        console.log(`#${rec.id} ${rec.title} (@${rec.owner})${rec.frozen ? ' [frozen]' : ''}`);
      }
      return;
    }
    case 'summary': {
      console.log(JSON.stringify(getSummary(file)));
      return;
    }
    default:
      throw new Error(USAGE);
  }
}

try {
  main(process.argv.slice(2));
} catch (err) {
  console.error(err.message);
  process.exitCode = 1;
}
