#!/usr/bin/env python3
"""Herdr Desk: install the desk layout and its mods into a Herdr desktop app home, or take them out again.

  python3 src/herdr_desk.py preview [--config PATH]     what your config says, and whether each key file is there
  python3 src/herdr_desk.py check   [--config PATH] [--home DIR]   everything install does, in memory; writes nothing
  python3 src/herdr_desk.py install [--config PATH] [--home DIR] [--keys]
  python3 src/herdr_desk.py undo    [--home DIR]
  python3 src/herdr_desk.py --demo                      all of it on the made-up data in examples/, in a temporary folder

The Herdr home is --home, else $HERDR_APP_HOME, else ~/.config/herdr-app. The config is --config, else
$HERDR_DESK_CONFIG, else ~/.config/herdr-desk/desk.json; the Desk's own scripts read it from that same place
when they run, so keep it there. It works on Herdr alone. When the Ormus look (playbook-herdr-ormus-look) is
installed too, the search button opens its picker and the chat list takes its space tiles.

install writes only layouts/desk.json, layouts/desk.svg, themes/desk-sol.json, the five mods/desk-* folders and
a manifest (.herdr-desk.json). With --keys it also adds two keys to keys.json, only where you have not bound
them, with a copy of the file from before. undo removes what the manifest lists and takes out only the keys
install added, while they still read as install left them. It never starts, stops or switches the app, never
reads a key's value, and sends nothing over the network.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shutil
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MODS = ("desk-chats", "desk-chrome", "desk-home", "desk-needs", "desk-pane")
FILES = ("layouts/desk.json", "layouts/desk.svg", "themes/desk-sol.json")
MANIFEST = ".herdr-desk.json"
BACKUP = ".bak-pre-desk"
# The Ormus look is optional. When it is installed, the search button opens its picker and the chat list takes
# the tiles built from its spaces config; else Herdr's own picker and the repo's accent tiles.
LOOK_PICKER = "ormus-picker"
OPEN_LOOK_PICKER = b'run("mod.open", { name: "ormus-picker" })'
OPEN_HERDR_PICKER = b'run("mod.open", { name: "picker" })'
KEYS = {"layout:desk": {"ctrl-shift-i": "desk-needs.needs", "ctrl-shift-g": "desk-needs.overview"}}
SKIP_NAMES = {"__pycache__", "jsconfig.json", ".DS_Store"}
MARK_TYPES = {".svg", ".png"}


class Stop(Exception):
    """A reason to write nothing, said in plain words."""


# --- places ---

def default_home() -> Path:
    return Path(os.environ.get("HERDR_APP_HOME") or Path.home() / ".config" / "herdr-app")


def default_config() -> Path:
    return Path(os.environ.get("HERDR_DESK_CONFIG") or Path.home() / ".config" / "herdr-desk" / "desk.json")


def shown(path: Path) -> str:
    """A path as printed: inside the repo relative to it, in the home folder with ~."""
    path = Path(path)
    for root, label in ((REPO, ""), (Path.home(), "~/")):
        try:
            rel = path.resolve().relative_to(root.resolve())
        except ValueError:
            continue
        return f"{label}{rel}" if str(rel) != "." else (label.rstrip("/") or ".")
    return str(path)


def expand(value: str, home_dir: Path) -> Path:
    value = str(value)
    return home_dir / value[2:] if value.startswith("~/") else Path(value)


# --- the config ---

def load_config(path: Path) -> dict:
    """The config, checked. Every problem stops with what to change."""
    try:
        cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise Stop(f"no config at {shown(path)}: copy examples/desk.json there first (PLAYBOOK.md, step 2)") from None
    except ValueError as e:
        raise Stop(f"{shown(path)} is not valid JSON: {e}") from None
    if not isinstance(cfg, dict):
        raise Stop(f"{shown(path)}: the config is one JSON object")
    problems = config_problems(cfg, Path(path).parent)
    if problems:
        raise Stop(f"{shown(path)}: " + "; ".join(problems))
    return cfg


def _texts(value) -> bool:
    return isinstance(value, list) and all(isinstance(v, str) and v for v in value)


def config_problems(cfg: dict, folder: Path) -> list[str]:
    out = []
    ws = cfg.get("workspaces")
    if not isinstance(ws, dict) or not ws:
        return ["'workspaces' needs at least one Linear workspace"]
    for name, w in ws.items():
        if not isinstance(w, dict):
            out.append(f"workspace '{name}' is not an object")
            continue
        for key in ("label", "about", "team", "linear_key"):
            if key in w and not (isinstance(w[key], str) and w[key]):
                out.append(f"workspace '{name}': '{key}' is text")
        for key in ("domains", "words"):
            if key in w and not _texts(w[key]):
                out.append(f"workspace '{name}': '{key}' is a list of text")
    if cfg.get("default_workspace") is not None and cfg["default_workspace"] not in ws:
        out.append(f"'default_workspace' is '{cfg['default_workspace']}', which is not one of the workspaces")
    gmail = cfg.get("gmail")
    if gmail is not None and not (isinstance(gmail, dict) and isinstance(gmail.get("tokens"), str)):
        out.append("'gmail' is {\"tokens\": a folder}")
    wa = cfg.get("whatsapp")
    if wa is not None and not (isinstance(wa, dict) and (wa.get("key_file") and wa.get("phone_id")
                                                          or wa.get("mcp_config") and wa.get("server"))):
        out.append("'whatsapp' needs key_file and phone_id, or mcp_config and server")
    ms = cfg.get("microsoft")
    if ms is not None:
        if not (isinstance(ms, dict) and (_texts(ms.get("command")) or ms.get("mcp_config") and ms.get("server"))):
            out.append("'microsoft' needs command (a list), or mcp_config and server")
        elif ms.get("workspace") is not None and ms["workspace"] not in ws:
            out.append(f"'microsoft.workspace' is '{ms['workspace']}', which is not one of the workspaces")
    if cfg.get("hide") is not None and not (isinstance(cfg["hide"], list) and all(isinstance(h, str) for h in cfg["hide"])):
        out.append("'hide' is a list of item or chat ids")
    brand = cfg.get("brand")
    if brand is not None:
        if not (isinstance(brand, dict) and isinstance(brand.get("name"), str)):
            out.append("'brand' is {\"name\": text, \"mark\": a picture file}")
        elif brand.get("mark"):
            mark = brand_mark(brand, folder)
            if mark.suffix.lower() not in MARK_TYPES:
                out.append(f"'brand.mark' is an .svg or .png file, not {mark.name}")
            elif not mark.is_file():
                out.append(f"'brand.mark': no file {shown(mark)} (a path relative to the config's folder, or mark.svg)")
    return out


def brand_mark(brand: dict, folder: Path) -> Path:
    """The brand's picture: a path from the config's folder; the bare name mark.svg is the repo's own."""
    mark = Path(os.path.expanduser(brand["mark"]))
    if not mark.is_absolute():
        mark = folder / mark
    if not mark.exists() and brand["mark"] == "mark.svg":
        mark = REPO / "mods" / "desk-chrome" / "mark.svg"
    return mark


