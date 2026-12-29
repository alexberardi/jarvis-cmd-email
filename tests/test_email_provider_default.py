"""Unset EMAIL_PROVIDER follows the member's only sign-in (staging 12-29 review)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_microsoft_mail_service import _load_real  # noqa: E402

_load_real("email_shared.google_gmail_service", "google_gmail_service.py")
_load_real("email_shared.imap_email_service", "imap_email_service.py")
f = _load_real("email_shared.email_service_factory", "email_service_factory.py")


def _setup(monkeypatch, chosen, google, microsoft):
    monkeypatch.setattr(f._storage, "get_secret", lambda key, scope=None: chosen)
    monkeypatch.setattr(f, "google_access_token", lambda: google)
    monkeypatch.setattr(f, "microsoft_access_token", lambda: microsoft)


def test_microsoft_only_member_uses_microsoft(monkeypatch):
    _setup(monkeypatch, None, None, "ms-token")
    assert f.get_email_provider() == "microsoft"


def test_google_both_or_none_use_gmail(monkeypatch):
    for g, m in (("g", None), ("g", "m"), (None, None)):
        _setup(monkeypatch, None, g, m)
        assert f.get_email_provider() == "gmail"


def test_explicit_choice_wins(monkeypatch):
    _setup(monkeypatch, "Yahoo", None, "ms-token")
    assert f.get_email_provider() == "yahoo"


def test_legacy_gmail_token_keeps_gmail(monkeypatch):
    # An old Connect Gmail token (no shared Google sign-in) plus a Microsoft sign-in stays on Gmail.
    monkeypatch.setattr(f._storage, "get_secret", lambda key, scope=None: {"GMAIL_ACCESS_TOKEN": "legacy"}.get(key))
    monkeypatch.setattr(f, "google_access_token", lambda: None)
    monkeypatch.setattr(f, "microsoft_access_token", lambda: "ms-token")
    assert f.get_email_provider() == "gmail"
