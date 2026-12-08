#!/usr/bin/env bash
# run.sh: see the Desk work on the made-up data in examples/, with no setup and no network.
# It reads examples/desk.json, runs the Desk's rules on examples/data/day.json, installs into a temporary
# copy of examples/herdr-home and undoes it. The output must match examples/expected-output.txt (a test checks it).
set -euo pipefail
cd "$(dirname "$0")/.."
python3 src/herdr_desk.py --demo
