# A made-up Herdr home

`examples/run.sh` installs into a temporary copy of this folder and undoes it. It stands in for
`~/.config/herdr-app` after the Ormus look (playbook-herdr-ormus-look) was installed:

- `mods/ormus-*`: stand-ins for the Ormus look's mods. The Desk layout uses their picker, fonts and
  space logos. `mods/ormus-needs/tiles.js` is what the Ormus look builds from a spaces config with two
  made-up spaces; install copies it into the Desk's chat list and Needs you.
- `mods/spaces`: a stand-in for one of Herdr's own mods, which install never touches.
- `keys.json`: two global keys and one key already bound in the desk layout, so the demo shows a key
  that install leaves alone.
