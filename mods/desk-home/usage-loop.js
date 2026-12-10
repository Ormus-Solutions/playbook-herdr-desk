// When the Desk reads your account usage (./usage.py).
// No app code here (tests/usage-loop.test.mjs runs it in node with a made-up clock); main.js passes read and show.

const RETRY_MS = 60 * 1000;

// Returns load(cx): reads the usage, hands it to show(usage or null, cx), and looks again soon after an error.
// One read and one waiting retry at a time. An error can stay for good (a login that is not yours), and load
// also runs from a 5-minute timer: if each read set its own retry, every tick would add a chain that never
// ends. After two days that was about 490 python3 starts each minute, and the window froze.
export function usageLoop(read, show) {
  let reading = false;
  let retryWaits = false;
  const load = (cx) => {
    if (reading) return;
    reading = true;
    cx.spawn(async (cx) => {
      let usage = null;
      try {
        usage = await read();
      } catch {
        // shown as no usage; read again below
      }
      reading = false;
      // A sign-in Claude Code hasn't refreshed yet usually clears within a minute: look again soon.
      if (!retryWaits && (!usage || usage.accounts.some((a) => a.error))) {
        retryWaits = true;
        cx.timer.after(RETRY_MS, (cx) => {
          retryWaits = false;
          load(cx);
        });
      }
      show(usage, cx);
    });
  };
  return load;
}
