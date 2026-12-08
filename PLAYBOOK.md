# The Herdr Desk: the playbook

This file is written for a coding agent (Claude Code, Codex, Grok) and is
readable by a person. Do the steps in order. Each step is one action, a
"Verify:" command and the result to expect. Stop at the first result that
does not match and report what you saw.

Agents: steps 1 to 5 change nothing outside this repo and the config folder
`~/.config/herdr-desk`. Steps 6 to 9 change the person's Herdr home and
window: ask before each of them, and never start, stop or signal the Herdr
app yourself. Never print, copy into chat or commit a key: say only whether
its file is there.

## Goal

The Herdr desktop app shows the `desk` layout: the chat list as the sidebar,
and a space named Home whose tab is the Desk, with the person's open Linear
tickets beside the messages that wait on them. Every other Herdr file stays as
it was. One command undoes it.

## Before you start

The Herdr home is the folder the desktop app keeps its files in:
`$HERDR_APP_HOME` when that is set, else `~/.config/herdr-app`. The commands
below spell it out in full, because an agent's shell may not keep variables
from one command to the next.

| Need | Check | Expected | If it fails |
|---|---|---|---|
| Python 3.11 or newer | `python3 -c 'import sys; print(sys.version_info >= (3, 11))'` | `True` | install a newer Python from python.org or your package manager |
| git | `git --version` | a version line | install git |
| The Herdr desktop app's command line | `command -v herdr-app` | a path | install the desktop app with the install script from herdr.dev. The terminal app `herdr` has no mods, so the Desk cannot work with it |
| herdr-core | `command -v hc` | a path | it comes with the app; without it the Desk cannot see sessions |
| The Ormus look (optional) | `test -f "${HERDR_APP_HOME:-$HOME/.config/herdr-app}/mods/ormus-picker/mod.json" && echo ok` | `ok`, or nothing | nothing to do: without it the search button opens Herdr's own picker and the chat list uses accent tiles. With it (playbook-herdr-ormus-look, installed first), search opens its picker and the chat list gets the person's space tiles |
| Claude Code | `claude --version` | a version line | install Claude Code and sign in; without it Draft ticket and the Send to session guess fail, and the rest works |
| A Linear personal API key per workspace | ask the person | they have one, or make one in Linear: Settings, Security & access, Personal API keys | the tape stays empty for a workspace without a key |
| node (optional) | `node --version` | a version line | nothing to do: the JavaScript tests are skipped without it |

## Steps

### 1. Run the demo on the synthetic data

This reads the example config, runs the Desk's own rules on one made-up day,
installs into a temporary copy of a made-up Herdr home and undoes it. Nothing
on your machine changes.

```bash
bash examples/run.sh
```

Verify: `bash examples/run.sh | diff - examples/expected-output.txt && echo same`
Expected: `same`

### 2. Make the config folder

The Desk reads its settings from `~/.config/herdr-desk/desk.json`. Start from
the example, so the next steps have something to read.

```bash
mkdir -p ~/.config/herdr-desk/linear
chmod 700 ~/.config/herdr-desk
cp -n examples/desk.json ~/.config/herdr-desk/desk.json
```

Verify: `python3 src/herdr_desk.py preview | head -1`
Expected: `Desk config ~/.config/herdr-desk/desk.json:`

### 3. Put the person's workspaces and sources in the config

Ask the person what their own messages should be called (`name`), and the
e-mail of their Claude login (`owner_email`, for the usage line). Then, for
each Linear workspace: a short name (lowercase, like `acme`), the label to
show, the team key a new ticket goes to, a sentence about what the workspace
is (Claude reads it when it drafts a ticket), the mail domains that belong to
it, and words that mark its group chats. Only the short name is needed: a
workspace without `about`, `domains` or `words` still works, and gets only
the mail and chats no other rule places when it is the default. Then ask
which sources they want: Gmail, WhatsApp (Periskope), Outlook and Teams
(ms365). Remove the made-up workspaces and every source they do not want:
a source the config does not name is never read. Ask whether they want their
own name and mark in the header (`brand`); the default is fine. Keep `hide`
as `[]`, and set `default_workspace` to their main workspace or leave it out.

