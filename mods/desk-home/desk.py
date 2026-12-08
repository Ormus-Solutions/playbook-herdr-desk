#!/usr/bin/env python3
"""The Desk: your open Linear tickets (the tape) and an inbox of messages where the last word isn't yours.

Run by the desk-home panel with `python3 -I desk.py <command>`:

  sweep                    print the Desk as JSON and keep a copy in the state folder
  cached                   print the last sweep (instant, for a panel that just opened)
  done <item> <stamp>      hide an inbox item until a newer message comes in it
  create-ticket --org O --title T [--description D] [--item ITEM]
                           make a Linear ticket assigned to you and link the item to it
  link <item> <ticket>     show an inbox item under a ticket already on the tape (no ticket is made)
  history                  print the History: every message someone sent you, newest first

Reads only, except create-ticket. It never sends a message. draft.py (Draft ticket) has Claude write the draft.
Settings: $HERDR_DESK_CONFIG, else ~/.config/herdr-desk/desk.json (see examples/desk.json in the playbook).
A source the config does not name is not read. Sources:
  Linear   one personal API key per workspace, in the file the workspace's "linear_key" names
  Gmail    "gmail.tokens": a folder of <address>.json Google sign-ins (refreshed in memory only)
  WhatsApp "whatsapp": the Periskope key and phone id (direct chats for the inbox; groups too for the History)
  Outlook and Teams  "microsoft": how to start an ms365 MCP server (Softeria's ms-365-mcp-server)
  Sessions herdr-core terminals (`hc`, the Herdr app) and the terminal herdr's agents (`herdr`, your terminal
           windows), and their Claude transcripts, for the tickets a session worked on
"""
import argparse
import datetime
import glob
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

DAYS = 14  # how far back the inbox looks
HISTORY_DAYS = 90  # how long the History keeps a message
HISTORY_MAX = 12000  # messages
HISTORY_TEXT = 800  # characters kept of each message
WA_READS = 40  # WhatsApp chats read per sweep; a chat is read again only when it changes, from where the last read ended
WA_PAGE, WA_PAGES = 100, 5  # messages a WhatsApp read asks for at once, and pages at most
WA_THREADS = 6
TEAMS_READS = 15  # Teams chats read per sweep (one at a time, about a second each); the rest wait for the next sweep
NAMES_EVERY = 86400000  # WhatsApp contact names (senders in groups) are read again after a day
TICKET_RE = re.compile(r"\b([A-Z][A-Z0-9]{1,9}-\d{1,6})\b")
NOREPLY_RE = re.compile(r"(no-?reply|do-?not-?reply|notifications?@|mailer-daemon|postmaster@|bounce)", re.I)
# Mailbox names and sub-domains that send mail no person waits on (found in a real work inbox).
ROBOT_WORDS = {"support", "hello", "hi", "team", "info", "news", "newsletter", "marketing", "communication", "communications",
               "update", "updates", "alert", "alerts", "billing", "digest", "mailer", "passbolt", "b2bdata", "application",
               "noreply", "donotreply", "notification", "notifications", "security", "service", "bounce", "accounts", "receipts"}
ROBOT_SUBDOMAINS = {"mkt", "mail", "email", "em", "news", "marketing", "updates", "ha"}
STATE_ORDER = {"started": 0, "unstarted": 1, "triage": 2, "backlog": 3}
WA_SKIP_TYPES = {"e2e_notification", "notification", "notification_template", "gp2", "revoked", "call_log", "ciphertext"}
UA = "Mozilla/5.0"


def home():
    return os.environ.get("HERDR_DESK_HOME_DIR") or os.path.expanduser("~")


# --- settings ---

def expand(path):
    """A path from the config: ~ is the home folder (HERDR_DESK_HOME_DIR in the tests)."""
    path = str(path or "")
    return os.path.join(home(), path[2:]) if path.startswith("~/") else path


def config_path():
    return os.environ.get("HERDR_DESK_CONFIG") or os.path.join(home(), ".config", "herdr-desk", "desk.json")


def config():
    """Your settings, outside the repo (examples/desk.json shows every key). {} when there is no file."""
    try:
        with open(config_path(), encoding="utf-8") as f:
            c = json.load(f)
    except (OSError, ValueError):
        return {}
    return c if isinstance(c, dict) else {}


def workspaces(cfg=None):
    """{name: settings}: your Linear workspaces, in the config's order."""
    ws = (cfg if cfg is not None else config()).get("workspaces") or {}
    return {k: v for k, v in ws.items() if isinstance(v, dict)}


def org_names(cfg=None):
    return tuple(workspaces(cfg))


def default_org(cfg=None):
    cfg = cfg if cfg is not None else config()
    return cfg.get("default_workspace") or next(iter(workspaces(cfg)), "")


def org_label(org, cfg=None):
    return (workspaces(cfg).get(org) or {}).get("label") or org.capitalize()


def org_labels(cfg=None):
    cfg = cfg if cfg is not None else config()
    return {o: org_label(o, cfg) for o in workspaces(cfg)}


def me(cfg=None):
    """What your own messages are called in what Claude reads (the config's "name")."""
    return (cfg if cfg is not None else config()).get("name") or "Me"


def state_dir():
    d = os.environ.get("HERDR_DESK_STATE") or os.path.join(home(), ".local", "state", "herdr-desk")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return d


def load_state():
    try:
        with open(os.path.join(state_dir(), "state.json"), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        s = {}
    for key in ("done", "links", "gmail", "worked", "wa_seen", "teams_seen", "wa_names"):
        s.setdefault(key, {})
    return s


def write_private(path, data):
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)


def save_state(s):
    write_private(os.path.join(state_dir(), "state.json"), s)


def http_json(url, headers=None, data=None, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, **(headers or {})}, data=data)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read())


# --- rules (no network) ---

def ticket_ids(text, known=None):
    ids = set(TICKET_RE.findall(text or ""))
    return ids & known if known is not None else ids


def is_robot(address):
    """A sender no person stands behind: a no-reply box, a robot mailbox name, or a marketing sub-domain."""
    address = (address or "").lower()
    local, _, domain = address.partition("@")
    if NOREPLY_RE.search(address) or "edelivery" in domain:
        return True
    if set(re.split(r"[._+-]", local)) & ROBOT_WORDS:
        return True
    labels = domain.split(".")
    return len(labels) > 2 and labels[0] in ROBOT_SUBDOMAINS


def org_for_account(address, cfg=None):
    """The workspace of a mail account: the one whose "domains" has its domain, else the default workspace."""
    domain = address.split("@")[-1].lower()
    for org, ws in workspaces(cfg).items():
        if any(domain == d.lower() or domain.endswith("." + d.lower()) for d in ws.get("domains") or []):
            return org
    return default_org(cfg)


def org_for_name(name, cfg=None):
    """The workspace of a group chat: the first whose "words" one is in its name, else the default workspace."""
    name = (name or "").lower()
    for org, ws in workspaces(cfg).items():
        if any(w and w.lower() in name for w in ws.get("words") or []):
            return org
    return default_org(cfg)


def sort_tape(issues):
    def key(i):
        pr = i.get("priority") or 0
        return (STATE_ORDER.get(i.get("stateType"), 9), pr if pr > 0 else 9, -(i.get("updated") or 0))
    return sorted(issues, key=key)


def header(msg, name):
    for h in (msg.get("payload") or {}).get("headers") or []:
        if h.get("name", "").lower() == name.lower():
            return h.get("value") or ""
    return ""


def sender_name(from_value):
    m = re.match(r'\s*"?([^"<]*?)"?\s*<([^>]+)>', from_value or "")
    if m:
        return m.group(1).strip() or m.group(2).strip()
    return (from_value or "").strip()


