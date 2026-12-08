"""Tests for mods/desk-home/usage.py. Run: python3 -m unittest discover -s test"""
import datetime
import json
import os
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "mods", "desk-home"))
# The synthetic config (examples/desk.json), never the real one in your home folder.
os.environ["HERDR_DESK_CONFIG"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "examples", "desk.json")
import usage  # noqa: E402

OWNER = "owner@example.example"
OTHER = "someone@example.example"
TZ = datetime.timezone(datetime.timedelta(hours=-6))


def write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)


class Home(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.home = self.dir.name
        os.environ["HERDR_DESK_HOME_DIR"] = self.home
        os.environ.pop("HERDR_OWNER_EMAIL", None)

    def tearDown(self):
        os.environ.pop("HERDR_DESK_HOME_DIR", None)
        os.environ.pop("HERDR_OWNER_EMAIL", None)
        self.dir.cleanup()

    def claude_login(self, email, token="tok", expires=10**13):
        write(os.path.join(self.home, ".claude.json"), {"oauthAccount": {"emailAddress": email, "planDisplayName": "Max"}})
        write(os.path.join(self.home, ".claude", ".credentials.json"), {"claudeAiOauth": {"accessToken": token, "expiresAt": expires}})

    def grok_login(self, *emails):
        write(os.path.join(self.home, ".grok", "auth.json"), {f"https://auth.x.ai::{i}": {"email": e, "key": "secret"} for i, e in enumerate(emails)})


class Limits(unittest.TestCase):
    def test_limits_list_with_scope(self):
        data = {"limits": [
            {"kind": "weekly_all", "group": "weekly", "percent": 47, "percent_precise": 47.0, "resets_at": "R", "is_active": False},
            {"kind": "weekly_scoped", "group": "weekly", "percent": 48, "percent_precise": 47.8, "resets_at": "R",
             "scope": {"model": {"display_name": "Fable"}}, "is_active": True},
            {"kind": "five_hour", "percent": None},
        ]}
        got = usage.claude_limits(data)
        self.assertEqual([(x["label"], x["percent"], x["active"]) for x in got],
                         [("This week, all models", 47.0, False), ("This week, Fable", 47.8, True)])

    def test_old_answer_shape(self):
        got = usage.claude_limits({"five_hour": {"utilization": 12, "resets_at": "A"}, "seven_day": {"utilization": 16.0, "utilization_precise": 15.3}})
        self.assertEqual([(x["label"], x["percent"]) for x in got], [("5-hour window", 12.0), ("This week", 15.3)])

    def test_unknown_kind(self):
        self.assertEqual(usage.limit_label({"kind": "monthly_extra"}), "Monthly extra")


class Claude(Home):
    def test_owner_gets_numbers_and_token_never_in_output(self):
        self.claude_login(OWNER, token="sk-secret")
        seen = []
        out = usage.claude(1000, OWNER, fetch=lambda tok: seen.append(tok) or {"limits": [{"kind": "weekly_all", "percent": 5, "is_active": True}]})
        self.assertEqual(seen, ["sk-secret"])
        self.assertEqual(out["limits"][0]["percent"], 5.0)
        self.assertNotIn("sk-secret", json.dumps(out))

    def test_someone_elses_login_shows_no_numbers(self):
        self.claude_login(OTHER)
        out = usage.claude(1000, OWNER, fetch=lambda tok: self.fail("must not call"))
        self.assertIn(OTHER, out["error"])
        self.assertNotIn("limits", out)

    def test_expired_token_is_not_used(self):
        self.claude_login(OWNER, expires=500)
        out = usage.claude(1000, OWNER, fetch=lambda tok: self.fail("must not call"))
        self.assertIn("refresh", out["error"])

    def test_401_and_network_errors(self):
        self.claude_login(OWNER)

        def unauthorized(tok):
            raise urllib.error.HTTPError("u", 401, "no", {}, None)

        def offline(tok):
            raise urllib.error.URLError("down")

        self.assertIn("refresh", usage.claude(1000, OWNER, fetch=unauthorized)["error"])
        self.assertIn("reach", usage.claude(1000, OWNER, fetch=offline)["error"])

    def test_recent_numbers_are_reused_without_asking(self):
        self.claude_login(OWNER)
        first = usage.claude(1000, OWNER, fetch=lambda tok: {"limits": [{"kind": "weekly_all", "percent": 5}]})
        self.assertEqual(first["as_of"], 1000)
        again = usage.claude(1000 + 60_000, OWNER, fetch=lambda tok: self.fail("asked again within the gap"))
        self.assertEqual(again["limits"][0]["percent"], 5.0)
        later = usage.claude(1000 + usage.MIN_GAP_MS + 1, OWNER, fetch=lambda tok: {"limits": [{"kind": "weekly_all", "percent": 9}]})
        self.assertEqual(later["limits"][0]["percent"], 9.0)

    def test_rate_limited_shows_last_numbers(self):
        self.claude_login(OWNER)

        def too_many(tok):
            raise urllib.error.HTTPError("u", 429, "slow down", {}, None)

        self.assertIn("429", usage.claude(1000, OWNER, fetch=too_many)["error"])  # nothing saved yet
        usage.claude(2000, OWNER, fetch=lambda tok: {"limits": [{"kind": "weekly_all", "percent": 7}]})
        out = usage.claude(2000 + usage.MIN_GAP_MS + 1, OWNER, fetch=too_many)
        self.assertTrue(out["stale"])
        self.assertEqual((out["limits"][0]["percent"], out["as_of"]), (7.0, 2000))
        self.assertNotIn("error", out)

    def test_cache_is_per_login(self):
        self.claude_login(OWNER)
        usage.claude(1000, OWNER, fetch=lambda tok: {"limits": [{"kind": "weekly_all", "percent": 7}]})
        self.claude_login(OTHER)
        self.assertIsNone(usage.read_cache(OTHER))

    def test_no_login(self):
        self.assertIn("No Claude Code login", usage.claude(1000, OWNER)["error"])

    def test_owner_defaults_to_claude_login_and_env_wins(self):
        self.claude_login(OWNER)
        with mock.patch.dict(os.environ, {"HERDR_DESK_CONFIG": os.path.join(self.home, "none.json")}):
            self.assertEqual(usage.owner_email(), OWNER)  # no config: the Claude Code login
        self.assertEqual(usage.owner_email(), "robin@acme.example")  # the config's owner_email
        os.environ["HERDR_OWNER_EMAIL"] = OTHER
        self.assertEqual(usage.owner_email(), OTHER)


class Grok(Home):
    def session(self, name, turns, mtime=None):
        path = os.path.join(self.home, ".grok", "sessions", "%2Fhome", name, "usage.json")
        write(path, {"turns": turns})
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def test_spend_today_and_week(self):
        now = datetime.datetime(2026, 12, 2, 15, 0, tzinfo=TZ)
        turn = lambda at, tok, ticks: {"endedAt": at, "totalTokens": tok, "costUsdTicks": ticks}
        a = self.session("a", [
            turn("2026-12-02T14:00:00-06:00", 1000, 10**10),          # today: $1
            turn("2026-12-01T23:30:00-06:00", 500, 5 * 10**9),        # yesterday: $0.50
            turn("2026-11-26T00:00:01-06:00", 100, 10**9),            # 6 days back, inside the week
            turn("2026-11-25T23:59:00-06:00", 999, 10**12),           # 7 days back: out
            {"endedAt": None, "totalTokens": 5},                      # still running: out
        ])
        b = self.session("b", [turn("2026-12-02T20:30:00+00:00", 2000, 2 * 10**10)])  # 14:30 local today
        old = self.session("c", [turn("2026-12-02T10:00:00-06:00", 7, 7)], mtime=0)  # file untouched for ages: skipped
        got = usage.grok_spend([a, b, old], now)
        self.assertEqual(got["today"], {"tokens": 3000, "usd": 3.0, "sessions": 2})
        self.assertEqual(got["week"], {"tokens": 3600, "usd": 3.6, "sessions": 2})

    def test_bad_files_are_skipped(self):
        path = os.path.join(self.home, "bad.json")
        os.makedirs(self.home, exist_ok=True)
        with open(path, "w") as f:
            f.write("{not json")
        got = usage.grok_spend([path, os.path.join(self.home, "missing.json")], datetime.datetime(2026, 12, 2, tzinfo=TZ))
        self.assertEqual(got["week"]["tokens"], 0)

    def test_login_must_match_owner(self):
        self.grok_login(OTHER)
        self.assertIn(OTHER, usage.grok(datetime.datetime.now(TZ), OWNER)["error"])
        self.grok_login(OWNER, OTHER)
        self.assertIn("not yours", usage.grok(datetime.datetime.now(TZ), OWNER)["error"])
        self.grok_login(OWNER)
        out = usage.grok(datetime.datetime.now(TZ), OWNER)
        self.assertNotIn("error", out)
        self.assertNotIn("secret", json.dumps(out))

    def test_no_owner_shows_no_numbers(self):
        self.grok_login(OWNER)
        self.assertIn("error", usage.grok(datetime.datetime.now(TZ), None))


if __name__ == "__main__":
    unittest.main()


class Renewal(unittest.TestCase):
    def test_next_monthly_renewal(self):
        d = datetime.date
        self.assertEqual(usage.next_renewal("2026-10-28T18:16:06Z", d(2026, 12, 3)), "2026-12-28")
        self.assertEqual(usage.next_renewal("2026-10-28T18:16:06Z", d(2026, 12, 28)), "2026-12-28")
        self.assertEqual(usage.next_renewal("2026-10-28T18:16:06Z", d(2026, 12, 29)), "2027-01-28")
        self.assertEqual(usage.next_renewal("2026-01-31T12:00:00Z", d(2026, 2, 10)), "2026-02-28")
        self.assertEqual(usage.next_renewal("2026-10-28T18:16:06Z", d(2026, 10, 28)), "2026-11-28")
        self.assertIsNone(usage.next_renewal(None, d(2026, 12, 3)))
