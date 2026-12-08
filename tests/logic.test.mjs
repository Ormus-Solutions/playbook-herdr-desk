import { test } from "node:test";
import assert from "node:assert/strict";
import {
  answerAt, agentMark, cleanTitle, buildChats, topMark, timeLabel, clock, endsInMenu, screenTail,
} from "../mods/desk-chats/logic.js";

test("answerAt: a working agent keeps the answer from before it started", () => {
  assert.equal(answerAt("working", { state: "working", ms: 500 }, 100), 100);
  assert.equal(answerAt("working", null, undefined), null);
});

test("answerAt: a finished agent answers at the core's status time", () => {
  assert.equal(answerAt("done", { state: "done", ms: 900 }, 100), 900);
  assert.equal(answerAt("blocked", { state: "blocked", ms: 950 }, null), 950);
});

test("answerAt: done turning idle (you looked) does not move it", () => {
  // The app says idle once seen; the core still says done with the same time.
  assert.equal(answerAt("idle", { state: "done", ms: 900 }, 900), 900);
});

test("answerAt: a stale core read that still says working keeps the old answer", () => {
  assert.equal(answerAt("done", { state: "working", ms: 1000 }, 700), 700);
});

test("agentMark", () => {
  assert.equal(agentMark("working", true), "typing");
  assert.equal(agentMark("blocked", false), "needs");
  assert.equal(agentMark("done", true), "needs");
  assert.equal(agentMark("idle", true), "needs");
  assert.equal(agentMark("done", false), "unread");
  assert.equal(agentMark("idle", false), null);
});

test("cleanTitle strips Claude Code's glyph", () => {
  assert.equal(cleanTitle("✳ Fix login"), "Fix login");
  assert.equal(cleanTitle("⠂ Dana's CRM"), "Dana's CRM");
  assert.equal(cleanTitle(null), "");
});

// A small world: Home, A (two tabs), B, C (no agents), D (agent never answered).
function world() {
  const tab = (id, extra = {}) => ({ id, name: "1", named: false, ...extra });
  const spaces = [
    { id: "sA", name: "Alpha", active: false, tabs: [tab("a1"), tab("a2", { name: "Build", named: true })] },
    { id: "sC", name: "Calm", active: false, tabs: [tab("c1")] },
    { id: "sH", name: "Home", active: false, tabs: [tab("h1")] },
    { id: "sB", name: "Beta", active: true, tabs: [tab("b1")] },
    { id: "sD", name: "Delta", active: false, tabs: [tab("d1")] },
  ];
  const panes = [
    { pane: "pa1", tab: "a1", terminal: "t1", title: "x" },
    { pane: "pa2", tab: "a2", terminal: "t2", title: "x" },
    { pane: "pc1", tab: "c1", terminal: "t3", title: "btop" },
    { pane: "ph1", tab: "h1", terminal: null, mod: "desk-home", title: "desk-home" },
    { pane: "pb1", tab: "b1", terminal: "t4", title: "x" },
    { pane: "pd1", tab: "d1", terminal: "t6", title: "x" },
  ];
  const agents = [
    { address: "t1", pane: "pa1", tab: "a1", status: "done", title: "✳ Old answer" },
    { address: "t2", pane: "pa2", tab: "a2", status: "working", title: "✳ Busy" },
    { address: "t4", pane: "pb1", tab: "b1", status: "idle", title: "Beta work" },
    { address: "t5", pane: "", tab: "b1", status: "done", title: "sub-agent" }, // no pane: ignored
    { address: "t6", pane: "pd1", tab: "d1", status: "idle", title: "New" },
  ];
  const answers = { t1: 1000, t2: 3000, t4: 2000, t5: 9999 };
  return { spaces, panes, agents, answers, menus: new Set(), open: new Set(["sA"]) };
}

test("buildChats: Home first, then newest answer, then no answer yet, then no agents", () => {
  const { rows } = buildChats(world());
  assert.deepEqual(rows.map((r) => r.space.name), ["Home", "Alpha", "Beta", "Delta", "Calm"]);
});

test("buildChats: tabs sort by newest answer, a working tab keeps its old answer", () => {
  const { rows } = buildChats(world());
  const alpha = rows.find((r) => r.space.name === "Alpha");
  assert.deepEqual(alpha.tabs.map((t) => t.tab.id), ["a2", "a1"]);
  assert.equal(alpha.at, 3000);
  assert.equal(alpha.marks.typing, true);
  assert.equal(alpha.marks.unread, 1);
});

test("buildChats: sub-agents without a pane don't count", () => {
  const { rows, order } = buildChats(world());
  const beta = rows.find((r) => r.space.name === "Beta");
  assert.equal(beta.at, 2000);
  assert.equal(beta.marks.unread, 0);
  assert.ok(!order.includes("t5"));
});

