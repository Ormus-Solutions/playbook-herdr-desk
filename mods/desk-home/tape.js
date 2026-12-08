// The tape's three groups and its plain words. Pure functions (test/tape.test.mjs runs them in node); main.js
// draws them. Working now: a session is open on the ticket. Half done: In Progress or In Review with no open
// session, the ones left longest first. Rest: To do, Triage and Backlog.

const PREFIX = /^\s*(feat|fix|chore|perf|data|docs|refactor|test|build|ci|style|revert|infra|arch)(\(([^)]*)\))?!?:\s*/i;
const SESSION_ORDER = { working: 0, blocked: 1 };

// A ticket title without its "feat(leads): " start; the part in brackets becomes `scope` ("leads").
export function plainTitle(title) {
  const text = String(title ?? "");
  const m = text.match(PREFIX);
  if (!m || m[0].length === text.length) return { text, scope: null };
  const rest = text.slice(m[0].length);
  return { text: rest.charAt(0).toUpperCase() + rest.slice(1), scope: m[3] ? m[3].trim() || null : null };
}

function dayStart(ms) {
  const d = new Date(ms);
  d.setHours(0, 0, 0, 0);
  return d.getTime();
}

// "touched today", "touched 3 days ago", "touched 5 weeks ago", by calendar days in local time.
export function touched(ms, now = Date.now()) {
  if (!ms) return "";
  const days = Math.round((dayStart(now) - dayStart(ms)) / 86400000);
  if (days <= 0) return "touched today";
  if (days === 1) return "touched yesterday";
  if (days < 14) return `touched ${days} days ago`;
  if (days < 60) return `touched ${Math.round(days / 7)} weeks ago`;
  return `touched ${Math.round(days / 30)} months ago`;
}

// Where a ticket stands, in one line: "In Review · touched 3 days ago · last note: Live 7 Dec."
export function statusLine(tk, now = Date.now()) {
  const parts = [tk.state, touched(tk.updated, now)].filter(Boolean);
  if (tk.note?.text) parts.push(`last note: ${tk.note.text}`);
  return parts.join(" · ");
}

// { working, half, rest }. openSessions(ticket) -> its open sessions ({ status }).
export function tapeGroups(tape, openSessions) {
  const working = [];
  const half = [];
  const rest = [];
  for (const tk of tape ?? []) {
    const open = openSessions(tk) ?? [];
    if (open.length) working.push({ tk, rank: Math.min(...open.map((s) => SESSION_ORDER[s.status] ?? 2)) });
    else if (tk.stateType === "started") half.push(tk);
    else rest.push(tk);
  }
  // Working now: a session working, then one waiting on you, then the rest; the newest touch first in each.
  working.sort((a, b) => a.rank - b.rank || (b.tk.updated ?? 0) - (a.tk.updated ?? 0));
  half.sort((a, b) => (a.updated ?? 0) - (b.updated ?? 0));
  return { working: working.map((w) => w.tk), half, rest };
}
