"""MicrosoftMailService (Outlook over Microsoft Graph) and the factory's microsoft branch.

httpx.request is faked: each test checks the verb, URL and body Graph gets, and how
the Gmail-style queries callers pass become $filter / $search.
"""

import base64
import importlib.util
import os
import sys
import types
from email.message import EmailMessage as MimeMessage

import httpx
import pytest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))


def _load_real(name: str, filename: str):
    spec = importlib.util.spec_from_file_location(name, os.path.join(_ROOT, "email_shared", filename))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


if "jarvis_log_client" not in sys.modules:  # the node's logger takes keyword fields; stdlib's doesn't
    _log = types.ModuleType("jarvis_log_client")
    _log.JarvisLogger = lambda **kw: types.SimpleNamespace(**{n: (lambda *a, **k: None) for n in ("debug", "info", "warning", "error")})
    sys.modules["jarvis_log_client"] = _log
if "email_shared" not in sys.modules:
    sys.path.insert(0, _ROOT)
    import email_shared  # noqa: F401  the real package, so later test files can import its modules
_load_real("email_shared.email_message", "email_message.py")
ms = _load_real("email_shared.microsoft_mail_service", "microsoft_mail_service.py")
EmailConnectionError = sys.modules["email_shared.email_message"].EmailConnectionError

GRAPH = "https://graph.microsoft.com/v1.0"

ITEM = {
    "id": "AAMk-1",
    "conversationId": "conv-1",
    "subject": "Lunch?",
    "from": {"emailAddress": {"name": "Dana W", "address": "dana@example.com"}},
    "toRecipients": [{"emailAddress": {"name": "Me", "address": "me@example.com"}}],
    "ccRecipients": [{"emailAddress": {"address": "cc@example.com"}}],
    "receivedDateTime": "2026-12-27T10:00:00Z",
    "isRead": False,
    "bodyPreview": "Are you free\r\n tomorrow?",
    "internetMessageHeaders": [
        {"name": "List-Unsubscribe", "value": "<https://x.example/u>, <mailto:u@x.example?subject=u>"},
        {"name": "List-Unsubscribe-Post", "value": "List-Unsubscribe=One-Click"},
        {"name": "Precedence", "value": "bulk"},
    ],
}


class FakeGraph:
    """Records calls; answers from a queue of (status, json-or-bytes)."""

    def __init__(self, monkeypatch, *responses):
        self.calls: list[dict] = []
        self.responses = list(responses) or [(200, {})]
        monkeypatch.setattr(ms.httpx, "request", self)

    def __call__(self, method, url, headers=None, **kwargs):
        self.calls.append({"method": method, "url": url, "headers": headers, **kwargs})
        status, body = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        req = httpx.Request(method, url)
        if isinstance(body, bytes):
            return httpx.Response(status, content=body, request=req)
        return httpx.Response(status, json=body, request=req)


@pytest.fixture
def svc():
    return ms.MicrosoftMailService("tok")


def test_scopes_are_only_the_mail_scopes():
    assert ms.SCOPES == ["Mail.ReadWrite", "Mail.Send"]


def test_unread_inbox_is_a_filter_ordered_newest_first(monkeypatch, svc):
    g = FakeGraph(monkeypatch, (200, {"value": [ITEM]}))
    [m] = svc.search("is:unread in:inbox", max_results=5)
    c = g.calls[0]
    assert (c["method"], c["url"]) == ("GET", f"{GRAPH}/me/mailFolders/inbox/messages")
    assert c["params"]["$filter"] == "receivedDateTime ge 1900-01-01T00:00:00Z and isRead eq false"
    assert c["params"]["$orderby"] == "receivedDateTime desc"
    assert c["params"]["$top"] == "5"
    assert c["headers"]["Authorization"] == "Bearer tok"
    assert 'IdType="ImmutableId"' in c["headers"]["Prefer"]
    assert (m.id, m.thread_id, m.sender, m.sender_name) == ("AAMk-1", "conv-1", "Dana W <dana@example.com>", "Dana W")
    assert (m.subject, m.is_unread, m.snippet) == ("Lunch?", True, "Are you free tomorrow?")
    assert (m.to, m.cc) == ("Me <me@example.com>", "cc@example.com")
    assert m.date.isoformat() == "2026-12-27T10:00:00+00:00"
    assert (m.unsubscribe_url, m.unsubscribe_mailto, m.unsubscribe_one_click) == ("https://x.example/u", "u@x.example", True)
    assert m.is_promotional


