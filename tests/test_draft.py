"""Tests for mods/desk-home/draft.py (Draft ticket, written by Claude). Run: python3 -m unittest discover -s test"""
import base64
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "mods", "desk-home"))
# The synthetic config (examples/desk.json), never the real one in your home folder.
os.environ["HERDR_DESK_CONFIG"] = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "examples", "desk.json")
import desk  # noqa: E402
import draft  # noqa: E402

PNG = b"\x89PNG\r\n\x1a\n" + b"x" * 100
PDF = b"%PDF-1.4 tiny"


def b64u(data):
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def docx(*paragraphs):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        body = "".join(f"<w:p><w:r><w:t>{p}</w:t></w:r></w:p>" for p in paragraphs)
        z.writestr("word/document.xml", f'<?xml version="1.0"?><w:document><w:body>{body}</w:body></w:document>')
    return buf.getvalue()


ASSESSMENT = {"title": "Send Ana the November invoice", "asker": "Ana Ruiz (Client Co)", "ask": "Ana wants the invoice by Friday.",
              "background": "Ana's team closes the month on Friday.", "next_steps": ["Find the invoice.", "Send it to Ana."],
              "done_when": "Ana has the invoice.", "org": "acme", "related_ticket": None, "related_why": ""}


class Quoted(unittest.TestCase):
    def test_cuts_history(self):
        self.assertEqual(draft.cut_quoted("Yes, Friday works.\n\nOn Mon, Dec 1, 2026 at 9:00 AM Ana <a@x.example> wrote:\n> can you?"), "Yes, Friday works.")
        self.assertEqual(draft.cut_quoted("Sure\n\nOn Mon, Dec 1, 2026 at 9:00 AM Ana Ruiz <a@x.example>\nwrote:\n> hi"), "Sure")
        self.assertEqual(draft.cut_quoted("Done.\n________________________________\nFrom: Ana\nSent: Monday"), "Done.")
        self.assertEqual(draft.cut_quoted("Ok\r\n-----Original Message-----\r\nFrom: x"), "Ok")
        self.assertEqual(draft.cut_quoted("Top\n> quoted line\nmore"), "Top\nmore")

    def test_forward_kept(self):
        text = "FYI\n---------- Forwarded message ---------\nFrom: Bob\nThe facts"
        self.assertEqual(draft.cut_quoted(text), text)