def gmail_mine(account, m):
    return "SENT" in (m.get("labelIds") or []) or account.lower() in header(m, "From").lower()


def gmail_person(m):
    """A message a person wrote: not a list, bulk or automatic mail, not a robot address."""
    if header(m, "List-Unsubscribe") or header(m, "Precedence").lower() in ("bulk", "list", "junk"):
        return False
    auto = header(m, "Auto-Submitted").lower()
    if auto and auto != "no":
        return False
    frm = header(m, "From")
    found = re.search(r"<([^>]+)>", frm)
    return not is_robot(found.group(1) if found else frm)


def gmail_item(account, thread):
    """An item for a Gmail thread someone wrote to you in: its newest message that isn't yours. waiting: that
    message is the thread's last (the last word isn't yours). None when only you, a list or a robot wrote."""
    msgs = thread.get("messages") or []
    last = next((m for m in reversed(msgs) if not gmail_mine(account, m)), None)
    if last is None or not gmail_person(last):
        return None
    frm = header(last, "From")
    subject = header(msg=msgs[0], name="Subject") or "(no subject)"
    return {
        "id": f"gmail:{account}:{thread['id']}",
        "source": "Gmail",
        "account": account,
        "org": org_for_account(account),
        "who": sender_name(frm),
        "title": subject,
        "text": (last.get("snippet") or "")[:240],
        "at": int(last.get("internalDate") or 0),
        "link": f"https://mail.google.com/mail/u/{urllib.parse.quote(account)}/#all/{thread['id']}",
        "waiting": last is msgs[-1],
    }


def gmail_heard(account, thread):
    """The History's part of a Gmail thread: (conversation, messages). Each message a person sent you in it, and
    when you last wrote in it (mine)."""
    msgs = thread.get("messages") or []
    conv = f"gmail:{account}:{thread['id']}"
    meta = {"source": "Gmail", "account": account, "org": org_for_account(account),
            "title": (header(msgs[0], "Subject") if msgs else "") or "(no subject)",
            "link": f"https://mail.google.com/mail/u/{urllib.parse.quote(account)}/#all/{thread['id']}", "mine": 0}
    out = []
    for m in msgs:
        at = int(m.get("internalDate") or 0)
        if gmail_mine(account, m):
            meta["mine"] = max(meta["mine"], at)
        elif gmail_person(m):
            out.append({"id": f"gmail:{account}:{m.get('id')}", "conv": conv, "who": sender_name(header(m, "From")),
                        "at": at, "text": (m.get("snippet") or "")[:HISTORY_TEXT]})
    return meta, out


def wa_time(ts):
    try:
        return int(datetime.datetime.fromisoformat(ts).timestamp() * 1000)
    except (TypeError, ValueError):
        return 0


def whatsapp_item(chat, now_ms, earlier=None):
    """An item for a WhatsApp direct chat someone wrote to you in. Its latest message when that isn't yours
    (waiting); else `earlier`, their last message before your reply (fetch_whatsapp looks it up). Or None."""
    if chat.get("chat_type") != "user" or chat.get("is_archived") or chat.get("is_exited"):
        return None
    latest = chat.get("latest_message") or {}
    waiting = latest.get("from_me") is False
    lm = latest if waiting else (earlier if latest.get("from_me") is True else None)
    if not lm or lm.get("from_me") is not False or lm.get("message_type") in WA_SKIP_TYPES:
        return None
    at = wa_time(lm.get("timestamp"))
    if not at or now_ms - at > DAYS * 86400000:
        return None
    number = re.sub(r"\D", "", str(chat.get("chat_id") or "").split("@")[0])
    kind = lm.get("message_type") or "chat"
    text = (lm.get("body") or "").strip() or f"[{kind}]"
    return {
        "id": f"wa:{chat.get('chat_id')}",
        "source": "WhatsApp",
        "account": "WhatsApp",
        "org": default_org(),
        "who": chat.get("chat_name") or f"+{number}",
        "title": chat.get("chat_name") or f"+{number}",
        "text": text[:240],
        "at": at,
        # WhatsApp Web straight to the chat; wa.me first asks whether to open the app.
        "link": f"https://web.whatsapp.com/send?phone={number}" if number else None,
        "waiting": waiting,
    }


def visible(items, done):
    """Items not marked done, or with a message newer than when they were marked."""
    return [i for i in items if done.get(i["id"], -1) < i["at"]]


COMMAND_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.S)


def typed_text(entry):
    """What you typed in one transcript entry: your prompt, or a slash command's arguments. Empty for tool
    results, loaded skill text and other text Claude Code adds."""
    if entry.get("type") != "user" or entry.get("isMeta") or entry.get("isCompactSummary"):
        return ""
    c = (entry.get("message") or {}).get("content")
    if isinstance(c, list):
        c = " ".join(b.get("text", "") for b in c if isinstance(b, dict) and b.get("type") == "text")
    if not isinstance(c, str) or "<local-command" in c:
        return ""
    if c.startswith("<command-"):
        return " ".join(COMMAND_ARGS_RE.findall(c))
    return c


LINEAR_WRITE_RE = re.compile(r"^mcp__linear[\w-]*__save_(issue|comment)$")
COMMIT_RE = re.compile(r"\bgit\b[^\n]*\bcommit\b|\bgh\s+pr\s+(create|edit)\b")
MADE_RE = re.compile(r'"id"\s*:\s*"([A-Z][A-Z0-9]{1,9}-\d{1,6})"')


def commit_message(cmd):
    """The commit or pull request part of a shell command and its message: that line, and when it reads a heredoc
    (`-F - <<'EOF'`), the heredoc up to its end marker. Edits earlier or later in the same command are left out."""
    found = COMMIT_RE.search(cmd or "")
    if not found:
        return ""
    lines = cmd[found.start():].split("\n")
    marker = re.search(r"<<-?\s*['\"]?(\w+)", lines[0])
    if not marker:
        return lines[0]
    for i, line in enumerate(lines[1:], 1):
        if line.strip() == marker.group(1):
            return "\n".join(lines[:i])
    return lines[0]  # never closed: not a real heredoc (say, a commit written inside an edit's text)


def worked_ids(entry, pending):
    """Ticket ids one transcript entry shows its session working on: what you typed; a Linear ticket it commented
    on, changed or made (`pending`: ids of save_issue calls that make a ticket, until their answer names it); a ticket
    named in a commit or pull request it wrote. Not tickets it only read about: a long session reads dozens."""
    ids = ticket_ids(typed_text(entry))
    content = (entry.get("message") or {}).get("content")
    for b in content if isinstance(content, list) else []:
        if not isinstance(b, dict):
            continue
        if b.get("type") == "tool_use":
            name, args = b.get("name") or "", b.get("input") or {}
            if LINEAR_WRITE_RE.match(name):
                named = args.get("issueId") or args.get("id")
                if named and TICKET_RE.fullmatch(str(named)):
                    ids.add(named)
                elif name.endswith("save_issue") and not args.get("id"):
                    pending.add(b.get("id"))
            elif name == "Bash":
                ids |= ticket_ids(commit_message(str(args.get("command") or "")))
        elif b.get("type") == "tool_result" and b.get("tool_use_id") in pending:
            pending.discard(b.get("tool_use_id"))
            c = b.get("content")
            text = c if isinstance(c, str) else " ".join(x.get("text", "") for x in c or [] if isinstance(x, dict))
            made = MADE_RE.search(text or "")
            if made:
                ids.add(made.group(1))
    return ids