def test_newer_than_leads_the_filter(monkeypatch, svc):
    g = FakeGraph(monkeypatch, (200, {"value": []}))
    svc.search("is:unread in:inbox newer_than:1d", max_results=20)
    f = g.calls[0]["params"]["$filter"]
    assert f.startswith("receivedDateTime ge 20") and f.endswith("Z and isRead eq false")


def test_text_terms_use_search_and_keep_read_state_client_side(monkeypatch, svc):
    read = {**ITEM, "id": "r", "isRead": True}
    g = FakeGraph(monkeypatch, (200, {"value": [read, ITEM]}))
    out = svc.search('from:dana "invoice" is:unread newer_than:7d', max_results=5)
    p = g.calls[0]["params"]
    assert g.calls[0]["url"] == f"{GRAPH}/me/messages"  # no in:inbox: whole mailbox, like Gmail
    assert p["$search"].startswith('"from:dana invoice received>=20') and "$filter" not in p and "$orderby" not in p
    assert [m.id for m in out] == ["AAMk-1"]


def test_search_follows_next_link_until_enough(monkeypatch, svc):
    g = FakeGraph(
        monkeypatch,
        (200, {"value": [ITEM], "@odata.nextLink": f"{GRAPH}/me/messages?$skip=1"}),
        (200, {"value": [{**ITEM, "id": "2"}, {**ITEM, "id": "3"}]}),
    )
    out = svc.search("is:unread", max_results=2)
    assert [m.id for m in out] == ["AAMk-1", "2"]
    assert g.calls[1]["url"] == f"{GRAPH}/me/messages?$skip=1" and g.calls[1]["params"] is None


def test_401_raises_reconnect(monkeypatch, svc):
    FakeGraph(monkeypatch, (401, {}))
    with pytest.raises(RuntimeError, match="Reconnect Microsoft"):
        svc.search("is:unread in:inbox")


def test_transport_failure_is_a_connection_error(monkeypatch, svc):
    def boom(*a, **k):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(ms.httpx, "request", boom)
    with pytest.raises(EmailConnectionError):
        svc.search("is:unread in:inbox")
    with pytest.raises(EmailConnectionError):
        svc.fetch_message("x")


def test_server_error_is_said_not_read_as_no_results(monkeypatch, svc):
    FakeGraph(monkeypatch, (500, {}))
    with pytest.raises(RuntimeError, match="Outlook"):
        svc.search("is:unread in:inbox")


def test_fetch_message_gets_the_text_body(monkeypatch, svc):
    g = FakeGraph(monkeypatch, (200, {**ITEM, "body": {"contentType": "text", "content": "Hi\n\n\n\nthere " * 10}}))
    m = svc.fetch_message("AAMk-1", max_body_chars=20)
    assert g.calls[0]["url"] == f"{GRAPH}/me/messages/AAMk-1"
    assert g.calls[0]["params"]["$select"].endswith(",body")
    assert m.body.startswith("Hi\n\nthere") and m.body.endswith("...") and len(m.body) == 23


def test_fetch_raw_returns_the_mime_bytes(monkeypatch, svc):
    g = FakeGraph(monkeypatch, (200, b"From: a@x\r\n\r\nhi"))
    assert svc.fetch_raw("AAMk-1") == b"From: a@x\r\n\r\nhi"
    assert g.calls[0]["url"] == f"{GRAPH}/me/messages/AAMk-1/$value"


def test_create_draft_posts_base64_mime_without_an_empty_from(monkeypatch, svc):
    g = FakeGraph(monkeypatch, (201, {"id": "draft-1"}))
    msg = MimeMessage()
    msg["To"] = "dana@example.com"
    msg["From"] = ""
    msg["Subject"] = "Re: Lunch?"
    msg.set_content("Yes!")
    assert svc.create_draft(msg, thread_id="conv-1") == {"id": "draft-1", "folder": "Drafts", "status": "draft"}
    c = g.calls[0]
    assert (c["method"], c["url"], c["headers"]["Content-Type"]) == ("POST", f"{GRAPH}/me/messages", "text/plain")
    mime = base64.b64decode(c["content"])
    assert b"Subject: Re: Lunch?" in mime and b"From:" not in mime


