# The Herdr Desk

A desk for the Herdr desktop app: your open Linear tickets beside every message that waits on you, in one Home space, with a chat-style list of your agents as the sidebar.

## What it is

Herdr's desktop app (`herdr-app`) draws its window from a layout, a theme and small JavaScript mods, all plain files in one folder (its home). This playbook is a layout called `desk` and five mods, plus an installer that puts them there. It works on Herdr alone. Its sibling, `playbook-herdr-ormus-look`, is optional: when it is installed, the search button opens that look's picker and the chat list gets its space tiles. The pattern is a single place that answers "what waits on me": the Desk reads your sources every three minutes and shows two lists side by side. The tape is your open Linear tickets, grouped as **Working now** (a session is open on it), **Half done** (started, no session) and **Rest**. The inbox is every conversation where the last word is not yours. A message that names a ticket shows under that ticket, and so does a session that worked on it. That is why it works: the two lists you check all day are the same work seen from two sides, and the Desk joins them for you.

What you get:

- **The Desk** (`mods/desk-home`), in a space named Home. The tape and the inbox, a usage line (Claude limits, Grok spend), and three actions on any message:
  - **Draft ticket**: Claude Code reads the whole conversation, pictures and PDFs too, and writes a Linear ticket for you to edit. Nothing is made until you press Create.
  - **Send to session**: hands the message to one of your open agent sessions, with a searchable picker and Claude's guess of the right one.
  - **Done**: hides a message until a newer one comes in.
- **History**: every message someone sent you, WhatsApp groups too, kept 90 days, with search, and the same two actions.
- **A chat list** (`mods/desk-chats`) as the sidebar: spaces fold open to their tabs, the newest answer is on top, typing dots while an agent works, red when it cannot go on without you. Home stays first, with the count of messages waiting.
- **Needs you and Overview** (`mods/desk-needs`), the header (`mods/desk-chrome`, with your own name and mark) and the pane header (`mods/desk-pane`), cloned from the Ormus look. The header brings the layout's fonts, Inter and Cormorant Garamond.
- **A theme**, `desk-sol`: warm paper and brown ink.

The sources are Linear (one personal API key per workspace), Gmail, WhatsApp through Periskope, and Outlook and Teams through an ms365 MCP server. Each one except Linear is optional: a source your config does not name is never read.

## What it saved me

I run many agent sessions across three workspaces, and messages reach me on WhatsApp, Teams, Outlook and Gmail. Before the Desk I went app by app to see who was waiting, and I missed messages in group chats. Now one screen shows what waits on me, and the History caught messages I would have missed. The tape says in plain words where each ticket stands, so a ticket number means something again. Send to session puts a message into the session that works on it, so I stop copying text between windows. I have not timed it, so I give no number.

## Who it is for

People who run several agents in the Herdr desktop app, track their work in Linear, and get asked for things on more than one channel. Skip it if you do not use Linear (the tape is the core), if you use only the terminal app `herdr` (it has no mods), or if one inbox already holds all your messages.

## Requirements