class Files(unittest.TestCase):
    def keep(self, name, mime, data, files=None, notes=None):
        files, notes = files if files is not None else [], notes if notes is not None else []
        draft.keep_file(files, notes, name, mime, data, "Ana")
        return files, notes

    def test_picture_pdf_text_word(self):
        f, n = self.keep("a.png", "image/png", PNG)
        self.assertEqual((f[0]["kind"], f[0]["mime"], f[0]["who"], n), ("image", "image/png", "Ana", []))
        self.assertEqual(self.keep("x.pdf", "application/pdf", PDF)[0][0]["kind"], "pdf")
        self.assertEqual(self.keep("notes.txt", "text/plain", "héllo".encode())[0][0]["text"], "héllo")
        f, _ = self.keep("plan.docx", "application/octet-stream", docx("First line", "Second &amp; last"))
        self.assertEqual((f[0]["kind"], f[0]["text"]), ("text", "First line\nSecond & last"))

    def test_type_from_name_when_generic(self):
        self.assertEqual(draft.mime_of("photo.JPG", "application/octet-stream"), "image/jpeg")
        self.assertEqual(draft.mime_of("x.pdf", ""), "application/pdf")
        self.assertEqual(draft.mime_of("x.bin", "image/png; name=x"), "image/png")

    def test_unreadable_files_are_named_in_notes(self):
        f, n = self.keep("sheet.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", b"PK..")
        self.assertEqual(f, [])
        self.assertIn("sheet.xlsx: not read", n[0])
        self.assertIn("empty", self.keep("e.png", "image/png", b"")[1][0])
        self.assertIn("Word file", self.keep("bad.docx", "", b"not a zip")[1][0])
        self.assertIn("too large", self.keep("big.pdf", "application/pdf", b"x" * (draft.PDF_MAX + 1))[1][0])

    def test_at_most_max_files(self):
        files, notes = [], []
        for i in range(draft.MAX_FILES + 2):
            draft.keep_file(files, notes, f"{i}.png", "image/png", PNG)
        self.assertEqual(len(files), draft.MAX_FILES)
        self.assertEqual(len(notes), 2)

    def test_big_or_odd_pictures_are_shrunk_or_named(self):
        with mock.patch.object(draft, "shrink", return_value=b"jpeg-bytes"):
            f, n = self.keep("huge.png", "image/png", b"x" * (draft.IMAGE_MAX + 1))
            self.assertEqual((f[0]["mime"], f[0]["data"], n), ("image/jpeg", b"jpeg-bytes", []))
            self.assertEqual(self.keep("photo.heic", "image/heic", b"heic")[0][0]["mime"], "image/jpeg")
        with mock.patch.object(draft, "shrink", return_value=None):
            f, n = self.keep("photo.heic", "image/heic", b"heic")
            self.assertEqual(f, [])
            self.assertIn("could not be made readable", n[0])

    def test_shrink_with_imagemagick(self):
        if not draft.shutil.which("magick"):
            self.skipTest("ImageMagick is not installed")
        r = subprocess.run(["magick", "-size", "2000x1000", "xc:#336699", "png:-"], capture_output=True, check=True)
        out = draft.shrink(r.stdout)
        self.assertTrue(out.startswith(b"\xff\xd8"))  # a JPEG
        size = subprocess.run(["magick", "identify", "-format", "%w %h", "jpg:-"], input=out, capture_output=True, check=True).stdout
        self.assertEqual(size, b"1568 784")


class GmailBody(unittest.TestCase):
    def test_text_and_attachments(self):
        payload = {"mimeType": "multipart/mixed", "parts": [
            {"mimeType": "multipart/alternative", "parts": [
                {"mimeType": "text/plain", "body": {"data": b64u(b"Hello Robin")}},
                {"mimeType": "text/html", "body": {"data": b64u(b"<p>Hello <b>Robin</b></p>")}}]},
            {"mimeType": "application/pdf", "filename": "invoice.pdf", "body": {"attachmentId": "A1", "size": 10}},
            {"mimeType": "image/png", "filename": "", "headers": [{"name": "Content-ID", "value": "<img1>"}], "body": {"attachmentId": "A2"}},
            {"mimeType": "text/plain", "filename": "notes.txt", "body": {"data": b64u(b"a note")}}]}
        text, atts = draft.gmail_body(payload)
        self.assertEqual(text, "Hello Robin")
        self.assertEqual([(a["name"], a["id"]) for a in atts], [("invoice.pdf", "A1"), ("picture.png", "A2"), ("notes.txt", None)])

    def test_html_only(self):
        text, atts = draft.gmail_body({"mimeType": "text/html", "body": {"data": b64u(b"<div>Hi&nbsp;there</div>")}})
        self.assertEqual((text, atts), ("Hi there", []))