def test_send_posts_send_mail(monkeypatch, svc):
    g = FakeGraph(monkeypatch, (202, {}))
    assert svc.send("Dana <dana@example.com>, b@x.com", "Hi", "Body")["status"] == "sent"
    c = g.calls[0]
    assert (c["method"], c["url"]) == ("POST", f"{GRAPH}/me/sendMail")
    m = c["json"]["message"]
    assert m["toRecipients"] == [{"emailAddress": {"address": "dana@example.com"}}, {"emailAddress": {"address": "b@x.com"}}]
    assert (m["subject"], m["body"]) == ("Hi", {"contentType": "Text", "content": "Body"})


def test_reply_posts_to_the_message(monkeypatch, svc):
    g = FakeGraph(monkeypatch, (202, {}))
    svc.reply("AAMk-1", "conv-1", "Thanks")
    c = g.calls[0]
    assert (c["method"], c["url"]) == ("POST", f"{GRAPH}/me/messages/AAMk-1/reply")
    assert c["json"] == {"message": {"body": {"contentType": "Text", "content": "Thanks"}}}


@pytest.mark.parametrize("verb,method,suffix,payload", [
    ("archive", "POST", "/move", {"destinationId": "archive"}),
    ("trash", "POST", "/move", {"destinationId": "deleteditems"}),  # a move, never a hard delete
    ("star", "PATCH", "", {"flag": {"flagStatus": "flagged"}}),
    ("unstar", "PATCH", "", {"flag": {"flagStatus": "notFlagged"}}),
    ("mark_read", "PATCH", "", {"isRead": True}),
    ("mark_unread", "PATCH", "", {"isRead": False}),
])
def test_message_verbs(monkeypatch, svc, verb, method, suffix, payload):
    g = FakeGraph(monkeypatch, (200, {}))
    assert getattr(svc, verb)("AAMk-1") is True
    c = g.calls[0]
    assert (c["method"], c["url"], c["json"]) == (method, f"{GRAPH}/me/messages/AAMk-1{suffix}", payload)


def test_failed_verb_is_false(monkeypatch, svc):
    FakeGraph(monkeypatch, (404, {}))
    assert svc.archive("gone") is False


def test_access_token_comes_from_the_shared_microsoft_sign_in(monkeypatch):
    import jarvis_command_sdk
    asked = []
    monkeypatch.setattr(jarvis_command_sdk, "get_access_token", lambda p: asked.append(p) or "ms-tok")
    assert ms.microsoft_access_token() == "ms-tok" and asked == ["microsoft"]


# -- factory ------------------------------------------------------------------

@pytest.fixture
def factory(monkeypatch):
    _load_real("email_shared.google_gmail_service", "google_gmail_service.py")
    _load_real("email_shared.imap_email_service", "imap_email_service.py")
    mod = _load_real("email_shared.email_service_factory", "email_service_factory.py")
    monkeypatch.setattr(mod, "get_email_provider", lambda: "microsoft")
    return mod


def test_factory_builds_the_graph_service_from_the_shared_token(monkeypatch, factory):
    monkeypatch.setattr(factory, "microsoft_access_token", lambda: "ms-tok")
    service = factory.create_email_service()
    assert isinstance(service, factory.MicrosoftMailService) and service.access_token == "ms-tok"


def test_factory_without_a_microsoft_sign_in_is_not_configured(monkeypatch, factory):
    monkeypatch.setattr(factory, "microsoft_access_token", lambda: None)
    with pytest.raises(ValueError):  # tile and agents read ValueError as "not configured"
        factory.create_email_service()


def test_outlook_stays_imap(monkeypatch, factory):
    monkeypatch.setattr(factory, "get_email_provider", lambda: "outlook")
    monkeypatch.setattr(factory._storage, "get_secret", lambda key, scope=None: {"IMAP_USERNAME": "u", "IMAP_PASSWORD": "p"}.get(key))
    assert isinstance(factory.create_email_service(), factory.ImapEmailService)
