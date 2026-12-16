"""checkin_draft: the server's check-in asks for a reply draft to one message (decision
2026-12-16-checkin-drafts-and-reminders in jarvis-server)."""

import importlib.util
import os
import sys
import types
from unittest.mock import MagicMock

import pytest

from jarvis_command_sdk import RequestInformation

_HERE = os.path.dirname(os.path.abspath(__file__))
_ROOT = os.path.abspath(os.path.join(_HERE, ".."))


def _load_real(name: str, *parts: str):
    path = os.path.join(_ROOT, *parts)
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def _stub_log_client() -> None:
    """No-op logger so error-path tests don't queue real log batches."""
    stub = types.ModuleType("jarvis_log_client")

    class _Logger:
        def __init__(self, **kwargs): ...
        def info(self, *args, **kwargs): ...
        def warning(self, *args, **kwargs): ...
        def error(self, *args, **kwargs): ...
        def debug(self, *args, **kwargs): ...

    stub.JarvisLogger = _Logger
    sys.modules["jarvis_log_client"] = stub


def _install_email_shared() -> None:
    _stub_log_client()
    if "email_shared" not in sys.modules:
        sys.modules["email_shared"] = types.ModuleType("email_shared")
    _load_real("email_shared.email_message", "email_shared", "email_message.py")
    if "email_shared.email_service_factory" not in sys.modules:
        esf = types.ModuleType("email_shared.email_service_factory")
        esf.create_email_service = lambda: None
        esf.get_email_provider = lambda: "gmail"
        sys.modules["email_shared.email_service_factory"] = esf
    _load_real("email_shared.triage", "email_shared", "triage.py")
    _load_real("email_shared.attachments", "email_shared", "attachments.py")


_install_email_shared()


def _load_command():
    cmd_path = os.path.join(_ROOT, "commands", "email", "command.py")
    spec = importlib.util.spec_from_file_location(
        "email_checkin_draft_cmd_under_test", cmd_path
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.EmailCommand


def _make_req() -> RequestInformation:
    return RequestInformation(
        voice_command="[mobile callback]",
        conversation_id="conv-1",
        user_id=42,
    )


class _Drafts(types.ModuleType):
    """email_shared.reply_drafts, recorded: the shared record keyed by (uid, message_id)."""

    DRAFT_BODY_CHARS = 3000

    def __init__(self):
        super().__init__("email_shared.reply_drafts")
        self.record = {}
        self.status = ("ok", "Sure, Saturday works.")
        self.posts = []

    def already_handled(self, uid, mid):
        return (uid, mid) in self.record

    def already_posted(self, uid, mid):
        return self.record.get((uid, mid)) == "posted"

    def generate_draft_status(self, email):
        return self.status

    def mark_declined(self, uid, mid):
        self.record[(uid, mid)] = "declined"

    def mark_posted(self, uid, mid):
        self.record[(uid, mid)] = "posted"

    def post_reply_item(self, uid, email, draft, *, title, reason):
        self.posts.append((uid, email.id, draft, title, reason))
        return "ok"


@pytest.fixture
def drafts(monkeypatch):
    d = _Drafts()
    monkeypatch.setitem(sys.modules, "email_shared.reply_drafts", d)
    return d


@pytest.fixture
def cmd():
    instance = _load_command()()
    instance._storage = MagicMock()
    return instance


@pytest.fixture
def service(cmd):
    svc = MagicMock()
    msg = MagicMock(id="m1", sender="pat@example.com", sender_name="Pat")
    svc.fetch_message.return_value = msg
    cmd._get_service = MagicMock(return_value=svc)
    return svc


def test_registered(cmd):
    assert "checkin_draft" in set(cmd.get_callbacks())


def test_drafts_once_as_the_member(cmd, service, drafts):
    resp = cmd.checkin_draft({"message_id": "m1"}, _make_req())
    assert resp.success and resp.context_data["drafted"] is True
    assert drafts.posts == [(42, "m1", "Sure, Saturday works.", "Reply ready — Pat", "checkin")]
    # Asked again (or the smart-reply agent already did it): no second draft.
    resp = cmd.checkin_draft({"message_id": "m1"}, _make_req())
    assert resp.context_data["drafted"] is True and len(drafts.posts) == 1
    assert service.fetch_message.call_count == 1


def test_no_reply_needed_is_recorded(cmd, service, drafts):
    drafts.status = ("no_reply", "")
    resp = cmd.checkin_draft({"message_id": "m1"}, _make_req())
    assert resp.success and resp.context_data["drafted"] is False and not drafts.posts
    assert drafts.record[(42, "m1")] == "declined"


def test_no_model_is_not_recorded(cmd, service, drafts):
    drafts.status = ("no_llm", "")
    resp = cmd.checkin_draft({"message_id": "m1"}, _make_req())
    assert not resp.success and not drafts.record


def test_needs_a_message_and_a_member(cmd, service, drafts):
    assert not cmd.checkin_draft({}, _make_req()).success
    anon = RequestInformation(voice_command="", conversation_id="c", user_id=None)
    assert not cmd.checkin_draft({"message_id": "m1"}, anon).success
    service.fetch_message.assert_not_called()