| Key | What it holds |
|---|---|
| `name` | what the person's own messages are called when Claude reads a conversation |
| `brand` | `{"name": ..., "mark": ...}` for the header; `mark` is an `.svg` or `.png` path from the config folder, or `mark.svg` for the repo's plain one |
| `workspaces.<name>` | `label`, `about`, `team`, `linear_key` (a file), `domains`, `words` |
| `default_workspace` | where mail and chats go that no rule places (default: the first workspace) |
| `gmail.tokens` | a folder of Google sign-ins, one `<address>.json` each |
| `whatsapp` | `{"key_file": ..., "phone_id": ...}`, or `{"mcp_config": ..., "server": ...}` to reuse a Periskope MCP server's env (`PERISKOPE_API_KEY`, `PERISKOPE_PHONE_ID`) |
| `microsoft` | `{"command": [...]}` or `{"mcp_config": ..., "server": ...}` for an ms365 MCP server; `workspace` and `label` for its messages; `open_with`: a program that opens a Teams chat link |
| `hide` | chat ids, item ids or WhatsApp senders (`wa:<number>@c.us`) to keep out for good |
| `owner_email` | whose usage the usage line shows; a login of someone else shows no numbers |

Verify: `python3 src/herdr_desk.py preview`
Expected: one line per workspace the person named, and one line per source, each saying `found`, `no file yet` or `not read` as they chose; no error

### 4. Save each Linear key in its file

Ask the person to save each workspace's key in the file its `linear_key`
names (by default `~/.config/herdr-desk/linear/<workspace>`), one line, and
make it private. Do not read the key or show it. No key yet? Go on: that
workspace's tickets stay off the tape until its file is there, and the Desk
says so. Count each such workspace in the Verify below.

```bash
chmod 600 ~/.config/herdr-desk/linear/* 2>/dev/null || true
```

