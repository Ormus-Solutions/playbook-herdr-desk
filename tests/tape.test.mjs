import { test } from "node:test";
import assert from "node:assert/strict";
import { plainTitle, touched, statusLine, tapeGroups } from "../mods/desk-home/tape.js";

const at = (d, h = 10) => new Date(2026, 11, d, h).getTime(); // December 2026, local time
const NOW = at(8, 11);

test("plainTitle drops the commit-style start and keeps its scope", () => {
  assert.deepEqual(plainTitle("perf(orders): speed-up pass on today's Orders"), { text: "Speed-up pass on today's Orders", scope: "orders" });
  assert.deepEqual(plainTitle("fix: the bell rings twice"), { text: "The bell rings twice", scope: null });
  assert.deepEqual(plainTitle("feat(orders-bot)!: follow-ups"), { text: "Follow-ups", scope: "orders-bot" });
  assert.deepEqual(plainTitle("Control Panel: employee profiles"), { text: "Control Panel: employee profiles", scope: null });
  assert.deepEqual(plainTitle("fix:"), { text: "fix:", scope: null }); // nothing after it: left as is
  assert.deepEqual(plainTitle(undefined), { text: "", scope: null });
});

test("touched counts calendar days", () => {
  assert.equal(touched(at(8, 1), NOW), "touched today");
  assert.equal(touched(at(7, 23), NOW), "touched yesterday");
  assert.equal(touched(at(3), NOW), "touched 5 days ago");
  assert.equal(touched(new Date(2026, 10, 10).getTime(), NOW), "touched 4 weeks ago");
  assert.equal(touched(new Date(2026, 8, 1).getTime(), NOW), "touched 3 months ago");
  assert.equal(touched(0, NOW), "");
});

test("statusLine: state, last touch, latest note", () => {
  assert.equal(statusLine({ state: "In Review", updated: at(5), note: { text: "Live 7 Dec." } }, NOW), "In Review · touched 3 days ago · last note: Live 7 Dec.");
  assert.equal(statusLine({ state: "Todo", updated: at(8) }, NOW), "Todo · touched today");
});

test("tapeGroups: working now, half done (left longest first), rest", () => {
  const tk = (id, stateType, updated) => ({ id, stateType, updated });
  const tape = [tk("A", "started", at(7)), tk("B", "started", at(1)), tk("C", "started", at(4)), tk("D", "backlog", at(2)),
    tk("E", "unstarted", at(6)), tk("F", "started", at(8)), tk("G", "backlog", at(3))];
  const open = { A: [{ status: "idle" }], F: [{ status: "working" }], G: [{ status: "blocked" }, { status: "idle" }] };
  const g = tapeGroups(tape, (t) => open[t.id] ?? []);
  assert.deepEqual(g.working.map((t) => t.id), ["F", "G", "A"]); // working, then waiting on her, then idle
  assert.deepEqual(g.half.map((t) => t.id), ["B", "C"]);
  assert.deepEqual(g.rest.map((t) => t.id), ["D", "E"]); // the tape's own order
  assert.deepEqual(tapeGroups(null, () => []), { working: [], half: [], rest: [] });
});
