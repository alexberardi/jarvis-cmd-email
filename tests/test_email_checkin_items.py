"""checkin_items: the member's unread inbox mail for Jarvis's check-in."""

from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

jcs = pytest.importorskip("jarvis_command_sdk")
if not hasattr(jcs, "CHECKIN_ITEMS"):
    pytest.skip("SDK before 0.24.0 has no checkin_items", allow_module_level=True)

from test_email_triage_command import _load_command  # noqa: E402  (installs the email_shared stubs)


def _mail(i: int, promo: bool = False) -> SimpleNamespace:
    return SimpleNamespace(id=f"id-{i}", sender=f"S{i} <s{i}@example.com>", sender_name=f"S{i}",
                           subject=f"Subject {i}", snippet=f"Snippet {i}",
                           date=datetime(2026, 12, 12, 9, i, tzinfo=timezone.utc), is_promotional=promo)


@pytest.fixture
def cmd():
    return _load_command()()


def test_declares_checkin_items(cmd):
    assert [op.name for op in cmd.context_operations] == ["checkin_items"]


def test_answers_with_unread_mail_and_skips_promotions(cmd):
    service = MagicMock()
    service.search.return_value = [_mail(1), _mail(2, promo=True), _mail(3)]
    cmd._get_service = MagicMock(return_value=service)
    res = cmd.execute_context_operation("checkin_items", {}).to_dict()
    assert res["ok"] is True
    assert [i["id"] for i in res["data"]["items"]] == ["id-1", "id-3"]
    assert res["data"]["items"][0] == {"id": "id-1", "kind": "email", "title": "Subject 1", "sender": "S1",
                                       "snippet": "Snippet 1", "when": "2026-12-12T09:01:00+00:00", "link": ""}
    service.search.assert_called_once_with("is:unread in:inbox", max_results=25)
    service.mark_read.assert_not_called()


def test_no_mailbox_fails_without_raising(cmd):
    cmd._get_service = MagicMock(side_effect=RuntimeError("no credentials"))
    res = cmd.execute_context_operation("checkin_items", {}).to_dict()
    assert res["ok"] is False and "no credentials" in res["error"]


def test_other_operations_fall_through(cmd):
    assert cmd.execute_context_operation("call_context", {}).to_dict()["ok"] is False