def preview(cfg: dict, path: Path, home_dir: Path) -> list[str]:
    """What the config says, in plain words. Never prints a key: only whether its file is there."""
    def found(p: Path) -> str:
        return "found" if p.is_file() else "no file yet"

    ws = cfg["workspaces"]
    default = cfg.get("default_workspace") or next(iter(ws))
    brand = cfg.get("brand") or {}
    lines = [f"Desk config {shown(path)}:", "",
             f"  Your messages are called: {cfg.get('name') or 'Me'}",
             f"  Brand in the header: {brand.get('name') or 'Desk'}, mark {Path(str(brand.get('mark') or 'mark.svg')).name}",
             f"  Workspaces (new mail and chats go to {default} unless the rules below say otherwise):"]
    width = max(len(n) for n in ws)
    for name, w in ws.items():
        key = w.get("linear_key") or f"~/.config/herdr-desk/linear/{name}"
        rules = ", ".join([*(w.get("domains") or []), *(f'"{x}" in a group name' for x in w.get("words") or [])])
        lines.append(f"    {name.ljust(width)}  {w.get('label') or name.capitalize()}, team {w.get('team') or '(its first)'}, "
                     f"key {key} ({found(expand(key, home_dir))})")
        if rules:
            lines.append(f"    {''.ljust(width)}  takes: {rules}")
    lines.append("  Sources:")
    gmail = (cfg.get("gmail") or {}).get("tokens")
    if gmail:
        folder = expand(gmail, home_dir)
        n = len(list(folder.glob("*@*.json"))) if folder.is_dir() else 0
        lines.append(f"    Gmail            sign-ins in {gmail}: {n}")
    else:
        lines.append("    Gmail            not read (no 'gmail')")
    wa = cfg.get("whatsapp")
    if wa and wa.get("key_file"):
        lines.append(f"    WhatsApp         Periskope, key in {wa['key_file']} ({found(expand(wa['key_file'], home_dir))})")
    elif wa:
        lines.append(f"    WhatsApp         Periskope, from server {wa['server']} in {wa['mcp_config']} "
                     f"({found(expand(wa['mcp_config'], home_dir))})")
    else:
        lines.append("    WhatsApp         not read (no 'whatsapp')")
    ms = cfg.get("microsoft")
    if ms:
        org = ms.get("workspace") or default
        label = ms.get("label") or (ws[org].get("label") or org.capitalize())
        how = f"command {ms['command'][0]}" if ms.get("command") else f"server {ms['server']} in {ms['mcp_config']}"
        lines.append(f"    Outlook + Teams  ms365, {how}; shown as {label} in {org}")
        if ms.get("open_with"):
            lines.append(f"                     a Teams chat opens with {ms['open_with']}")
    else:
        lines.append("    Outlook + Teams  not read (no 'microsoft')")
    lines.append(f"  Kept out for good: {len(cfg.get('hide') or [])} chats or senders")
    return lines


