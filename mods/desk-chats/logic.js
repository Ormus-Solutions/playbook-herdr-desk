// The chat list's rules, with no Herdr imports, so `node --test` can run them (test/logic.test.mjs).
//
// An agent "answers" when it stops working: it finished its turn, or it stopped to ask (a permission
// prompt or a pick-one menu). The list sorts by the time of the last answer, never by the start of work,
// so a session that starts typing stays where it is.

export const HOME_NAME = "Home";

// When an agent last answered, in ms, or null.
// `status`: the app's word for it now. `core`: what `hc get` said last ({ state, ms }: the core's status and
// `status_ms`, the time that status began; the core keeps "done" after you look, so `ms` does not move when
// you open the tab). `remembered`: the answer time kept from before.
export function answerAt(status, core, remembered) {
  if (status === "working") return remembered ?? null;
  if (core && core.state !== "working" && Number.isFinite(core.ms)) return core.ms;
  return remembered ?? null;
}

// The marks of one agent: "needs" (it can't continue without you), "unread" (an answer you haven't seen),
// "typing" (working), or null. `menu`: its screen ends in a pick-one menu.
export function agentMark(status, menu) {
  if (status === "working") return "typing";
  if (status === "blocked" || menu) return "needs";
  if (status === "done") return "unread";
  return null;
}

// What an agent's terminal title says, without the status glyph Claude Code puts in front ("✳ Fix login").
export function cleanTitle(title) {
  return String(title ?? "").replace(/^[^\p{L}\p{N}]+/u, "").trim();
}

const newestFirst = (a, b) => b.at - a.at;

// Items with an answer time first (newest first), then items with agents but no answer yet, then items
// without agents, each group keeping Herdr's own order.
function sortChats(items) {
  const answered = items.filter((x) => x.agents && x.at != null).sort(newestFirst);
  const fresh = items.filter((x) => x.agents && x.at == null);
  const plain = items.filter((x) => !x.agents);
  return [...answered, ...fresh, ...plain];
}

// The list. Inputs are Herdr's live data, read once by the caller:
//   spaces: spaces(); agents: agents(); panes: panes();
//   answers: { address: ms }; menus: Set of addresses whose screen ends in a menu;
//   open: Set of space ids opened in the list (the shown space is always open).
// Returns { rows: [{ space, home, open, at, agents, marks, tabs: [{ tab, title, at, agents, marks }] }],
// order: agent addresses in list order (for setAgentOrder) }.
// Only agents with a pane count: a sub-agent's parent reacts to it and answers itself.
export function buildChats({ spaces, agents, panes, answers, menus, open }) {
  const paneIds = new Set((panes ?? []).filter((p) => p.terminal).map((p) => p.pane));
  const byTab = new Map();
  for (const a of agents ?? []) {
    if (!a.pane || !paneIds.has(a.pane)) continue;
    if (!byTab.has(a.tab)) byTab.set(a.tab, []);
    byTab.get(a.tab).push(a);
  }
  const paneTitle = new Map();
  for (const p of panes ?? []) if (!paneTitle.has(p.tab)) paneTitle.set(p.tab, p.name || cleanTitle(p.title));

  const rows = (spaces ?? []).map((s) => {
    const tabs = sortChats((s.tabs ?? []).map((tab) => {
      const list = byTab.get(tab.id) ?? [];
      const times = list.map((a) => answers?.[a.address]).filter((x) => x != null);
      const kinds = list.map((a) => agentMark(a.status, menus?.has(a.address)));
      const first = list.find((a) => cleanTitle(a.title)) ?? null;
      const title = tab.named ? tab.name : (first ? cleanTitle(first.title) : paneTitle.get(tab.id) || tab.name);
      return {
        tab,
        title,
        at: times.length ? Math.max(...times) : null,
        agents: list.length > 0,
        addresses: list.map((a) => a.address),
        marks: { needs: kinds.includes("needs"), unread: kinds.includes("unread"), typing: kinds.includes("typing") },
      };
    }));
    const times = tabs.map((t) => t.at).filter((x) => x != null);
    return {
      space: s,
      home: s.name === HOME_NAME,
      open: Boolean(s.active || open?.has(s.id)),
      at: times.length ? Math.max(...times) : null,
      agents: tabs.some((t) => t.agents),
      tabs,
      marks: {
        needs: tabs.filter((t) => t.marks.needs).length,
        unread: tabs.filter((t) => t.marks.unread && !t.marks.needs).length,
        typing: tabs.some((t) => t.marks.typing),
      },
    };
  });

  const home = rows.filter((r) => r.home);
  const sorted = [...home, ...sortChats(rows.filter((r) => !r.home))];
  const order = sorted.flatMap((r) => r.tabs.flatMap((t) => t.addresses));
  return { rows: sorted, order };
}

