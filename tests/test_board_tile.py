"""The unread board tile: the declaration passes the SDK's check, tile_data lists the viewer's
unread mail (or a notice without a mailbox), and Archive runs the triage archive."""

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

jcs = pytest.importorskip("jarvis_command_sdk")
if "buttons" not in getattr(getattr(jcs, "TileRow", None), "__dataclass_fields__", {}):
    pytest.skip("SDK before 0.27.0 has no row buttons", allow_module_level=True)

from jarvis_command_sdk.board_tiles import tile_data_to_dict  # noqa: E402
from test_email_triage_command import _load_command  # noqa: E402  (installs the email_shared stubs)


@pytest.fixture
def cmd():
    c = _load_command()()
    c._storage = MagicMock()
    c._storage.get_secret.return_value = "token"
    return c


def _mail(i: int, age: timedelta) -> SimpleNamespace:
    return SimpleNamespace(id=f"id-{i}", sender=f"S{i} <s{i}@example.com>", sender_name=f"S{i}",
                           subject=f"Subject {i}", date=datetime.now(timezone.utc) - age)


def test_the_declaration_passes_the_sdk_check(cmd):
    tiles = cmd.get_board_tiles()
    assert list(tiles) == ["unread"]
    t = tiles["unread"]
    assert (t.shape, t.scope, t.refresh_seconds) == ("list", "personal", 300)
    preview = cmd.get_tile_preview(t)
    assert preview["rows"][0]["title"] == "Dana Whitfield"
    assert preview["rows"][0]["subtitle"] == "Q1 planning notes before Thursday · 12m"
    assert preview["rows"][0]["buttons"][0]["callback"] == "triage_archive"


def test_tile_data_lists_unread_mail_with_archive_buttons(cmd):
    service = MagicMock()
    service.search.return_value = [_mail(1, timedelta(minutes=3)), _mail(2, timedelta(hours=26))]
    cmd._get_service = MagicMock(return_value=service)
    data = cmd.tile_data("unread", {}, MagicMock())
    d = tile_data_to_dict(cmd.get_board_tiles()["unread"], data, "email", set(cmd.get_callbacks()))
    service.search.assert_called_once_with("is:unread in:inbox", max_results=5)
    assert [(r["title"], r["subtitle"]) for r in d["rows"]] == [("S1", "Subject 1 · 3m"), ("S2", "Subject 2 · 1d")]
    btn = d["rows"][0]["buttons"][0]
    assert btn["label"] == "Archive" and btn["callback"] == "triage_archive"
    assert btn["data"] == {"selected": [{"key": "id-1"}], "context": {"subjects": {"id-1": "Subject 1"}}}
    service.archive.assert_not_called()


def test_no_gmail_token_is_a_notice(cmd):
    # No shared Google sign-in and no legacy token: the factory raises, as for IMAP / Microsoft.
    cmd._get_service = MagicMock(side_effect=ValueError("Continue with Google in the Jarvis app to use Gmail"))
    data = cmd.tile_data("unread", {}, MagicMock())
    assert isinstance(data, jcs.TileNotice) and "Connect your email" in data.message


def test_imap_without_login_is_a_notice(cmd, monkeypatch):
    monkeypatch.setitem(type(cmd).tile_data.__globals__, "get_email_provider", lambda: "proton")
    cmd._get_service = MagicMock(side_effect=ValueError("IMAP_USERNAME and IMAP_PASSWORD secrets are required"))
    assert isinstance(cmd.tile_data("unread", {}, MagicMock()), jcs.TileNotice)


def test_archive_button_archives_and_refreshes_tiles(cmd):
    service = MagicMock()
    service.archive.return_value = True
    cmd._get_service = MagicMock(return_value=service)
    cmd.tiles_changed = MagicMock()
    btn = cmd._tile_row("id-7", "S7", "Subject 7", None, datetime.now(timezone.utc)).buttons[0]
    res = cmd.get_callbacks()[btn.callback](btn.data, MagicMock())
    service.archive.assert_called_once_with("id-7")
    cmd.tiles_changed.assert_called_once_with()
    assert res.context_data["message"] == "Archived 1."


def test_failed_archive_does_not_refresh_tiles(cmd):
    service = MagicMock()
    service.archive.return_value = False
    cmd._get_service = MagicMock(return_value=service)
    cmd.tiles_changed = MagicMock()
    cmd.triage_archive({"selected": [{"key": "id-7"}]}, MagicMock())
    cmd.tiles_changed.assert_not_called()


def test_microsoft_without_sign_in_is_a_notice(cmd, monkeypatch):
    monkeypatch.setitem(type(cmd).tile_data.__globals__, "get_email_provider", lambda: "microsoft")
    cmd._get_service = MagicMock(side_effect=ValueError("Sign in with Microsoft in the Jarvis app"))
    assert isinstance(cmd.tile_data("unread", {}, MagicMock()), jcs.TileNotice)


def test_microsoft_tile_lists_graph_mail(cmd, monkeypatch):
    monkeypatch.setitem(type(cmd).tile_data.__globals__, "get_email_provider", lambda: "microsoft")
    cmd._storage.get_secret.return_value = None  # no Gmail token or IMAP login: not needed
    service = MagicMock()
    service.search.return_value = [_mail(1, timedelta(minutes=3))]
    cmd._get_service = MagicMock(return_value=service)
    data = cmd.tile_data("unread", {}, MagicMock())
    assert [r.title for r in data.rows] == ["S1"]