class Prompt(unittest.TestCase):
    ITEM = {"id": "gmail:me@x.example:T1", "source": "Gmail", "account": "me@x.example", "org": "acme", "who": "Ana Ruiz",
            "title": "Invoice", "text": "can you send it?", "at": 1_800_000_000_000, "link": "https://mail.google.com/x"}

    def test_content_blocks(self):
        msgs = [{"who": "Ana Ruiz", "at": 1_800_000_000_000, "text": "Send the invoice?", "mine": False},
                {"who": "Robin", "at": 0, "text": "", "mine": True}]
        files = [{"name": "a.png", "who": "Ana Ruiz", "kind": "image", "mime": "image/png", "data": PNG},
                 {"name": "x.pdf", "who": "", "kind": "pdf", "mime": "application/pdf", "data": PDF},
                 {"name": "n.txt", "who": "", "kind": "text", "mime": "text/plain", "text": "note"}]
        tape = [{"id": "ACM-1", "org": "acme", "state": "Todo", "title": "Bill Ana"}]
        c = draft.build_content(self.ITEM, msgs, files, ["sheet.xlsx: not read"], tape)
        head = c[0]["text"]
        self.assertIn("Ana Ruiz: Send the invoice?", head)
        self.assertIn("Robin: (no text)", head)  # no time when it is unknown
        self.assertIn("1. a.png (from Ana Ruiz); 2. x.pdf; 3. n.txt", head)
        self.assertIn("Not read: sheet.xlsx: not read", head)
        self.assertIn("ACM-1 · acme · Todo · Bill Ana", head)
        self.assertEqual([b["type"] for b in c[1:]], ["text", "image", "text", "document", "text", "text"])
        self.assertEqual(base64.b64decode(c[2]["source"]["data"]), PNG)
        self.assertEqual(c[4]["source"]["media_type"], "application/pdf")
        self.assertEqual(c[6]["text"], "note")

    def test_a_picked_message_is_named(self):
        head = draft.build_content({**self.ITEM, "picked": 1_800_000_000_000}, [], [], [], [])[0]["text"]
        self.assertIn(f"Robin picked this message from it: Ana Ruiz ({draft.stamp(1_800_000_000_000)}): can you send it?", head)
        self.assertNotIn("picked", draft.build_content(self.ITEM, [], [], [], [])[0]["text"])

    def test_nothing_read_falls_back_to_the_item(self):
        head = draft.build_content(self.ITEM, [], [], [], [])[0]["text"]
        self.assertIn("Ana Ruiz: can you send it?", head)
        self.assertIn("(none known)", head)

    def test_long_conversations_keep_the_newest(self):
        msgs = [{"who": f"P{i}", "at": 0, "text": "x" * 5000, "mine": False} for i in range(20)]
        text = draft.conversation_text(msgs)
        self.assertTrue(text.startswith("[older messages left out]"))
        self.assertIn("P19:", text)
        self.assertNotIn("P0:", text)
        self.assertLess(len(text), draft.MAX_TEXT + 6000)

    def test_description_and_related(self):
        d = draft.description(ASSESSMENT, self.ITEM)
        self.assertTrue(d.startswith("**Who asks:** Ana Ruiz (Client Co) · Gmail, "))
        self.assertIn("**Next steps**\n- Find the invoice.\n- Send it to Ana.", d)
        self.assertIn("**Done when:** Ana has the invoice.", d)
        self.assertTrue(d.endswith("Source: https://mail.google.com/x"))
        tape = [{"id": "ACM-7", "title": "Invoices", "url": "u", "org": "acme"}]
        self.assertEqual(draft.related_ticket({**ASSESSMENT, "related_ticket": "acm-7", "related_why": "Same invoice"}, tape),
                         {"id": "ACM-7", "title": "Invoices", "url": "u", "org": "acme", "why": "Same invoice"})
        self.assertIsNone(draft.related_ticket({**ASSESSMENT, "related_ticket": "ACM-99"}, tape))  # not on the tape
        self.assertIsNone(draft.related_ticket(ASSESSMENT, tape))


def result_line(**over):
    return json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "{}", "structured_output": ASSESSMENT, **over})