# --- what install writes ---

def mod_files(mod: str) -> dict[str, bytes]:
    out = {}
    root = REPO / "mods" / mod
    for p in sorted(root.rglob("*")):
        if p.is_dir() or any(part in SKIP_NAMES for part in p.relative_to(root).parts) or p.name.endswith(".d.ts"):
            continue
        out[f"mods/{mod}/{p.relative_to(root).as_posix()}"] = p.read_bytes()
    return out


def brand_js(name: str, mark: str) -> bytes:
    return ("// Herdr Desk: the brand in the sidebar header, written by install from your config's \"brand\".\n"
            f"export const BRAND = {{ name: {json.dumps(name, ensure_ascii=False)}, mark: {json.dumps(mark)} }};\n").encode("utf-8")


def plan(cfg: dict, cfg_folder: Path, home: Path) -> tuple[dict[str, bytes], list[str]]:
    """{path in the home: bytes} that install writes, and notes about where parts came from."""
    if not home.is_dir():
        raise Stop(f"no Herdr home at {shown(home)}: start the desktop app once, or pass --home")
    files: dict[str, bytes] = {}
    for mod in MODS:
        files.update(mod_files(mod))
    for rel in FILES:
        files[rel] = (REPO / rel).read_bytes()
    notes = []
    brand = cfg.get("brand") or {}
    if brand.get("mark"):
        mark = brand_mark(brand, cfg_folder)
        name = "mark" + mark.suffix.lower()
        files.pop("mods/desk-chrome/mark.svg", None)
        files[f"mods/desk-chrome/{name}"] = mark.read_bytes()
    else:
        name = "mark.svg"
    files["mods/desk-chrome/brand.js"] = brand_js(brand.get("name") or "Desk", name)
    tiles = home / "mods" / "ormus-needs" / "tiles.js"
    if tiles.is_file():
        for mod in ("desk-chats", "desk-needs"):
            files[f"mods/{mod}/tiles.js"] = tiles.read_bytes()
        notes.append("tiles.js in desk-chats and desk-needs: copied from your mods/ormus-needs (your space tiles)")
    else:
        notes.append("tiles.js: the repo's own (no mods/ormus-needs/tiles.js in the home: accent tiles only)")
    chrome = "mods/desk-chrome/main.js"
    if (home / "mods" / LOOK_PICKER / "mod.json").is_file():
        notes.append("search button: the Ormus look's picker (mods/ormus-picker)")
    else:
        if files[chrome].count(OPEN_LOOK_PICKER) != 1:
            raise Stop(f"{chrome} in this repo no longer opens the picker the way install expects: fix OPEN_LOOK_PICKER")
        files[chrome] = files[chrome].replace(OPEN_LOOK_PICKER, OPEN_HERDR_PICKER)
        notes.append("search button: Herdr's own picker (no mods/ormus-picker in the home)")
    return files, notes