def scan_worked(path, cache):
    """Ticket ids a session worked on (worked_ids), from its Claude transcript. `cache[path]` keeps {v, size, ids,
    pending}; it reads whole new lines only, so a line still being written waits."""
    try:
        size = os.path.getsize(path)
    except OSError:
        return set()
    entry = cache.get(path) or {}
    if entry.get("v") != 5:
        entry = {"v": 5, "size": 0, "ids": [], "pending": []}
    start = entry["size"] if size >= entry["size"] else 0
    ids = set(entry["ids"]) if start else set()
    pending = set(entry["pending"]) if start else set()
    if size > start:
        with open(path, "rb") as f:
            f.seek(start)
            chunk = f.read(size - start)
        end = chunk.rfind(b"\n") + 1
        for line in chunk[:end].decode("utf-8", "ignore").splitlines():
            if not ('"user"' in line or ('"tool_use"' in line and ("mcp__linear" in line or '"Bash"' in line))):
                continue
            try:
                ids |= worked_ids(json.loads(line), pending)
            except (ValueError, AttributeError, TypeError):
                continue
        start += end
    cache[path] = {"v": 5, "size": start, "ids": sorted(ids), "pending": sorted(p for p in pending if p)}
    return ids


def build_links(tape_ids, sessions, items, item_links):
    """{ticket: {"sessions": [address], "messages": [item id]}} for tickets on the tape."""
    links = {t: {"sessions": [], "messages": []} for t in tape_ids}
    for address, ids in sessions.items():
        for t in sorted(ids & tape_ids):
            links[t]["sessions"].append(address)
    for item in items:
        named = ticket_ids(f"{item['title']} {item['text']}", tape_ids)
        linked = item_links.get(item["id"])
        if linked in tape_ids:
            named.add(linked)
        for t in sorted(named):
            links[t]["messages"].append(item["id"])
        item["tickets"] = sorted(named)
    return {t: v for t, v in links.items() if v["sessions"] or v["messages"]}


# --- sources (network) ---

def linear_key(org):
    """The workspace's Linear API key: the file its "linear_key" names, else ~/.config/herdr-desk/linear/<org>."""
    ws = workspaces().get(org)
    if ws is None:
        return None
    path = expand(ws.get("linear_key") or f"~/.config/herdr-desk/linear/{org}")
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip() or None
    except OSError:
        return None


def linear(org, query, variables=None, key=None):
    key = key or linear_key(org)
    data = json.dumps({"query": query, "variables": variables or {}}).encode()
    out = http_json("https://api.linear.app/graphql", {"Authorization": key, "Content-Type": "application/json"}, data)
    if out.get("errors"):
        raise RuntimeError(out["errors"][0].get("message", "Linear error"))
    return out["data"]


TAPE_QUERY = """query($after: String) { viewer { assignedIssues(first: 100, after: $after,
  filter: {state: {type: {nin: ["completed", "canceled", "duplicate"]}}}) {
  nodes { identifier title url priority updatedAt state { name type } team { key }
    comments(first: 1, orderBy: createdAt) { nodes { createdAt body } } }
  pageInfo { hasNextPage endCursor } } } }"""
TAPE_PAGES = 5  # up to 500 open tickets per workspace


def fetch_tape(sources):
    tape = []
    for org in org_names():
        key = linear_key(org)
        name = f"Linear {org_label(org)}"
        if not key:
            sources.append({"name": name, "ok": False, "note": "needs your Linear key"})
            continue
        try:
            nodes, after = [], None
            for _ in range(TAPE_PAGES):
                page = linear(org, TAPE_QUERY, {"after": after}, key=key)["viewer"]["assignedIssues"]
                nodes += page["nodes"]
                if not page["pageInfo"]["hasNextPage"]:
                    break
                after = page["pageInfo"]["endCursor"]
        except Exception as e:  # noqa: BLE001 - one source failing must not hide the rest
            sources.append({"name": name, "ok": False, "note": short_error(e)})
            continue
        tape += [tape_item(n, org) for n in nodes]
        sources.append({"name": name, "ok": True, "note": f"{len(nodes)} open"})
    return sort_tape(tape)


def tape_item(n, org):
    """A tape row from one Linear issue (a node of TAPE_QUERY)."""
    updated = n.get("updatedAt")
    return {
        "id": n["identifier"], "title": n["title"], "url": n["url"], "org": org,
        "state": n["state"]["name"], "stateType": n["state"]["type"], "priority": n.get("priority") or 0,
        "updated": int(datetime.datetime.fromisoformat(updated.replace("Z", "+00:00")).timestamp() * 1000) if updated else 0,
        "note": tape_note(((n.get("comments") or {}).get("nodes") or [None])[0]),
    }


def note_line(body):
    """The first line of a Linear comment in plain words: markdown marks and links' addresses left out."""
    for line in (body or "").splitlines():
        line = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", line)  # [text](url) -> text
        line = re.sub(r"^\s*(>\s*)+", "", line)  # quote
        line = re.sub(r"^\s*#+\s+", "", line)  # heading
        line = re.sub(r"^\s*[-+*]\s+", "", line)  # bullet
        line = re.sub(r"\*\*|__|[*`|]", "", line)
        line = re.sub(r"\s+", " ", line).strip()
        if line and not re.fullmatch(r"\[![A-Za-z]+\]", line):  # a callout's marker line
            return line[:160] + ("…" if len(line) > 160 else "")
    return ""


def tape_note(c):
    """{at, text}: a ticket's latest comment, for the tape's "where it stands" line, or None."""
    text = note_line((c or {}).get("body"))
    return {"at": graph_time(c.get("createdAt")), "text": text} if text else None


def short_error(e):
    if isinstance(e, urllib.error.HTTPError):
        return f"HTTP {e.code}"
    return type(e).__name__ if not str(e) else str(e)[:80]


def gmail_accounts():
    """[(address, token file)]: the Google sign-ins in the folder the config's "gmail.tokens" names."""
    folder = ((config().get("gmail") or {}).get("tokens"))
    if not folder:
        return []
    out = []
    for path in sorted(glob.glob(os.path.join(expand(folder), "*@*.json"))):
        out.append((os.path.basename(path)[:-5], path))
    return out


