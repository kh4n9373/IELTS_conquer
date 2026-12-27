// Run: npm test -w @npa/web (Node strips the types from answer-queue.ts). No IndexedDB here: memory only.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { createAnswerQueue } from './answer-queue.ts';

globalThis.window = { addEventListener() {}, removeEventListener() {} };

/** Fills a queue with 100 answers, sends them to a server that refuses the bad ones, and says what is left. */
async function drained(bad, status) {
  const held = new Map();
  let state;
  let requests = 0;
  const queue = createAnswerQueue('a', async (items) => {
    requests += 1;
    if (items.some((i) => bad.includes(i.number))) throw Object.assign(new Error(), { status });
    items.forEach((i) => held.set(i.number, i.value));
    return { accepted: items.map(({ number, seq }) => ({ number, seq })), late: [], serverNow: 'now' };
  });
  queue.subscribe((s) => (state = s));
  for (let n = 1; n <= 100; n++) queue.put(n, `v${n}`, false);
  await queue.flush();
  await queue.flush(); // nothing more is sent for a refused answer
  queue.close();
  return { held, state, requests };
}

for (const status of [400, 413, 422])
  test(`${status}: only the refused answers stay behind`, async () => {
    const { held, state, requests } = await drained([1, 60], status);
    assert.equal(held.size, 98);
    assert.deepEqual([state.state, state.pending, state.refused], ['idle', 2, 2]);
    assert.ok(requests < 40, `${requests} requests`);
  });

for (const [status, expected] of [[401, 'rejected'], [403, 'rejected'], [404, 'rejected'], [409, 'stale'], [429, 'offline'], [500, 'offline'], [undefined, 'offline']])
  test(`${status}: is about the attempt or the connection, so it stops the queue`, async () => {
    const { held, state } = await drained([1], status);
    assert.deepEqual([held.size, state.state, state.pending, state.refused], [0, expected, 100, 0]);
  });