class Claude(unittest.TestCase):
    def test_parse_result(self):
        out = "\n".join(['{"type":"system"}', "not json", result_line()])
        self.assertEqual(draft.parse_result(out), ASSESSMENT)
        with self.assertRaisesRegex(RuntimeError, "no answer"):
            draft.parse_result('{"type":"assistant"}')
        with self.assertRaisesRegex(RuntimeError, "Not logged in"):
            draft.parse_result(result_line(is_error=True, subtype="error", result="Not logged in"))
        with self.assertRaisesRegex(RuntimeError, "not in the asked shape"):
            draft.parse_result(result_line(structured_output={"title": "x"}))

    def test_run_has_no_tools_settings_or_saved_session(self):
        seen = {}

        def run(argv, **kw):
            seen.update(argv=argv, **kw)
            self.assertTrue(os.path.isdir(kw["cwd"]))
            return subprocess.CompletedProcess(argv, 0, result_line() + "\n", "")

        self.assertEqual(draft.ask_claude([{"type": "text", "text": "hi"}], run=run), ASSESSMENT)
        argv = seen["argv"]
        for flag, value in (("--tools", ""), ("--setting-sources", ""), ("--mcp-config", '{"mcpServers":{}}'), ("--model", draft.MODEL)):
            self.assertEqual(argv[argv.index(flag) + 1], value)
        for flag in ("-p", "--strict-mcp-config", "--no-session-persistence", "--disable-slash-commands"):
            self.assertIn(flag, argv)
        self.assertEqual(json.loads(argv[argv.index("--json-schema") + 1]), draft.ticket_schema())
        self.assertEqual(draft.ticket_schema()["properties"]["org"]["enum"], ["acme", "globex", "initech"])
        sent = json.loads(seen["input"])
        self.assertEqual(sent["message"]["content"], [{"type": "text", "text": "hi"}])
        self.assertFalse(os.path.exists(seen["cwd"]))  # the empty work folder is gone

    def test_run_failures(self):
        def timeout(argv, **kw):
            raise subprocess.TimeoutExpired(argv, 1)

        def missing(argv, **kw):
            raise FileNotFoundError(argv[0])

        def crash(argv, **kw):
            return subprocess.CompletedProcess(argv, 1, "", "boom\nError: credit gone\n")

        with self.assertRaisesRegex(RuntimeError, "longer than 240 seconds"):
            draft.ask_claude([], run=timeout)
        with self.assertRaisesRegex(RuntimeError, "not installed"):
            draft.ask_claude([], run=missing)
        with self.assertRaisesRegex(RuntimeError, "credit gone"):
            draft.ask_claude([], run=crash)


class FakeMcp:
    def __init__(self, answers):
        self.answers = answers
        self.calls = []

    def tool(self, name, args=None):
        self.calls.append((name, args))
        a = self.answers[name]
        return a(args) if callable(a) else a


def graph_png(args):
    return {"contentType": "image/png", "encoding": "base64", "contentBytes": base64.b64encode(PNG).decode()}


