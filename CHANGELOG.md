# Changelog

Every change a reader should know about, newest first.

## 0.1.0 - 2026-12-08

- First version: the `desk` layout, the `desk-sol` theme and five mods (the Desk, the chat list, Needs you,
  the header, the pane header). It works on Herdr alone and brings its own fonts; when the Ormus look is
  installed, the search button opens its picker and the chat list takes its space tiles.
- The Desk reads every setting from `~/.config/herdr-desk/desk.json`: Linear workspaces and where their keys
  live, and which of Gmail, WhatsApp (Periskope) and Outlook and Teams (ms365) to read. A source the config
  does not name is never read.
- `src/herdr_desk.py`: `preview`, `check`, `install` (with `--keys`), `undo` and `--demo`, with a manifest,
  so undo takes out only what install wrote.
