"""Gmail through the shared Google sign-in: the token comes from the SDK's
get_access_token("google") first, the legacy GMAIL_ACCESS_TOKEN until that
member signs in to Google, and neither means "not configured"."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_microsoft_mail_service import _load_real  # noqa: E402  (also stubs the logger)

gmail = _load_real("email_shared.google_gmail_service", "google_gmail_service.py")
_load_real("email_shared.imap_email_service", "imap_email_service.py")


@pytest.fixture
def factory(monkeypatch):
    mod = _load_real("email_shared.email_service_factory", "email_service_factory.py")
    monkeypatch.setattr(mod, "get_email_provider", lambda: "gmail")
    return mod


def _legacy(monkeypatch, factory, token):
    monkeypatch.setattr(factory._storage, "get_secret", lambda key, scope=None: {"GMAIL_ACCESS_TOKEN": token}.get(key))


def test_access_token_comes_from_the_shared_google_sign_in(monkeypatch):
    import jarvis_command_sdk
    asked = []
    monkeypatch.setattr(jarvis_command_sdk, "get_access_token", lambda p: asked.append(p) or "g-tok")
    assert gmail.google_access_token() == "g-tok" and asked == ["google"]


def test_scopes_are_gmail_only():
    assert gmail.SCOPES == ["https://www.googleapis.com/auth/gmail.modify"]


def test_shared_token_wins_over_the_legacy_one(monkeypatch, factory):
    monkeypatch.setattr(factory, "google_access_token", lambda: "shared")
    _legacy(monkeypatch, factory, "legacy")
    service = factory.create_email_service()
    assert isinstance(service, factory.GoogleGmailService) and service.access_token == "shared"


def test_legacy_token_until_the_member_signs_in_to_google(monkeypatch, factory):
    monkeypatch.setattr(factory, "google_access_token", lambda: None)
    _legacy(monkeypatch, factory, "legacy")
    assert factory.create_email_service().access_token == "legacy"


def test_no_token_at_all_is_not_configured(monkeypatch, factory):
    monkeypatch.setattr(factory, "google_access_token", lambda: None)
    _legacy(monkeypatch, factory, None)
    assert factory.gmail_access_token() is None
    with pytest.raises(ValueError):  # tile and agents read ValueError as "not configured"
        factory.create_email_service()


def test_401_flags_the_shared_google_sign_in(monkeypatch):
    import types
    flagged = []
    services = types.ModuleType("services")
    cas = types.ModuleType("services.command_auth_service")
    cas.set_needs_auth = lambda provider, reason: flagged.append(provider)
    monkeypatch.setitem(sys.modules, "services", services)
    monkeypatch.setitem(sys.modules, "services.command_auth_service", cas)
    gmail.GoogleGmailService._flag_reauth()
    assert flagged == ["google"]  # legacy members too: the fix is signing in to Google under Accounts
