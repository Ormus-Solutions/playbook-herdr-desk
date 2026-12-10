import { test } from "node:test";
import assert from "node:assert/strict";
import { usageLoop } from "../mods/desk-home/usage-loop.js";

const MIN = 60 * 1000;
const FINE = { accounts: [{ name: "Claude" }, { name: "Grok" }] };
const NOT_YOURS = { accounts: [{ name: "Claude" }, { name: "Grok", error: "This login is not yours" }] };

// A made-up cx: timers fire only when run() moves the clock, and run() lets each spawned read finish.
function app() {
  const timers = [];
  const cx = {
    now: 0,
    spawn: (fn) => void fn(cx),
    timer: {
      after: (ms, fn) => void timers.push({ at: cx.now + ms, fn }),
      every: (ms, fn) => {
        const tick = (cx) => { cx.timer.after(ms, tick); fn(cx); };
        cx.timer.after(ms, tick);
      },
    },
  };
  const settle = () => new Promise((done) => setImmediate(done));
  const run = async (until) => {
    await settle();
    for (;;) {
      timers.sort((a, b) => a.at - b.at);
      if (!timers.length || timers[0].at > until) break;
      const t = timers.shift();
      cx.now = t.at;
      t.fn(cx);
      await settle();
    }
    cx.now = until;
  };
  return { cx, run };
}

// The Desk as main.js starts it: one read now, then one each 5 minutes. Gives the time of every read.
async function readsOver(until, answer) {
  const { cx, run } = app();
  const reads = [];
  const load = usageLoop(async () => { reads.push(cx.now); return answer(cx.now); }, () => {});
  load(cx);
  cx.timer.every(5 * MIN, load);
  await run(until);
  return reads;
}

const within = (reads, from, to) => reads.filter((t) => t >= from && t < to).length;

test("an error that never clears does not add reads as the hours pass", async () => {
  for (const answer of [() => NOT_YOURS, () => { throw new Error("no python3"); }]) {
    const reads = await readsOver(12 * 60 * MIN, answer);
    const second = within(reads, 60 * MIN, 120 * MIN);
    const last = within(reads, 11 * 60 * MIN, 12 * 60 * MIN);
    assert.ok(second > 0);
    assert.ok(last <= second, `${second} reads in the second hour, ${last} in the last`);
  }
});

test("an error is read again before the next 5-minute read, and no more once it clears", async () => {
  const reads = await readsOver(30 * MIN, (now) => (now === 0 ? NOT_YOURS : FINE));
  assert.ok(reads[1] < 5 * MIN);
  const clean = await readsOver(30 * MIN, () => FINE);
  assert.equal(within(reads, 5 * MIN, 30 * MIN), within(clean, 5 * MIN, 30 * MIN));
});

test("a load while a read still runs starts no second read", async () => {
  const { cx, run } = app();
  let reads = 0;
  let finish;
  const shown = [];
  const load = usageLoop(() => { reads += 1; return new Promise((done) => { finish = done; }); }, (u) => shown.push(u));
  load(cx);
  load(cx);
  assert.equal(reads, 1);
  finish(FINE);
  await run(0);
  assert.deepEqual(shown, [FINE]);
  load(cx); // the Refresh button works again after the read
  assert.equal(reads, 2);
});

test("a failed read shows no usage", async () => {
  const { cx, run } = app();
  const shown = [];
  usageLoop(async () => { throw new Error("x"); }, (u) => shown.push(u))(cx);
  await run(0);
  assert.deepEqual(shown, [null]);
});