Verify: `python3 src/herdr_desk.py preview | grep ', key ' | grep -c 'no file yet'`
Expected: `0` (each workspace's key line says `found`), or the number of workspaces the person has no key for yet

### 5. Check it fits, writing nothing

This reads the config and the Herdr home and builds everything in memory.

```bash
python3 src/herdr_desk.py check --keys --home "${HERDR_APP_HOME:-$HOME/.config/herdr-app}"
```

Verify: the command above
Expected: `check: the Desk fits ...; install would write N files`

### 6. Install

Ask first. This writes `layouts/desk.json`, `layouts/desk.svg`,
`themes/desk-sol.json` and the five `mods/desk-*` folders in the Herdr home,
and the manifest `.herdr-desk.json`. With `--keys` it also adds two keys to
`keys.json` where the person has not bound them, after a copy of the file
(`keys.json.bak-pre-desk`). Leave out `--keys` to keep `keys.json` as it is;
the command then prints the two lines to add by hand.

```bash
python3 src/herdr_desk.py install --keys --home "${HERDR_APP_HOME:-$HOME/.config/herdr-app}"
```

Verify: `H="${HERDR_APP_HOME:-$HOME/.config/herdr-app}"; test -f "$H/.herdr-desk.json" && ls "$H/mods" | grep -c '^desk-'`
Expected: `5`

### 7. Let Herdr check each mod

Ask first. This only reads: it loads each mod once and draws it.

```bash
for m in desk-chats desk-chrome desk-home desk-needs desk-pane; do herdr-app check "${HERDR_APP_HOME:-$HOME/.config/herdr-app}/mods/$m"; done
```

Verify: the loop above
Expected: `check passed: ...` five times. desk-needs may also print a `WARN ... a reload stranded script tasks` line: that is Herdr noting work the check does not wait for, not a failure. If one fails, stop and report its message: do not switch the layout

### 8. Switch the window to the desk layout

Ask first. This changes the open window; the person can go back with the
undo command below.

```bash
herdr-app do layout.switch '{"name":"desk"}'
```

Verify: `herdr-app status`
Expected: `"layout": "desk"`, and no error in `errors` that was not there before the switch; then ask the person whether the sidebar shows the header with their brand, Needs you, and the chat list (or take `herdr-app shot /tmp/desk.png` and look). The Desk reads every 3 minutes: right after a config change it may show the reading before it, until its next read or a press on Refresh

### 9. Make the Home space with the Desk in it

Ask first. The chat list keeps the space named `Home` at the top, and the
Desk is a mod in one of its tabs. If the person already has a space they want
to use, rename it to `Home` instead of making one.

```bash
herdr-app do space.new '{"name":"Home"}'
herdr-app do tab.new '{"name":"Desk","mod":"desk-home"}'
```

The new space starts with a terminal tab; the person can close it.

Verify: `herdr-app ls | python3 -c 'import json, sys; print(sum(t["name"] == "Desk" for s in json.load(sys.stdin)["spaces"] if s["name"] == "Home" for t in s["tabs"]))'`
Expected: `1`; then ask the person whether the Desk shows the tape and the inbox (the first read of every source takes up to a minute). A workspace with no key yet shows as "needs your Linear key" on the tape and counts in the red "sources need you" line. The usage line says "Claude: not shown" when `owner_email` is not the login Claude Code is signed in with.

## Adapt it

| Setting | Where | Example |
|---|---|---|
| A workspace | `~/.config/herdr-desk/desk.json`, key `workspaces` | `"acme": {"label": "Acme", "team": "ACM", "linear_key": "~/.config/herdr-desk/linear/acme"}` |
| Which workspace a mail account belongs to | the workspace's `domains` | `["acme.example"]` (sub-domains count too) |
| Which workspace a group chat belongs to | the workspace's `words` | `["acme"]` (a group whose name holds the word) |
| Outlook and Teams | key `microsoft` | `{"command": ["npx", "-y", "@softeria/ms-365-mcp-server", "--org-mode", "--read-only"], "workspace": "acme"}` |
| Open a Teams chat in an app | `microsoft.open_with` | `"~/.local/bin/teams"` (a program that takes the chat link) |
| A chat or sender to keep out | key `hide` | `["outlook:<conversation id>", "wa:<number>@c.us"]` |
| The header's name and mark | key `brand`, then `install` again | `{"name": "Acme", "mark": "logo.svg"}` |
| The colors | `themes/desk-sol.json`; copy it under a new name for your own theme | `"background": "#f8efd8"` |
| How far back the inbox looks | `DAYS` in `mods/desk-home/desk.py`, then `install` again | `14` |
| Where the Desk keeps its state | `HERDR_DESK_STATE` in the app's environment | default `~/.local/state/herdr-desk` |
| The Herdr home | `--home DIR` or `HERDR_APP_HOME` | `--home ~/.config/herdr-app` |

## Done when

- `./check.sh` prints `check: ok`. Its warnings about a missing deny-list or gitleaks are for whoever packages a playbook, not for you.
- `python3 src/herdr_desk.py check` prints `check: the Desk fits ...`.
- `herdr-app check` passes for each of the five `desk-*` mods.
- The person sees the desk layout, and the Home space shows the Desk with
  their open tickets on the tape (a workspace still without a key says
  "needs your Linear key" instead), and no source in red that they chose to use.

## Undo

1. Switch the window back: `herdr-app do layout.switch '{"name":"main"}'`.
2. `python3 src/herdr_desk.py undo --home "${HERDR_APP_HOME:-$HOME/.config/herdr-app}"`
   removes everything `install` wrote: the layout, the theme, the five mod
   folders and the manifest. In `keys.json` it takes out only the keys
   `install` added, each only while it still reads as install left it, and
   removes `keys.json.bak-pre-desk` when the file is back as it was. It
   refuses a manifest that names a path that is not one of the Desk's own.
3. The Home space stays: close its Desk tab, or the space, in the app.
4. Delete `~/.config/herdr-desk` (the config and the keys) and
   `~/.local/state/herdr-desk` (done marks, links, caches and the History) if
   the person no longer wants them.
5. Herdr keeps a folder for each mod it ran in the home's `data/`
   (`data/desk-chats` and the others). Undo leaves them, as Herdr does for any
   mod; delete them if the person wants no trace.

## Safety

- Reads: the config and the key files it names; Linear (the person's open
  tickets and their latest comment); Gmail, WhatsApp through Periskope, and
  Outlook and Teams through the ms365 server, each only when the config names
  it; the Herdr app's terminals (`hc`) and the terminal herdr's agents; the
  Claude Code session files and transcripts of those sessions, for the tickets
  they worked on.
- Writes: the installer writes only the Desk's own files in the Herdr home
  (listed in step 6), the manifest, and with `--keys` two keys in `keys.json`
  with a backup. It stops, writing nothing, when one of those names exists
  and it did not make it. The Desk writes its state, mode 600, in
  `~/.local/state/herdr-desk`. Linear gets a ticket only when the person
  presses Create in the draft form.
- Sends: Draft ticket and the Send to session guess send the conversation to
  Claude Code, run with no tools, no MCP servers, no settings and no saved
  session. Send and go types the message into the session the person picked,
  on their press only.
- Never: the Desk never sends a message to a person, never replies, and never
  writes a sign-in or a key. The installer never
  starts, stops or switches the app (it prints the commands), never reads a
  key's value, and sends nothing over the network.
