// The Desk's History (desk.py history): every conversation someone wrote to you in, newest first.
// Pure functions (test/history.test.mjs runs them in node); main.js draws the list.

// The entries that hold every word of the search, in any order, case ignored: name, subject, text, source.
export function searchHistory(items, query) {
  const words = String(query ?? "").toLowerCase().split(/\s+/).filter(Boolean);
  const list = Array.isArray(items) ? items : [];
  if (!words.length) return list;
  return list.filter((m) => {
    const hay = [m.who, m.title, m.text, m.source, m.account].join(" ").toLowerCase();
    return words.every((w) => hay.includes(w));
  });
}

// The tag on a History row, or null.
export function stateLabel(state) {
  return { waiting: "Waiting", answered: "Answered", done: "Done" }[state] ?? null;
}
