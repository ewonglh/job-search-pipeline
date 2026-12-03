import assert from 'node:assert/strict';
import {EventEmitter} from 'node:events';
import {mkdtempSync, readdirSync, rmSync, rmdirSync, symlinkSync} from 'node:fs';
import {tmpdir} from 'node:os';
import {dirname, join} from 'node:path';
import {Writable} from 'node:stream';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {isMainModule, run} from './run-email-ingest.mjs';

class Child extends EventEmitter {
  constructor() {
    super();
    this.stderr = new EventEmitter();
    this.input = '';
    this.stdin = new Writable({write: (chunk, _encoding, done) => {
      this.input += chunk.toString();
      done();
    }});
  }
  kill() {}
}

const secret = ['pipe', 'only', 'runtime', 'value'].join('-');
const child = new Child();
const temp = mkdtempSync(join(tmpdir(), 'email-ingest-pipe-'));
let argv;
let childEnv;
process.env.SYNTHETIC_SECRET_CANARY = secret;
let logs = '';
const oldError = process.stderr.write;
process.stderr.write = function (chunk, ...rest) { logs += String(chunk); return oldError.call(this, chunk, ...rest); };
try {
  const exit = run(['--mode', 'initial'], {
    readConfig: async () => ({plugins: {entries: {imap: {config: {accounts: {
      synthetic: {host: 'mail.example.invalid', port: 993,
        user: 'user@example.invalid', password: {source: 'secret-ref'}}
    }}}}}}),
    resolveSecret: async () => secret,
    spawn: (_program, args, options) => {
      argv = args;
      childEnv = options.env;
      assert.deepEqual(options.stdio, ['pipe', 'inherit', 'pipe']);
      process.nextTick(() => child.emit('exit', 0));
      return child;
    },
    deadlineMs: 100,
  });
  assert.equal(await exit, 0);
  assert.equal(JSON.parse(child.input).password, secret);
  assert.equal(argv.includes(secret), false);
  assert.equal(Object.values(childEnv).includes(secret), false);
  assert.equal(Object.hasOwn(childEnv, 'SYNTHETIC_SECRET_CANARY'), false);
  assert.equal(argv.includes('--mode'), true);
  assert.equal(logs.includes(secret), false);
  assert.deepEqual(readdirSync(temp), []);

  await assert.rejects(run(['--password', secret], {
    readConfig: async () => { throw new Error(secret); },
  }), /managed_email_ingestion_unavailable/);
  assert.equal(logs.includes(secret), false);
} finally {
  process.stderr.write = oldError;
  delete process.env.SYNTHETIC_SECRET_CANARY;
  rmdirSync(temp);
}

// A script launched through a linked directory is still the main module.
const adapterPath = join(dirname(fileURLToPath(import.meta.url)), 'run-email-ingest.mjs');
const adapterUrl = pathToFileURL(adapterPath).href;
assert.equal(isMainModule(adapterPath, adapterUrl), true);
assert.equal(isMainModule(undefined, adapterUrl), false);
assert.equal(isMainModule(join(dirname(adapterPath), 'test_run_email_ingest.mjs'), adapterUrl), false);
const linkRoot = mkdtempSync(join(tmpdir(), 'synthetic-ingest-link-'));
try {
  let linked = null;
  try {
    symlinkSync(dirname(adapterPath), join(linkRoot, 'scripts'), 'dir');
    linked = join(linkRoot, 'scripts', 'run-email-ingest.mjs');
  } catch (_) {
    // Symlink creation can be unavailable without extra privileges on Windows.
  }
  if (linked) assert.equal(isMainModule(linked, adapterUrl), true);
} finally {
  // Remove only the link itself, never the directory it points at.
  rmSync(join(linkRoot, 'scripts'), {force: true});
  rmdirSync(linkRoot);
}
console.log('test_run_email_ingest: all assertions passed');
