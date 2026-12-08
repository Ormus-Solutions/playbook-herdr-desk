// your chat list: spaces that fold open to their tabs, like chats in a messaging app.
// The tab that answered last is on top, and spaces sort by their newest answer. A working session shows
// typing dots, an answer you haven't seen a green mark, and a session that can't go on without you a red
// one (a permission prompt, or a pick-one menu on its screen). Typing never moves a row; only an answer does.
// Home (the space named "Home") stays at the top. Rules: ./logic.js. Repo: playbook-herdr-desk.

import { View, div, svg } from "gpui-kit";
import { v_flex, h_flex } from "gpui-base";
import { spaces, agents, panes, run, hc, theme, openOverlay, setAgentOrder, nextCommand, checking, shared } from "herdr";
import { answerAt, buildChats, endsInMenu, timeLabel, topMark } from "./logic.js";
import { spaceTile, keepSpaceColors } from "./tiles.js";

const ANSWERS_KEY = "desk-chats.answers"; // localStorage: { address: ms of its last answer }
const OPEN_KEY = "desk-chats.open"; // localStorage: [space id] opened in the list
const NARROW_PX = 160; // narrower than this, the list is a rail of tiles
const SYNC_MS = 1000; // how often it compares agents' status with what it last asked the core
const RETRY_MS = 15000; // an address whose core read failed is asked again after this
const CLOCK_MS = 60000; // the times ("5:44 PM", "Yesterday") are drawn again this often
const DOTS = ["•··", "·•·", "··•"]; // the typing dots, one brighter in turn (JetBrains Mono keeps them still)

function load(key, fallback) {
  try {
    const v = JSON.parse(localStorage.getItem(key) ?? "null");
    return v ?? fallback;
  } catch {
    return fallback;
  }
}

function save(key, value) {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // storage is a convenience: the list still works from the core's times
  }
}

export default class Chats extends View {
  init(_props, cx) {
    this.answers = load(ANSWERS_KEY, {}); // address -> ms
    this.open = new Set(load(OPEN_KEY, []));
    this.core = {}; // address -> { state, ms } from `hc get`
    this.menus = new Set(); // addresses whose screen ends in a pick-one menu
    this.asked = {}; // address -> the app status when the core was last asked
    this.failed = {}; // address -> when a core read last failed
    this.queue = new Set();
    this.fetching = false;
    this.narrow = false;
    if (checking()) return;
    cx.timer.every(SYNC_MS, (cx) => this.sync(cx));
    cx.timer.every(CLOCK_MS, (cx) => cx.notify());
    this.sync(cx);
    // Key commands (keys.json: "desk-chats.open-all" / "desk-chats.close-all").
    cx.spawn(async (cx) => {
      for (;;) {
        try {
          const c = await nextCommand();
          if (c === "open-all") this.open = new Set(spaces().map((s) => s.id));
          if (c === "close-all") this.open = new Set();
          save(OPEN_KEY, [...this.open]);
          cx.notify();
        } catch {
          await new Promise((done) => cx.timer.after(1000, () => done()));
        }
      }
    });
  }

  // Answer times from the core's status times; asks the core again for any agent whose status changed.
  sync(cx) {
    const list = agents();
    const live = new Set(list.map((a) => a.address));
    let changed = false;
    for (const a of list) {
      const before = this.answers[a.address] ?? null;
      const at = answerAt(a.status, this.core[a.address], before);
      if (at !== before) {
        if (at == null) delete this.answers[a.address];
        else this.answers[a.address] = at;
        changed = true;
      }
      const stale = this.asked[a.address] !== a.status;
      const retry = this.failed[a.address] && Date.now() - this.failed[a.address] > RETRY_MS;
      if (stale || retry) this.queue.add(a.address);
    }
    for (const address of Object.keys(this.answers)) {
      if (!live.has(address)) {
        delete this.answers[address];
        changed = true;
      }
    }
    for (const address of Object.keys(this.core)) if (!live.has(address)) delete this.core[address];
    for (const address of [...this.menus]) if (!live.has(address)) this.menus.delete(address);
    if (changed) {
      save(ANSWERS_KEY, this.answers);
      cx.notify();
    }
    if (this.queue.size && !this.fetching) this.fetch(cx);
  }

  // One core read at a time: the status and its time, and for an agent that isn't working, whether its
  // screen ends in a menu.
  fetch(cx) {
    this.fetching = true;
    cx.spawn(async (cx) => {
      while (this.queue.size) {
        const address = this.queue.values().next().value;
        this.queue.delete(address);
        const agent = agents().find((a) => a.address === address);
        if (!agent) continue;
        const status = agent.status;
        try {
          const r = await hc(["get", address, "--json"]);
          if (r.code !== 0) throw new Error(r.stderr || `hc get ended with ${r.code}`);
          const d = JSON.parse(r.stdout);
          this.core[address] = { state: d.status?.state ?? null, ms: d.status_ms ?? null };
          let menu = false;
          if (status !== "working") {
            const s = await hc(["read", address, "--lines", "80"]);
            menu = s.code === 0 && endsInMenu(s.stdout);
          }
          if (menu) this.menus.add(address);
          else this.menus.delete(address);
          delete this.failed[address];
        } catch {
          this.failed[address] = Date.now();
        }
        this.asked[address] = status;
      }
      this.fetching = false;
      this.sync(cx);
      cx.notify();
    });
  }