def read_manifest(home: Path) -> dict | None:
    path = home / MANIFEST
    if not path.is_file():
        return None
    try:
        m = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise Stop(f"{shown(path)} is not valid JSON: fix or remove it by hand") from None
    if not isinstance(m, dict):
        raise Stop(f"{shown(path)} is not a manifest from this tool")
    return m


def ours(top: str) -> bool:
    """Only the Desk's own names: the five mod folders and the three files."""
    return top in FILES or top in (f"mods/{m}" for m in MODS)


def tops(files: dict[str, bytes]) -> list[str]:
    out = set()
    for rel in files:
        parts = rel.split("/")
        out.add("/".join(parts[:2]) if parts[0] == "mods" else rel)
    return sorted(out)


def conflicts(home: Path, wanted: list[str], manifest: dict | None) -> list[str]:
    made = set((manifest or {}).get("paths") or [])
    return [t for t in wanted if (home / t).exists() and t not in made]


# --- keys.json ---

def add_keys(keys: dict) -> tuple[dict, dict, list[str]]:
    """keys.json with the Desk's keys added where the key is free: (new keys, {section: {key: action}} added, notes)."""
    out = json.loads(json.dumps(keys))
    added: dict = {}
    notes = []
    for section, binds in KEYS.items():
        have = out.setdefault(section, {})
        if not isinstance(have, dict):
            raise Stop(f"keys.json: '{section}' is not an object; add the keys by hand")
        for key, action in binds.items():
            if key in have:
                if have[key] != action:
                    notes.append(f"{section} {key} is already {json.dumps(have[key])}: left as it is")
                continue
            have[key] = action
            added.setdefault(section, {})[key] = action
    return out, added, notes


def remove_keys(keys: dict, added: dict) -> tuple[dict, list[str]]:
    out = json.loads(json.dumps(keys))
    notes = []
    for section, binds in (added or {}).items():
        have = out.get(section)
        for key, action in binds.items():
            if isinstance(have, dict) and have.get(key) == action:
                del have[key]
            else:
                notes.append(f"{section} {key} was changed after install: left as it is")
        if isinstance(have, dict) and not have:
            del out[section]
    return out, notes


def write_json(path: Path, data: dict) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_keys(path: Path) -> dict:
    try:
        keys = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise Stop(f"{shown(path)} is not valid JSON: fix it, or install without --keys") from None
    if not isinstance(keys, dict):
        raise Stop(f"{shown(path)} is not a JSON object: install without --keys")
    return keys


# --- commands ---

def check(cfg_path: Path, home: Path, with_keys: bool = False) -> tuple[dict, dict[str, bytes], list[str]]:
    cfg = load_config(cfg_path)
    files, notes = plan(cfg, cfg_path.parent, home)
    manifest = read_manifest(home)
    clash = conflicts(home, tops(files), manifest)
    if clash:
        raise Stop(f"{', '.join(clash)} already in {shown(home)} and not made by this tool: move it away first")
    if with_keys and (home / "keys.json").is_file():
        add_keys(read_keys(home / "keys.json"))
    return cfg, files, notes


def install(cfg_path: Path, home: Path, with_keys: bool = False) -> list[str]:
    _, files, notes = check(cfg_path, home, with_keys)
    manifest = read_manifest(home) or {}
    lines = [f"Install into {shown(home)}:"]
    for top in tops(files):
        target = home / top
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    for rel, data in sorted(files.items()):
        target = home / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    for mod in MODS:
        lines.append(f"  mods/{mod}/  {sum(1 for r in files if r.startswith(f'mods/{mod}/'))} files")
    lines += [f"  {rel}" for rel in FILES]
    lines += [f"  {n}" for n in notes]
    added = manifest.get("keys") or {}
    kpath = home / "keys.json"
    if with_keys and kpath.is_file():
        keys = read_keys(kpath)
        backup = kpath.with_name(kpath.name + BACKUP)
        if not backup.exists():
            shutil.copy2(kpath, backup)
        new, more, knotes = add_keys(keys)
        for section, binds in more.items():
            added.setdefault(section, {}).update(binds)
        if new != keys:
            write_json(kpath, new)
        lines.append("keys.json: " + (", ".join(f"{k} → {a}" for b in more.values() for k, a in b.items()) or "nothing to add"))
        lines += [f"  {n}" for n in knotes]
    else:
        lines.append("keys.json: not changed. To add the keys by hand, in \"layout:desk\":")
        lines += [f"  \"{k}\": \"{a}\"" for b in KEYS.values() for k, a in b.items()]
    write_json(home / MANIFEST, {"tool": "playbook-herdr-desk", "paths": tops(files), "keys": added})
    return lines


