"""Tests for mods/desk-home/desk.py. Run: python3 -m unittest discover -s test"""
import io
import json
import os
import stat
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "mods", "desk-home"))
# The synthetic config (examples/desk.json), never the real one in your home folder.
os.environ["HERDR_DESK_CONFIG"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "examples", "desk.json")
import desk  # noqa: E402

ME = "me@example.example"
NOW = 1_800_000_000_000


def thread(*msgs, tid="T1"):
    return {"id": tid, "messages": list(msgs)}


def msg(frm, subject="Hello", labels=("INBOX",), at=1000, snippet="hi there", **extra):
    headers = [{"name": "From", "value": frm}, {"name": "Subject", "value": subject}]
    headers += [{"name": k, "value": v} for k, v in extra.items()]
    return {"labelIds": list(labels), "internalDate": str(at), "snippet": snippet, "payload": {"headers": headers}}


class Gmail(unittest.TestCase):
    def test_waiting_on_me(self):
        it = desk.gmail_item(ME, thread(msg("Ana Ruiz <ana@client.example>", subject="Invoice", at=5000, snippet="can you send it?")))
        self.assertEqual((it["who"], it["title"], it["text"], it["at"], it["org"]), ("Ana Ruiz", "Invoice", "can you send it?", 5000, "acme"))
        self.assertTrue(it["id"].startswith("gmail:me@example.example:"))
        self.assertTrue(it["waiting"])

    def test_my_reply_last_resolves_it(self):
        # Answered: still an item (for the History), with Ana's message, not waiting.
        for mine in (msg(ME, labels=("SENT",), snippet="sent it"), msg(f"Me <{ME}>", snippet="sent it")):
            it = desk.gmail_item(ME, thread(msg("Ana <ana@client.example>", snippet="can you send it?", at=1000), mine))
            self.assertEqual((it["who"], it["text"], it["at"], it["waiting"]), ("Ana", "can you send it?", 1000, False))
        self.assertIsNone(desk.gmail_item(ME, thread(msg(ME, labels=("SENT",)))))  # only Robin wrote
        # A robot after Ana: her message counts only when it is the newest that isn't Robin's.
        self.assertIsNone(desk.gmail_item(ME, thread(msg("ana@client.example"), msg("GitHub <noreply@github.example>"))))

    def test_newsletters_and_robots_are_skipped(self):
        self.assertIsNone(desk.gmail_item(ME, thread(msg("news@shop.example", **{"List-Unsubscribe": "<mailto:x>"}))))
        self.assertIsNone(desk.gmail_item(ME, thread(msg("list@x.example", Precedence="bulk"))))
        self.assertIsNone(desk.gmail_item(ME, thread(msg("ana@client.example", **{"Auto-Submitted": "auto-replied"}))))
        self.assertIsNone(desk.gmail_item(ME, thread(msg("GitHub <noreply@github.example>"))))
        self.assertIsNotNone(desk.gmail_item(ME, thread(msg("ana@client.example", **{"Auto-Submitted": "no"}))))

    def test_subject_from_first_message(self):
        it = desk.gmail_item(ME, thread(msg("a@x.example", subject="First"), msg("b@x.example", subject="Re: First")))
        self.assertEqual(it["title"], "First")

    def test_org_by_account(self):
        self.assertEqual(desk.org_for_account("robin@initech.example"), "initech")
        self.assertEqual(desk.org_for_account("someone@globex.example"), "globex")
        self.assertEqual(desk.org_for_account("someone@gmail.example"), "acme")


def chat(**over):
    base = {"chat_id": "15550001111@c.us", "chat_type": "user", "chat_name": "Dana", "is_archived": False,  # scrub:allow (a made-up WhatsApp id)
            "latest_message": {"from_me": False, "message_type": "chat", "body": "can you check?", "timestamp": "2027-01-15T08:00:00+00:00"}}
    lm = over.pop("lm", {})
    base.update(over)
    base["latest_message"] = {**base["latest_message"], **lm}
    return base


class WhatsApp(unittest.TestCase):
    now = 1_800_000_000_000  # 2027-01-15T08:00Z

    def test_waiting_on_me(self):
        it = desk.whatsapp_item(chat(), self.now)
        self.assertEqual((it["who"], it["text"], it["link"]), ("Dana", "can you check?", "https://web.whatsapp.com/send?phone=15550001111"))

    def test_skips(self):
        self.assertIsNone(desk.whatsapp_item(chat(chat_type="group"), self.now))
        self.assertIsNone(desk.whatsapp_item(chat(lm={"from_me": True}), self.now))
        self.assertIsNone(desk.whatsapp_item(chat(lm={"from_me": None}), self.now))
        self.assertIsNone(desk.whatsapp_item(chat(is_archived=True), self.now))
        self.assertIsNone(desk.whatsapp_item(chat(lm={"message_type": "e2e_notification"}), self.now))
        self.assertIsNone(desk.whatsapp_item(chat(lm={"timestamp": "2026-12-01T00:00:00+00:00"}), self.now))
        self.assertIsNone(desk.whatsapp_item(chat(lm={"timestamp": None}), self.now))

    def test_media_without_text(self):
        self.assertEqual(desk.whatsapp_item(chat(lm={"body": "", "message_type": "image"}), self.now)["text"], "[image]")

    def test_no_name_uses_number(self):
        self.assertEqual(desk.whatsapp_item(chat(chat_name=None), self.now)["who"], "+15550001111")  # scrub:allow (a made-up WhatsApp id)


class Rules(unittest.TestCase):
    def test_done_hides_until_newer(self):
        items = [{"id": "a", "at": 10}, {"id": "b", "at": 20}, {"id": "c", "at": 30}]
        self.assertEqual([i["id"] for i in desk.visible(items, {"a": 10, "b": 15})], ["b", "c"])

    def test_ticket_ids(self):
        self.assertEqual(desk.ticket_ids("see ACM-51 and GLX-1099, not acm-1 or X-"), {"ACM-51", "GLX-1099"})
        self.assertEqual(desk.ticket_ids("ACM-51 GLX-1", {"ACM-51"}), {"ACM-51"})

    def test_sort_tape(self):
        tape = [
            {"id": "backlog", "stateType": "backlog", "priority": 1, "updated": 9},
            {"id": "todo", "stateType": "unstarted", "priority": 0, "updated": 9},
            {"id": "doing-low", "stateType": "started", "priority": 4, "updated": 9},
            {"id": "doing-urgent", "stateType": "started", "priority": 1, "updated": 1},
            {"id": "doing-none-new", "stateType": "started", "priority": 0, "updated": 50},
            {"id": "doing-none-old", "stateType": "started", "priority": 0, "updated": 5},
        ]
        self.assertEqual([t["id"] for t in desk.sort_tape(tape)],
                         ["doing-urgent", "doing-low", "doing-none-new", "doing-none-old", "todo", "backlog"])

    def test_build_links(self):
        inbox = [{"id": "m1", "title": "re ACM-1", "text": ""}, {"id": "m2", "title": "x", "text": "y"}, {"id": "m3", "title": "GLX-9", "text": ""}]
        links = desk.build_links({"ACM-1", "ACM-2"}, {"t4": {"ACM-2", "XYZ-1"}, "t5": set()}, inbox, {"m2": "ACM-2", "m3": "GONE-1"})
        self.assertEqual(links, {"ACM-1": {"sessions": [], "messages": ["m1"]}, "ACM-2": {"sessions": ["t4"], "messages": ["m2"]}})
        self.assertEqual([i["tickets"] for i in inbox], [["ACM-1"], ["ACM-2"], []])

    def test_pick_team(self):
        teams = [{"key": "OTH", "id": "s"}, {"key": "ACM", "id": "o"}]
        self.assertEqual(desk.pick_team("acme", teams)["id"], "o")
        self.assertEqual(desk.pick_team("initech", [{"key": "MEL", "id": "m"}])["id"], "m")
        self.assertIsNone(desk.pick_team("initech", []))


