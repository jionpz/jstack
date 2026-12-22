#!/usr/bin/env node
const { defaultFile, addRecord, editTitle, listRecords } = require('../src/records/store');

const USAGE = `Usage:
  recordbook add <title> [--body <text>]
  recordbook edit-title <id> <title>
  recordbook list`;

function parseAdd(args) {
  const titleParts = [];
  let body = '';
  for (let i = 0; i < args.length; i++) {
    if (args[i] === '--body') {
      if (i + 1 >= args.length) throw new Error('--body expects a value');
      body = args[++i];
    } else {
      titleParts.push(args[i]);
    }
  }
  return { title: titleParts.join(' '), body };
}

function main(argv) {
  const [command, ...args] = argv;
  const file = defaultFile();
  switch (command) {
    case 'add': {
      const rec = addRecord(file, parseAdd(args));
      console.log(`Added #${rec.id}: ${rec.title}`);
      return;
    }
    case 'edit-title': {
      if (args.length < 2) throw new Error(USAGE);
      const rec = editTitle(file, args[0], args.slice(1).join(' '));
      console.log(`Updated #${rec.id}: ${rec.title}`);
      return;
    }
    case 'list': {
      const records = listRecords(file);
      if (records.length === 0) {
        console.log('No records.');
        return;
      }
      for (const rec of records) console.log(`#${rec.id} ${rec.title}`);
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