class Microsoft(unittest.TestCase):
    def test_teams_chat(self):
        msgs = [  # newest first, as Graph gives them
            {"id": "m3", "messageType": "message", "createdDateTime": "2026-12-04T10:00:00Z", "from": {"user": {"id": "ME", "displayName": "Robin R"}},
             "body": {"contentType": "html", "content": "<p>On it</p>"}, "attachments": []},
            {"id": "m2", "messageType": "systemEventMessage", "body": {"content": ""}},
            {"id": "m1", "messageType": "message", "createdDateTime": "2026-12-04T09:00:00Z", "from": {"user": {"id": "U2", "displayName": "Sid"}},
             "body": {"contentType": "html", "content": '<p>See <img src="https://graph.microsoft.com/v1.0/chats/C1/messages/m1/hostedContents/H1/$value"></p>'},
             "attachments": [{"contentType": "reference", "name": "Plan.pdf"}, {"contentType": "messageReference"}]},
            {"id": "m0", "messageType": "message", "deletedDateTime": "2026-12-04T08:00:00Z", "from": {"user": {"id": "U2"}}, "body": {}}]
        mcp = FakeMcp({"get-current-user": {"id": "ME"}, "list-chat-messages": {"value": msgs}, "download-bytes": graph_png})
        got, files, notes = draft.teams_conversation({"id": "teams:C1", "source": "Teams"}, mcp)
        self.assertEqual([(m["who"], m["text"], m["mine"]) for m in got], [("Sid", "See [shared file: Plan.pdf]", False), ("Robin", "On it", True)])
        self.assertEqual([(f["name"], f["kind"]) for f in files], [("picture 1 (from Sid)", "image")])
        self.assertIn(("download-bytes", {"target": "/chats/C1/messages/m1/hostedContents/H1/$value"}), mcp.calls)
        self.assertEqual(notes, ["Plan.pdf: a shared file (OneDrive or SharePoint), not read"])

    def test_outlook_conversation(self):
        listed = {"value": [
            {"id": "B", "receivedDateTime": "2026-12-02T10:00:00Z", "hasAttachments": True},
            {"id": "A", "receivedDateTime": "2026-12-01T10:00:00Z", "hasAttachments": False},
            {"id": "D", "isDraft": True}]}
        texts = [{"id": "A", "from": "Ana Ruiz <ana@client.example>", "text": "Can you send it?"},
                 {"id": "B", "from": "Robin <me@globex.example>", "text": "Here it is"}]
        atts = {"value": [{"id": "X1", "name": "invoice.pdf", "contentType": "application/octet-stream"},
                          {"id": "X2", "name": "Fwd", "@odata.type": "#microsoft.graph.itemAttachment"}]}
        mcp = FakeMcp({"list-mail-messages": listed, "get-current-user": {"mail": "me@globex.example"}, "read-mail-text": texts,
                       "list-mail-attachments": atts,
                       "download-bytes": lambda a: {"contentType": "application/octet-stream", "contentBytes": base64.b64encode(PDF).decode()}})
        got, files, notes = draft.outlook_conversation({"id": "outlook:CONV'1", "source": "Outlook"}, mcp)
        self.assertEqual([(m["who"], m["mine"]) for m in got], [("Ana Ruiz", False), ("Robin", True)])
        self.assertEqual(mcp.calls[0][1]["filter"], "conversationId eq 'CONV''1'")  # a quote in the id is doubled
        self.assertEqual([(f["name"], f["kind"], f["who"]) for f in files], [("invoice.pdf", "pdf", "Robin")])
        self.assertEqual(notes, ["Fwd: an attached mail or link, not read"])
        self.assertIn(("download-bytes", {"target": "/me/messages/B/attachments/X1/$value"}), mcp.calls)

    def test_a_failed_download_is_a_note(self):
        def broken(args):
            raise RuntimeError("Graph said no")
        msgs = [{"id": "m1", "messageType": "message", "createdDateTime": "2026-12-04T09:00:00Z", "from": {"user": {"id": "U2", "displayName": "Sid"}},
                 "body": {"contentType": "html", "content": '<img src="x/hostedContents/H1/$value">'}}]
        mcp = FakeMcp({"get-current-user": {"id": "ME"}, "list-chat-messages": {"value": msgs}, "download-bytes": broken})
        got, files, notes = draft.teams_conversation({"id": "teams:C1"}, mcp)
        self.assertEqual((len(got), files), (1, []))
        self.assertIn("could not be downloaded (Graph said no)", notes[0])