def undo(home: Path) -> list[str]:
    manifest = read_manifest(home)
    if not manifest:
        raise Stop(f"no {MANIFEST} in {shown(home)}: nothing from this tool to undo")
    paths = manifest.get("paths") or []
    bad = [p for p in paths if not isinstance(p, str) or not ours(p)]
    if bad:
        raise Stop(f"the manifest names {bad[0]!r}, which is not one of the Desk's own files: nothing was removed")
    lines = []
    kpath = home / "keys.json"
    if manifest.get("keys") and kpath.is_file():
        keys = read_keys(kpath)
        new, notes = remove_keys(keys, manifest["keys"])
        if new != keys:
            write_json(kpath, new)
            lines.append("  keys.json: the keys install added were taken out; your other keys stay")
        lines += [f"  {n}" for n in notes]
    backup = kpath.with_name(kpath.name + BACKUP)
    if backup.is_file() and kpath.is_file() and backup.read_bytes() == kpath.read_bytes():
        backup.unlink()
    for top in paths:
        target = home / top
        if target.is_dir():
            shutil.rmtree(target)
            lines.append(f"  {top} removed")
        elif target.exists():
            target.unlink()
            lines.append(f"  {top} removed")
    (home / MANIFEST).unlink()
    return lines


NEXT = [
    "Next, in the app (the tool never switches it):",
    "  for m in desk-chats desk-chrome desk-home desk-needs desk-pane; do herdr-app check \"${HERDR_APP_HOME:-$HOME/.config/herdr-app}/mods/$m\"; done",
    "  herdr-app do layout.switch '{\"name\":\"desk\"}'",
]


# --- the demo ---

def load_desk():
    spec = importlib.util.spec_from_file_location("desk", REPO / "mods" / "desk-home" / "desk.py")
    desk = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(desk)
    return desk


def day_lines(desk, data: dict) -> list[str]:
    """The Desk's rules (mods/desk-home/desk.py) on one made-up day: the tape, the inbox and what links them."""
    import datetime

    now_ms = int(datetime.datetime.fromisoformat(data["now"]).timestamp() * 1000)
    tape = desk.sort_tape([desk.tape_item(n, org) for org, nodes in data["linear"].items() for n in nodes])
    items = [i for i in (desk.whatsapp_item(c, now_ms) for c in data["whatsapp"]) if i]
    o = data["outlook"]
    items += desk.outlook_items(o["inbox"], o["sent"], o["me"], now_ms)
    inbox = sorted([i for i in items if i["waiting"]], key=lambda i: -i["at"])
    sessions = {a: set(s["tickets"]) for a, s in data["sessions"].items()}
    links = desk.build_links({t["id"] for t in tape}, sessions, inbox, {})
    names = {a: s["name"] for a, s in data["sessions"].items()}
    labels = desk.org_labels()
    lines = ["The Desk on one made-up day (examples/data/day.json, read by mods/desk-home/desk.py):", "",
             f"Tape: {len(tape)} open tickets, in the order desk.py gives (the panel groups them as Working now,",
             "Half done and Rest):"]
    for t in tape:
        note = f" · {t['note']['text']}" if t.get("note") else ""
        lines.append(f"  {t['id']:<7} {labels.get(t['org'], t['org']):<8} {t['state']:<12} {t['title']}{note}")
        link = links.get(t["id"]) or {}
        for a in link.get("sessions", []):
            lines.append(f"          session: {names[a]}")
        for m in link.get("messages", []):
            msg = next(i for i in inbox if i["id"] == m)
            lines.append(f"          message: {msg['who']} on {msg['source']}")
    lines += ["", f"Inbox: {len(inbox)} waiting on you:"]
    for i in inbox:
        about = i["text"] if i["title"] == i["who"] else f"{i['title']}: {i['text']}"
        lines.append(f"  {i['source']:<9} {i['who']:<10} {labels.get(i['org'], i['org']):<8} {about}")
    answered = [f"{i['who']} ({i['title']})" if i["title"] != i["who"] else i["who"] for i in items if not i["waiting"]]
    if answered:
        lines.append(f"  Answered (your reply is newer): {', '.join(answered)}")
    seen = {i["id"] for i in items}
    robots, old, yours = [], [], []
    for c in data["whatsapp"]:
        if f"wa:{c['chat_id']}" not in seen:
            (yours if (c.get("latest_message") or {}).get("from_me") else old).append(c["chat_name"])
    for m in o["inbox"]:
        if f"outlook:{m['conversationId']}" not in seen:
            sender = m["from"]["emailAddress"]
            (robots if desk.is_robot(sender["address"]) else old).append(sender["name"])
    for label, names in (("your message is the last one", yours), ("older than 14 days", old), ("a robot sent it", robots)):
        if names:
            lines.append(f"  Not in the inbox, {label}: {', '.join(names)}")
    return lines