class WithState(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        os.environ["HERDR_DESK_STATE"] = os.path.join(self.dir.name, "state")
        os.environ["HERDR_DESK_HOME_DIR"] = self.dir.name

    def tearDown(self):
        os.environ.pop("HERDR_DESK_STATE", None)
        os.environ.pop("HERDR_DESK_HOME_DIR", None)
        self.dir.cleanup()


class Transcripts(WithState):
    def test_incremental_scan(self):
        def typed(text):
            return json.dumps({"type": "user", "message": {"content": text}}) + "\n"

        path = os.path.join(self.dir.name, "t.jsonl")
        with open(path, "w") as f:
            f.write(typed("working on ACM-51"))
        cache = {"/old": {"size": 9, "ids": ["GLX-1"]}}  # a cache from before 8 Dec (no "v"): read again
        self.assertEqual(desk.scan_worked(path, cache), {"ACM-51"})
        with open(path, "a") as f:
            f.write(typed("and GLX-1099"))
        with mock.patch("builtins.open", wraps=open) as opened:
            self.assertEqual(desk.scan_worked(path, cache), {"ACM-51", "GLX-1099"})
            self.assertEqual(opened.call_count, 1)
        with open(path, "w") as f:  # rewritten shorter: read again from the start
            f.write(typed("ACM-7"))
        self.assertEqual(desk.scan_worked(path, cache), {"ACM-7"})
        self.assertEqual(desk.scan_worked(os.path.join(self.dir.name, "missing"), cache), set())
        self.assertEqual(desk.scan_worked("/old", {"/old": {"size": 9, "ids": ["GLX-1"]}}), set())

    def test_transcript_for_pid(self):
        os.makedirs(os.path.join(self.dir.name, ".claude", "sessions"))
        os.makedirs(os.path.join(self.dir.name, ".claude", "projects", "-home-x-proj"))
        with open(os.path.join(self.dir.name, ".claude", "sessions", "42.json"), "w") as f:
            json.dump({"sessionId": "abc", "cwd": "/srv/x/proj"}, f)
        want = os.path.join(self.dir.name, ".claude", "projects", "-home-x-proj", "abc.jsonl")
        open(want, "w").close()
        self.assertEqual(desk.transcript_for(42), want)
        self.assertIsNone(desk.transcript_for(43))


class Commands(WithState):
    def test_done_and_sweep_prune(self):
        desk.mark_done("wa:1", 50)
        desk.mark_done("gone", 5)
        items = [{"id": "wa:1", "at": 50, "title": "a", "text": ""}, {"id": "wa:2", "at": 60, "title": "b", "text": ""}]
        with mock.patch.object(desk, "fetch_tape", return_value=[]), \
             mock.patch.object(desk, "fetch_gmail", return_value=[]), \
             mock.patch.object(desk, "fetch_whatsapp", return_value=items), \
             mock.patch.object(desk, "fetch_microsoft", return_value=[]), \
             mock.patch.object(desk, "session_tickets", return_value={}), \
             mock.patch.object(desk, "terminal_or_none", return_value=[{"address": "herdr:w1:p1", "pane": "w1:p1", "name": "Orders",
                                                                        "space": "ORDERS", "tab": "1", "status": "idle", "seq": 3}]), \
             mock.patch.object(desk, "linear_key", return_value=None):
            out = desk.sweep()
        self.assertEqual([i["id"] for i in out["inbox"]], ["wa:2"])
        self.assertEqual(out["terminal"], {"herdr:w1:p1": {"pane": "w1:p1", "name": "Orders", "space": "ORDERS", "tab": "1", "status": "idle"}})
        self.assertEqual(desk.load_state()["done"], {"wa:1": 50})
        path = os.path.join(os.environ["HERDR_DESK_STATE"], "desk.json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(desk.cached()["inbox"][0]["id"], "wa:2")
        self.assertEqual(stat.S_IMODE(os.stat(os.environ["HERDR_DESK_STATE"]).st_mode), 0o700)

    def test_cached_before_any_sweep(self):
        self.assertEqual(desk.cached()["tape"], [])

    def test_create_ticket_checks_and_links(self):
        with self.assertRaises(ValueError):
            desk.create_ticket("other", "t", "", None)
        with self.assertRaises(ValueError):
            desk.create_ticket("acme", "  ", "", None)
        with mock.patch.object(desk, "linear_key", return_value=None), self.assertRaises(RuntimeError):
            desk.create_ticket("acme", "Title", "", None)
        calls = []

        def fake_linear(org, query, variables=None, key=None):
            calls.append((org, variables))
            if "teams" in query:
                return {"viewer": {"id": "me"}, "teams": {"nodes": [{"id": "t-orm", "key": "ACM", "name": "Acme"}]}}
            return {"issueCreate": {"success": True, "issue": {"identifier": "ACM-9", "url": "https://linear.app/x/ACM-9"}}}

        with mock.patch.object(desk, "linear_key", return_value="k"), mock.patch.object(desk, "linear", side_effect=fake_linear):
            out = desk.create_ticket("acme", " Call Ana ", "from WhatsApp", "wa:1")
        self.assertEqual(out, {"ok": True, "id": "ACM-9", "url": "https://linear.app/x/ACM-9"})
        self.assertEqual(calls[1][1]["input"], {"teamId": "t-orm", "title": "Call Ana", "description": "from WhatsApp", "assigneeId": "me"})
        self.assertEqual(desk.load_state()["links"], {"wa:1": "ACM-9"})

    def test_main_reports_errors_as_json(self):
        with mock.patch("sys.stdout") as out:
            desk.main(["create-ticket", "--org", "nope", "--title", "x"])
        written = "".join(c.args[0] for c in out.write.call_args_list)
        self.assertEqual(json.loads(written)["ok"], False)


if __name__ == "__main__":
    unittest.main()


def mail(cid, frm, at, folder_note="", **extra):
    return {"id": f"m-{cid}-{at}", "conversationId": cid, "from": {"emailAddress": {"name": frm.split("@")[0].title(), "address": frm}},
            "subject": f"About {cid}", "bodyPreview": "<p>Please &amp; thanks</p>", "receivedDateTime": at,
            "webLink": f"https://outlook.office.com/{cid}", "inferenceClassification": "focused", **extra}


class Outlook(unittest.TestCase):
    now = desk.graph_time("2027-01-15T12:00:00Z")

    def test_waiting_threads(self):
        inbox = [
            mail("A", "ana@client.example", "2027-01-15T10:00:00Z"),                          # waiting
            mail("B", "bo@client.example", "2027-01-14T10:00:00Z"),                           # answered after
            mail("C", "cy@client.example", "2027-01-14T09:00:00Z"),
            mail("C", "cy@client.example", "2027-01-15T09:00:00Z"),                           # newer than my reply
            mail("D", "news@x.example", "2027-01-15T08:00:00Z", inferenceClassification="other"),
            mail("E", "noreply@x.example", "2027-01-15T08:00:00Z"),
            mail("F", "me@globex.example", "2027-01-15T08:00:00Z"),                            # my own copy
            mail("G", "old@client.example", "2026-12-01T08:00:00Z"),
            mail("H", "dr@client.example", "2027-01-15T08:00:00Z", isDraft=True),
        ]
        sent = [{"conversationId": "B", "sentDateTime": "2027-01-14T11:00:00Z"},
                {"conversationId": "C", "sentDateTime": "2027-01-14T10:00:00Z"}]
        got = desk.outlook_items(inbox, sent, "Me@Globex.example", self.now)
        self.assertEqual(sorted((i["id"], i["waiting"]) for i in got), [("outlook:A", True), ("outlook:B", False), ("outlook:C", True)])
        a = next(i for i in got if i["id"] == "outlook:A")
        self.assertEqual((a["who"], a["text"], a["org"], a["source"]), ("Ana", "Please & thanks", "globex", "Outlook"))


class Teams(unittest.TestCase):
    now = desk.graph_time("2027-01-15T12:00:00Z")

    def chat(self, cid, who, at, kind="oneOnOne", **lp):
        return {"id": cid, "chatType": kind, "topic": None, "webUrl": f"https://teams.microsoft.com/l/chat/{cid}/0",
                "lastMessagePreview": {"createdDateTime": at, "messageType": "message", "isDeleted": False,
                                       "from": {"user": {"id": who, "displayName": who.title()}}, "body": {"content": "<p>ping</p>"}, **lp}}

    def test_waiting_chats(self):
        chats = [
            self.chat("c1", "ana", "2027-01-15T10:00:00Z"),
            self.chat("c2", "me", "2027-01-15T10:00:00Z"),
            self.chat("c3", "bo", "2027-01-15T10:00:00Z", kind="group"),  # kept since 4 Dec
            self.chat("c4", "cy", "2026-12-01T10:00:00Z"),
            self.chat("c5", "dee", "2027-01-15T10:00:00Z", messageType="systemEventMessage"),
            self.chat("c6", "eve", "2027-01-15T10:00:00Z", isDeleted=True),
        ]
        got = desk.teams_items(chats, "me", self.now)
        self.assertEqual([(i["id"], i["who"], i["text"]) for i in got], [("teams:c1", "Ana", "ping"), ("teams:c3", "Bo", "ping")])
        self.assertEqual(got[1]["app_link"], "msteams:/l/chat/c3/0")  # a group chat keeps its own link


class Hide(WithState):
    def test_hide_list_from_config(self):
        path = os.path.join(self.dir.name, "desk.json")
        with open(path, "w") as f:
            json.dump({"hide": ["wa:1"]}, f)
        self.enterContext(mock.patch.dict(os.environ, {"HERDR_DESK_CONFIG": path}))
        items = [{"id": "wa:1"}, {"id": "wa:2"}]
        self.assertEqual(desk.not_hidden(items, desk.config().get("hide")), [{"id": "wa:2"}])
        self.assertEqual(desk.not_hidden(items, None), items)

    def test_no_config(self):
        with mock.patch.dict(os.environ, {"HERDR_DESK_CONFIG": os.path.join(self.dir.name, "none.json")}):
            self.assertEqual(desk.config(), {})
            self.assertEqual((desk.org_names(), desk.default_org(), desk.me()), ((), "", "Me"))

    def test_default_config_path_is_in_the_home_folder(self):
        with mock.patch.dict(os.environ, {}):
            os.environ.pop("HERDR_DESK_CONFIG")
            self.assertEqual(desk.config_path(), os.path.join(self.dir.name, ".config", "herdr-desk", "desk.json"))


FAKE_SERVER = r'''
import json, sys
for line in sys.stdin:
    m = json.loads(line)
    if "id" not in m:
        continue
    if m["method"] == "initialize":
        r = {"protocolVersion": "2025-06-18", "capabilities": {}, "serverInfo": {"name": "fake", "version": "1"}}
    elif m["params"]["name"] == "boom":
        r = {"content": [{"type": "text", "text": "it broke"}], "isError": True}
    else:
        r = {"content": [{"type": "text", "text": json.dumps({"echo": m["params"]["arguments"]})}]}
    print(json.dumps({"jsonrpc": "2.0", "id": "noise"}), flush=True)
    print(json.dumps({"jsonrpc": "2.0", "id": m["id"], "result": r}), flush=True)
'''


class McpClient(WithState):
    def test_calls_tools_and_reports_errors(self):
        path = os.path.join(self.dir.name, "fake.py")
        with open(path, "w") as f:
            f.write(FAKE_SERVER)
        mcp = desk.Mcp([sys.executable, "-I", path], timeout=10)
        try:
            self.assertEqual(mcp.tool("list-chats", {"top": 5}), {"echo": {"top": 5}})
            with self.assertRaises(RuntimeError):
                mcp.tool("boom")
        finally:
            mcp.close()

    def test_server_that_exits_at_start(self):
        with self.assertRaises(RuntimeError) as e:
            desk.Mcp([sys.executable, "-c", "import sys; sys.exit(1)"], timeout=10)
        self.assertIn("stopped", str(e.exception))

    def test_microsoft_not_signed_in_is_a_source_note(self):
        sources = []
        with mock.patch.object(desk, "ms365_argv", return_value=[sys.executable, "-c", "import sys; sys.exit(1)"]):
            self.assertEqual(desk.fetch_microsoft(sources, NOW), [])
        self.assertEqual(sources, [{"name": "Globex Outlook + Teams", "ok": False, "note": "needs a Microsoft sign-in"}])


class Robots(unittest.TestCase):
    def test_robot_senders(self):
        for a in ["noreply@globex.example", "no-reply@zoom.example", "notifications@vercel.example", "support@apollo.example",
                  "hello@mail.apollo.example", "communications@ramp.example", "passbolt@globex.example", "adp.wfn.application@adp.example",
                  "b2bdata@mkt.zoominfo.example", "voyaadp@ha.edelivery-view.example", "adpdirectdeposit_noreply@adp.example", "x@news.shop.example"]:
            self.assertTrue(desk.is_robot(a), a)

    def test_people(self):
        for a in ["kim.g@globex.example", "dana.reyes@initech.example", "ana@client.example", "hello.kitty@client.example".replace("hello.", "h.")]:
            self.assertFalse(desk.is_robot(a), a)

    def test_gmail_uses_robot_check(self):
        self.assertIsNone(desk.gmail_item(ME, thread(msg("Apollo <support@apollo.example>"))))


class TeamsAppLink(unittest.TestCase):
    def test_app_link(self):
        web = "https://teams.microsoft.com/l/chat/19%3Aabc%40unq.gbl.spaces/0?tenantId=t1"
        self.assertEqual(desk.teams_app_link(web), "msteams:/l/chat/19%3Aabc%40unq.gbl.spaces/0?tenantId=t1")
        self.assertIsNone(desk.teams_app_link("https://evil.example.com/l/chat/x"))
        self.assertIsNone(desk.teams_app_link(None))

    def test_items_carry_it(self):
        chat = {"id": "c1", "chatType": "oneOnOne", "webUrl": "https://teams.microsoft.com/l/chat/c1/0",
                "lastMessagePreview": {"createdDateTime": "2027-01-15T10:00:00Z", "from": {"user": {"id": "ana", "displayName": "Ana"}}, "body": {"content": "hi"}}}
        it = desk.teams_items([chat], "me", desk.graph_time("2027-01-15T12:00:00Z"))[0]
        self.assertEqual(it["app_link"], "msteams:/l/chat/c1/0")


class TeamsPersonLink(unittest.TestCase):
    """Teams for Linux switches chats in place only for /l/chat/0/0?users=<email> links (its toHashRoute);
    thread-id links reload the whole window."""
    now = desk.graph_time("2027-01-15T12:00:00Z")

    def chat(self, members):
        return {"id": "c1", "chatType": "oneOnOne", "webUrl": "https://teams.microsoft.com/l/chat/19%3Ax/0?tenantId=t",
                "members": members,
                "lastMessagePreview": {"createdDateTime": "2027-01-15T10:00:00Z", "from": {"user": {"id": "ana-id", "displayName": "Ana"}},
                                       "body": {"content": "hi"}}}

    def test_link_names_the_other_person(self):
        members = [{"userId": "me", "email": "me@globex.example"}, {"userId": "ana-id", "email": "Ana.Ruiz+x@globex.example"}]
        it = desk.teams_items([self.chat(members)], "me", self.now)[0]
        self.assertEqual(it["app_link"], "msteams:/l/chat/0/0?users=Ana.Ruiz%2Bx%40globex.example")

    def test_without_an_email_falls_back_to_the_chat_link(self):
        it = desk.teams_items([self.chat([{"userId": "me", "email": "me@globex.example"}, {"userId": "ana-id", "email": None}])], "me", self.now)[0]
        self.assertEqual(it["app_link"], "msteams:/l/chat/19%3Ax/0?tenantId=t")


class TerminalHerdr(unittest.TestCase):
    """The terminal herdr's sessions (Robin's terminal windows): listing them, and the tickets she typed there."""

    AGENTS = {"agents": [
        {"agent": "claude", "agent_status": "idle", "pane_id": "w1D:p1F", "tab_id": "w1D:t1D", "workspace_id": "w1D",
         "terminal_title_stripped": "Orders-next handoff context", "state_change_seq": 384},
        {"agent": "codex", "agent_status": "working", "pane_id": "w1Z:p9", "tab_id": "w1Z:t9", "workspace_id": "w1Z",
         "terminal_title_stripped": "", "state_change_seq": 12},
        {"agent": "claude", "agent_status": "idle", "tab_id": "w1Z:t3"}]}  # no pane: left out

    def fake(self, answers):
        def herdr(*args, timeout=15):
            return answers[args]
        return herdr

    def test_sessions_are_named_from_their_workspace_and_tab(self):
        herdr = self.fake({("agent", "list"): self.AGENTS,
                           ("workspace", "list"): {"workspaces": [{"workspace_id": "w1D", "label": "ORDERS"}, {"workspace_id": "w1Z", "label": "Set-up"}]},
                           ("tab", "list"): {"tabs": [{"tab_id": "w1D:t1D", "label": "next"}]}})
        with mock.patch.object(desk, "herdr", side_effect=herdr):
            got = desk.terminal_sessions()
        self.assertEqual(got, [
            {"address": "herdr:w1D:p1F", "pane": "w1D:p1F", "name": "Orders-next handoff context", "space": "ORDERS", "tab": "next",
             "status": "idle", "seq": 384, "app": "claude", "terminal": True},
            {"address": "herdr:w1Z:p9", "pane": "w1Z:p9", "name": "codex", "space": "Set-up", "tab": "", "status": "working",
             "seq": 12, "app": "codex", "terminal": True}])

    def test_no_agents_no_more_calls(self):
        with mock.patch.object(desk, "herdr", side_effect=self.fake({("agent", "list"): {"agents": []}})) as h:
            self.assertEqual(desk.terminal_sessions(), [])
        self.assertEqual(h.call_count, 1)

    def test_herdr_errors_are_its_own_words(self):
        def run(argv, **kw):
            if argv[1] == "bad":
                return mock.Mock(returncode=1, stdout="", stderr='{"error":{"code":"agent_not_found","message":"agent target x not found"}}\n')
            if argv[1] == "odd":
                return mock.Mock(returncode=2, stdout="", stderr="unknown option: x\n")
            return mock.Mock(returncode=0, stdout='{"id":"cli","result":{"agents":[]}}', stderr="")

        with mock.patch.object(desk.subprocess, "run", side_effect=run), mock.patch.dict(os.environ, {"HERDR_BIN": "/bin/herdr"}):
            self.assertEqual(desk.herdr("agent", "list"), {"agents": []})
            with self.assertRaisesRegex(RuntimeError, "^agent target x not found$"):
                desk.herdr("bad")
            with self.assertRaisesRegex(RuntimeError, "unknown option"):
                desk.herdr("odd")

    def test_pid_is_the_claude_in_the_pane(self):
        info = {"process_info": {"foreground_processes": [{"name": "uv", "pid": 1}, {"name": "claude", "pid": 57380}]}}
        with mock.patch.object(desk, "herdr", return_value=info):
            self.assertEqual(desk.terminal_pid("w1Z:p2"), 57380)
        with mock.patch.object(desk, "herdr", return_value={"process_info": {"foreground_processes": [{"name": "bash", "pid": 2}]}}):
            self.assertIsNone(desk.terminal_pid("w1Z:p2"))


class TapeNote(unittest.TestCase):
    def test_first_line_in_plain_words(self):
        self.assertEqual(desk.note_line("**5 Dec. #2495 is live.**\n\n- more"), "5 Dec. #2495 is live.")
        self.assertEqual(desk.note_line("\n\n> [!NOTE]\n> PR [#365](https://github.com/x/365) open, `not live`"), "PR #365 open, not live")
        self.assertEqual(desk.note_line("## Status\nlater"), "Status")
        self.assertEqual(desk.note_line("lead_activity rows"), "lead_activity rows")
        self.assertEqual(desk.note_line("- Docs [PR](https://x) merged"), "Docs PR merged")
        self.assertEqual(desk.note_line("   \n"), "")
        self.assertEqual(len(desk.note_line("x" * 300)), 161)
        self.assertEqual(desk.tape_note({"createdAt": "2027-01-15T12:00:00Z", "body": "Live 7 Dec."}),
                         {"at": desk.graph_time("2027-01-15T12:00:00Z"), "text": "Live 7 Dec."})
        self.assertIsNone(desk.tape_note(None))
        self.assertIsNone(desk.tape_note({"body": "**"}))


class Typed(unittest.TestCase):
    def test_only_what_you_typed(self):
        t = desk.typed_text
        self.assertEqual(t({"type": "user", "message": {"content": "look at GLX-1201"}}), "look at GLX-1201")
        self.assertEqual(t({"type": "user", "message": {"content": [{"type": "text", "text": "a"}, {"type": "image"}, {"type": "text", "text": "b"}]}}), "a b")
        self.assertEqual(t({"type": "user", "message": {"content": [{"type": "tool_result", "content": "GLX-1 GLX-2"}]}}), "")
        self.assertEqual(t({"type": "user", "isMeta": True, "message": {"content": "skill text GLX-9"}}), "")
        self.assertEqual(t({"type": "user", "isCompactSummary": True, "message": {"content": "summary GLX-9"}}), "")
        self.assertEqual(t({"type": "assistant", "message": {"content": "GLX-9"}}), "")
        cmd = "<command-message>pickup</command-message>\n<command-name>/pickup</command-name>\n<command-args>GLX-1301 next</command-args>"
        self.assertEqual(t({"type": "user", "message": {"content": cmd}}), "GLX-1301 next")
        self.assertEqual(t({"type": "user", "message": {"content": "<local-command-stdout>GLX-9</local-command-stdout>"}}), "")

    def test_scan_reads_whole_new_lines_only(self):
        def line(text, **over):
            return json.dumps({"type": "user", "message": {"content": text}, **over}) + "\n"

        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "s.jsonl")
            cache = {}
            with open(path, "w") as f:
                f.write(line("work on GLX-1") + json.dumps({"type": "user", "message": {"content": [{"type": "tool_result", "content": "GLX-77"}]}}) + "\n")
                f.write(line("GLX-2 too")[:12])  # still being written
            self.assertEqual(desk.scan_worked(path, cache), {"GLX-1"})
            with open(path, "a") as f:
                f.write(line("GLX-2 too")[12:] + line("and ACM-5"))
            self.assertEqual(desk.scan_worked(path, cache), {"GLX-1", "GLX-2", "ACM-5"})
            self.assertEqual(cache[path]["size"], os.path.getsize(path))
            with open(path, "w") as f:  # rewritten shorter: read again from the start
                f.write(line("only GLX-3"))
            self.assertEqual(desk.scan_worked(path, cache), {"GLX-3"})
        self.assertEqual(desk.scan_worked("/no/such/file", {}), set())

    def test_what_a_session_worked_on(self):
        def use(uid, name, **args):
            return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": uid, "name": name, "input": args}]}}

        def result(uid, text):
            return {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": uid, "content": [{"type": "text", "text": text}]}]}}

        pending = set()
        w = lambda e: desk.worked_ids(e, pending)  # noqa: E731
        self.assertEqual(w(use("a", "mcp__linear-globex__save_comment", issueId="GLX-10", body="see GLX-99")), {"GLX-10"})
        self.assertEqual(w(use("b", "mcp__linear-ormus__save_issue", id="ACM-5", state="Done")), {"ACM-5"})
        self.assertEqual(w(use("c", "mcp__linear-ormus__save_issue", team="Acme", title="New")), set())  # makes one
        self.assertEqual(w(result("x", '{"id":"ACM-8"}')), set())  # not the making call's answer
        self.assertEqual(w(result("c", '{"id":"ACM-9","uuid":"u"}')), {"ACM-9"})
        self.assertEqual(pending, set())
        self.assertEqual(w(use("d", "mcp__linear-globex__get_issue", id="GLX-11")), set())  # only read
        self.assertEqual(w(use("e", "Bash", command="git -c user.name=x commit -m 'fix: thing (GLX-12)'")), {"GLX-12"})
        self.assertEqual(w(use("f", "Bash", command="gh pr create --title 'GLX-13 tape'")), {"GLX-13"})
        self.assertEqual(w(use("g", "Bash", command="grep -r GLX-14 .")), set())
        edit_then_commit = "python3 - <<'PY'\nopen('t.py','w').write('GLX-1099')\nPY\ngit add -A && git commit -q -F - <<'EOF'\nfix: x (GLX-16)\nEOF"
        self.assertEqual(w(use("h", "Bash", command=edit_then_commit)), {"GLX-16"})
        self.assertEqual(w(use("i", "Bash", command=edit_then_commit + "\npython3 -c \"print('GLX-17')\"")), {"GLX-16"})  # after the heredoc
        self.assertEqual(w(use("j", "Bash", command="git commit -m 'GLX-18 tape'\necho GLX-19")), {"GLX-18"})
        self.assertEqual(w(use("k", "Bash", command="x = \"git commit -F - <<'EOF'\\\\nGLX-20\"\nprint('GLX-21')")), set())  # never closed
        self.assertEqual(w({"type": "user", "message": {"content": "pick up GLX-15"}}), {"GLX-15"})

    def test_session_tickets_reads_what_each_session_worked_on(self):
        terminal = [{"address": "herdr:w1D:p1F", "pane": "w1D:p1F", "app": "claude"}, {"address": "herdr:w1Z:p9", "pane": "w1Z:p9", "app": "codex"}]
        state = {"transcripts": {"/gone": {}}, "typed": {"/gone": {}}, "worked": {"/gone": {}}}
        sources = []
        with mock.patch.object(desk, "hc", side_effect=lambda *a: {"terminals": [{"address": "t4", "status": "idle"}]} if a == ("ls",) else {"foreground": {"pid": 11}}), \
                mock.patch.object(desk, "terminal_pid", return_value=22) as tp, \
                mock.patch.object(desk, "transcript_for", side_effect=lambda pid: f"/t/{pid}.jsonl"), \
                mock.patch.object(desk, "scan_worked", side_effect=lambda path, cache: {"/t/11.jsonl": {"GLX-1"}, "/t/22.jsonl": {"GLX-2"}}[path]):
            got = desk.session_tickets(state, sources, terminal)
        self.assertEqual(got, {"t4": {"GLX-1"}, "herdr:w1D:p1F": {"GLX-2"}})
        tp.assert_called_once_with("w1D:p1F")  # codex has no Claude transcript
        self.assertEqual(state, {"worked": {}})  # caches of closed sessions and the old caches dropped
        self.assertEqual(sources, [{"name": "Sessions", "ok": True, "note": "2 read"}])

    def test_terminal_sessions_count_when_hc_fails(self):
        sources = []
        with mock.patch.object(desk, "hc", side_effect=RuntimeError("hc down")), \
                mock.patch.object(desk, "terminal_pid", return_value=22), \
                mock.patch.object(desk, "transcript_for", return_value="/t/22.jsonl"), \
                mock.patch.object(desk, "scan_worked", return_value={"GLX-2"}):
            got = desk.session_tickets({"worked": {}}, sources, [{"address": "herdr:w1:p1", "pane": "w1:p1", "app": "claude"}])
        self.assertEqual(got, {"herdr:w1:p1": {"GLX-2"}})
        self.assertEqual(sources, [{"name": "Sessions", "ok": False, "note": "hc down"}])

    def test_no_terminal_herdr_is_quiet(self):
        sources = []
        with mock.patch.object(desk, "terminal_sessions", side_effect=FileNotFoundError("herdr")):
            self.assertEqual(desk.terminal_or_none(sources), [])
        self.assertEqual(sources, [])
        with mock.patch.object(desk, "terminal_sessions", side_effect=RuntimeError("socket refused")):
            self.assertEqual(desk.terminal_or_none(sources), [])
        self.assertEqual(sources, [{"name": "Terminal sessions", "ok": False, "note": "socket refused"}])


class Answered(unittest.TestCase):
    """Conversations whose last word is Robin's still come back (waiting: False), for the History."""
    now = desk.graph_time("2027-01-15T12:00:00Z")

    def test_whatsapp_uses_their_message_before_her_reply(self):
        mine = chat(lm={"from_me": True, "body": "done!", "timestamp": "2027-01-15T09:00:00+00:00"})
        earlier = {"from_me": False, "message_type": "chat", "body": "can you check?", "timestamp": "2027-01-15T08:00:00+00:00"}
        it = desk.whatsapp_item(mine, self.now, earlier)
        self.assertEqual((it["text"], it["at"], it["waiting"]), ("can you check?", desk.wa_time("2027-01-15T08:00:00+00:00"), False))
        self.assertIsNone(desk.whatsapp_item(mine, self.now))  # nothing from them found
        self.assertIsNone(desk.whatsapp_item(mine, self.now, {**earlier, "from_me": True}))
        self.assertTrue(desk.whatsapp_item(chat(), self.now, earlier)["waiting"])
        self.assertIsNone(desk.whatsapp_item(chat(lm={"from_me": None}), self.now, earlier))  # unknown sender: skipped as before

    def test_teams_uses_their_message_before_her_reply(self):
        c = {"id": "c1", "chatType": "oneOnOne", "webUrl": "https://teams.microsoft.com/l/chat/c1/0",
             "lastMessagePreview": {"id": "p9", "createdDateTime": "2027-01-15T11:00:00Z", "messageType": "message",
                                    "from": {"user": {"id": "me", "displayName": "Robin"}}, "body": {"content": "on it"}}}
        earlier = {"c1": {"createdDateTime": "2027-01-15T10:00:00Z", "messageType": "message",
                          "from": {"user": {"id": "ana", "displayName": "Ana"}}, "body": {"content": "the report?"}}}
        it = desk.teams_items([c], "me", self.now, earlier)[0]
        self.assertEqual((it["who"], it["text"], it["waiting"]), ("Ana", "the report?", False))
        self.assertEqual(desk.teams_items([c], "me", self.now), [])



T0 = desk.graph_time("2027-01-15T12:00:00Z")  # "now" in the reader tests


def wam(mid, at, from_me=False, body="hi", sender="15550001111@c.us", kind="chat", **over):  # scrub:allow (a made-up WhatsApp id)
    return {"message_id": mid, "timestamp": at, "from_me": from_me, "body": body, "sender_phone": sender, "message_type": kind, **over}


class WhatsAppReads(unittest.TestCase):
    """wa_read: every chat that changed (direct and groups) is read from where its last read ended."""

    def setUp(self):
        self.pages = {}  # chat id -> its messages, newest first
        self.calls = []

    def http(self, url, headers=None, data=None, timeout=20):
        self.calls.append(url)
        cid = desk.urllib.parse.unquote(url.split("/v1/chats/")[1].split("/messages")[0])
        q = dict(desk.urllib.parse.parse_qsl(url.split("?")[1]))
        got = self.pages.get(cid, [])
        return {"messages": got[int(q["offset"]):int(q["offset"]) + int(q["limit"])]}

    def read(self, state, chats, reads=None):
        names = {"15550002222@c.us": "Stella"}  # scrub:allow (a made-up WhatsApp id)
        with mock.patch.object(desk, "http_json", side_effect=self.http):
            return desk.wa_read(state, chats, T0, {}, names, reads)

    def test_direct_and_group_messages_names_and_answered(self):
        direct = chat(lm={"from_me": True, "timestamp": "2027-01-15T09:00:00+00:00"})
        group = chat(chat_id="120@g.us", chat_type="group", chat_name="GLOBEX Tech", lm={"timestamp": "2027-01-15T10:00:00+00:00"})  # scrub:allow (a made-up WhatsApp id)
        old = chat(chat_id="9@c.us", lm={"timestamp": "2026-12-01T10:00:00+00:00"})  # older than DAYS: not read  # scrub:allow (a made-up WhatsApp id)
        gone = chat(chat_id="8@c.us", is_exited=True)  # scrub:allow (a made-up WhatsApp id)
        self.pages["15550001111@c.us"] = [wam("d3", "2027-01-15T09:00:00+00:00", True, "on it"),  # scrub:allow (a made-up WhatsApp id)
                                          wam("d2", "2027-01-15T08:00:00+00:00", body="can you check?"),
                                          wam("d1x", "2027-01-15T07:30:00+00:00", kind="e2e_notification"),
                                          wam("d1", "2027-01-15T07:00:00+00:00", body="", kind="image")]
        self.pages["120@g.us"] = [wam("g2", "2027-01-15T10:00:00+00:00", sender="15550002222@c.us", body="deploy?"),  # scrub:allow (a made-up WhatsApp id)
                                  wam("g1", "2027-01-15T09:30:00+00:00", sender="15550003333@c.us", body="morning")]  # scrub:allow (a made-up WhatsApp id)
        state = {}
        earlier, convs, msgs = self.read(state, [direct, group, old, gone])
        self.assertEqual(sorted(convs), ["wa:120@g.us", "wa:15550001111@c.us"])  # scrub:allow (a made-up WhatsApp id)
        self.assertEqual(convs["wa:120@g.us"]["org"], "globex")  # "globex" in a group's name  # scrub:allow (a made-up WhatsApp id)
        self.assertIsNone(convs["wa:120@g.us"]["link"])  # scrub:allow (a made-up WhatsApp id)
        self.assertEqual(convs["wa:15550001111@c.us"]["mine"], desk.wa_time("2027-01-15T09:00:00+00:00"))  # scrub:allow (a made-up WhatsApp id)
        got = {(m["id"], m["who"], m["text"]) for m in msgs}
        self.assertEqual({m["sender"] for m in msgs if m["conv"] == "wa:120@g.us"}, {"wa:15550002222@c.us", "wa:15550003333@c.us"})  # scrub:allow (a made-up WhatsApp id)
        self.assertEqual(got, {("wa:d2", "Dana", "can you check?"), ("wa:d1", "Dana", "[image]"),
                               ("wa:g2", "Stella", "deploy?"), ("wa:g1", "+15550003333", "morning")})  # scrub:allow (a made-up WhatsApp id)
        self.assertEqual(earlier, {"15550001111@c.us": {"from_me": False, "timestamp": "2027-01-15T08:00:00+00:00",  # scrub:allow (a made-up WhatsApp id)
                                                        "message_type": "chat", "body": "can you check?"}})
        self.assertEqual(len(self.calls), 2)
        # Nothing moved: no reads, and the answered direct chat still knows their last message.
        earlier, convs, msgs = self.read(state, [direct, group])
        self.assertEqual((len(self.calls), msgs), (2, []))
        self.assertIn("15550001111@c.us", earlier)  # scrub:allow (a made-up WhatsApp id)
        # The group moved: read again from where the last read ended (the same second comes back; ids dedupe).
        self.pages["120@g.us"].insert(0, wam("g3", "2027-01-15T11:00:00+00:00", sender="15550002222@c.us", body="?"))  # scrub:allow (a made-up WhatsApp id)
        group2 = chat(chat_id="120@g.us", chat_type="group", chat_name="GLOBEX Tech", lm={"timestamp": "2027-01-15T11:00:00+00:00"})  # scrub:allow (a made-up WhatsApp id)
        earlier, convs, msgs = self.read(state, [direct, group2])
        self.assertEqual([m["id"] for m in msgs], ["wa:g2", "wa:g3"])
        self.assertEqual(state["wa_seen"]["120@g.us"]["since"], desk.wa_time("2027-01-15T11:00:00+00:00"))  # scrub:allow (a made-up WhatsApp id)

    def test_reads_are_capped_and_the_rest_wait_their_turn(self):
        chats = [chat(chat_id=f"{n}@c.us", lm={"timestamp": f"2027-01-15T0{n}:00:00+00:00"}) for n in range(1, 4)]
        for n in range(1, 4):
            self.pages[f"{n}@c.us"] = [wam(f"m{n}", f"2027-01-15T0{n}:00:00+00:00")]
        state = {}
        _e, _c, msgs = self.read(state, chats, reads=2)
        self.assertEqual(sorted(m["id"] for m in msgs), ["wa:m2", "wa:m3"])  # newest chats first
        _e, _c, msgs = self.read(state, chats, reads=2)
        self.assertEqual([m["id"] for m in msgs], ["wa:m1"])
        self.assertEqual(len(self.calls), 3)

    def test_paging_stops_at_the_last_read(self):
        self.pages["1@c.us"] = [wam(f"m{i}", f"2027-01-15T10:{59 - i:02d}:00+00:00") for i in range(30)]  # scrub:allow (a made-up WhatsApp id)
        with mock.patch.object(desk, "http_json", side_effect=self.http), mock.patch.object(desk, "WA_PAGE", 10):
            got = desk.wa_messages("1@c.us", desk.wa_time("2027-01-15T10:45:00+00:00"), {})  # scrub:allow (a made-up WhatsApp id)
        self.assertEqual(len(got), 15)  # 10:59 .. 10:45
        self.assertEqual(len(self.calls), 2)

    def test_names_contacts_daily_then_direct_chats(self):
        calls = []

        def http(url, headers=None, data=None, timeout=20):
            calls.append(url)
            return {"contacts": [{"contact_id": "1@c.us", "contact_name": "Ana (phone)"}, {"contact_id": "2@c.us", "contact_name": "Bo"}]}  # scrub:allow (a made-up WhatsApp id)

        state = {}
        chats = [chat(chat_id="1@c.us", chat_name="Ana")]  # scrub:allow (a made-up WhatsApp id)
        with mock.patch.object(desk, "http_json", side_effect=http):
            self.assertEqual(desk.wa_names(state, chats, {}, T0), {"1@c.us": "Ana", "2@c.us": "Bo"})  # scrub:allow (a made-up WhatsApp id)
            desk.wa_names(state, chats, {}, T0 + 1000)
            self.assertEqual(len(calls), 1)  # read again only after a day
            with mock.patch.object(desk, "http_json", side_effect=OSError("down")):
                self.assertEqual(desk.wa_names(state, [], {}, T0 + desk.NAMES_EVERY + 1)["2@c.us"], "Bo")  # a failure keeps the old names  # scrub:allow (a made-up WhatsApp id)


class TeamsReads(unittest.TestCase):
    def chat_(self, pid, at, me=False, cid="c1", kind="group"):
        return {"id": cid, "chatType": kind, "topic": "Web team", "webUrl": "https://teams.microsoft.com/l/chat/c1/0",
                "lastMessagePreview": {"id": pid, "createdDateTime": at, "from": {"user": {"id": "me" if me else "ana"}}}}

    def test_reads_changed_chats_from_the_last_read(self):
        listed = {"value": [
            {"id": "3", "messageType": "message", "createdDateTime": "2027-01-15T11:00:00Z", "lastModifiedDateTime": "2027-01-15T11:00:00Z",
             "from": {"user": {"id": "me"}}, "body": {"content": "on it"}},
            {"id": "2", "messageType": "message", "createdDateTime": "2027-01-15T10:00:00Z", "lastModifiedDateTime": "2027-01-15T10:00:00Z",
             "from": {"user": {"id": "ana", "displayName": "Ana"}}, "body": {"content": "<p>the <b>report</b>?</p>"}},
            {"id": "x", "messageType": "systemEventMessage", "from": None},
            {"id": "y", "messageType": "message", "deletedDateTime": "x", "from": {"user": {"id": "bo"}}},
            {"id": "z", "messageType": "message", "createdDateTime": "2027-01-15T09:00:00Z", "from": {"application": {"displayName": "Bot"}}},
        ]}
        calls = []

        class Mcp:
            def tool(self, name, args):
                calls.append(args)
                return listed

        state = {}
        earlier, convs, msgs = desk.teams_read(state, Mcp(), [self.chat_("p1", "2027-01-15T11:00:00Z", me=True)], "me", T0)
        self.assertEqual([(m["id"], m["who"], m["text"]) for m in msgs], [("teams:2", "Ana", "the report ?")])
        self.assertEqual(convs["teams:c1"]["mine"], desk.graph_time("2027-01-15T11:00:00Z"))
        self.assertEqual(earlier["c1"]["body"]["content"], "the report ?")
        self.assertIn("lastModifiedDateTime gt 2027-01-01T11:59:59Z", calls[0]["filter"])  # DAYS back, less a second
        desk.teams_read(state, Mcp(), [self.chat_("p1", "2027-01-15T11:00:00Z", me=True)], "me", T0)
        self.assertEqual(len(calls), 1)  # unchanged: not read
        desk.teams_read(state, Mcp(), [self.chat_("p2", "2027-01-15T11:30:00Z")], "me", T0)
        self.assertIn("lastModifiedDateTime gt 2027-01-15T10:59:59Z", calls[1]["filter"])  # from where it ended

    def test_chat_names(self):
        members = [{"userId": "me", "displayName": "Robin Reyes"}, {"userId": "s", "displayName": "Sid Park"}]
        one = {"id": "c", "chatType": "oneOnOne", "members": members,
               "lastMessagePreview": {"createdDateTime": "2027-01-15T11:00:00Z", "from": {"user": {"id": "me", "displayName": "Robin Reyes"}}}}
        self.assertEqual(desk.teams_conv(one, "me")["title"], "Sid Park")  # not her own name when she wrote last
        many = {**one, "chatType": "group", "members": members + [{"userId": str(i), "displayName": f"P{i}"} for i in range(5)]}
        self.assertEqual(desk.teams_conv(many, "me")["title"], "Sid Park, P0, P1, P2 +2")
        self.assertEqual(desk.teams_conv({**many, "topic": "Web team"}, "me")["title"], "Web team")
        self.assertEqual(desk.teams_conv({"id": "c"}, "me")["title"], "Chat")

    def test_capped_newest_first(self):
        class Mcp:
            n = 0

            def tool(self, name, args):
                Mcp.n += 1
                return {"value": []}

        chats = [self.chat_("p", f"2027-01-15T1{n}:00:00Z", cid=f"c{n}") for n in (3, 2, 1)]
        state = {}
        desk.teams_read(state, Mcp(), chats, "me", T0, reads=2)
        self.assertEqual(sorted(state["teams_seen"]), ["c2", "c3"])
        desk.teams_read(state, Mcp(), chats, "me", T0, reads=2)
        self.assertEqual((Mcp.n, sorted(state["teams_seen"])), (3, ["c1", "c2", "c3"]))


class MailHeard(unittest.TestCase):
    def test_outlook_messages(self):
        def m(mid, cid, who, at, **over):
            return {"id": mid, "conversationId": cid, "from": {"emailAddress": {"address": who, "name": who.split("@")[0]}},
                    "subject": "Rates", "bodyPreview": "<p>see&nbsp;below</p>", "receivedDateTime": at, "webLink": "https://outlook/x", **over}
        inbox = [m("1", "A", "ana@client.example", "2027-01-15T08:00:00Z"), m("2", "A", "ana@client.example", "2027-01-15T10:00:00Z"),
                 m("3", "B", "noreply@x.example", "2027-01-15T10:00:00Z"), m("4", "C", "bo@x.example", "2027-01-15T10:00:00Z", inferenceClassification="other"),
                 m("5", "D", "me@globex.example", "2027-01-15T10:00:00Z"), m("6", "E", "cy@x.example", "2026-11-01T10:00:00Z")]
        sent = [{"conversationId": "A", "sentDateTime": "2027-01-15T09:00:00Z"}]
        convs, msgs = desk.outlook_heard(inbox, sent, "me@globex.example", T0)
        self.assertEqual([(x["id"], x["conv"], x["text"]) for x in msgs], [("outlook:1", "outlook:A", "see below"), ("outlook:2", "outlook:A", "see below")])
        self.assertEqual(convs["outlook:A"]["mine"], desk.graph_time("2027-01-15T09:00:00Z"))

    def test_gmail_messages(self):
        t = thread(msg("Ana Ruiz <ana@client.example>", at=1000, snippet="one"), msg(ME, labels=("SENT",), at=2000),
                   msg("News <news@shop.example>", at=2500, **{"List-Unsubscribe": "<x>"}), msg("Ana Ruiz <ana@client.example>", at=3000, snippet="two"))
        for i, m in enumerate(t["messages"]):
            m["id"] = f"m{i}"
        conv, msgs = desk.gmail_heard(ME, t)
        self.assertEqual([(x["id"], x["who"], x["text"]) for x in msgs], [(f"gmail:{ME}:m0", "Ana Ruiz", "one"), (f"gmail:{ME}:m3", "Ana Ruiz", "two")])
        self.assertEqual((conv["mine"], conv["title"]), (2000, "Hello"))


class History(WithState):
    CONV = {"source": "WhatsApp", "account": "WhatsApp", "org": "acme", "title": "Dana", "link": "https://wa/x"}

    def heard(self, *msgs, mine=0, conv="wa:1", **meta):
        return {"convs": {conv: {**self.CONV, **meta, "mine": mine}},
                "msgs": [{"id": i, "conv": conv, "who": "Dana", "at": at, "text": f"about GLX-1201 {i}"} for i, at in msgs]}

    def test_every_message_with_its_state(self):
        ok = [{"name": "WhatsApp", "ok": True}]
        got = desk.update_history(self.heard(("a", NOW - 4000), ("b", NOW - 3000), ("c", NOW - 1000), mine=NOW - 2000),
                                  [{"id": "wa:1"}], {"wa:1": NOW - 3500}, ok, NOW, {"GLX-1201"}, {"wa:1": "GLX-1"})
        self.assertEqual([(m["id"], m["state"]) for m in got], [("c", "waiting"), ("b", "answered"), ("a", "done")])
        self.assertEqual(got[0]["tickets"], ["GLX-1201"])
        h = desk.read_history()
        self.assertEqual((h[0]["id"], h[0]["title"], h[0]["link"], h[0]["source"]), ("c", "Dana", "https://wa/x", "WhatsApp"))
        # Next sweep: nothing new read, she answered (mine moves), the done mark was forgotten by the sweep: kept here.
        got = desk.update_history({"convs": {"wa:1": {**self.CONV, "mine": NOW - 500}}, "msgs": []}, [], {}, ok, NOW)
        self.assertEqual([(m["id"], m["state"]) for m in got], [("c", "answered"), ("b", "answered"), ("a", "done")])
        path = os.path.join(os.environ["HERDR_DESK_STATE"], "history.json")
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_failed_source_keeps_states_and_ids_dedupe(self):
        desk.update_history(self.heard(("a", NOW - 1000)), [{"id": "wa:1"}], {}, [{"name": "WhatsApp", "ok": True}], NOW)
        got = desk.update_history(self.heard(("a", NOW - 1000)), [], {}, [{"name": "WhatsApp", "ok": False}], NOW)
        self.assertEqual([(m["id"], m["state"]) for m in got], [("a", "waiting")])
        got = desk.update_history(self.heard(("a", NOW - 1000)), [], {}, [{"name": "WhatsApp", "ok": True}], NOW)
        self.assertEqual([(m["id"], m["state"]) for m in got], [("a", "")])

    def test_keeping_limits_hide_and_old_files(self):
        path = os.path.join(desk.state_dir(), "history.json")
        with open(path, "w") as f:
            json.dump([{"id": "wa:1", "at": NOW}], f)  # v1: one entry a conversation
        self.assertEqual(desk.read_history(), [])
        desk.update_history(self.heard(("a", NOW - 1000), ("b", NOW - 2000)), [], {}, [], NOW)
        desk.update_history(self.heard(("z", NOW - 10), conv="wa:2"), [], {}, [], NOW)
        later = NOW + desk.HISTORY_DAYS * 86400000 - 1500
        with mock.patch.object(desk, "HISTORY_MAX", 2):
            got = desk.update_history({"convs": {}, "msgs": []}, [], {}, [], later)
        self.assertEqual([m["id"] for m in got], ["z", "a"])  # b is older than HISTORY_DAYS
        got = desk.update_history({"convs": {}, "msgs": []}, [], {}, [], later, hide=["wa:2"])
        self.assertEqual([m["id"] for m in got], ["a"])
        # A hidden sender (a digest bot) is left out of a group; the rest of the group stays.
        group = self.heard(("digest", later - 10), ("dana", later - 5), conv="wa:g")
        group["msgs"][0]["sender"], group["msgs"][1]["sender"] = "wa:digest@c.us", "wa:dana@c.us"  # scrub:allow (a made-up WhatsApp id)
        got = desk.update_history(group, [], {}, [], later, hide=["wa:digest@c.us"])  # scrub:allow (a made-up WhatsApp id)
        self.assertEqual([m["id"] for m in got], ["dana", "a"])
        self.assertNotIn("sender", got[0])
        with open(path) as f:
            self.assertEqual(sorted(json.load(f)["convs"]), ["wa:1", "wa:g"])  # wa:2 (hidden) is gone

    def test_command(self):
        desk.update_history(self.heard(("a", NOW)), [], {}, [], NOW)
        buf = io.StringIO()
        with redirect_stdout(buf):
            desk.main(["history"])
        out = json.loads(buf.getvalue())
        self.assertEqual((out["ok"], [h["id"] for h in out["items"]], out["items"][0]["title"]), (True, ["a"], "Dana"))

    def test_source_names(self):
        self.assertEqual(desk.source_name({"source": "Gmail", "account": "a@b.example"}), "Gmail a@b.example")
        self.assertEqual(desk.source_name({"source": "Teams"}), "Globex Outlook + Teams")
        self.assertEqual(desk.source_name({"source": "WhatsApp"}), "WhatsApp")


class Settings(WithState):
    """The config (examples/desk.json) decides workspaces, where keys live and which sources are read."""

    def write(self, rel, text):
        path = os.path.join(self.dir.name, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            f.write(text if isinstance(text, str) else json.dumps(text))
        return path

    def use(self, cfg):
        self.enterContext(mock.patch.dict(os.environ, {"HERDR_DESK_CONFIG": self.write("cfg.json", cfg)}))

    def test_workspaces_in_order_with_labels(self):
        self.assertEqual(desk.org_names(), ("acme", "globex", "initech"))
        self.assertEqual(desk.org_labels(), {"acme": "Acme", "globex": "Globex", "initech": "Initech"})
        self.assertEqual((desk.default_org(), desk.me()), ("acme", "Robin"))

    def test_account_goes_by_domain_else_default(self):
        self.assertEqual(desk.org_for_account("robin@globex.example"), "globex")
        self.assertEqual(desk.org_for_account("robin@mail.initech.example"), "initech")  # a sub-domain
        self.assertEqual(desk.org_for_account("robin@notglobex.example"), "acme")  # not a sub-domain
        self.assertEqual(desk.org_for_account("me@gmail.example"), "acme")

    def test_group_goes_by_a_word_in_its_name(self):
        self.assertEqual(desk.org_for_name("Globex dev chat"), "globex")
        self.assertEqual(desk.org_for_name("Family"), "acme")
        self.assertEqual(desk.wa_conv({"chat_id": "1@g.us", "chat_type": "group", "chat_name": "INITECH ops"})["org"], "initech")  # scrub:allow (a made-up WhatsApp id)
        self.assertEqual(desk.wa_conv({"chat_id": "1@g.us", "chat_type": "user", "chat_name": "Initech Ana"})["org"], "acme")  # scrub:allow (a made-up WhatsApp id)

    def test_default_workspace_is_the_first_when_unset(self):
        self.use({"workspaces": {"zeta": {}, "acme": {}}})
        self.assertEqual(desk.default_org(), "zeta")
        self.assertEqual(desk.org_label("zeta"), "Zeta")

    def test_linear_key_from_the_named_file_or_the_default_place(self):
        self.write(".config/herdr-desk/linear/globex", "lin_api_globex\n")
        self.assertEqual(desk.linear_key("globex"), "lin_api_globex")
        self.assertIsNone(desk.linear_key("acme"))  # no file yet
        self.assertIsNone(desk.linear_key("umbrella"))  # not a workspace
        self.use({"workspaces": {"w": {}}})
        self.write(".config/herdr-desk/linear/w", "k2")
        self.assertEqual(desk.linear_key("w"), "k2")

    def test_whatsapp_key_from_a_file_or_an_mcp_config(self):
        self.write(".claude/mcp.json", {"mcpServers": {"periskope-whatsapp": {"env": {"PERISKOPE_API_KEY": "K", "PERISKOPE_PHONE_ID": "P"}}}})
        self.assertEqual(desk.periskope(), ("K", "P"))
        self.write("wa-key", "K2\n")
        self.use({"whatsapp": {"key_file": "~/wa-key", "phone_id": "P2"}})
        self.assertEqual(desk.periskope(), ("K2", "P2"))

    def test_microsoft_command_and_place(self):
        self.write(".claude.json", {"mcpServers": {"ms365": {"command": "npx", "args": ["-y", "ms-365"]}}})
        self.assertEqual(desk.ms365_argv(), ["npx", "-y", "ms-365"])
        self.assertEqual((desk.ms_place(), desk.ms_source()), (("globex", "Globex"), "Globex Outlook + Teams"))
        self.use({"workspaces": {"a": {"label": "A"}}, "microsoft": {"command": ["ms", 1]}})
        self.assertEqual(desk.ms365_argv(), ["ms", "1"])
        self.assertEqual(desk.ms_place(), ("a", "A"))
        it = desk.teams_items([{"id": "c", "chatType": "oneOnOne", "lastMessagePreview": {
            "createdDateTime": "2026-01-01T00:00:00Z", "from": {"user": {"id": "x", "displayName": "Ana"}}, "body": {"content": "hi"}}}],
            "me", desk.graph_time("2026-01-02T00:00:00Z"))
        self.assertEqual((it[0]["account"], it[0]["org"]), ("A Teams", "a"))

    def test_gmail_reads_only_the_named_folder(self):
        self.write(".config/herdr-desk/google/robin@acme.example.json", "{}")  # scrub:allow (a made-up sign-in file name)
        self.write(".config/herdr-desk/google/notes.json", "{}")
        self.assertEqual([a for a, _ in desk.gmail_accounts()], ["robin@acme.example"])
        self.use({})
        self.assertEqual(desk.gmail_accounts(), [])

    def test_a_source_the_config_does_not_name_is_not_read(self):
        self.use({"workspaces": {"a": {}}})
        with mock.patch.object(desk, "fetch_whatsapp") as wa, mock.patch.object(desk, "fetch_microsoft") as ms, \
             mock.patch.object(desk, "terminal_or_none", return_value=[]), mock.patch.object(desk, "session_tickets", return_value={}):
            out = desk.sweep()
        wa.assert_not_called()
        ms.assert_not_called()
        self.assertEqual(out["sources"], [{"name": "Linear A", "ok": False, "note": "needs your Linear key"}])
        self.assertEqual((out["orgs"], out["labels"], out["teams_opener"]), ({"a": False}, {"a": "A"}, None))

    def test_sweep_reports_the_teams_opener_in_the_home_folder(self):
        with mock.patch.object(desk, "fetch_tape", return_value=[]), mock.patch.object(desk, "fetch_gmail", return_value=[]), \
             mock.patch.object(desk, "fetch_whatsapp", return_value=[]) as wa, mock.patch.object(desk, "fetch_microsoft", return_value=[]) as ms, \
             mock.patch.object(desk, "terminal_or_none", return_value=[]), mock.patch.object(desk, "session_tickets", return_value={}):
            out = desk.sweep()
        wa.assert_called_once()
        ms.assert_called_once()
        self.assertEqual(out["teams_opener"], os.path.join(self.dir.name, ".local", "bin", "teams-globex"))
