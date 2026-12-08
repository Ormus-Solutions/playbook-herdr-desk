#!/usr/bin/env python3
"""Usage for the machine owner's own AI accounts, as one JSON object on stdout.

Run by the desk-home panel: python3 -I usage.py. Read only: it never refreshes or writes a login,
and never prints a token.

  claude: the Claude Code login (~/.claude.json, ~/.claude/.credentials.json). Its limits come from
          the OAuth usage call behind Claude Code's /usage.
  grok:   the Grok CLI login (~/.grok/auth.json). xAI gives the CLI no plan limit, so this is spend:
          tokens and cost per day, summed from ~/.grok/sessions/*/*/usage.json (costUsdTicks is
          10^10 ticks to the dollar, per `grok usage --help`).

The owner is HERDR_OWNER_EMAIL when set, else the config's "owner_email", else whoever is signed in to Claude Code here. A login that
belongs to someone else shows whose it is and no numbers.
"""
import datetime
import glob
import json
import os
import sys
import time
import urllib.error
import urllib.request

USAGE_URL = "https://api.anthropic.com/api/oauth/usage"
TICKS_PER_USD = 10**10
LIMIT_NAMES = {
    "five_hour": "5-hour window",
    "weekly_all": "This week, all models",
    "seven_day": "This week",
    "weekly_opus": "This week, Opus",
    "seven_day_opus": "This week, Opus",
    "weekly_sonnet": "This week, Sonnet",
    "seven_day_sonnet": "This week, Sonnet",
}


def home():
    return os.environ.get("HERDR_DESK_HOME_DIR") or os.path.expanduser("~")


def read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def limit_label(item):
    """A limit's name for people: "This week, all models", "This week, Fable", "5-hour window"."""
    kind = item.get("kind")
    scope = item.get("scope") or {}
    model = (scope.get("model") or {}).get("display_name") if isinstance(scope, dict) else None
    surface = scope.get("surface") if isinstance(scope, dict) else None
    if model or surface:
        when = "This week" if item.get("group") == "weekly" or "week" in str(kind) else "Now"
        return f"{when}, {model or surface}"
    if kind in LIMIT_NAMES:
        return LIMIT_NAMES[kind]
    return str(kind or "Limit").replace("_", " ").capitalize()


def claude_limits(data):
    """Every limit in a usage answer: [{kind, label, percent, resets_at, active}]. `active`: the one
    Claude Code counts against right now."""
    out = []
    for item in data.get("limits") or []:
        if item.get("percent") is None:
            continue
        pct = item.get("percent_precise", item.get("percent"))
        out.append({"kind": item.get("kind"), "label": limit_label(item), "percent": round(float(pct), 1),
                    "resets_at": item.get("resets_at"), "active": bool(item.get("is_active", True))})
    if out:
        return out
    # Older answers have no "limits" list, only named windows.
    for key in ("five_hour", "seven_day", "seven_day_opus", "seven_day_sonnet"):
        w = data.get(key)
        if isinstance(w, dict) and w.get("utilization") is not None:
            pct = w.get("utilization_precise", w.get("utilization"))
            out.append({"kind": key, "label": limit_label({"kind": key}), "percent": round(float(pct), 1),
                        "resets_at": w.get("resets_at"), "active": True})
    return out


def fetch_usage(token):
    req = urllib.request.Request(USAGE_URL, headers={
        "Authorization": "Bearer " + token,
        "anthropic-beta": "oauth-2025-04-20",
        "Content-Type": "application/json",
        "User-Agent": "Mozilla/5.0",
    })
    with urllib.request.urlopen(req, timeout=15) as r:
        return json.loads(r.read())


def next_renewal(created_iso, today):
    """The next monthly renewal date on or after `today`, from the subscription's start (same day each month; a
    start on the 31st renews on the month's last day). Anthropic's account info gives only the start, so this is
    worked out, not stated. Returns an ISO date or None."""
    try:
        start = datetime.datetime.fromisoformat(str(created_iso).replace("Z", "+00:00")).astimezone().date()
    except (TypeError, ValueError):
        return None
    import calendar
    y, m = today.year, today.month
    for _ in range(3):
        day = min(start.day, calendar.monthrange(y, m)[1])
        candidate = datetime.date(y, m, day)
        if candidate >= today and candidate > start:
            return candidate.isoformat()
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return None


def claude_login():
    """(email, plan) of the Claude Code login here, or (None, None)."""
    try:
        acct = read_json(os.path.join(home(), ".claude.json")).get("oauthAccount") or {}
    except (OSError, ValueError):
        return None, None
    return acct.get("emailAddress"), acct.get("planDisplayName") or acct.get("organizationType")


def claude_renewal():
    try:
        acct = read_json(os.path.join(home(), ".claude.json")).get("oauthAccount") or {}
    except (OSError, ValueError):
        return None
    return next_renewal(acct.get("subscriptionCreatedAt"), datetime.date.today())


def config_owner():
    """The config's "owner_email" ($HERDR_DESK_CONFIG, else ~/.config/herdr-desk/desk.json), or None."""
    path = os.environ.get("HERDR_DESK_CONFIG") or os.path.join(home(), ".config", "herdr-desk", "desk.json")
    try:
        return read_json(path).get("owner_email") or None
    except (OSError, ValueError, AttributeError):
        return None