  toggle(id, cx) {
    if (this.open.has(id)) this.open.delete(id);
    else this.open.add(id);
    save(OPEN_KEY, [...this.open]);
    cx.notify();
  }

  showSpace(s, cx) {
    run("space.select", { id: s.id });
    if (!this.open.has(s.id)) {
      this.open.add(s.id);
      save(OPEN_KEY, [...this.open]);
    }
    cx.notify();
  }

  // --- marks ---

  dots(t) {
    return div().flex_none().font_family("JetBrains Mono").text_size(17).line_height(1)
      .text_color(t.working).tooltip("Working").frames(DOTS, 280).child(DOTS[0]);
  }

  pill(t, color, text, tip) {
    return h_flex().flex_none().h(16).min_w(16).px(4).rounded(8).bg(color).items_center().justify_center()
      .text_size(10.5).font_semibold().text_color(t.accent_foreground).tooltip(tip).child(text);
  }

  dot(t, color, tip) {
    return div().flex_none().size(9).rounded(5).bg(color).tooltip(tip);
  }

  spaceMarks(t, m) {
    return h_flex().flex_none().gap(5).items_center()
      .when(m.typing, (el) => el.child(this.dots(t)))
      .when(m.needs > 0, (el) => el.child(this.pill(t, t.blocked, m.needs > 1 ? String(m.needs) : "!",
        m.needs > 1 ? `${m.needs} sessions need you` : "A session needs you")))
      .when(m.unread > 0, (el) => el.child(this.pill(t, t.done, String(m.unread),
        m.unread > 1 ? `${m.unread} new answers` : "A new answer")));
  }

  tabMarks(t, m) {
    return h_flex().flex_none().gap(5).items_center()
      .when(m.typing, (el) => el.child(this.dots(t)))
      .when(m.needs, (el) => el.child(this.pill(t, t.blocked, "!", "Needs you")))
      .when(m.unread && !m.needs, (el) => el.child(this.dot(t, t.done, "A new answer")));
  }

  // The time of the last answer: red when it needs you, green when it's new, else quiet.
  time(t, at, needs, unread) {
    return div().flex_none().text_size(11).text_color(needs ? t.blocked : unread ? t.done : t.dim).child(timeLabel(at));
  }

  // --- rows ---

  menu(props) {
    openOverlay({ mod: "menu", kind: "popup", width: 200, height: 260, props });
  }

  homeTile(t) {
    return h_flex().size(18).flex_none().rounded(5).bg(t.accent).items_center().justify_center()
      .child(svg("mods/desk-chats/home.svg").size(12).text_color(t.accent_foreground));
  }

  homeRow(t, r) {
    const s = r.space;
    const waiting = Number(shared("desk-home.count") ?? 0); // the Desk's inbox: messages waiting on you
    return h_flex().id(`chat-home-${s.id}`).h(34).pl(4).pr(8).gap(7).items_center().rounded(8).flex_none()
      .when(s.active, (el) => el.bg(t.selected))
      .when(!s.active, (el) => el.hover((x) => x.bg(t.hover)))
      .on_mouse_down("left", (_e, cx) => {
        run("space.select", { id: s.id });
        cx.notify();
      })
      .on_mouse_down("right", () => this.menu({ tab: "space", target: { id: s.id } }))
      .child(div().w(16).flex_none())
      .child(this.homeTile(t))
      .child(div().flex_1().min_w(0).truncate().text_size(13).font_semibold().text_color(t.foreground).child(s.name))
      .when(waiting > 0, (el) => el.child(this.pill(t, t.done, String(waiting),
        waiting === 1 ? "A message is waiting on you" : `${waiting} messages are waiting on you`)));
  }

  spaceRow(t, r) {
    const s = r.space;
    const fresh = r.marks.unread > 0 || r.marks.needs > 0;
    const chevron = div().id(`chat-fold-${s.id}`).size(16).flex_none().flex().items_center().justify_center().rounded(4)
      .text_color(s.active ? t.dim : t.muted)
      .when(!s.active, (el) => el.hover((x) => x.bg(t.hover).text_color(t.foreground)))
      .tooltip(s.active ? "The space you're in stays open" : r.open ? "Close" : "Open")
      .on_mouse_down("left", (_e, cx) => {
        cx.stop_propagation();
        if (!s.active) this.toggle(s.id, cx);
      })
      .child(svg(`mods/workspace-chrome/chevron-${r.open ? "down" : "right"}.svg`).size(11));
    return h_flex().id(`chat-space-${s.id}`).h(32).pl(4).pr(8).gap(7).items_center().rounded(8).flex_none()
      .when(s.active && !r.open, (el) => el.bg(t.selected))
      .hover((x) => x.bg(s.active && !r.open ? t.selected : t.hover))
      .on_mouse_down("left", (_e, cx) => this.showSpace(s, cx))
      .on_mouse_down("right", () => this.menu({ tab: "space", target: { id: s.id } }))
      .child(chevron)
      .child(spaceTile(s))
      .child(div().flex_1().min_w(0).truncate().text_size(13)
        .text_color(s.active || fresh ? t.foreground : t.muted)
        .when(s.active || fresh, (el) => el.font_semibold())
        .child(s.name))
      .child(this.spaceMarks(t, r.marks))
      .when(r.at != null, (el) => el.child(this.time(t, r.at, r.marks.needs > 0, r.marks.unread > 0)));
  }