test("buildChats: titles: named tab keeps its name, unnamed shows the agent's title or the pane", () => {
  const { rows } = buildChats(world());
  const alpha = rows.find((r) => r.space.name === "Alpha");
  assert.equal(alpha.tabs.find((t) => t.tab.id === "a2").title, "Build");
  assert.equal(alpha.tabs.find((t) => t.tab.id === "a1").title, "Old answer");
  assert.equal(rows.find((r) => r.space.name === "Calm").tabs[0].title, "btop");
});

test("buildChats: open = opened in the list or the shown space", () => {
  const { rows } = buildChats(world());
  const open = Object.fromEntries(rows.map((r) => [r.space.name, r.open]));
  assert.equal(open.Alpha, true);
  assert.equal(open.Beta, true); // shown
  assert.equal(open.Calm, false);
});

test("buildChats: a menu on screen makes needs-you, not unread", () => {
  const w = world();
  w.menus = new Set(["t1"]);
  const alpha = buildChats(w).rows.find((r) => r.space.name === "Alpha");
  assert.equal(alpha.marks.needs, 1);
  assert.equal(alpha.marks.unread, 0);
});

test("buildChats: order follows the list", () => {
  assert.deepEqual(buildChats(world()).order, ["t2", "t1", "t4", "t6"]);
});

test("buildChats: ties keep Herdr's order", () => {
  const w = world();
  w.answers = { t1: 5, t2: 5, t4: 5, t6: 5 };
  assert.deepEqual(buildChats(w).rows.map((r) => r.space.name), ["Home", "Alpha", "Beta", "Delta", "Calm"]);
});

test("buildChats: empty world", () => {
  assert.deepEqual(buildChats({ spaces: [], agents: [], panes: [], answers: {}, menus: new Set(), open: new Set() }), { rows: [], order: [] });
});

test("topMark", () => {
  assert.equal(topMark({ needs: 1, unread: 2, typing: true }), "needs");
  assert.equal(topMark({ needs: 0, unread: 2, typing: true }), "unread");
  assert.equal(topMark({ needs: 0, unread: 0, typing: true }), "typing");
  assert.equal(topMark({ needs: 0, unread: 0, typing: false }), null);
});

test("clock", () => {
  assert.equal(clock(new Date(2026, 11, 2, 17, 44)), "5:44 PM");
  assert.equal(clock(new Date(2026, 11, 2, 0, 5)), "12:05 AM");
  assert.equal(clock(new Date(2026, 11, 2, 12, 0)), "12:00 PM");
});

test("timeLabel: today, yesterday, this week, this year, older", () => {
  const now = new Date(2026, 11, 2, 9, 0).getTime(); // Wed 2 Dec 2026, 9 AM
  assert.equal(timeLabel(new Date(2026, 11, 2, 0, 1).getTime(), now), "12:01 AM");
  assert.equal(timeLabel(new Date(2026, 11, 1, 23, 59).getTime(), now), "Yesterday");
  assert.equal(timeLabel(new Date(2026, 10, 27, 10, 0).getTime(), now), "Fri");
  assert.equal(timeLabel(new Date(2026, 10, 25, 10, 0).getTime(), now), "Nov 25");
  assert.equal(timeLabel(new Date(2025, 10, 25, 10, 0).getTime(), now), "Nov 25, 2025");
  assert.equal(timeLabel(null, now), "");
});

const MENU = [
  "● Which layout should open?",
  "",
  "╭────────────────────────────╮",
  "│ Pick one                   │",
  "│                            │",
  "│ ❯ 1. Chats                 │",
  "│   2. Flock                 │",
  "│   3. Both                  │",
  "╰────────────────────────────╯",
  "  Enter to select · Esc to cancel",
].join("\n");

test("endsInMenu: a Claude Code menu at the end", () => {
  assert.equal(endsInMenu(MENU), true);
  assert.equal(endsInMenu(`\x1b[1m${MENU}\x1b[0m\n\n`), true);
});

test("endsInMenu: a numbered list in an answer is not a menu", () => {
  assert.equal(endsInMenu("Here are the steps:\n1. Build\n2. Test\n3. Ship\n\n> "), false);
});

test("endsInMenu: a menu far above the end is not waiting", () => {
  const filler = Array.from({ length: 20 }, (_, i) => `line ${i}`).join("\n");
  assert.equal(endsInMenu(`${MENU}\n${filler}`), false);
});

test("screenTail drops trailing blank lines and color codes", () => {
  assert.deepEqual(screenTail("a\n\x1b[31mb\x1b[0m\n\n\n", 5), ["a", "b"]);
});