def gmail_token(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    if not any("gmail" in s for s in d.get("scopes") or []):
        raise PermissionError("no Gmail access in this sign-in")
    body = urllib.parse.urlencode({"client_id": d["client_id"], "client_secret": d["client_secret"],
                                   "refresh_token": d["refresh_token"], "grant_type": "refresh_token"}).encode()
    return http_json(d.get("token_uri") or "https://oauth2.googleapis.com/token", data=body)["access_token"]


GMAIL_Q = f"in:inbox newer_than:{DAYS}d -category:promotions -category:social -category:updates -category:forums"
GMAIL_HEADERS = ["From", "Subject", "List-Unsubscribe", "Precedence", "Auto-Submitted"]


def fetch_gmail(state, sources, heard=None):
    items = []
    for account, path in gmail_accounts():
        name = f"Gmail {account}"
        try:
            token = gmail_token(path)
        except urllib.error.HTTPError as e:
            note = "sign in again" if e.code in (400, 401) else short_error(e)
            sources.append({"name": name, "ok": False, "note": note})
            continue
        except Exception as e:  # noqa: BLE001
            sources.append({"name": name, "ok": False, "note": short_error(e)})
            continue
        auth = {"Authorization": "Bearer " + token}
        base = "https://gmail.googleapis.com/gmail/v1/users/me/threads"
        cache = state["gmail"].setdefault(account, {})
        try:
            listed = http_json(f"{base}?{urllib.parse.urlencode({'q': GMAIL_Q, 'maxResults': 50})}", auth).get("threads") or []
            keep = {}
            for t in listed:
                hit = cache.get(t["id"])
                # v3 (7 Dec 2026): every message for the History; older cache entries are read again.
                if not hit or hit.get("history") != t.get("historyId") or hit.get("v") != 3:
                    q = urllib.parse.urlencode([("format", "metadata")] + [("metadataHeaders", h) for h in GMAIL_HEADERS])
                    thread = http_json(f"{base}/{t['id']}?{q}", auth)
                    conv, msgs = gmail_heard(account, thread)
                    hit = {"v": 3, "history": t.get("historyId"), "item": gmail_item(account, thread), "conv": conv, "msgs": msgs}
                keep[t["id"]] = hit
                if hit["item"]:
                    items.append(hit["item"])
                if heard is not None and hit["msgs"]:
                    heard["convs"][hit["msgs"][0]["conv"]] = hit["conv"]
                    heard["msgs"] += hit["msgs"]
            state["gmail"][account] = keep
            sources.append({"name": name, "ok": True, "note": f"{sum(1 for v in keep.values() if v['item'] and v['item']['waiting'])} waiting"})
        except Exception as e:  # noqa: BLE001
            sources.append({"name": name, "ok": False, "note": short_error(e)})
    return items


def mcp_server(spec):
    """An MCP server's entry in an MCP config file: {"mcp_config": file, "server": name}."""
    with open(expand(spec["mcp_config"]), encoding="utf-8") as f:
        return json.load(f)["mcpServers"][spec["server"]]


def periskope():
    """(key, phone id) for Periskope: from the config's "whatsapp" (key_file and phone_id), or from an MCP
    server's env in an MCP config file (mcp_config and server: PERISKOPE_API_KEY, PERISKOPE_PHONE_ID)."""
    w = config().get("whatsapp") or {}
    if w.get("key_file"):
        with open(expand(w["key_file"]), encoding="utf-8") as f:
            return f.read().strip(), str(w.get("phone_id") or "")
    env = mcp_server(w).get("env") or {}
    return env["PERISKOPE_API_KEY"], env["PERISKOPE_PHONE_ID"]


def wa_sender(m, names):
    """Who sent a WhatsApp group message: the name in your chats or contacts, else the number."""
    sp = str(m.get("sender_phone") or "")
    digits = re.sub(r"\D", "", sp.split("@")[0])
    return names.get(sp) or (f"+{digits}" if digits else "Someone")


def wa_names(state, chats, auth, now_ms):
    """{"<number>@c.us": name}: your contacts (read again after NAMES_EVERY), then your direct chats' names."""
    got = state.get("wa_names") or {}
    if now_ms - (got.get("at") or 0) > NAMES_EVERY:
        try:
            names = {}
            for page in range(5):
                cs = http_json(f"https://api.periskope.app/v1/contacts?limit=2000&offset={page * 2000}", auth, timeout=60).get("contacts") or []
                names.update({c["contact_id"]: c["contact_name"] for c in cs if c.get("contact_id") and c.get("contact_name")})
                if len(cs) < 2000:
                    break
            got = {"at": now_ms, "names": names}
        except Exception:  # noqa: BLE001 - the numbers show instead; tried again next sweep
            pass
    names = dict(got.get("names") or {})
    names.update({c["chat_id"]: c["chat_name"] for c in chats if c.get("chat_type") == "user" and c.get("chat_id") and c.get("chat_name")})
    state["wa_names"] = {"at": got.get("at") or 0, "names": names}
    return names


def wa_usable(m):
    return not m.get("is_deleted") and (m.get("message_type") or "chat") not in WA_SKIP_TYPES


def wa_messages(cid, since, auth):
    """A chat's messages from `since` on (newest first, at most WA_PAGES pages)."""
    out = []
    for page in range(WA_PAGES):
        got = http_json(f"https://api.periskope.app/v1/chats/{urllib.parse.quote(cid)}/messages?limit={WA_PAGE}&offset={page * WA_PAGE}",
                        auth, timeout=40).get("messages") or []
        out += got
        if len(got) < WA_PAGE or min(wa_time(m.get("timestamp")) for m in got) < since:
            break
    return [m for m in out if wa_time(m.get("timestamp")) >= since]


def wa_conv(c):
    """The History's facts about a WhatsApp chat (a group's org from its name)."""
    cid = str(c.get("chat_id") or "")
    number = re.sub(r"\D", "", cid.split("@")[0])
    group = c.get("chat_type") == "group"
    title = c.get("chat_name") or ("A group" if group else f"+{number}")
    return {"source": "WhatsApp", "account": "WhatsApp", "org": org_for_name(title) if group else default_org(),
            "title": title, "link": None if group else f"https://web.whatsapp.com/send?phone={number}", "mine": 0}


def wa_read(state, chats, now_ms, auth, names, reads=None):
    """Read the WhatsApp chats (direct and groups) that changed since the last sweep, from where the last read ended.
    Returns (earlier, convs, msgs): earlier = {chat id: their last message}, for a direct chat whose latest message
    is your (the inbox's answered item); convs and msgs = the History's part. state["wa_seen"][chat] keeps the
    latest message seen (key), where the next read starts (since) and their last message (msg)."""
    reads = WA_READS if reads is None else reads
    seen, keep = state.get("wa_seen") or {}, {}
    earlier, convs, msgs, todo = {}, {}, [], []
    floor = now_ms - DAYS * 86400000
    live = [c for c in chats if c.get("chat_id") and c.get("chat_type") in ("user", "group") and not c.get("is_archived")
            and not c.get("is_exited") and wa_time((c.get("latest_message") or {}).get("timestamp")) >= floor]
    live.sort(key=lambda c: -wa_time((c.get("latest_message") or {}).get("timestamp")))
    for c in live:
        cid, lm = c["chat_id"], c.get("latest_message") or {}
        conv = wa_conv(c)
        if lm.get("from_me") is True:
            conv["mine"] = wa_time(lm.get("timestamp"))
        convs[f"wa:{cid}"] = conv
        hit = seen.get(cid)
        if hit and hit.get("key") == lm.get("timestamp") and "since" in hit:
            keep[cid] = hit
        elif len(todo) < reads:
            todo.append((c, hit if hit and "since" in hit else None))
        elif hit and "since" in hit:
            keep[cid] = {**hit, "key": None}  # changed, read at a later sweep from where it stopped
    if todo:
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(WA_THREADS) as pool:
            got = list(pool.map(lambda t: wa_messages(t[0]["chat_id"], t[1]["since"] if t[1] else floor, auth), todo))
        for (c, hit), found in zip(todo, got):
            cid, group = c["chat_id"], c.get("chat_type") == "group"
            conv = f"wa:{cid}"
            last = (hit or {}).get("msg")
            for m in sorted(found, key=lambda m: wa_time(m.get("timestamp"))):
                if not wa_usable(m):
                    continue
                at = wa_time(m.get("timestamp"))
                if m.get("from_me") is True:
                    convs[conv]["mine"] = max(convs[conv]["mine"], at)
                elif m.get("from_me") is False:
                    last = {k: m.get(k) for k in ("from_me", "timestamp", "message_type", "body")}
                    kind = m.get("message_type") or "chat"
                    msgs.append({"id": f"wa:{m.get('message_id') or (cid + '|' + str(at))}", "conv": conv, "at": at,
                                 "sender": f"wa:{m.get('sender_phone') or cid}",  # a hidden sender is left out in groups too
                                 "who": wa_sender(m, names) if group else convs[conv]["title"],
                                 "text": ((m.get("body") or "").strip() or f"[{kind}]")[:HISTORY_TEXT]})
            newest = max((wa_time(m.get("timestamp")) for m in found), default=0)
            keep[cid] = {"key": (c.get("latest_message") or {}).get("timestamp"),
                         "since": max(newest, (hit or {}).get("since") or floor), "msg": last}
    for c in live:
        hit = keep.get(c["chat_id"])
        if c.get("chat_type") == "user" and hit and hit.get("key") and hit.get("msg") and (c.get("latest_message") or {}).get("from_me") is True:
            earlier[c["chat_id"]] = hit["msg"]
    state["wa_seen"] = keep
    return earlier, convs, msgs


def fetch_whatsapp(sources, now_ms, state=None, heard=None):
    try:
        key, phone = periskope()
        auth = {"Authorization": "Bearer " + key, "x-phone": phone}
        chats = []
        for kind in ("user", "group") if heard is not None else ("user",):  # groups only for the History
            for page in range(10):
                got = http_json(f"https://api.periskope.app/v1/chats?chat_type={kind}&limit=500&offset={page * 500}", auth, timeout=40).get("chats") or []
                chats += got
                if len(got) < 500:
                    break
        earlier = {}
        if state is not None:
            try:
                earlier, convs, msgs = wa_read(state, chats, now_ms, auth, wa_names(state, chats, auth, now_ms))
                if heard is not None:
                    heard["convs"].update(convs)
                    heard["msgs"] += msgs
            except Exception:  # noqa: BLE001 - the inbox still stands; the History catches up next sweep
                earlier = {}
        items = [i for i in (whatsapp_item(c, now_ms, earlier.get(c.get("chat_id"))) for c in chats) if i]
        sources.append({"name": "WhatsApp", "ok": True, "note": f"{sum(1 for i in items if i['waiting'])} waiting"})
        return items
    except Exception as e:  # noqa: BLE001
        sources.append({"name": "WhatsApp", "ok": False, "note": short_error(e)})
        return []


def strip_html(text):
    text = re.sub(r"<[^>]+>", " ", text or "")
    for a, b in (("&nbsp;", " "), ("&amp;", "&"), ("&lt;", "<"), ("&gt;", ">"), ("&quot;", '"'), ("&#39;", "'")):
        text = text.replace(a, b)
    return re.sub(r"\s+", " ", text).strip()


def graph_time(ts):
    try:
        return int(datetime.datetime.fromisoformat(str(ts).replace("Z", "+00:00")).timestamp() * 1000)
    except (TypeError, ValueError):
        return 0


def outlook_items(inbox, sent, me, now_ms):
    """Items for Outlook threads someone wrote to you in: the newest Inbox message of each.

    inbox: messages in your Inbox; sent: messages in your Sent Items (both the last DAYS days). A thread counts when
    its newest Inbox message came from someone else, sits in Focused (not Other) and isn't from a robot. It waits
    (waiting: True) when that message is newer than your last reply in it. Archived or deleted mail has left the
    Inbox, so it counts as handled."""
    org, label = ms_place()
    replied = {}
    for m in sent:
        cid = m.get("conversationId")
        if cid:
            replied[cid] = max(replied.get(cid, 0), graph_time(m.get("sentDateTime") or m.get("receivedDateTime")))
    newest = {}
    for m in inbox:
        if m.get("isDraft"):
            continue
        cid = m.get("conversationId") or m.get("id")
        if graph_time(m.get("receivedDateTime")) >= graph_time((newest.get(cid) or {}).get("receivedDateTime")):
            newest[cid] = m
    items = []
    for cid, m in newest.items():
        sender = ((m.get("from") or {}).get("emailAddress") or {})
        address = (sender.get("address") or "").lower()
        at = graph_time(m.get("receivedDateTime"))
        if not address or address == (me or "").lower():
            continue
        if m.get("inferenceClassification") == "other" or is_robot(address):
            continue
        if not at or now_ms - at > DAYS * 86400000:
            continue
        items.append({
            "id": f"outlook:{cid}", "source": "Outlook", "account": f"{label} Outlook", "org": org,
            "who": sender.get("name") or address, "title": m.get("subject") or "(no subject)",
            "text": strip_html(m.get("bodyPreview"))[:240], "at": at, "link": m.get("webLink"),
            "waiting": replied.get(cid, 0) < at,
        })
    return items


def outlook_heard(inbox, sent, me, now_ms):
    """The History's part of your Outlook mail: (convs, messages). Each Focused Inbox message a person sent you in
    the last DAYS days, and when you last wrote in its thread (mine)."""
    org, label = ms_place()
    replied = {}
    for m in sent:
        cid = m.get("conversationId")
        if cid:
            replied[cid] = max(replied.get(cid, 0), graph_time(m.get("sentDateTime") or m.get("receivedDateTime")))
    convs, msgs = {}, []
    for m in sorted(inbox, key=lambda m: graph_time(m.get("receivedDateTime"))):
        sender = ((m.get("from") or {}).get("emailAddress") or {})
        address = (sender.get("address") or "").lower()
        at = graph_time(m.get("receivedDateTime"))
        if (m.get("isDraft") or not address or address == (me or "").lower() or m.get("inferenceClassification") == "other"
                or is_robot(address) or not at or now_ms - at > DAYS * 86400000):
            continue
        cid = m.get("conversationId") or m.get("id")
        conv = f"outlook:{cid}"
        convs[conv] = {"source": "Outlook", "account": f"{label} Outlook", "org": org, "title": m.get("subject") or "(no subject)",
                       "link": m.get("webLink"), "mine": replied.get(cid, 0)}
        msgs.append({"id": f"outlook:{m.get('id')}", "conv": conv, "who": sender.get("name") or address, "at": at,
                     "text": strip_html(m.get("bodyPreview"))[:HISTORY_TEXT]})
    return convs, msgs


def teams_items(chats, me_id, now_ms, earlier=None):
    """Items for Teams one-on-one and group chats someone wrote to you in (posts from apps left out). The last
    message when it isn't yours (waiting); else `earlier[chat id]`, their last message before your reply."""
    org, label = ms_place()
    items = []
    for c in chats:
        if c.get("chatType") not in ("oneOnOne", "group"):  # one-on-one and group chats
            continue
        lp = c.get("lastMessagePreview") or {}
        user = ((lp.get("from") or {}).get("user") or {})
        waiting = user.get("id") != me_id
        if not waiting:
            lp = (earlier or {}).get(c.get("id")) or {}
            user = ((lp.get("from") or {}).get("user") or {})
        at = graph_time(lp.get("createdDateTime"))
        if not user.get("id") or user.get("id") == me_id or lp.get("isDeleted") or lp.get("messageType", "message") != "message":
            continue
        if not at or now_ms - at > DAYS * 86400000:
            continue
        text = strip_html((lp.get("body") or {}).get("content")) or "[attachment]"
        items.append({
            "id": f"teams:{c.get('id')}", "source": "Teams", "account": f"{label} Teams", "org": org,
            "who": user.get("displayName") or "Someone", "title": c.get("topic") or user.get("displayName") or "Chat",
            "text": text[:240], "at": at, "link": c.get("webUrl"), "waiting": waiting,
            # A person link only for a one-on-one chat: a group chat is named by its own id.
            "app_link": (teams_person_link(c.get("members"), me_id) if c.get("chatType") == "oneOnOne" else None)
                        or teams_app_link(c.get("webUrl")),
        })
    return items


def teams_person_link(members, me_id):
    """msteams:/l/chat/0/0?users=<the other person's email>, or None. Teams for Linux switches to this kind of link
    inside the open window; links that name the chat by its id make it reload the whole window instead."""
    for m in members or []:
        if m.get("userId") != me_id and m.get("email"):
            return "msteams:/l/chat/0/0?users=" + urllib.parse.quote(m["email"], safe="")
    return None


def teams_app_link(url):
    """The chat link for the Teams app, in its short form (msteams:/l/chat/...), or None.

    Teams for Linux joins the short form to its own address (teams.cloud.microsoft), where it is signed in. The long
    form (msteams://teams.microsoft.com/...) sent it to teams.microsoft.com, which is signed out: it showed a
    Microsoft sign-in page instead of the chat (3 Dec 2026)."""
    m = re.match(r"^https://teams\.(?:microsoft\.com|live\.com|cloud\.microsoft)(/l/[^\s]+)$", url or "")
    return "msteams:" + m.group(1) if m else None


class Mcp:
    """A minimal MCP client over stdio: start a server, call its tools, stop it."""

    def __init__(self, argv, timeout=60):
        import queue
        import threading
        self.p = subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.timeout = timeout
        self.n = 0
        self.lines = queue.Queue()

        def read():  # a thread, so lines that arrive together are never stuck in a buffer
            for line in self.p.stdout:
                self.lines.put(line)
            self.lines.put(None)

        threading.Thread(target=read, daemon=True).start()
        try:
            self.request("initialize", {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "desk", "version": "1"}})
            self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        except Exception:
            self.close()
            raise

    def send(self, msg):
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def request(self, method, params):
        import queue
        self.n += 1
        try:
            self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        except (BrokenPipeError, OSError):
            raise RuntimeError("the Microsoft connection stopped (not signed in?)")
        deadline = time.time() + self.timeout
        while True:
            try:
                line = self.lines.get(timeout=max(0.05, deadline - time.time()))
            except queue.Empty:
                raise TimeoutError("the Microsoft connection did not answer")
            if line is None:
                raise RuntimeError("the Microsoft connection stopped (not signed in?)")
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"].get("message"))[:80])
                return msg.get("result") or {}
            if time.time() > deadline:
                raise TimeoutError("the Microsoft connection did not answer")

    def tool(self, name, args=None):
        r = self.request("tools/call", {"name": name, "arguments": args or {}})
        text = "".join(c.get("text", "") for c in r.get("content") or [] if c.get("type") == "text")
        if r.get("isError"):
            raise RuntimeError(text[:80] or f"{name} failed")
        return json.loads(text) if text.strip().startswith(("{", "[")) else text

    def close(self):
        for stream in (self.p.stdin,):
            try:
                stream.close()
            except Exception:  # noqa: BLE001
                pass
        try:
            self.p.terminate()
            self.p.wait(timeout=5)
        except Exception:  # noqa: BLE001
            self.p.kill()
        try:
            self.p.stdout.close()
        except Exception:  # noqa: BLE001
            pass