def demo() -> int:
    cfg_path = REPO / "examples" / "desk.json"
    with tempfile.TemporaryDirectory(prefix="herdr-desk-demo-") as tmp:
        tmp = Path(tmp)
        fake_home = tmp / "home"
        key = fake_home / ".config" / "herdr-desk" / "linear" / "acme"
        key.parent.mkdir(parents=True)
        key.write_text("a made-up key\n", encoding="utf-8")
        os.environ.update({"HERDR_DESK_CONFIG": str(cfg_path), "HERDR_DESK_HOME_DIR": str(fake_home),
                           "HERDR_DESK_STATE": str(tmp / "state")})
        cfg = load_config(cfg_path)
        out = preview(cfg, cfg_path, fake_home)
        out += ["", *day_lines(load_desk(), json.loads((REPO / "examples" / "data" / "day.json").read_text(encoding="utf-8")))]
        home = tmp / "herdr-home"
        shutil.copytree(REPO / "examples" / "herdr-home", home)
        before = snapshot(home)
        out += ["", "Install into a copy of examples/herdr-home (a made-up Herdr home with the Ormus look):"]
        out += install(cfg_path, home, with_keys=True)[1:]
        out += ["", *NEXT, "", "Undo:"]
        out += undo(home)
        out.append(f"The demo home is back as it was: {'yes' if snapshot(home) == before else 'NO'}")
    print("\n".join(out))
    return 0


def snapshot(root: Path) -> dict[str, bytes]:
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="herdr_desk.py", description="Install the Herdr Desk layout and mods, or undo it.")
    p.add_argument("--demo", action="store_true", help="run everything on the made-up data in examples/")
    sub = p.add_subparsers(dest="cmd")
    for name in ("preview", "check", "install", "undo"):
        s = sub.add_parser(name)
        if name != "undo":
            s.add_argument("--config", type=Path, default=None)
        if name != "preview":
            s.add_argument("--home", type=Path, default=None)
        if name in ("check", "install"):
            s.add_argument("--keys", action="store_true", help="add the Desk's two keys to keys.json where they are free")
    a = p.parse_args(argv)
    if a.demo:
        return demo()
    if not a.cmd:
        p.print_help()
        return 2
    cfg_path = getattr(a, "config", None) or default_config()
    home = getattr(a, "home", None) or default_home()
    try:
        if a.cmd == "preview":
            print("\n".join(preview(load_config(cfg_path), cfg_path, Path.home())))
        elif a.cmd == "check":
            _, files, _ = check(cfg_path, home, a.keys)
            print(f"check: the Desk fits {shown(home)}; install would write {len(files)} files")
        elif a.cmd == "install":
            print("\n".join(install(cfg_path, home, a.keys) + ["", *NEXT]))
        else:
            print("\n".join(["Undo:", *undo(home)]))
    except Stop as e:
        print(f"{a.cmd}: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