def owner_email():
    return os.environ.get("HERDR_OWNER_EMAIL") or config_owner() or claude_login()[0]


MIN_GAP_MS = 4 * 60 * 1000  # Anthropic rate-limits the usage call: ask at most this often


def cache_path():
    d = os.environ.get("HERDR_DESK_STATE") or os.path.join(home(), ".local", "state", "herdr-desk")
    os.makedirs(d, mode=0o700, exist_ok=True)
    return os.path.join(d, "usage-claude.json")


def read_cache(email):
    try:
        c = read_json(cache_path())
    except (OSError, ValueError):
        return None
    return c if c.get("email") == email and isinstance(c.get("limits"), list) else None


def write_cache(email, limits, at):
    path = cache_path()
    fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({"email": email, "limits": limits, "at": at}, f)
    os.replace(path + ".tmp", path)


def claude(now_ms, owner, fetch=fetch_usage):
    email, plan = claude_login()
    out = {"name": "Claude", "email": email, "plan": plan, "renews": claude_renewal()}
    if not email:
        return {**out, "error": "No Claude Code login found on this machine."}
    if email != owner:
        return {**out, "error": f"This login is {email}, not yours, so no numbers."}
    cached = read_cache(email)
    if cached and now_ms - cached["at"] < MIN_GAP_MS:
        return {**out, "limits": cached["limits"], "as_of": cached["at"]}

    def fallback(error):
        # The last good numbers, with their time, beat no numbers.
        if cached:
            return {**out, "limits": cached["limits"], "as_of": cached["at"], "stale": True, "note": error}
        return {**out, "error": error}

    try:
        creds = read_json(os.path.join(home(), ".claude", ".credentials.json")).get("claudeAiOauth") or {}
    except (OSError, ValueError):
        creds = {}
    token = creds.get("accessToken")
    if not token:
        return fallback("Can't read the Claude Code sign-in.")
    if creds.get("expiresAt") and creds["expiresAt"] < now_ms:
        return fallback("The sign-in is waiting for Claude Code to refresh it. Trying again soon.")
    try:
        data = fetch(token)
    except urllib.error.HTTPError as e:
        if e.code == 401:
            return fallback("The sign-in is waiting for Claude Code to refresh it. Trying again soon.")
        return fallback(f"Anthropic answered {e.code}. Trying again soon.")
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return fallback("Couldn't reach Anthropic. Trying again soon.")
    out["limits"] = claude_limits(data)
    out["as_of"] = now_ms
    write_cache(email, out["limits"], now_ms)
    return out


def day_start(dt):
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def grok_spend(files, now):
    """Tokens and cost for today and the last 7 days (today and the 6 before), local time.

    files: usage.json paths. now: an aware local datetime."""
    today0 = day_start(now)
    week0 = today0 - datetime.timedelta(days=6)
    week0_ts = week0.timestamp()
    totals = {"today": {"tokens": 0, "usd": 0.0, "sessions": 0}, "week": {"tokens": 0, "usd": 0.0, "sessions": 0}}
    for path in files:
        try:
            if os.path.getmtime(path) < week0_ts:
                continue  # nothing in it can be this week
            data = read_json(path)
        except (OSError, ValueError):
            continue
        hit = {"today": False, "week": False}
        for turn in data.get("turns") or []:
            ended = turn.get("endedAt")
            if not ended:
                continue
            try:
                at = datetime.datetime.fromisoformat(ended).astimezone(now.tzinfo)
            except ValueError:
                continue
            if at < week0 or at > now + datetime.timedelta(minutes=5):
                continue
            tokens = int(turn.get("totalTokens") or 0)
            usd = int(turn.get("costUsdTicks") or 0) / TICKS_PER_USD
            for key, start in (("today", today0), ("week", week0)):
                if at >= start:
                    totals[key]["tokens"] += tokens
                    totals[key]["usd"] += usd
                    hit[key] = True
        for key in hit:
            if hit[key]:
                totals[key]["sessions"] += 1
    for key in totals:
        totals[key]["usd"] = round(totals[key]["usd"], 4)
    return totals


def grok(now, owner):
    out = {"name": "Grok"}
    try:
        auth = read_json(os.path.join(home(), ".grok", "auth.json"))
    except (OSError, ValueError):
        return {**out, "error": "No Grok login found on this machine."}
    entries = [v for v in auth.values() if isinstance(v, dict)] if isinstance(auth, dict) else []
    emails = sorted({e.get("email") for e in entries if e.get("email")})
    out["email"] = ", ".join(emails) or None
    if not owner or emails != [owner]:
        return {**out, "error": f"This login is {out['email'] or 'unknown'}, not yours, so no numbers."}
    files = glob.glob(os.path.join(home(), ".grok", "sessions", "*", "*", "usage.json"))
    out.update(grok_spend(files, now))
    return out


def main():
    now = datetime.datetime.now().astimezone()
    now_ms = int(time.time() * 1000)
    owner = owner_email()
    accounts = []
    for part in (lambda: claude(now_ms, owner), lambda: grok(now, owner)):
        try:
            accounts.append(part())
        except Exception as e:  # one broken card must not hide the other
            accounts.append({"name": "?", "error": f"Failed: {type(e).__name__}"})
    json.dump({"at": now_ms, "accounts": accounts}, sys.stdout)


if __name__ == "__main__":
    main()