def ms365_argv():
    """How to start the ms365 MCP server: the config's "microsoft.command" (a list), or the command of a server
    in an MCP config file ("mcp_config" and "server"), so the Desk uses the same sign-in as your agent."""
    m = config().get("microsoft") or {}
    if m.get("command"):
        return [str(a) for a in m["command"]]
    cfg = mcp_server(m)
    return [cfg["command"], *cfg.get("args", [])]


def ms_place(cfg=None):
    """(workspace, label) for Outlook and Teams messages: the config's "microsoft.workspace" and "label"."""
    m = (cfg if cfg is not None else config()).get("microsoft") or {}
    org = m.get("workspace") or default_org(cfg)
    return org, m.get("label") or org_label(org, cfg)


def ms_source(cfg=None):
    return f"{ms_place(cfg)[1]} Outlook + Teams"


def teams_conv(c, me_id):
    """The History's facts about a Teams chat."""
    lp = c.get("lastMessagePreview") or {}
    user = ((lp.get("from") or {}).get("user") or {})
    # Named like Teams names it: its topic, else the other people in it (not the last writer, who may be you).
    others = [m["displayName"] for m in c.get("members") or [] if m.get("userId") != me_id and m.get("displayName")]
    title = c.get("topic") or ", ".join(others[:4]) + (f" +{len(others) - 4}" if len(others) > 4 else "") or "Chat"
    org, label = ms_place()
    return {"source": "Teams", "account": f"{label} Teams", "org": org, "title": title,
            "link": c.get("webUrl"),
            "app_link": (teams_person_link(c.get("members"), me_id) if c.get("chatType") == "oneOnOne" else None) or teams_app_link(c.get("webUrl")),
            "mine": graph_time(lp.get("createdDateTime")) if user.get("id") == me_id else 0}