| Tool | Version | Check |
|---|---|---|
| Python | 3.11 or newer | `python3 --version` |
| git | any recent version | `git --version` |
| [Herdr](https://herdr.dev) desktop app | 0.1.21 (tested in a live window); a newer one works while `herdr-app check` passes on each mod | `herdr-app --version` |
| herdr-core `hc` | the one that comes with the app | `hc --version` |
| The Ormus look (optional) | with it, search opens its picker and the chat list gets your space tiles ([playbook-herdr-ormus-look](https://github.com/Ormus-Solutions/playbook-herdr-ormus-look)) | `ls ~/.config/herdr-app/mods/ormus-picker/mod.json` |
| A Linear personal API key | one per workspace | Linear: Settings, Security & access, Personal API keys |
| Claude Code | any recent version, signed in; Draft ticket and the Send to session guess use it | `claude --version` |
| WhatsApp (optional) | a [Periskope](https://periskope.app) account and its API key | your Periskope dashboard |
| Outlook and Teams (optional) | an ms365 MCP server, such as [Softeria's ms-365-mcp-server](https://github.com/Softeria/ms-365-mcp-server) with `--org-mode`, signed in | `npx -y @softeria/ms-365-mcp-server --help` |
| Gmail (optional) | Google sign-ins saved as `<address>.json` (client_id, client_secret, refresh_token, scopes), as the google-workspace MCP server saves them | `ls` your sign-ins folder |
| The terminal app `herdr` (optional) | for sessions in your terminal windows | `herdr --version` |
| node (optional) | any recent version, for the JavaScript tests | `node --version` |

### Which systems it works on

- **Linux: this is what is verified.** The tests, the demo and an install into a throwaway copy of a Herdr home pass on Linux x86_64. In a live Herdr 0.1.21 window, without the Ormus look, all five mods pass `herdr-app check`, the desk layout draws and the Desk tab shows, with no errors. A fresh agent that had never seen the setup followed PLAYBOOK.md from the Quick start prompt alone to "Done when", in a throwaway Herdr home. The Desk itself has run daily in the author's own Herdr window; the copy in this repo differs from that one only in reading its settings from a config file.
- **macOS: not tested.** The installer is plain Python. A Teams chat opens with `setsid`, which macOS does not have: leave `microsoft.open_with` out there, and the chat opens in the browser.
- **Windows: not tested, not claimed.**

## Quick start

### Hand it to your agent

```bash
git clone https://github.com/Ormus-Solutions/playbook-herdr-desk
cd playbook-herdr-desk
```

Clone this repo, open your coding agent (Claude Code, Codex, Grok) inside the clone, and paste this:

```text
Read PLAYBOOK.md in this repo and follow it step by step. After each step,
run its "Verify:" command and compare the result with "Expected:". If they
differ, stop and tell me what you saw. Ask me for my Linear workspaces and
which message sources I want, and never print a key. Ask me before any step
that changes something outside this repo and its config folder
~/.config/herdr-desk (my Herdr home, my Herdr window). When you finish, run
the "Done when" checks and show me their output.
```

### Do it by hand

1. See it work on made-up data: `bash examples/run.sh`.
2. Make your config: `mkdir -p ~/.config/herdr-desk/linear && cp examples/desk.json ~/.config/herdr-desk/desk.json`. Put your workspaces in it, and save each Linear key in the file its `linear_key` names (mode 600).
3. Read it back: `python3 src/herdr_desk.py preview`.
4. Check, writing nothing: `python3 src/herdr_desk.py check --keys`.
5. Install: `python3 src/herdr_desk.py install --keys` (leave out `--keys` to keep `keys.json` as it is).
6. Check each mod: `herdr-app check ~/.config/herdr-app/mods/desk-home` (and `desk-chats`, `desk-chrome`, `desk-needs`, `desk-pane`).
7. Switch: `herdr-app do layout.switch '{"name":"desk"}'`.
8. Make the Home space with the Desk in it: `herdr-app do space.new '{"name":"Home"}'`, then `herdr-app do tab.new '{"name":"Desk","mod":"desk-home"}'` while Home is shown.

To undo: `herdr-app do layout.switch '{"name":"main"}'`, then `python3 src/herdr_desk.py undo`.

## Preview

The output of `bash examples/run.sh`: it reads the example config, runs the Desk's own rules on one made-up day, installs into a temporary copy of a made-up Herdr home and undoes it.

```text
Desk config examples/desk.json:

  Your messages are called: Robin
  Brand in the header: Desk, mark mark.svg
  Workspaces (new mail and chats go to acme unless the rules below say otherwise):
    acme     Acme, team ACM, key ~/.config/herdr-desk/linear/acme (found)
             takes: acme.example, "acme" in a group name
    globex   Globex, team GLX, key ~/.config/herdr-desk/linear/globex (no file yet)
             takes: globex.example, "globex" in a group name
    initech  Initech, team (its first), key ~/.config/herdr-desk/linear/initech (no file yet)
             takes: initech.example, "initech" in a group name
  Sources:
    Gmail            sign-ins in ~/.config/herdr-desk/google: 0
    WhatsApp         Periskope, from server periskope-whatsapp in ~/.claude/mcp.json (no file yet)
    Outlook + Teams  ms365, server ms365 in ~/.claude.json; shown as Globex in globex
                     a Teams chat opens with ~/.local/bin/teams-globex
  Kept out for good: 0 chats or senders

The Desk on one made-up day (examples/data/day.json, read by mods/desk-home/desk.py):

Tape: 4 open tickets, in the order desk.py gives (the panel groups them as Working now,
Half done and Rest):
  GLX-12  Globex   In Progress  fix(web): export button does nothing · Found it: the click handler is never bound.
          session: web · fix-export
          message: Dana Lee on Outlook
  ACM-7   Acme     In Review    feat(site): pricing page copy · Waiting on the new screenshots
  ACM-9   Acme     Todo         Renew the domain
  GLX-15  Globex   Backlog      Weekly report for the API team

Inbox: 2 waiting on you:
  WhatsApp  Ana Ruiz   Acme     Can you send the March invoice?
  Outlook   Dana Lee   Globex   GLX-12 still broken on Safari?: The export button still does nothing for me.
  Answered (your reply is newer): Sid Park (Lunch Friday)
  Not in the inbox, your message is the last one: Ben Ito
  Not in the inbox, older than 14 days: Old friend
  Not in the inbox, a robot sent it: Digest

Install into a copy of examples/herdr-home (a made-up Herdr home with the Ormus look):
  mods/desk-chats/  5 files
  mods/desk-chrome/  12 files
  mods/desk-home/  10 files
  mods/desk-needs/  3 files
  mods/desk-pane/  2 files
  layouts/desk.json
  layouts/desk.svg
  themes/desk-sol.json
  tiles.js in desk-chats and desk-needs: copied from your mods/ormus-needs (your space tiles)
  search button: the Ormus look's picker (mods/ormus-picker)
keys.json: ctrl-shift-i → desk-needs.needs
  layout:desk ctrl-shift-g is already "layout.switch:main": left as it is

Next, in the app (the tool never switches it):
  for m in desk-chats desk-chrome desk-home desk-needs desk-pane; do herdr-app check "${HERDR_APP_HOME:-$HOME/.config/herdr-app}/mods/$m"; done
  herdr-app do layout.switch '{"name":"desk"}'

Undo:
  keys.json: the keys install added were taken out; your other keys stay
  layouts/desk.json removed
  layouts/desk.svg removed
  mods/desk-chats removed
  mods/desk-chrome removed
  mods/desk-home removed
  mods/desk-needs removed
  mods/desk-pane removed
  themes/desk-sol.json removed
The demo home is back as it was: yes
```

## Watch out

- The Desk reads its config from `~/.config/herdr-desk/desk.json` (or `$HERDR_DESK_CONFIG` in the app's environment). Keep it there: `--config` only tells the installer where to look.
- Keys stay in files, never in the config. `preview` says only whether each file is there. Make the files mode 600.
- Draft ticket and the Send to session guess run Claude Code with no tools, no MCP servers, no settings and no saved session, and send it the conversation's text and files. They count against your Claude plan.
- Send and go types into an agent session only when you press it, marked as outside material with "do not reply to anyone unless I say so". Read `mods/desk-home/route.py` before you trust a tool that types for you.
- The History keeps each message 90 days, at most 12,000, in `~/.local/state/herdr-desk/history.json` (mode 600). `undo` does not delete that folder: delete it yourself if you want it gone.
- Installing again replaces the five `desk-*` mod folders, the layout and the theme with fresh copies, and `undo` removes them. Keep your own edits to them elsewhere. `install` stops, writing nothing, when one of those names exists and this tool did not make it.
- With the Ormus look installed, the space tiles come from it: run this `install` again after you change that look's spaces config, so the chat list gets the new tiles. Without it, `install` points the search button at Herdr's own picker and the chat list uses accent tiles.

## Keys

`install --keys` adds these where you have not bound the key (it prints each one it left alone). Add them by hand to `keys.json` otherwise:

| Section | Key | Action |
|---|---|---|
| `layout:desk` | `ctrl-shift-i` | `desk-needs.needs` (Needs you) |
| `layout:desk` | `ctrl-shift-g` | `desk-needs.overview` (Overview) |

The chat list also takes `desk-chats.open-all` and `desk-chats.close-all`.

## Files

| Path | What it is |
|---|---|
| `PLAYBOOK.md` | the steps, for an agent or a person |
| `src/herdr_desk.py` | the installer: `preview`, `check`, `install`, `undo`, `--demo` |
| `mods/desk-home/` | the Desk: `main.js` (the panel), `desk.py` (reads the sources, makes tickets), `draft.py` (Draft ticket), `route.py` (Send to session), `usage.py` (the usage line), `usage-loop.js` (when it is read), `tape.js`, `history.js`, `choices.js` |
| `mods/desk-chats/` | the chat list sidebar |
| `mods/desk-needs/`, `mods/desk-chrome/`, `mods/desk-pane/` | Needs you and Overview, the header, the pane header |
| `layouts/desk.json`, `layouts/desk.svg` | the layout and its picture |
| `themes/desk-sol.json` | the theme |
| `examples/desk.json` | a synthetic config: three made-up workspaces and every source |
| `examples/data/day.json` | one made-up day: Linear issues, sessions, WhatsApp chats, Outlook mail |
| `examples/herdr-home/` | a made-up Herdr home with stand-ins for the Ormus look's mods |
| `examples/expected-output.txt` | what `bash examples/run.sh` must print |
| `tests/` | offline tests on the synthetic data; they never call Claude or the network |
| `check.sh` | the one gate: tests, placeholders, scrub, decoded scrub. The scrub's private-name check reads your own deny-list (`$PLAYBOOK_DENYLIST`, default `~/.config/playbooks/denylist.txt`) |
| `scripts/scrub.sh` | the scrub check, copied unchanged from playbook-packaging |
| `scripts/decoded_scrub.py` | the scrub on decoded text, from playbook-herdr-ormus-look |
| `NOTICE`, `LICENSE-APACHE-2.0.txt`, `LICENSE-LUCIDE.txt` | what is derived from Herdr and the Ormus look, and the licenses |
| `CHANGELOG.md` | what changed, newest first |

## Credits

Made by Ormus (Ormus Solutions). MIT license for this repo's own code (`LICENSE`).

It builds on [Herdr](https://herdr.dev) (Apache License 2.0) and on the Ormus look ([playbook-herdr-ormus-look](https://github.com/Ormus-Solutions/playbook-herdr-ormus-look), MIT); `NOTICE` lists each derived file and what was changed. Needs you and Overview borrow ideas from [Flockbook](https://github.com/minchenlee/flockbook) (MIT). The icons are [Lucide](https://lucide.dev) (ISC, with parts from Feather, MIT).

Packaged with
[playbook-packaging](https://github.com/Ormus-Solutions/playbook-packaging),
the playbook that sets how these playbook repos are packaged. MIT license.
