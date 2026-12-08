// Herdr Desk: a clone of the Ormus look's ormus-pane (Herdr's mod.clone) for the desk layout: also shows a pane's own name
// (pane.rename), so a panel such as Home reads "Usage" instead of its folder name.
// Ormus (playbook-herdr-ormus-look src/pane_head.py): a pane whose terminal has the label
// ormus.title shows that name, and the agent's own title in place of the folder
// (the folder when the title is empty or the same). Layout: { "mod": "desk-pane" }.
// A pane whose terminal has the label ormus.spotlight (a command, JSON list) gets a
// Spotlight button; it, or a double-click on the header, runs it on the pane's machine.
// The first pane of a tab with 4+ terminal panes gets an Overview button: every
// terminal of the tab in a grid window (this mod draws its cells' headers and its top bar).
// A pane's header, for layouts that frame their panes:
//   { "tab": "active", "pane": { "header": { "content": { "mod": "pane" } } } }
// Shows the program's icon (the app's program table), the agent's name or
// the terminal's title, the folder, and the agent's status; buttons split, zoom and close
// this pane. Props from the app: { pane, terminal }. Click: focus the pane.

import { View, div, svg, image } from "gpui-kit";
import { h_flex } from "gpui-base";
import { panes, props, run, theme, home, layout, terminals, spaces, exec, notify, openOverlay, closeOverlay } from "herdr";

// Match the first visible tab frame, including the active child of a stack.
function paneFrame(node) {
  if (!node || node.hidden) return null;
  if (node.content?.tab && node.content.pane) return node.content.pane;
  let children = node.children ?? [];
  if (node.type === "stack") {
    const visible = children.filter(child => !child.hidden);
    children = [visible.find(child => child.id === node.active) ?? visible[0]];
  }
  for (const child of children) {
    const frame = paneFrame(child);
    if (frame) return frame;
  }
  return null;
}

function icon(p, size, color) {
  if (!p?.icon) return null;
  return p.tint ? svg(p.icon).size(size).flex_none().text_color(color) : image(p.icon).w(size).h(size).flex_none();
}

function folder(cwd) {
  if (!cwd) return "";
  const h = home();
  return cwd === h ? "~" : cwd.startsWith(h + "/") ? "~" + cwd.slice(h.length) : cwd;
}

// Ormus: the pane's own name, from its terminal's label "ormus.title" (hc label <t> ormus.title=...).
function ormusName(p) {
  if (!p.terminal) return "";
  const rec = terminals().find((x) => x.address === p.terminal);
  const v = rec?.labels?.["ormus.title"];
  return typeof v === "string" ? v.trim() : "";
}

// Ormus: the command the pane's spotlight button runs, from the label "ormus.spotlight" (a JSON list).
function ormusSpot(p) {
  if (!p.terminal) return null;
  const rec = terminals().find((x) => x.address === p.terminal);
  const v = rec?.labels?.["ormus.spotlight"];
  if (typeof v !== "string" || !v.trim()) return null;
  try {
    const argv = JSON.parse(v);
    return Array.isArray(argv) && argv.length > 0 && argv.every((a) => typeof a === "string" && a) ? argv : null;
  } catch {
    return null;
  }
}

// The machine of the pane's space (null: this computer), where its command runs.
function ormusMachine(p) {
  return spaces().find((s) => s.tabs.some((t) => t.id === p.tab))?.machine ?? null;
}

// Ormus: the overview window's layout: a top bar, then every terminal pane of the tab in an equal grid,
// each cell this header (props: pane, terminal) over its terminal, at a smaller text size.
function ormusOverview(tab, title) {
  const cells = panes().filter((x) => x.tab === tab && x.terminal);
  const cols = Math.max(1, Math.ceil(Math.sqrt(cells.length)));
  const line = { width: 1, color: "border" };
  const rows = [];
  for (let i = 0; i < cells.length; i += cols) {
    rows.push({
      id: `ov-r${i / cols}`,
      type: "row",
      divider: line,
      children: cells.slice(i, i + cols).map((c, j) => ({
        id: `ov-c${i + j}`,
        type: "column",
        children: [
          { id: `ov-h${i + j}`, type: "block", size: { px: 30 }, content: { mod: "desk-pane", props: { pane: c.pane, terminal: c.terminal } } },
          { id: `ov-t${i + j}`, type: "block", content: { terminal: c.terminal } },
        ],
      })),
    });
  }
  return {
    id: "ov-root",
    type: "column",
    font_size: 11,
    background: "background",
    children: [
      { id: "ov-bar", type: "block", size: { px: 36 }, content: { mod: "desk-pane", props: { overview: true, title, count: cells.length } } },
      { id: "ov-grid", type: "column", divider: line, children: rows },
    ],
  };
}

// Ormus: the pane that carries its tab's Overview button: the first terminal pane of a busy tab.
function ormusOverviewHere(p) {
  const cells = panes().filter((x) => x.tab === p.tab && x.terminal);
  return cells.length >= 4 && cells[0].pane === p.pane;
}

export default class Pane extends View {
  init() { this.hovered = false; this.busy = false; }

  // Ormus: a small always-shown button in the header.
  pill(t, id, text, tip, onClick) {
    return div()
      .id(id)
      .flex_none()
      .px(6)
      .h(18)
      .flex()
      .items_center()
      .rounded(5)
      .border(1)
      .border_color(t.border)
      .text_size(10.5)
      .font_medium()
      .text_color(t.dim)
      .hover((s) => s.bg(t.hover).text_color(t.foreground))
      .tooltip(tip)
      .on_click((_e, cx) => {
        cx.stop_propagation();
        onClick(cx);
      })
      .child(text);
  }