def iso_utc(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def teams_read(state, mcp, chats, me_id, now_ms, reads=None):
    """Read the Teams chats that changed since the last sweep, from where the last read ended (at most TEAMS_READS a
    sweep, newest first). Returns (earlier, convs, msgs) like wa_read; state["teams_seen"][chat] = {key: the last
    message's id, since, msg}."""
    reads = TEAMS_READS if reads is None else reads
    seen, keep = state.get("teams_seen") or {}, {}
    earlier, convs, msgs, done = {}, {}, [], 0
    floor = now_ms - DAYS * 86400000
    for c in chats:
        lp = c.get("lastMessagePreview") or {}
        if c.get("chatType") not in ("oneOnOne", "group") or not c.get("id") or graph_time(lp.get("createdDateTime")) < floor:
            continue
        conv = f"teams:{c['id']}"
        convs[conv] = teams_conv(c, me_id)
        hit = seen.get(c["id"])
        old = hit if hit and "since" in hit else None
        if old and old.get("key") == lp.get("id"):
            keep[c["id"]] = old
        elif done < reads:
            done += 1
            since = old["since"] if old else floor
            listed = mcp.tool("list-chat-messages", {"chatId": c["id"], "top": 50, "fetchAllPages": True,
                                                     "filter": f"lastModifiedDateTime gt {iso_utc(since - 1000)}",
                                                     "orderby": ["lastModifiedDateTime desc"]}).get("value") or []
            last = (old or {}).get("msg")
            for m in sorted(listed, key=lambda m: graph_time(m.get("createdDateTime"))):
                user = ((m.get("from") or {}).get("user") or {})
                if m.get("messageType") != "message" or m.get("deletedDateTime") or not user.get("id"):
                    continue
                at = graph_time(m.get("createdDateTime"))
                if user["id"] == me_id:
                    convs[conv]["mine"] = max(convs[conv]["mine"], at)
                    continue
                text = strip_html((m.get("body") or {}).get("content"))[:HISTORY_TEXT] or "[attachment]"
                if at >= graph_time((last or {}).get("createdDateTime")):
                    last = {"createdDateTime": m.get("createdDateTime"), "messageType": "message",
                            "from": {"user": {"id": user["id"], "displayName": user.get("displayName")}}, "body": {"content": text}}
                msgs.append({"id": f"teams:{m.get('id')}", "conv": conv, "who": user.get("displayName") or "Someone", "at": at, "text": text})
            newest = max((graph_time(m.get("lastModifiedDateTime") or m.get("createdDateTime")) for m in listed), default=0)
            keep[c["id"]] = {"key": lp.get("id"), "since": max(newest, since), "msg": last}
        elif old:
            keep[c["id"]] = {**old, "key": None}  # changed, read at a later sweep from where it stopped
        mine = ((lp.get("from") or {}).get("user") or {}).get("id") == me_id
        hit = keep.get(c["id"])
        if mine and hit and hit.get("key") and hit.get("msg"):
            earlier[c["id"]] = hit["msg"]
    state["teams_seen"] = keep
    return earlier, convs, msgs


def fetch_microsoft(sources, now_ms, state=None, heard=None):
    name = ms_source()
    try:
        mcp = Mcp(ms365_argv())
    except Exception as e:  # noqa: BLE001
        sources.append({"name": name, "ok": False, "note": "needs a Microsoft sign-in" if "stopped" in str(e) else short_error(e)})
        return []
    items = []
    try:
        me = mcp.tool("get-current-user", {"select": ["id", "mail", "userPrincipalName"]})
        my_mail = me.get("mail") or me.get("userPrincipalName")
        since = datetime.datetime.fromtimestamp(now_ms / 1000 - DAYS * 86400, datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        fields = ["id", "conversationId", "from", "subject", "bodyPreview", "receivedDateTime", "sentDateTime",
                  "webLink", "inferenceClassification", "isDraft"]
        inbox = mcp.tool("list-mail-folder-messages", {"mailFolderId": "inbox", "filter": f"receivedDateTime ge {since}",
                                                       "top": 250, "orderby": ["receivedDateTime desc"], "select": fields})
        sent = mcp.tool("list-mail-folder-messages", {"mailFolderId": "sentitems", "filter": f"sentDateTime ge {since}",
                                                      "top": 250, "orderby": ["sentDateTime desc"], "select": ["conversationId", "sentDateTime"]})
        mail = outlook_items(inbox.get("value") or [], sent.get("value") or [], my_mail, now_ms)
        if heard is not None:
            convs, msgs = outlook_heard(inbox.get("value") or [], sent.get("value") or [], my_mail, now_ms)
            heard["convs"].update(convs)
            heard["msgs"] += msgs
        chats = mcp.tool("list-chats", {"expand": ["members", "lastMessagePreview"], "top": 50,
                                        "orderby": ["lastMessagePreview/createdDateTime desc"]})
        chats = chats.get("value") or []
        earlier = {}
        if state is not None:
            try:
                earlier, convs, msgs = teams_read(state, mcp, chats, me.get("id"), now_ms)
                if heard is not None:
                    heard["convs"].update(convs)
                    heard["msgs"] += msgs
            except Exception:  # noqa: BLE001 - the inbox still stands; the History catches up next sweep
                earlier = {}
        chat = teams_items(chats, me.get("id"), now_ms, earlier)
        items = mail + chat
        waiting = lambda xs: sum(1 for i in xs if i["waiting"])  # noqa: E731
        sources.append({"name": name, "ok": True, "note": f"{waiting(mail)} mail, {waiting(chat)} chats waiting"})
    except Exception as e:  # noqa: BLE001
        sources.append({"name": name, "ok": False, "note": short_error(e)})
    finally:
        mcp.close()
    return items


def not_hidden(items, hide):
    hide = set(hide or [])
    return [i for i in items if i["id"] not in hide]


def hc(*args):
    exe = os.environ.get("HC_BIN") or "hc"
    r = subprocess.run([exe, *args, "--json"], capture_output=True, text=True, timeout=15)
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip()[:80])
    return json.loads(r.stdout)


def transcript_for(pid):
    try:
        with open(os.path.join(home(), ".claude", "sessions", f"{pid}.json"), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        return None
    sid = s.get("sessionId")
    if not sid:
        return None
    slug = re.sub(r"[^A-Za-z0-9]", "-", s.get("cwd") or "")
    path = os.path.join(home(), ".claude", "projects", slug, f"{sid}.jsonl")
    if os.path.exists(path):
        return path
    found = glob.glob(os.path.join(home(), ".claude", "projects", "*", f"{sid}.jsonl"))
    return found[0] if found else None


def herdr_exe():
    return os.environ.get("HERDR_BIN") or shutil.which("herdr") or os.path.join(home(), ".local", "bin", "herdr")


def herdr(*args, timeout=15):
    """The terminal herdr's answer (its `result`), or raise with its own message (it writes errors as JSON)."""
    r = subprocess.run([herdr_exe(), *args], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        last = (r.stderr or "").strip().splitlines()[-1:] or [""]
        try:
            msg = json.loads(last[0])["error"]["message"]
        except (ValueError, KeyError, TypeError):
            msg = last[0][:120] or f"herdr ended with code {r.returncode}"
        raise RuntimeError(msg)
    return json.loads(r.stdout or "{}").get("result") or {}


def terminal_sessions():
    """The agents in the terminal herdr (your terminal windows), as the Desk shows sessions:
    [{address "herdr:<pane>", pane, name, space, tab, status, seq, app, terminal: True}]."""
    agents = herdr("agent", "list").get("agents") or []
    if not agents:
        return []
    spaces = {w.get("workspace_id"): w.get("label") or "" for w in herdr("workspace", "list").get("workspaces") or []}
    tabs = {t.get("tab_id"): t.get("label") or "" for t in herdr("tab", "list").get("tabs") or []}
    out = []
    for a in agents:
        pane = a.get("pane_id")
        if not pane:
            continue
        out.append({"address": "herdr:" + pane, "pane": pane,
                    "name": a.get("terminal_title_stripped") or a.get("name") or a.get("agent") or "Session",
                    "space": spaces.get(a.get("workspace_id"), ""), "tab": tabs.get(a.get("tab_id"), ""),
                    "status": a.get("agent_status") or "unknown", "seq": a.get("state_change_seq") or 0,
                    "app": a.get("agent"), "terminal": True})
    return out


def terminal_pid(pane):
    """The pid of the `claude` in a terminal herdr pane, or None."""
    info = herdr("pane", "process-info", "--pane", pane).get("process_info") or {}
    for p in info.get("foreground_processes") or []:
        if p.get("name") == "claude":
            return p.get("pid")
    return None


def session_tickets(state, sources, terminal=()):
    """{session address: ticket ids it worked on (scan_worked)}, for the Herdr app's terminals (`t7`) and the
    terminal herdr's agents (`herdr:w1Z:p4`, from terminal_sessions)."""
    out = {}
    pids = []
    try:
        for t in hc("ls").get("terminals") or []:
            if not t.get("status"):
                continue
            try:
                pids.append((t["address"], (hc("get", t["address"]).get("foreground") or {}).get("pid")))
            except Exception:  # noqa: BLE001
                continue
    except Exception as e:  # noqa: BLE001 - the terminal herdr's sessions still count
        sources.append({"name": "Sessions", "ok": False, "note": short_error(e)})
        if not terminal:
            return out
    for s in terminal:
        if s.get("app") != "claude":
            continue
        try:
            pids.append((s["address"], terminal_pid(s["pane"])))
        except Exception:  # noqa: BLE001
            continue
    seen = set()
    for address, pid in pids:
        path = transcript_for(pid) if pid else None
        if not path:
            continue
        seen.add(path)
        out[address] = scan_worked(path, state["worked"])
    state["worked"] = {p: v for p, v in state["worked"].items() if p in seen}
    state.pop("transcripts", None)  # the caches before 8 Dec 2026 (every id a transcript named; what you typed)
    state.pop("typed", None)
    if not any(s["name"] == "Sessions" for s in sources):
        sources.append({"name": "Sessions", "ok": True, "note": f"{len(out)} read"})
    return out


def terminal_or_none(sources):
    """terminal_sessions(), or [] when the terminal herdr is not running (said in sources only on a real error)."""
    try:
        return terminal_sessions()
    except FileNotFoundError:
        return []
    except Exception as e:  # noqa: BLE001
        sources.append({"name": "Terminal sessions", "ok": False, "note": short_error(e)})
        return []


# --- commands ---

def sweep():
    state = load_state()
    now_ms = int(time.time() * 1000)
    sources = []
    tape = fetch_tape(sources)
    # Every conversation someone wrote to you in; the inbox is those still waiting on you. `heard`: every message
    # read this sweep, for the History.
    heard = {"convs": {}, "msgs": []}
    cfg = config()
    hide = cfg.get("hide")
    items = fetch_gmail(state, sources, heard)
    if cfg.get("whatsapp"):
        items += fetch_whatsapp(sources, now_ms, state, heard)
    if cfg.get("microsoft"):
        items += fetch_microsoft(sources, now_ms, state, heard)
    items = not_hidden(items, hide)
    inbox = sorted(visible([i for i in items if i.get("waiting", True)], state["done"]), key=lambda i: -i["at"])
    terminal = terminal_or_none(sources)
    sessions = session_tickets(state, sources, terminal)
    links = build_links({t["id"] for t in tape}, sessions, inbox, state["links"])
    keys = {org: bool(linear_key(org)) for org in org_names(cfg)}
    # The terminal herdr's sessions as of this sweep, for the tape (the Herdr app's own are live in the panel).
    shown = {s["address"]: {k: s[k] for k in ("pane", "name", "space", "tab", "status")} for s in terminal}
    history = update_history(heard, inbox, state["done"], sources, now_ms, {t["id"] for t in tape}, state["links"], hide)
    desk = {"at": now_ms, "tape": tape, "inbox": inbox, "links": links, "sources": sources, "orgs": keys, "labels": org_labels(cfg),
            "teams_opener": expand((cfg.get("microsoft") or {}).get("open_with")) or None, "terminal": shown,
            "history_count": len(history)}
    # forget done marks for items that are gone (answered, archived, older than the window)
    live = {i["id"] for i in items}
    state["done"] = {k: v for k, v in state["done"].items() if k in live}
    save_state(state)
    write_private(os.path.join(state_dir(), "desk.json"), desk)
    return desk


# --- history ---

CONV_KEYS = ("source", "account", "org", "title", "link", "app_link")
MSG_KEYS = ("id", "conv", "who", "at", "text")


def source_name(item):
    """The name a source reports itself under in a sweep's sources list."""
    if item.get("source") == "Gmail":
        return f"Gmail {item.get('account')}"
    if item.get("source") in ("Outlook", "Teams"):
        return ms_source()
    return item.get("source")


def message_state(m, conv, inbox_ids, done):
    """waiting (its conversation is in the inbox and you haven't written since), done (you pressed Done after it),
    answered (you wrote in the conversation after it), or ""."""
    if m["conv"] in inbox_ids and m["at"] > (conv.get("mine") or 0):
        return "waiting"
    if max(done.get(m["conv"], -1), conv.get("done") or -1) >= m["at"]:
        return "done"
    if (conv.get("mine") or 0) > m["at"]:
        return "answered"
    return ""


def history_file():
    """{"v": 2, "messages": [...], "convs": {conversation id: its facts}}; anything older (v1 kept one entry a
    conversation) starts over, filled in again from the sources' last DAYS days."""
    try:
        with open(os.path.join(state_dir(), "history.json"), encoding="utf-8") as f:
            got = json.load(f)
    except (OSError, ValueError):
        got = None
    if not isinstance(got, dict) or got.get("v") != 2:
        return {"v": 2, "messages": [], "convs": {}}
    return got


def read_history():
    """Every message in the History, newest first, each with its conversation's facts (source, title, link...)."""
    h = history_file()
    convs = h.get("convs") or {}
    return [{**{k: v for k, v in (convs.get(m.get("conv")) or {}).items() if k in CONV_KEYS}, **m} for m in h.get("messages") or []]


def update_history(heard, inbox, done, sources, now_ms, tape_ids=(), item_links=None, hide=()):
    """Fold this sweep's messages into the History (state folder, mode 600), kept HISTORY_DAYS, at most HISTORY_MAX.
    A message keeps its last state while its source fails. Returns the messages, newest first."""
    h = history_file()
    hide = set(hide or [])
    convs = {k: v for k, v in h["convs"].items() if k not in hide}
    for cid, meta in heard["convs"].items():
        if cid in hide:
            continue
        old = convs.get(cid) or {}
        convs[cid] = {**old, **{k: meta[k] for k in CONV_KEYS if meta.get(k) is not None},
                      "mine": max(old.get("mine") or 0, meta.get("mine") or 0)}
    for cid, stamp in done.items():
        if cid in convs:
            convs[cid]["done"] = max(convs[cid].get("done") or 0, stamp)
    msgs = {m["id"]: m for m in h["messages"] if isinstance(m, dict) and m.get("id") and m.get("conv") in convs}
    for m in heard["msgs"]:
        if m["conv"] in convs and m.get("sender") not in hide:
            msgs[m["id"]] = {**msgs.get(m["id"], {}), **{k: m[k] for k in MSG_KEYS}}
    inbox_ids = {i["id"] for i in inbox}
    ok = {s["name"] for s in sources if s.get("ok")}
    tape_ids = set(tape_ids)
    keep = []
    for m in msgs.values():
        if now_ms - (m.get("at") or 0) > HISTORY_DAYS * 86400000:
            continue
        conv = convs[m["conv"]]
        if source_name(conv) in ok or "state" not in m:
            m["state"] = message_state(m, conv, inbox_ids, done)
        named = ticket_ids(f"{conv.get('title') or ''} {m.get('text') or ''}", tape_ids)
        if (item_links or {}).get(m["conv"]) in tape_ids:
            named.add(item_links[m["conv"]])
        m["tickets"] = sorted(named)
        keep.append(m)
    keep = sorted(keep, key=lambda m: -(m.get("at") or 0))[:HISTORY_MAX]
    used = {m["conv"] for m in keep}
    write_private(os.path.join(state_dir(), "history.json"),
                  {"v": 2, "messages": keep, "convs": {k: v for k, v in convs.items() if k in used}})
    return keep


def cached():
    try:
        with open(os.path.join(state_dir(), "desk.json"), encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {"at": None, "tape": [], "inbox": [], "links": {}, "sources": [], "orgs": {}}


def mark_done(item, stamp):
    state = load_state()
    state["done"][item] = int(stamp)
    save_state(state)
    return {"ok": True}


def link_item(item, ticket):
    if not TICKET_RE.fullmatch(ticket or ""):
        raise ValueError(f"not a ticket id: {ticket}")
    state = load_state()
    state["links"][item] = ticket
    save_state(state)
    return {"ok": True, "id": ticket}


def pick_team(org, teams):
    want = (workspaces().get(org) or {}).get("team")
    for t in teams:
        if want and t["key"] == want:
            return t
    return teams[0] if teams else None


def create_ticket(org, title, description, item):
    if org not in org_names():
        raise ValueError(f"unknown workspace {org}")
    if not title.strip():
        raise ValueError("a ticket needs a title")
    key = linear_key(org)
    if not key:
        raise RuntimeError(f"no Linear key for {org_label(org)} yet")
    d = linear(org, "query { viewer { id } teams { nodes { id key name } } }", key=key)
    team = pick_team(org, d["teams"]["nodes"])
    if not team:
        raise RuntimeError("no team in that workspace")
    made = linear(org, """mutation($input: IssueCreateInput!) { issueCreate(input: $input) { success issue { identifier url } } }""",
                  {"input": {"teamId": team["id"], "title": title.strip(), "description": description or "", "assigneeId": d["viewer"]["id"]}},
                  key=key)["issueCreate"]
    if not made.get("success"):
        raise RuntimeError("Linear did not make the ticket")
    issue = made["issue"]
    if item:
        state = load_state()
        state["links"][item] = issue["identifier"]
        save_state(state)
    return {"ok": True, "id": issue["identifier"], "url": issue["url"]}


def main(argv=None):
    p = argparse.ArgumentParser(prog="desk.py")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("sweep")
    sub.add_parser("cached")
    d = sub.add_parser("done")
    d.add_argument("item")
    d.add_argument("stamp", type=int)
    c = sub.add_parser("create-ticket")
    c.add_argument("--org", required=True)
    c.add_argument("--title", required=True)
    c.add_argument("--description", default="")
    c.add_argument("--item")
    k = sub.add_parser("link")
    k.add_argument("item")
    k.add_argument("ticket")
    sub.add_parser("history")
    a = p.parse_args(argv)
    try:
        if a.cmd == "sweep":
            out = sweep()
        elif a.cmd == "cached":
            out = cached()
        elif a.cmd == "done":
            out = mark_done(a.item, a.stamp)
        elif a.cmd == "link":
            out = link_item(a.item, a.ticket)
        elif a.cmd == "history":
            out = {"ok": True, "items": read_history()}
        else:
            out = create_ticket(a.org, a.title, a.description, a.item)
    except Exception as e:  # noqa: BLE001 - the panel shows the reason
        out = {"ok": False, "error": short_error(e)}
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
