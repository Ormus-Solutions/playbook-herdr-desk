// The Desk (the Home space): your open Linear tickets (the tape: Working now, Half done, Rest, each with a
// line saying where it stands; ./tape.js) beside an inbox of messages where the last word isn't yours, with your
// account usage on top. Data: ./desk.py (tape, inbox, links; makes tickets)
// and ./usage.py (Claude limits, Grok spend). Both read only, except "Create" in the draft form.
// Draft ticket: ./draft.py reads the whole conversation (pictures and files too) and has Claude write the
// ticket; the form fills in when it comes back, unless you have typed in it already.
//
// Send to session: ./route.py writes what to type and Claude guesses the session (./choices.js orders the
// picker); on your press it goes in with hc send, and the window shows that session.
//
// History: the inbox's second view lists every message someone sent you (desk.py history, kept 90 days):
// WhatsApp direct chats and groups, Teams, Outlook, Gmail, answered and Done ones too, with search (./history.js)
// and the same Draft ticket / Send to session, which take the message's conversation up to that message.
//
// Views (props.view): "desk" (default, a pane), "draft" (the Draft ticket dialog, props.item) and "route"
// (the Send to session dialog, props.item and props.links).

import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex, Input, InputState, Textarea, TextareaState } from "gpui-base";
import { exec, theme, appHome, checking, props, agents, run, openOverlay, closeOverlay, shared, setShared, notify } from "herdr";
import { sessionList, terminalList, linkedSessions, orderChoices, firstPick, sendBlock, sendError, fallbackText, searchSessions } from "./choices.js";
import { searchHistory, stateLabel } from "./history.js";
import { plainTitle, statusLine, tapeGroups } from "./tape.js";

const SWEEP_MS = 3 * 60 * 1000; // the Desk reads every source this often
const USAGE_MS = 5 * 60 * 1000;
const CLOCK_MS = 60 * 1000;
const HISTORY_PAGE = 60; // History rows drawn at first; "Show more" adds this many
const REFRESH_KEY = "desk-home.refresh"; // shared: bumped after a ticket is made, so the Desk reads again
const COUNT_KEY = "desk-home.count"; // shared: messages waiting, for the chat list's Home row
// Your Linear workspaces, { name: label }, and the program that opens a Teams chat: both from your config,
// as desk.py reports them in each sweep (learn() keeps them).
let ORG_NAMES = {};
let TEAMS_OPENER = null;

function learn(d) {
  if (d?.labels) ORG_NAMES = d.labels;
  if (d && "teams_opener" in d) TEAMS_OPENER = d.teams_opener || null;
}
const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const DOTS = ["•··", "·•·", "··•"];

function clock(d) {
  const h = d.getHours();
  return `${h % 12 || 12}:${String(d.getMinutes()).padStart(2, "0")} ${h < 12 ? "AM" : "PM"}`;
}

function ago(ms) {
  if (!ms) return "";
  const d = new Date(ms);
  const now = new Date();
  const days = Math.round((new Date(now.toDateString()) - new Date(d.toDateString())) / 86400000);
  if (days <= 0) return clock(d);
  if (days === 1) return "Yesterday";
  if (days < 7) return DAYS[d.getDay()];
  return `${d.getMonth() + 1}/${d.getDate()}`;
}

// A History row's time: the clock today, else the weekday, date and clock ("Fri 12/4, 3:23 PM").
function when(ms) {
  if (!ms) return "";
  const d = new Date(ms);
  if (d.toDateString() === new Date().toDateString()) return clock(d);
  return `${DAYS[d.getDay()]} ${d.getMonth() + 1}/${d.getDate()}, ${clock(d)}`;
}

function dollars(x) {
  if (!x) return "$0";
  return x < 0.01 ? "<$0.01" : `$${x.toFixed(2)}`;
}

function oneLine(text, n) {
  const s = String(text ?? "").replace(/\s+/g, " ").trim();
  return s.length > n ? `${s.slice(0, n - 1)}…` : s;
}

async function script(name, args, timeout = 60000) {
  const r = await exec("python3", ["-I", `${appHome()}/mods/desk-home/${name}`, ...args], { timeout });
  if (r.code !== 0) throw new Error(String(r.stderr || "").trim().split("\n").pop() || `${name} ended with ${r.code}`);
  return JSON.parse(r.stdout);
}

function open(url) {
  if (url) exec("xdg-open", [url], { timeout: 10000 }).catch(() => {});
}

// A message opens in its own app when it has one: a Teams chat in the program your config's
// "microsoft.open_with" names (a Teams for Linux window, say), started apart with setsid so nothing here
// waits on it. Else its web link.
function openItem(m) {
  if (m.app_link && m.source === "Teams" && TEAMS_OPENER) {
    exec("setsid", ["-f", TEAMS_OPENER, m.app_link], { timeout: 10000 }).catch(() => open(m.link));
    return;
  }
  open(m.link);
}

export default class Desk extends View {
  init(_props, cx) {
    this.view = props()?.view ?? "desk";
    if (this.view === "draft") return this.initDraft(cx);
    if (this.view === "route") return this.initRoute(cx);
    this.desk = null;
    this.usage = null;
    this.error = null;
    this.sweeping = false;
    this.filter = "all";
    this.restOpen = false; // the tape's Rest group (To do, Triage, Backlog) starts folded
    this.sourcesOpen = false;
    this.refreshSeen = shared(REFRESH_KEY) ?? 0;
    this.inboxView = "waiting"; // or "history"
    this.history = null; // desk.py history: every conversation, newest first
    this.historyError = null;
    this.historyLimit = HISTORY_PAGE;
    this.search = InputState.new({ placeholder: "Search names, subjects, messages" });
    this.search.on("change", (_e, cx) => {
      this.historyLimit = HISTORY_PAGE;
      cx.notify();
    });
    if (checking()) return;
    cx.spawn(async (cx) => {
      try {
        this.desk = await script("desk.py", ["cached"]);
        learn(this.desk);
      } catch {
        // nothing saved yet: the sweep below fills it
      }
      cx.notify();
      this.sweep(cx);
    });
    this.loadUsage(cx);
    cx.timer.every(SWEEP_MS, (cx) => this.sweep(cx));
    cx.timer.every(USAGE_MS, (cx) => this.loadUsage(cx));
    cx.timer.every(CLOCK_MS, (cx) => cx.notify());
  }