// Which marks a row shows, most urgent first, for a narrow rail that has room for one.
export function topMark(marks) {
  if (marks.needs) return "needs";
  if (marks.unread) return "unread";
  if (marks.typing) return "typing";
  return null;
}

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];

// "5:44 PM" (no Intl in Herdr's script engine, so by hand).
export function clock(d) {
  const h = d.getHours();
  const m = String(d.getMinutes()).padStart(2, "0");
  return `${h % 12 || 12}:${m} ${h < 12 ? "AM" : "PM"}`;
}

function dayStart(d) {
  return new Date(d.getFullYear(), d.getMonth(), d.getDate()).getTime();
}

// The time of an answer, as a chat list shows it: today "5:44 PM", yesterday "Yesterday", this past week
// "Mon", this year "Nov 28", else "Nov 28, 2025". Local time.
export function timeLabel(ms, now = Date.now()) {
  if (ms == null) return "";
  const d = new Date(ms);
  const n = new Date(now);
  const days = Math.round((dayStart(n) - dayStart(d)) / 86400000);
  if (days <= 0) return clock(d);
  if (days === 1) return "Yesterday";
  if (days < 7) return DAYS[d.getDay()];
  const md = `${MONTHS[d.getMonth()]} ${d.getDate()}`;
  return d.getFullYear() === n.getFullYear() ? md : `${md}, ${d.getFullYear()}`;
}

// --- pick-one menus on screen ---
// Copied from the Ormus look's ormus-needs (playbook-herdr-ormus-look, mods/ormus-needs: screenTail, unboxed, parseMenu), trimmed to
// what the chat list needs: whether the end of a screen is a Claude Code menu (numbered choices with the ❯
// selector on one), as a question or a permission prompt draws it. A numbered list in an answer has no
// selector, so it is never taken for a menu.

// The end of a terminal's screen as `hc read` prints it: no color codes, no blank lines at the end.
export function screenTail(text, n) {
  const clean = String(text ?? "")
    .replace(/\x1b\][^\x07\x1b]*(\x07|\x1b\\)/g, "")
    .replace(/\x1b\[[0-?]*[ -/]*[@-~]/g, "")
    .replace(/\r/g, "");
  const lines = clean.split("\n").map((l) => l.replace(/\s+$/, ""));
  while (lines.length && !lines[lines.length - 1]) lines.pop();
  return lines.slice(-n);
}

function unboxed(line) {
  return String(line ?? "").replace(/^\s*│ ?/, "").replace(/\s*│\s*$/, "");
}

const OPTION_LINE = /^(\s*)([❯›])?\s*(\d{1,2})[.)]\s+(\S.*?)\s*$/;

// Whether the screen ends in a pick-one menu.
export function endsInMenu(text) {
  const all = screenTail(text, 80);
  let end = all.length;
  while (end > 0 && (!all[end - 1].trim() || /^\[hc\]/.test(all[end - 1].trim()))) end -= 1;
  const start = Math.max(0, end - 60);
  const found = [];
  for (let i = start; i < end; i++) {
    const m = unboxed(all[i]).match(OPTION_LINE);
    if (m) found.push({ i, n: Number(m[3]), selected: Boolean(m[2]) });
  }
  let run = null;
  for (let j = found.length - 1; j >= 0 && !run; j--) {
    if (found[j].n !== 1) continue;
    const r = [found[j]];
    for (let k = j + 1; k < found.length && found[k].n === r[r.length - 1].n + 1; k++) r.push(found[k]);
    run = r;
  }
  if (!run || run.length < 2) return false;
  if (run.filter((o) => o.selected).length !== 1) return false;
  return run[run.length - 1].i >= end - 12; // a menu sits at the end of the screen
}