  tabRow(t, r, c) {
    const s = r.space;
    const on = s.active && c.tab.active;
    const fresh = c.marks.unread || c.marks.needs;
    return h_flex().id(`chat-tab-${c.tab.id}`).h(28).pl(46).pr(8).gap(7).items_center().rounded(7).flex_none()
      .when(on, (el) => el.bg(t.selected))
      .when(!on, (el) => el.hover((x) => x.bg(t.hover)))
      .on_mouse_down("left", (_e, cx) => {
        run("space.select", { id: s.id });
        run("tab.select", { id: c.tab.id });
        cx.notify();
      })
      .on_mouse_down("right", () => this.menu({ tab: "tab", target: { id: c.tab.id, space: s.id } }))
      .child(div().flex_1().min_w(0).truncate().text_size(12.5)
        .text_color(on || fresh ? t.foreground : c.agents ? t.muted : t.dim)
        .when(Boolean(fresh), (el) => el.font_semibold())
        .child(c.title))
      .child(this.tabMarks(t, c.marks))
      .when(c.at != null, (el) => el.child(this.time(t, c.at, c.marks.needs, c.marks.unread)));
  }

  // A narrow sidebar: each space's tile, with its most urgent mark on the corner.
  railRow(t, r) {
    const s = r.space;
    const top = topMark(r.marks);
    const color = { needs: t.blocked, unread: t.done, typing: t.working }[top];
    return h_flex().id(`chat-rail-${s.id}`).h(30).w_full().flex_none().justify_center().items_center().rounded(7)
      .when(s.active, (el) => el.bg(t.selected))
      .when(!s.active, (el) => el.hover((x) => x.bg(t.hover)))
      .tooltip(s.name)
      .on_mouse_down("left", (_e, cx) => this.showSpace(s, cx))
      .child(div().relative().flex_none()
        .child(r.home ? this.homeTile(t) : spaceTile(s))
        .when(Boolean(top), (el) => el.child(div().absolute().right(-3).bottom(-3).size(8).rounded(4).bg(color)
          .border(1).border_color(t.chrome)
          .when(top === "typing", (d) => d.loop("opacity", { from: 0.3, to: 1, period: 1200 })))));
  }

  render(cx) {
    const t = theme();
    const sp = spaces();
    keepSpaceColors(sp);
    const { rows, order } = buildChats({ spaces: sp, agents: agents(), panes: panes(), answers: this.answers, menus: this.menus, open: this.open });
    setAgentOrder(order);
    const items = this.narrow
      ? rows.map((r) => this.railRow(t, r))
      : rows.flatMap((r) => (r.home ? [this.homeRow(t, r)] : [this.spaceRow(t, r), ...(r.open ? r.tabs.map((c) => this.tabRow(t, r, c)) : [])]));
    const plus = div().id("chat-new-space").size(24).flex_none().flex().items_center().justify_center().rounded(6)
      .text_color(t.muted).hover((x) => x.bg(t.hover).text_color(t.foreground)).tooltip("New space")
      .on_click(() => run("space.new"))
      .child(svg("mods/workspace-chrome/plus.svg").size(14));
    return v_flex().id("root").size_full().min_h(0).bg(t.chrome).text_size(13)
      .on_size_change((size, cx) => {
        const narrow = (size?.width ?? 999) < NARROW_PX;
        if (narrow !== this.narrow) {
          this.narrow = narrow;
          cx.notify();
        }
      })
      .child(h_flex().h(30).flex_none().pl(this.narrow ? 0 : 14).pr(this.narrow ? 0 : 8).items_center()
        .when(this.narrow, (el) => el.justify_center())
        .when(!this.narrow, (el) => el.justify_between().child(div().text_size(11.5).font_semibold().text_color(t.muted).child("Chats")))
        .child(plus))
      .child(v_flex().id("chat-list").flex_1().min_h(0).px(this.narrow ? 4 : 6).pb(12).gap(1).overflow_y_scrollbar()
        .when(rows.length === 0, (el) => el.child(div().px(10).py(8).text_size(12).text_color(t.dim).child("No spaces yet. Press + to make one.")))
        .children(items));
  }
}