class GmailAndWhatsApp(unittest.TestCase):
    def test_gmail_thread(self):
        thread = {"messages": [
            {"id": "M1", "labelIds": ["INBOX"], "internalDate": "1000", "payload": {
                "headers": [{"name": "From", "value": "Ana Ruiz <ana@client.example>"}], "mimeType": "multipart/mixed", "parts": [
                    {"mimeType": "text/plain", "body": {"data": b64u(b"Invoice please")}},
                    {"mimeType": "image/png", "filename": "shot.png", "body": {"attachmentId": "A1"}}]}},
            {"id": "M2", "labelIds": ["SENT"], "internalDate": "2000", "payload": {
                "headers": [{"name": "From", "value": "Me <me@x.example>"}], "mimeType": "text/plain",
                "body": {"data": b64u(b"Sending it\n\nOn Mon Ana wrote:\n> Invoice please")}}}]}

        def http(url, headers=None, data=None, timeout=20):
            self.assertEqual(headers["Authorization"], "Bearer TOKEN")
            if "/threads/T1?format=full" in url:
                return thread
            if url.endswith("/messages/M1/attachments/A1"):
                return {"data": b64u(PNG)}
            raise AssertionError(url)

        with mock.patch.object(desk, "gmail_accounts", return_value=[("me@x.example", "/tok")]), \
                mock.patch.object(desk, "gmail_token", return_value="TOKEN"), mock.patch.object(desk, "http_json", side_effect=http):
            got, files, notes = draft.gmail_conversation({"id": "gmail:me@x.example:T1", "source": "Gmail"})
        self.assertEqual([(m["who"], m["text"], m["mine"]) for m in got], [("Ana Ruiz", "Invoice please", False), ("Robin", "Sending it", True)])
        self.assertEqual([(f["name"], f["data"]) for f in files], [("shot.png", PNG)])
        self.assertEqual(notes, [])

    def test_gmail_without_sign_in(self):
        with mock.patch.object(desk, "gmail_accounts", return_value=[]):
            with self.assertRaisesRegex(RuntimeError, "no Gmail sign-in"):
                draft.gmail_conversation({"id": "gmail:me@x.example:T1"})

    def test_whatsapp_chat(self):
        messages = {"messages": [
            {"timestamp": "2026-12-04T10:00:00+00:00", "from_me": True, "message_type": "chat", "body": "Got it"},
            {"timestamp": "2026-12-04T09:00:00+00:00", "from_me": False, "message_type": "image", "body": "",
             "media": {"path": "https://api.periskope.app/app/media/x", "mimetype": "image/jpeg", "filename": "IMG"}},
            {"timestamp": "2026-12-04T09:05:00+00:00", "from_me": False, "message_type": "ptt", "body": "",
             "media": {"path": "https://api.periskope.app/app/media/y", "mimetype": "audio/ogg"}},
            {"timestamp": "2026-12-04T09:06:00+00:00", "from_me": False, "message_type": "e2e_notification", "body": ""},
            {"timestamp": "2026-12-04T08:00:00+00:00", "from_me": False, "message_type": "chat", "body": "Look at this"}]}
        fetched = []

        def fetch(url, headers):
            fetched.append(url)
            return b"\xff\xd8jpeg"

        with mock.patch.object(desk, "periskope", return_value=("KEY", "PHONE")), \
                mock.patch.object(desk, "http_json", return_value=messages) as http:
            got, files, notes = draft.whatsapp_conversation({"id": "wa:15550001111@c.us", "who": "Dana"}, fetch=fetch)  # scrub:allow (a made-up WhatsApp id)
        self.assertIn("/v1/chats/15550001111%40c.us/messages?limit=", http.call_args[0][0])
        self.assertEqual([(m["who"], m["text"]) for m in got],
                         [("Dana", "Look at this"), ("Dana", "[image]"), ("Dana", "[a voice note]"), ("Robin", "Got it")])
        self.assertEqual([(f["name"], f["mime"]) for f in files], [("IMG.jpg", "image/jpeg")])
        self.assertEqual(fetched, ["https://api.periskope.app/app/media/x"])  # the voice note is not fetched
        self.assertEqual(notes, ["a voice note from Dana: not read"])

    def test_media_key_goes_only_to_periskope(self):
        sent = []

        class Resp(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def urlopen(req, timeout=None):
            sent.append((req.full_url, req.get_header("Authorization")))
            return Resp(b"data")

        with mock.patch.object(draft.urllib.request, "urlopen", side_effect=urlopen):
            draft.media_bytes("https://api.periskope.app/app/media/x", {"Authorization": "Bearer K"})
            draft.media_bytes("https://cdn.example.com/x", {"Authorization": "Bearer K"})
        self.assertEqual(sent, [("https://api.periskope.app/app/media/x", "Bearer K"), ("https://cdn.example.com/x", None)])


class Command(unittest.TestCase):
    ITEM = {"id": "teams:C1", "source": "Teams", "org": "globex", "who": "Sid", "title": "CRM", "text": "hi", "at": 0, "link": "L"}

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = mock.patch.dict(os.environ, {"HERDR_DESK_STATE": self.tmp.name})
        self.env.start()
        with open(os.path.join(self.tmp.name, "desk.json"), "w") as f:
            json.dump({"tape": [{"id": "GLX-5", "title": "CRM alpha", "url": "u", "org": "globex", "state": "Todo"}]}, f)

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def read(self, item):
        return [{"who": "Sid", "at": 0, "text": "Northwind please", "mine": False}], [], ["Plan.pdf: not read"]

    def test_draft(self):
        seen = {}

        def ask(content):
            seen["content"] = content
            return {**ASSESSMENT, "org": "globex", "related_ticket": "GLX-5", "related_why": "Same CRM work"}

        out = draft.draft(self.ITEM, ask=ask, read=self.read)
        self.assertEqual((out["ok"], out["title"], out["org"]), (True, ASSESSMENT["title"], "globex"))
        self.assertEqual(out["related"]["id"], "GLX-5")
        self.assertEqual(out["read"], {"messages": 1, "files": []})
        self.assertEqual(out["notes"], ["Plan.pdf: not read"])
        self.assertIn("GLX-5 · globex · Todo · CRM alpha", seen["content"][0]["text"])

    def test_bad_workspace_keeps_the_account_one(self):
        out = draft.draft(self.ITEM, ask=lambda c: {**ASSESSMENT, "org": "umbrella"}, read=self.read)
        self.assertEqual(out["org"], "globex")

    def test_unreadable_conversation_still_drafts_from_the_item(self):
        def broken(item):
            raise RuntimeError("signed out")

        seen = {}
        out = draft.draft(self.ITEM, ask=lambda c: seen.setdefault("c", c) and ASSESSMENT, read=broken)
        self.assertTrue(out["ok"])
        self.assertEqual(out["notes"], ["the conversation could not be read (signed out)"])
        self.assertIn("Sid: hi", seen["c"][0]["text"])

    def test_dry_run_asks_nothing(self):
        out = draft.draft(self.ITEM, dry_run=True, ask=lambda c: self.fail("asked Claude"), read=self.read)
        self.assertEqual((out["dry_run"], out["read"]["messages"], out["file_kinds"]), (True, 1, []))

    def test_main_reports_errors_as_json(self):
        for argv in (["--item", "not json"], ["--item", "{}"], ["--item", json.dumps({"id": "x", "source": "Fax"})]):
            buf = io.StringIO()
            with mock.patch.object(sys, "stdout", buf), mock.patch.object(draft, "ask_claude", side_effect=RuntimeError("no network in tests")):
                draft.main(argv)
            out = json.loads(buf.getvalue())
            self.assertFalse(out["ok"])
            self.assertTrue(out["error"])

    def test_unknown_source(self):
        with self.assertRaisesRegex(ValueError, "cannot read Fax"):
            draft.conversation({"id": "x", "source": "Fax"})


class Link(unittest.TestCase):
    def test_link_item_to_a_ticket(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, {"HERDR_DESK_STATE": tmp}):
            self.assertEqual(desk.link_item("teams:C1", "GLX-5"), {"ok": True, "id": "GLX-5"})
            self.assertEqual(desk.load_state()["links"], {"teams:C1": "GLX-5"})
            with self.assertRaisesRegex(ValueError, "not a ticket id"):
                desk.link_item("teams:C1", "glx 5")
            buf = io.StringIO()
            with mock.patch.object(sys, "stdout", buf):
                desk.main(["link", "wa:1", "ACM-9"])
            self.assertEqual(json.loads(buf.getvalue()), {"ok": True, "id": "ACM-9"})


if __name__ == "__main__":
    unittest.main()