  sweep(cx) {
    if (this.sweeping) return;
    this.sweeping = true;
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const d = await script("desk.py", ["sweep"], 120000);
        if (d.ok === false) throw new Error(d.error);
        this.desk = d;
        learn(d);
        this.error = null;
        setShared(COUNT_KEY, d.inbox.length);
        if (this.inboxView === "history") this.loadHistory(cx);
      } catch (e) {
        this.error = String(e?.message ?? e);
      }
      this.sweeping = false;
      cx.notify();
    });
  }

  loadHistory(cx) {
    cx.spawn(async (cx) => {
      try {
        const r = await script("desk.py", ["history"]);
        if (!r.ok) throw new Error(r.error);
        this.history = r.items;
        this.historyError = null;
      } catch (e) {
        this.historyError = String(e?.message ?? e);
      }
      cx.notify();
    });
  }

  loadUsage(cx) {
    cx.spawn(async (cx) => {
      try {
        this.usage = await script("usage.py", []);
      } catch {
        this.usage = null;
      }
      // A sign-in Claude Code hasn't refreshed yet usually clears within a minute: look again soon.
      if (!this.usage || this.usage.accounts.some((a) => a.error)) cx.timer.after(60000, (cx) => this.loadUsage(cx));
      cx.notify();
    });
  }

  done(item, cx) {
    // Hidden at once; the sweep keeps it hidden until a newer message comes in it.
    this.desk.inbox = this.desk.inbox.filter((i) => i.id !== item.id);
    setShared(COUNT_KEY, this.desk.inbox.length);
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        await script("desk.py", ["done", item.id, String(item.at)]);
      } catch (e) {
        this.error = `Couldn't mark it done: ${e?.message ?? e}`;
        cx.notify();
      }
    });
  }

  draft(item) {
    openOverlay({ mod: "desk-home", kind: "dialog", width: 680, height: 700, props: { view: "draft", item, orgs: this.desk?.orgs ?? {}, labels: this.desk?.labels ?? {} } });
  }

  route(item) {
    openOverlay({ mod: "desk-home", kind: "dialog", width: 640, height: 600, props: { view: "route", item, links: this.desk?.links ?? {} } });
  }

  // A terminal herdr session (your terminal windows): route.py focuses its pane, then that window.
  goTerminal(a) {
    script("route.py", ["go", "--pane", a.pane, "--space", a.space ?? ""], 20000)
      .then((r) => { if (!r.ok) throw new Error(r.error); })
      .catch((e) => notify({ title: "Couldn't show that session", body: String(e?.message ?? e), level: "warning", timeout: 5000 }));
  }

  showSession(a) {
    run("space.select", { id: a.space });
    run("tab.select", { id: a.tab });
    if (a.pane) run("pane.focus", { terminal: a.address });
  }

  // --- small parts ---

  button(t, id, label, onClick, strong = false) {
    return div().id(id).px(9).h(24).flex().items_center().rounded(6).text_size(12)
      .bg(strong ? t.accent : t.raised).text_color(strong ? t.accent_foreground : t.foreground)
      .border(1).border_color(strong ? t.accent : t.border)
      .hover((s) => s.opacity(0.85))
      .on_click((_e, cx) => onClick(cx))
      .child(label);
  }

  tag(t, text) {
    return div().flex_none().px(6).h(17).flex().items_center().rounded(8).bg(t.selected).text_size(10.5).text_color(t.muted).child(text);
  }

  sessionMark(t, status) {
    if (status === "working") return div().flex_none().font_family("JetBrains Mono").text_size(15).line_height(1).text_color(t.working).frames(DOTS, 280).child(DOTS[0]);
    if (status === "blocked") return div().flex_none().size(9).rounded(5).bg(t.blocked);
    if (status === "done") return div().flex_none().size(9).rounded(5).bg(t.done);
    return div();
  }

  // --- header ---

  usageLine(t) {
    const parts = [];
    for (const a of this.usage?.accounts ?? []) {
      if (a.error) {
        parts.push(`${a.name}: ${/refresh/.test(a.error) ? "waiting for its sign-in to refresh" : "not shown"}`);
        continue;
      }
      if (a.name === "Claude") {
        for (const l of a.limits ?? []) {
          // The weekly limits start over on their reset; say when, so a drop from 90% to 5% reads as the reset.
          const r = l.resets_at ? new Date(l.resets_at) : null;
          const reset = r && !Number.isNaN(r.getTime()) ? `, resets ${DAYS[r.getDay()]} ${r.getMonth() + 1}/${r.getDate()} ${clock(r)}` : "";
          parts.push(`${l.label.replace("This week, ", "Claude ").replace("Claude all models", "Claude all models (weekly)")} ${Math.round(l.percent)}%${reset}`);
        }
        if (a.stale && a.as_of) parts.push(`(Claude as of ${clock(new Date(a.as_of))})`);
        if (a.renews) {
          const [y, mo, da] = a.renews.split("-").map(Number);
          parts.push(`Claude renews ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][mo - 1]} ${da}`);
        }
      }
      if (a.name === "Grok") parts.push(`Grok ${dollars(a.today?.usd)} today`);
    }
    return div().text_size(12).text_color(t.muted).child(parts.join("  ·  "));
  }

  header(t) {
    const d = this.desk;
    const need = (d?.sources ?? []).filter((s) => !s.ok);
    const stamp = this.sweeping ? "reading…" : d?.at ? `updated ${clock(new Date(d.at))}` : "";
    return v_flex().gap(4).flex_none()
      .child(h_flex().gap(14).items_center()
        .child(div().text_size(24).font_semibold().text_color(t.foreground).child("Desk"))
        .child(div().flex_1().child(this.usageLine(t)))
        .child(this.button(t, "desk-refresh", this.sweeping ? "Reading…" : "Refresh", (cx) => { this.sweep(cx); this.loadUsage(cx); })))
      .child(h_flex().gap(8).items_center().text_size(12).text_color(t.dim)
        .child(div().child(stamp))
        .when(need.length > 0, (el) => el.child(div().id("desk-sources").text_color(t.blocked).cursor_pointer()
          .on_click((_e, cx) => { this.sourcesOpen = !this.sourcesOpen; cx.notify(); })
          .child(`· ${need.length} ${need.length === 1 ? "source needs" : "sources need"} you ${this.sourcesOpen ? "▾" : "▸"}`))))
      .when(this.sourcesOpen, (el) => el.child(this.sources(t)))
      .when(Boolean(this.error), (el) => el.child(div().text_size(12).text_color(t.blocked).child(this.error)));
  }

  sources(t) {
    const help = {
      "needs your Linear key": "Make a personal key in Linear (Settings → Security & access → Personal API keys), then save it in the file your config's linear_key names for that workspace.",
      "sign in again": "Google signed this mailbox out. Sign in again through the google-workspace connection.",
      "needs a Microsoft sign-in": "Sign in once through the ms365 MCP server your config names.",
    };
    return v_flex().gap(4).p(12).rounded(10).bg(t.raised).border(1).border_color(t.border)
      .children((this.desk?.sources ?? []).map((s, i) => h_flex().id(`src-${i}`).gap(8).items_start().text_size(12)
        .child(div().w(14).flex_none().text_color(s.ok ? t.done : t.blocked).child(s.ok ? "✓" : "!"))
        .child(div().w(220).flex_none().text_color(t.foreground).child(s.name))
        .child(div().flex_1().min_w(0).text_color(s.ok ? t.dim : t.muted).child(s.ok ? s.note : `${s.note}. ${help[s.note] ?? ""}`))));
  }

  // --- tape ---

  // The sessions on a ticket: the Herdr app's live ones, the terminal ones from the last sweep, else closed.
  ticketSessions(tk, live) {
    const term = (addr) => {
      const x = this.desk.terminal?.[addr];
      return x && { address: addr, terminal: true, pane: x.pane, space: x.space, space_name: x.space, title: x.name, status: x.status };
    };
    return (this.desk.links?.[tk.id]?.sessions ?? []).map((addr) => live.get(addr) ?? term(addr) ?? { address: addr, gone: true });
  }

  ticketRow(t, tk, live) {
    const links = this.desk.links?.[tk.id] ?? { sessions: [], messages: [] };
    const items = new Map((this.desk.inbox ?? []).map((i) => [i.id, i]));
    const msgs = links.messages.map((id) => items.get(id)).filter(Boolean);
    const sess = this.ticketSessions(tk, live);
    const title = plainTitle(tk.title);
    return v_flex().id(`tk-${tk.id}`).gap(2).py(5).px(8).rounded(8).hover((s) => s.bg(t.hover))
      .child(h_flex().id(`tk-open-${tk.id}`).gap(8).items_center().cursor_pointer().on_click(() => open(tk.url))
        .child(div().w(76).flex_none().font_family("JetBrains Mono").text_size(11.5).text_color(t.dim).child(tk.id))
        .child(div().flex_1().min_w(0).truncate().text_size(13).text_color(t.foreground).child(title.text))
        .when(Boolean(title.scope), (el) => el.child(this.tag(t, title.scope)))
        .when(this.filter === "all", (el) => el.child(this.tag(t, ORG_NAMES[tk.org] ?? tk.org))))
      .child(div().pl(84).truncate().text_size(12).text_color(t.muted).child(statusLine(tk)))
      .children(msgs.map((m) => h_flex().id(`tkm-${tk.id}-${m.id}`).pl(84).gap(6).items_center().text_size(12)
        .child(div().flex_none().text_color(t.done).child("✉"))
        .child(div().flex_1().min_w(0).truncate().text_color(t.muted).cursor_pointer().on_click(() => openItem(m))
          .child(`${m.who}: ${oneLine(m.text || m.title, 90)}`))
        .child(div().id(`tkm-route-${m.id}`).flex_none().text_color(t.dim).hover((s) => s.text_color(t.foreground))
          .tooltip("Send to the session that works on it").on_click(() => this.route(m)).child("Send"))
        .child(div().id(`tkm-done-${m.id}`).flex_none().text_color(t.dim).hover((s) => s.text_color(t.foreground))
          .on_click((_e, cx) => this.done(m, cx)).child("Done"))))
      .children(sess.map((a) => h_flex().id(`tks-${tk.id}-${a.address}`).pl(84).gap(6).items_center().text_size(12)
        .when(!a.gone, (el) => el.cursor_pointer().on_click(() => (a.terminal ? this.goTerminal(a) : this.showSession(a))))
        .child(div().flex_none().text_color(t.dim).child("└"))
        .child(div().flex_1().min_w(0).truncate().text_color(a.gone ? t.dim : t.muted)
          .child(a.gone ? `${a.address} (closed)` : `${a.space_name} · ${oneLine(a.title || a.tab_name, 60)}`))
        .when(Boolean(a.terminal), (el) => el.child(this.tag(t, "Terminal")))
        .when(!a.gone, (el) => el.child(this.sessionMark(t, a.status)))));
  }

  tape(t) {
    const d = this.desk;
    const live = new Map(agents().map((a) => [a.address, a]));
    const all = (d?.tape ?? []).filter((tk) => this.filter === "all" || tk.org === this.filter);
    const orgs = ["all", ...Object.keys(ORG_NAMES).filter((o) => (d?.tape ?? []).some((tk) => tk.org === o))];
    const chips = h_flex().gap(4).children(orgs.map((o) => div().id(`tf-${o}`).px(8).h(22).flex().items_center().rounded(11).text_size(11.5)
      .bg(this.filter === o ? t.accent : t.chrome).text_color(this.filter === o ? t.accent_foreground : t.muted)
      .on_click((_e, cx) => { this.filter = o; cx.notify(); })
      .child(o === "all" ? "All" : ORG_NAMES[o])));
    const groups = d ? tapeGroups(all, (tk) => this.ticketSessions(tk, live).filter((a) => !a.gone)) : { working: [], half: [], rest: [] };
    const body = [];
    for (const [key, label, hint] of [["working", "Working now", "a session is open on it"],
      ["half", "Half done", "started, no session open; left longest first"], ["rest", "Rest", "to do and backlog"]]) {
      const list = groups[key];
      if (!list.length) continue;
      const folded = key === "rest" && !this.restOpen;
      body.push(h_flex().id(`tg-${key}`).pt(10).pb(2).px(8).gap(6).items_center()
        .when(key === "rest", (el) => el.cursor_pointer().on_click((_e, cx) => { this.restOpen = !this.restOpen; cx.notify(); }))
        .child(div().text_size(12.5).font_semibold().text_color(t.foreground).child(`${key === "rest" ? (folded ? "▸ " : "▾ ") : ""}${label} · ${list.length}`))
        .child(div().text_size(11.5).text_color(t.dim).child(hint)));
      if (!folded) body.push(...list.map((tk) => this.ticketRow(t, tk, live)));
    }
    const missing = Object.entries(d?.orgs ?? {}).filter(([, ok]) => !ok).map(([o]) => ORG_NAMES[o]);
    return v_flex().flex_1().min_w(0).min_h(0).rounded(12).bg(t.raised).border(1).border_color(t.border)
      .child(h_flex().px(14).pt(12).pb(6).gap(10).items_center().flex_none()
        .child(div().text_size(15).font_semibold().text_color(t.foreground).child("Tape"))
        .child(div().text_size(12).text_color(t.dim).child(`${groups.working.length} working now · ${groups.half.length} half done`))
        .child(div().flex_1())
        .child(chips))
      .when(missing.length > 0, (el) => el.child(div().px(14).pb(4).text_size(11.5).text_color(t.dim)
        .child(`${missing.join(" and ")} not shown yet: needs your Linear key.`)))
      .child(v_flex().id("tape-list").flex_1().min_h(0).px(6).pb(10).overflow_y_scrollbar()
        .when(!d, (el) => el.child(div().p(10).text_size(12).text_color(t.dim).child("Reading your tickets…")))
        .when(Boolean(d) && !all.length, (el) => el.child(div().p(10).text_size(12).text_color(t.dim).child("Nothing open.")))
        .children(body));
  }

  // --- inbox ---

  inboxRow(t, m) {
    return v_flex().id(`in-${m.id}`).gap(4).p(10).rounded(10).border(1).border_color(t.border).bg(t.background)
      .child(h_flex().gap(6).items_center().text_size(11.5).text_color(t.dim)
        .child(div().flex_none().text_color(t.done).child("●"))
        .child(div().flex_none().child(m.source))
        .child(this.tag(t, ORG_NAMES[m.org] ?? m.org))
        .child(div().flex_1())
        .child(div().flex_none().child(ago(m.at))))
      .child(div().text_size(13).font_semibold().text_color(t.foreground).truncate()
        .child(m.source === "Gmail" ? `${m.who} · ${m.title}` : m.who))
      .child(div().text_size(12.5).text_color(t.muted).child(oneLine(m.text, 200)))
      .child(h_flex().gap(6).pt(4)
        .child(this.button(t, `in-draft-${m.id}`, "Draft ticket", () => this.draft(m), true))
        .child(this.button(t, `in-route-${m.id}`, "Send to session", () => this.route(m)))
        .child(this.button(t, `in-done-${m.id}`, "Done", (cx) => this.done(m, cx)))
        .when(Boolean(m.link), (el) => el.child(this.button(t, `in-open-${m.id}`, "Open", () => openItem(m)))));
  }

  historyRow(t, m) {
    const label = stateLabel(m.state);
    const item = { ...m, id: m.conv, picked: m.at }; // Draft ticket and Send to session work on its conversation
    return v_flex().id(`hi-${m.id}`).gap(4).p(10).rounded(10).border(1).border_color(t.border).bg(t.background)
      .child(h_flex().gap(6).items_center().text_size(11.5).text_color(t.dim)
        .child(div().flex_none().child(m.source))
        .child(this.tag(t, ORG_NAMES[m.org] ?? m.org))
        .when(Boolean(label), (el) => el.child(this.tag(t, label)))
        .child(div().flex_1())
        .child(div().flex_none().child(when(m.at))))
      .child(div().text_size(13).font_semibold().text_color(t.foreground).truncate()
        .child(m.title && m.title !== m.who ? `${m.who} · ${m.title}` : m.who))
      .child(div().text_size(12.5).text_color(t.muted).child(oneLine(m.text, 200)))
      .child(h_flex().gap(6).pt(4)
        .child(this.button(t, `hi-draft-${m.id}`, "Draft ticket", () => this.draft(item), true))
        .child(this.button(t, `hi-route-${m.id}`, "Send to session", () => this.route(item)))
        .when(Boolean(m.link), (el) => el.child(this.button(t, `hi-open-${m.id}`, "Open", () => openItem(m)))));
  }

  showInbox(view, cx) {
    this.inboxView = view;
    if (view === "history") this.loadHistory(cx);
    cx.notify();
  }

  inbox(t) {
    const list = (this.desk?.inbox ?? []).filter((m) => !(m.tickets ?? []).length);
    const chip = (view, label) => div().id(`iv-${view}`).px(8).h(22).flex().items_center().rounded(11).text_size(11.5)
      .bg(this.inboxView === view ? t.accent : t.chrome).text_color(this.inboxView === view ? t.accent_foreground : t.muted)
      .on_click((_e, cx) => this.showInbox(view, cx))
      .child(label);
    const history = this.inboxView === "history";
    const found = history ? searchHistory(this.history, this.search.value()) : [];
    const body = v_flex().id("inbox-list").flex_1().min_h(0).px(10).pb(10).gap(8).overflow_y_scrollbar();
    return v_flex().flex_1().min_w(0).max_w(520).min_h(0).rounded(12).bg(t.raised).border(1).border_color(t.border)
      .child(h_flex().px(14).pt(12).pb(6).gap(10).items_center().flex_none()
        .child(div().text_size(15).font_semibold().text_color(t.foreground).child("Inbox"))
        .child(div().text_size(12).text_color(t.dim).child(history
          ? (this.history ? `${found.length} of ${this.history.length} messages` : "")
          : `${list.length} waiting on you`))
        .child(div().flex_1())
        .child(h_flex().gap(4).child(chip("waiting", "Waiting")).child(chip("history", "History"))))
      .when(history, (el) => el.child(div().px(10).pb(6).flex_none()
        .child(div().w_full().px(8).py(5).rounded(7).bg(t.background).border(1).border_color(t.input).text_size(12.5)
          .child(Input.new(this.search).w_full()))))
      .child(history
        ? body
          .when(!this.history && !this.historyError, (el) => el.child(div().p(6).text_size(12).text_color(t.dim).child("Reading the history…")))
          .when(Boolean(this.historyError), (el) => el.child(div().p(6).text_size(12).text_color(t.blocked).child(`Couldn't read the history: ${this.historyError}`)))
          .when(Boolean(this.history) && !found.length, (el) => el.child(div().p(6).text_size(12).text_color(t.dim)
            .child(this.history.length ? "Nothing matches." : "Nothing yet. The History fills in at the next sweep.")))
          .children(found.slice(0, this.historyLimit).map((m) => this.historyRow(t, m)))
          .when(found.length > this.historyLimit, (el) => el.child(h_flex().justify_center().pt(4)
            .child(this.button(t, "hi-more", `Show more (${found.length - this.historyLimit} left)`, (cx) => {
              this.historyLimit += HISTORY_PAGE;
              cx.notify();
            }))))
        : body
          .when(Boolean(this.desk) && !list.length, (el) => el.child(div().p(6).text_size(12).text_color(t.dim).child("Nothing waiting on you.")))
          .children(list.map((m) => this.inboxRow(t, m))));
  }

  // --- draft dialog ---

  initDraft(cx) {
    const p = props();
    this.item = p.item;
    const orgs = p.orgs ?? {};
    this.orgs = orgs;
    learn({ labels: p.labels });
    // The workspace guessed from the account, even without a key: never fall over to another workspace
    // (a workspace may be shared with a team).
    this.org = this.item.org;
    const when = this.item.at ? `${new Date(this.item.at).toDateString()} ${clock(new Date(this.item.at))}` : "";
    const desc = [
      `From ${this.item.who} on ${this.item.source}${this.item.account && this.item.account !== this.item.source ? ` (${this.item.account})` : ""}, ${when}:`,
      "",
      `> ${String(this.item.text ?? "").replace(/\n/g, "\n> ")}`,
      "",
      this.item.link ? `Open: ${this.item.link}` : "",
    ].join("\n").trim();
    this.firstTitle = this.item.source === "Gmail" ? this.item.title : `${this.item.who}: ${oneLine(this.item.text, 70)}`;
    this.firstDesc = desc;
    this.title = InputState.new({ placeholder: "Ticket title", value: this.firstTitle });
    this.desc = TextareaState.new({ placeholder: "What needs doing", value: desc, rows: 14 });
    this.busy = false;
    this.result = null;
    this.orgPicked = false; // you chose a workspace herself: Claude's guess does not move it
    this.ai = null; // Claude's draft: { title, description, org, related, read, notes }
    this.aiShown = false; // its words are in the form
    this.aiError = null;
    this.drafting = !checking();
    cx.timer.after(60, () => this.title.focus());
    if (this.drafting) this.writeDraft(cx);
  }

  // Claude reads the whole conversation and writes the ticket (draft.py); about 20-60 s.
  writeDraft(cx) {
    cx.spawn(async (cx) => {
      try {
        const r = await script("draft.py", ["--item", JSON.stringify(this.item)], 300000);
        if (!r.ok) throw new Error(r.error);
        this.ai = r;
        // Your own typing wins: the draft goes in only while the form still holds what it opened with.
        if (this.title.value() === this.firstTitle && this.desc.value() === this.firstDesc) this.useDraft();
        if (!this.orgPicked && ORG_NAMES[r.org]) this.org = r.org;
      } catch (e) {
        this.aiError = String(e?.message ?? e);
      }
      this.drafting = false;
      try {
        cx.notify();
      } catch {
        // the dialog was closed while Claude wrote: nothing to show
      }
    });
  }

  useDraft() {
    this.title.set_value(this.ai.title);
    this.desc.set_value(this.ai.description);
    this.aiShown = true;
  }

  // Show the message under a ticket already on the tape, instead of making a new one.
  linkTo(ticket, cx) {
    if (this.busy) return;
    this.busy = true;
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const r = await script("desk.py", ["link", this.item.id, ticket.id]);
        if (!r.ok) throw new Error(r.error);
        setShared(REFRESH_KEY, Date.now());
        notify({ title: `Linked to ${ticket.id}`, body: ticket.title, level: "info", timeout: 4000 });
        closeOverlay(props().overlay);
      } catch (e) {
        this.result = { ok: false, error: `Couldn't link it: ${e?.message ?? e}` };
      }
      this.busy = false;
      cx.notify();
    });
  }

  // What Claude did: reading, done (with what it read and left out), its draft waiting, or why it failed.
  draftNote(t) {
    const line = (color, text) => div().text_size(12).text_color(color).child(text);
    if (this.drafting) {
      return h_flex().gap(6).items_center()
        .child(div().flex_none().font_family("JetBrains Mono").text_size(14).line_height(1).text_color(t.working).frames(DOTS, 280).child(DOTS[0]))
        .child(line(t.muted, "Claude is reading the whole conversation, pictures and files too…"));
    }
    if (this.aiError) return line(t.blocked, `Claude couldn't draft it (${this.aiError}). The form holds the message as it came.`);
    if (!this.ai) return div();
    const n = this.ai.read?.messages ?? 0;
    const f = this.ai.read?.files?.length ?? 0;
    const what = `${n} ${n === 1 ? "message" : "messages"}${f ? ` and ${f} ${f === 1 ? "file" : "files"}` : ""}`;
    const notes = this.ai.notes ?? [];
    const left = notes.length ? `Not read: ${notes.slice(0, 3).join("; ")}${notes.length > 3 ? `; and ${notes.length - 3} more` : ""}.` : "";
    return v_flex().gap(3)
      .child(h_flex().gap(8).items_center()
        .child(line(t.muted, this.aiShown ? `Written by Claude from ${what}. Check it before you create it.` : `Claude's draft is ready (from ${what}). You typed already, so it is not in the form.`))
        .when(!this.aiShown, (el) => el.child(this.button(t, "dr-use", "Use Claude's draft", (cx) => { this.useDraft(); cx.notify(); }))))
      .when(Boolean(left), (el) => el.child(line(t.dim, left)));
  }

  // The open ticket Claude thinks this belongs to, with Open and Link to it instead.
  relatedBox(t) {
    const r = this.ai?.related;
    if (!r) return div();
    return h_flex().gap(8).items_center().px(10).py(8).rounded(8).bg(t.raised).border(1).border_color(t.border)
      .child(v_flex().flex_1().min_w(0).gap(2)
        .child(div().truncate().text_size(12.5).text_color(t.foreground).child(`Looks like ${r.id}: ${r.title}`))
        .when(Boolean(r.why), (el) => el.child(div().text_size(11.5).text_color(t.muted).child(r.why))))
      .when(Boolean(r.url), (el) => el.child(this.button(t, "dr-rel-open", "Open", () => open(r.url))))
      .child(this.button(t, "dr-rel-link", "Link to it instead", (cx) => this.linkTo(r, cx)));
  }

  create(cx) {
    if (this.busy) return;
    if (!this.orgs[this.org]) {
      this.result = { ok: false, error: `${ORG_NAMES[this.org]} needs your Linear key first.` };
      cx.notify();
      return;
    }
    this.busy = true;
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const r = await script("desk.py", ["create-ticket", "--org", this.org, "--title", this.title.value(), "--description", this.desc.value(), "--item", this.item.id]);
        this.result = r;
        if (r.ok) {
          setShared(REFRESH_KEY, Date.now());
          notify({ title: `${r.id} made`, body: this.title.value(), level: "info", timeout: 4000 });
          closeOverlay(props().overlay);
        }
      } catch (e) {
        this.result = { ok: false, error: String(e?.message ?? e) };
      }
      this.busy = false;
      cx.notify();
    });
  }

  renderDraft(t) {
    const seg = (o) => {
      const on = this.org === o;
      const ok = this.orgs[o];
      return div().id(`dr-org-${o}`).px(10).h(26).flex().items_center().rounded(6).text_size(12.5)
        .bg(on ? t.accent : t.raised).text_color(on ? t.accent_foreground : ok ? t.foreground : t.dim)
        .border(1).border_color(on ? t.accent : t.border)
        .tooltip(ok ? `Make it in ${ORG_NAMES[o]}` : `${ORG_NAMES[o]} needs your Linear key first`)
        .on_click((_e, cx) => { this.org = o; this.orgPicked = true; this.result = null; cx.notify(); })
        .child(ok ? ORG_NAMES[o] : `${ORG_NAMES[o]} (no key)`);
    };
    const field = (label, el) => v_flex().gap(5).child(div().text_size(12).text_color(t.muted).child(label)).child(el);
    const box = (el) => div().w_full().px(8).py(6).rounded(7).bg(t.background).border(1).border_color(t.input).text_size(13).child(el);
    return v_flex().id("draft-root").size_full().p(20).gap(14).bg(t.popover)
      .child(div().text_size(17).font_semibold().text_color(t.foreground).child("Draft ticket"))
      .child(this.draftNote(t))
      .child(this.relatedBox(t))
      .child(field("Title", box(Input.new(this.title).w_full())))
      .child(field("Description", box(Textarea.new(this.desc).w_full())))
      .child(field("Workspace", h_flex().gap(6).children(Object.keys(ORG_NAMES).map(seg))))
      .when(Boolean(this.result && !this.result.ok), (el) => el.child(div().text_size(12.5).text_color(t.blocked).child(this.result.error)))
      .child(div().flex_1())
      .child(h_flex().gap(8).justify_end()
        .child(this.button(t, "dr-cancel", "Cancel", () => closeOverlay(props().overlay)))
        .child(this.button(t, "dr-create", this.busy ? "Creating…" : "Create", (cx) => this.create(cx), true)));
  }

  // --- send to session dialog ---

  initRoute(cx) {
    const p = props();
    this.item = p.item;
    this.links = p.links ?? {};
    this.terminal = []; // the terminal herdr's sessions, read below
    this.terminalError = null;
    this.linked = linkedSessions(this.item, this.links, this.allSessions());
    this.guess = null;
    this.prep = null; // route.py's { text, guess, notes }
    this.prepError = null;
    this.preparing = !checking();
    this.picked = firstPick(this.linked, null);
    this.userPicked = false;
    this.busy = false;
    this.note = null; // { bad, text } after a press
    this.sessionSearch = InputState.new({ placeholder: "Search sessions: name, workspace, ticket, terminal" });
    this.sessionSearch.on("change", (_e, cx) => cx.notify());
    if (!this.preparing) return;
    this.sessionSearch.focus();
    cx.spawn(async (cx) => {
      try {
        const r = await script("route.py", ["sessions"], 20000);
        if (!r.ok) throw new Error(r.error);
        this.terminal = terminalList(r.sessions, this.links);
      } catch (e) {
        this.terminalError = String(e?.message ?? e);
      }
      this.linked = linkedSessions(this.item, this.links, this.allSessions());
      if (!this.userPicked) this.picked = firstPick(this.linked, null);
      try {
        cx.notify();
      } catch {
        return; // the dialog was closed meanwhile
      }
      try {
        const sessions = this.allSessions().map(({ seq, pane, terminal, ...s }) => ({ ...s, where: terminal ? "terminal window" : "Herdr app" }));
        const args = ["prepare", "--item", JSON.stringify(this.item),
          "--sessions", JSON.stringify(sessions), "--linked", this.linked.join(",")];
        const r = await script("route.py", args, 150000);
        if (!r.ok) throw new Error(r.error);
        this.prep = r;
        this.guess = r.guess ?? null;
        if (!this.userPicked && !this.picked) this.picked = firstPick(this.linked, this.guess);
      } catch (e) {
        this.prepError = String(e?.message ?? e);
      }
      this.preparing = false;
      try {
        cx.notify();
      } catch {
        // the dialog was closed meanwhile
      }
    });
  }

  // The Herdr app's sessions (live) and the terminal herdr's (as read when the dialog opened).
  allSessions() {
    return [...sessionList(agents(), this.links), ...(this.terminal ?? [])];
  }

  // Type the message into the picked session (only now, on your press), then show that session.
  sendRoute(cx) {
    if (this.busy || this.preparing) return;
    const s = this.allSessions().find((x) => x.address === this.picked);
    if (s?.terminal) return this.sendTerminal(s, cx);
    const block = this.picked ? sendBlock(s?.status) : "Pick a session first.";
    if (block) {
      this.note = { bad: true, text: block };
      cx.notify();
      return;
    }
    const text = this.prep?.text ?? fallbackText(this.item);
    this.busy = true;
    this.note = null;
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        // "--": words that start with "-" stay words. hc send refuses a session that waits on a menu.
        const r = await exec("hc", ["send", s.address, "--", text], { timeout: 20000 });
        if (r.code !== 0) {
          this.note = { bad: true, text: `Not sent: ${sendError(r.stderr, r.code)}` };
        } else {
          notify({ title: `Sent to ${s.name}`, body: `${this.item.who}: ${oneLine(this.item.text, 80)}`, level: "info", timeout: 4000 });
          closeOverlay(props().overlay);
          run("agent.focus", { terminal: s.address });
        }
      } catch (e) {
        // A send that did not answer may have typed already (unfinished text there makes hc wait).
        this.note = { bad: true, text: `The send did not answer (${e?.message ?? e}). Look at that session before you send again.` };
      }
      this.busy = false;
      try {
        cx.notify();
      } catch {
        // closed
      }
    });
  }

  // A terminal herdr session: route.py checks it is free right now, types the message (herdr agent prompt),
  // and then shows it.
  sendTerminal(s, cx) {
    const text = this.prep?.text ?? fallbackText(this.item);
    this.busy = true;
    this.note = null;
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const r = await script("route.py", ["send", "--pane", s.pane, "--text", text], 40000);
        if (!r.ok) {
          this.note = { bad: true, text: `Not sent: ${r.error}` };
        } else {
          notify({ title: `Sent to ${s.name}`, body: `${this.item.who}: ${oneLine(this.item.text, 80)}`, level: "info", timeout: 4000 });
          closeOverlay(props().overlay);
          this.goTerminal(s);
        }
      } catch (e) {
        this.note = { bad: true, text: `The send did not answer (${e?.message ?? e}). Look at that session before you send again.` };
      }
      this.busy = false;
      try {
        cx.notify();
      } catch {
        // closed
      }
    });
  }

  routeNote(t, list) {
    const line = (color, text) => div().text_size(12).text_color(color).child(text);
    if (this.preparing) {
      return h_flex().gap(6).items_center()
        .child(div().flex_none().font_family("JetBrains Mono").text_size(14).line_height(1).text_color(t.working).frames(DOTS, 280).child(DOTS[0]))
        .child(line(t.muted, this.linked.length ? "Reading the message…" : "Reading the message and finding its session…"));
    }
    const parts = [];
    const linked = list.find((s) => s.linked);
    if (linked) {
      const tk = linked.tickets.filter((x) => (this.item.tickets ?? []).includes(x));
      parts.push(line(t.muted, `Best match: ${linked.name}, it works on ${tk.join(", ") || "this ticket"}.`));
    } else if (this.guess && list.some((s) => s.best)) {
      const lead = this.guess.sure ? "Best match (Claude's guess)" : "Maybe (Claude isn't sure, so it isn't picked)";
      parts.push(line(t.muted, `${lead}: ${list.find((s) => s.best).name}. ${oneLine(this.guess.why, 160)}`));
    } else if (!this.prepError) {
      parts.push(line(t.muted, "No session looks clearly related. Pick one, or Cancel."));
    }
    if (this.prepError) parts.push(line(t.blocked, `Couldn't read the conversation (${this.prepError}). The Desk's preview goes in instead.`));
    if (this.terminalError) parts.push(line(t.dim, `Terminal windows' sessions not listed (${this.terminalError}).`));
    for (const n of this.prep?.notes ?? []) parts.push(line(t.dim, n));
    return v_flex().gap(3).children(parts);
  }

  renderRoute(t) {
    const list = orderChoices(this.allSessions(), this.linked, this.guess);
    const shown = searchSessions(list, this.sessionSearch.value());
    const picked = list.find((s) => s.address === this.picked);
    const row = (s) => {
      const on = s.address === this.picked;
      const tags = [];
      if (s.linked && s.address === this.linked[0]) tags.push(this.tag(t, "Best match"));
      else if (s.best) tags.push(this.tag(t, this.guess?.sure ? "Best match" : "Maybe"));
      if (s.terminal) tags.push(this.tag(t, "Terminal"));
      for (const tk of s.tickets.slice(0, 3)) tags.push(this.tag(t, tk));
      return h_flex().id(`rt-${s.address}`).gap(10).px(10).py(7).rounded(8).items_center()
        .bg(on ? t.selected : t.background).border(1).border_color(on ? t.accent : t.border)
        .hover((x) => x.bg(on ? t.selected : t.hover))
        .on_click((_e, cx) => { this.picked = s.address; this.userPicked = true; this.note = null; cx.notify(); })
        .child(div().w(14).flex_none().flex().justify_center().child(this.sessionMark(t, s.status)))
        .child(v_flex().flex_1().min_w(0)
          .child(div().truncate().text_size(13).text_color(t.foreground).child(s.name))
          .child(div().truncate().text_size(11.5).text_color(t.muted).child(`${s.space} · ${s.tab}`)))
        .children(tags);
    };
    const m = this.item;
    return v_flex().id("route-root").size_full().p(20).gap(12).bg(t.popover)
      .child(div().text_size(17).font_semibold().text_color(t.foreground).child("Send to a session"))
      .child(v_flex().gap(2).px(10).py(8).rounded(8).bg(t.raised).border(1).border_color(t.border)
        .child(div().text_size(12).text_color(t.dim).child(`${m.source} · ${m.who}${m.title && m.title !== m.who ? ` · ${m.title}` : ""}`))
        .child(div().text_size(12.5).text_color(t.foreground).child(oneLine(m.text, 220))))
      .child(this.routeNote(t, list))
      .child(div().w_full().px(8).py(5).rounded(7).bg(t.background).border(1).border_color(t.input).text_size(12.5)
        .child(Input.new(this.sessionSearch).w_full()))
      .child(v_flex().id("route-list").flex_1().min_h(0).gap(6).overflow_y_scrollbar()
        .when(!list.length, (el) => el.child(div().text_size(12.5).text_color(t.dim).child("No open sessions.")))
        .when(list.length > 0 && !shown.length, (el) => el.child(div().text_size(12.5).text_color(t.dim).child("No session matches.")))
        .children(shown.map(row)))
      .when(Boolean(this.note), (el) => el.child(div().text_size(12.5).text_color(this.note.bad ? t.blocked : t.done).child(this.note.text)))
      .child(div().text_size(11.5).text_color(t.dim)
        .child("Send types who sent it, the messages since your last reply and the link into that session, then shows it."))
      .child(h_flex().gap(8).justify_end().items_center()
        .child(div().flex_1().min_w(0).truncate().text_size(12).text_color(t.muted)
          .child(picked ? `Goes to: ${picked.name} (${picked.space})` : "Pick a session."))
        .child(this.button(t, "rt-cancel", "Cancel", () => closeOverlay(props().overlay)))
        .child(this.button(t, "rt-send", this.busy ? "Sending…" : this.preparing ? "Reading…" : "Send and go", (cx) => this.sendRoute(cx), true)));
  }

  render(cx) {
    const t = theme();
    if (this.view === "draft") return this.renderDraft(t);
    if (this.view === "route") return this.renderRoute(t);
    const bump = shared(REFRESH_KEY) ?? 0;
    if (bump !== this.refreshSeen) {
      this.refreshSeen = bump;
      this.sweep(cx);
    }
    return v_flex().id("desk-root").size_full().bg(t.background).px(24).py(20).gap(14)
      .child(this.header(t))
      .child(h_flex().flex_1().min_h(0).gap(14).items_start()
        .child(this.tape(t).h_full())
        .child(this.inbox(t).h_full()));
  }
}