  // Ormus: run the pane's spotlight command; a failure shows a toast. In the overview window, a run that
  // succeeds closes the window.
  spotlight(argv, on, cx) {
    if (this.busy) return;
    const overlay = props()?.overlay;
    this.busy = true;
    cx.notify();
    cx.spawn(async (cx) => {
      let ok = false;
      try {
        const r = await exec(argv[0], argv.slice(1), { on, timeout: 60000 });
        ok = r.code === 0;
        if (!ok) {
          notify({ title: "Spotlight failed", body: (r.stderr || r.stdout || `exit ${r.code}`).trim().slice(0, 300), level: "error" });
        }
      } catch (e) {
        notify({ title: "Spotlight failed", body: String(e?.message ?? e), level: "error" });
      }
      if (ok && overlay) {
        closeOverlay(overlay); // this view goes with the window: nothing of it is touched after this
        return;
      }
      this.busy = false;
      cx.notify();
    });
  }

  spotButton(t, pane, argv, on) {
    return this.pill(t, `ph-s-${pane}`, this.busy ? "Moving..." : "Spotlight",
      "Show this pane in the spotlight (or double-click the header)", (cx) => this.spotlight(argv, on, cx));
  }

  overviewButton(t, p) {
    const tab = spaces().flatMap((s) => s.tabs).find((x) => x.id === p.tab);
    return this.pill(t, `ph-o-${p.pane}`, "Overview", "Every pane of this tab in one window, smaller text", () =>
      openOverlay({ kind: "dialog", width: 0.98, height: 0.96, layout: ormusOverview(p.tab, tab?.name ?? "") }));
  }

  // Ormus: the overview window's top bar (props: overview, title, count, overlay).
  overviewBar(t) {
    const pr = props();
    return h_flex()
      .id("ov-bar")
      .size_full()
      .px(12)
      .gap(10)
      .items_center()
      .bg(t.chrome)
      .border_b(1)
      .border_color(t.border)
      .text_size(12)
      .child(div().flex_none().font_medium().text_color(t.foreground).child(`Overview: ${pr.title || "this tab"}`))
      .child(div().flex_1().truncate().text_color(t.dim).child(`${pr.count} panes. Click a pane to type in it.`))
      .child(this.pill(t, "ov-close", "Close", "Close the overview", () => closeOverlay(pr.overlay)));
  }

  me() {
    const pr = props();
    // Ormus: an overview cell finds its pane by terminal too (a new layout gives panes new ids).
    return panes().find((p) => p.pane === pr?.pane) ?? (pr?.terminal ? panes().find((p) => p.terminal === pr.terminal) : undefined);
  }

  button(t, id, icon, command, args) {
    return div()
      .id(id)
      .p(3)
      .rounded(4)
      .text_color(t.dim)
      .hover((s) => s.bg(t.hover).text_color(t.foreground))
      .on_click((_e, cx) => {
        cx.stop_propagation();
        run(command, args);
      })
      .child(svg(`mods/pane/${icon}.svg`).size(14));
  }

  render(cx) {
    const t = theme();
    if (props()?.overview) return this.overviewBar(t);
    const inOverlay = Boolean(props()?.overlay);
    const p = this.me();
    if (!p) return div();
    const own = ormusName(p);
    const spot = ormusSpot(p);
    const name = own || p.name || ((p.program?.agent || p.program?.shell) && p.program.name) || p.title || p.program?.name || "shell";
    const pic = icon(p.program, 14, t.dim);
    const st = p.status;
    const pane = p.pane;
    const bottom = paneFrame(layout())?.header?.position === "bottom";
    return h_flex()
      .id(`pane-head-${pane}`)
      .size_full()
      .px(10)
      .gap(8)
      .items_center()
      .bg(t.background)
      .when(bottom, el => el.border_t(1))
      .when(!bottom, el => el.border_b(1))
      .border_color(t.border)
      .text_size(12)
      .on_hover((hovered, cx) => { this.hovered = hovered; cx.notify(); })
      .on_click((e, cx) => {
        run("pane.focus", inOverlay ? { terminal: p.terminal } : { pane });
        if (spot && e?.click_count === 2) this.spotlight(spot, ormusMachine(p), cx);
      })
      .when(Boolean(pic), (el) => el.child(pic))
      .child(div().flex_none().truncate().max_w(260).font_medium().text_color(t.foreground).child(name))
      .child(div().flex_1().truncate().text_color(t.dim).child(own && p.title && p.title !== own ? p.title : folder(p.cwd)))
      .when(st === "working", el => el.child(svg("mods/workspace-chrome/spinner.svg").size(12).flex_none().text_color(t.working).spin(900)))
      .when(st === "blocked", el => el.child(div().flex_none().px(6).h(18).flex().items_center().rounded(5).bg(t.blocked + "26").text_size(10.5).font_semibold().text_color(t.blocked).child("Needs you")))
      .when(st === "done", el => el.child(div().size(7).flex_none().rounded(4).bg(t.done)))
      .when(Boolean(spot), el => el.child(this.spotButton(t, pane, spot, ormusMachine(p))))
      .when(!inOverlay && ormusOverviewHere(p), el => el.child(this.overviewButton(t, p)))
      .when(this.hovered && !inOverlay, el => el
        .child(this.button(t, `ph-r-${pane}`, "split-right", "pane.split", { direction: "right", pane }))
        .child(this.button(t, `ph-d-${pane}`, "split-down", "pane.split", { direction: "down", pane }))
        .child(this.button(t, `ph-z-${pane}`, p.zoomed ? "unzoom" : "zoom", "pane.zoom", { pane }))
        .child(this.button(t, `ph-x-${pane}`, "close", "pane.close", { pane })));
  }
}
