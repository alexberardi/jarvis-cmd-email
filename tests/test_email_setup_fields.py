"""Gmail-first setup: a Gmail user sees only the provider choice (Gmail signs in
through the shared Google sign-in), an IMAP-provider user sees the IMAP/SMTP
fields, and the setup guide leads with the Google sign-in."""

import importlib.util
import os
import sys

import pytest

_HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(_HERE, ".."))


def _load_module():
    path = os.path.join(_HERE, "..", "commands", "email", "command.py")
    spec = importlib.util.spec_from_file_location("email_cmd_setup_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


mod = _load_module()

IMAP_FIELDS = [
    "EMAIL_PROVIDER", "IMAP_HOST", "IMAP_PORT", "IMAP_USERNAME",
    "IMAP_PASSWORD", "SMTP_HOST", "SMTP_PORT", "IMAP_USE_SSL",
]


def shown(secrets, provider):
    values = {"EMAIL_PROVIDER": provider} if provider else {}
    return [s.key for s in secrets if s.is_shown(values)]


@pytest.mark.parametrize("provider,expected", [
    (None, ["EMAIL_PROVIDER"]),
    ("gmail", ["EMAIL_PROVIDER"]),  # the shared Google sign-in: nothing to type
    ("microsoft", ["EMAIL_PROVIDER"]),  # the shared Microsoft sign-in: nothing to type
    *[(p, IMAP_FIELDS) for p in ("yahoo", "outlook", "proton", "fastmail", "imap")],
])
def test_fields_shown_per_provider(provider, expected):
    assert shown(mod.EmailCommand().required_secrets, provider) == expected


def test_hidden_imap_fields_not_reported_missing_for_gmail():
    cmd = mod.EmailCommand()
    missing = [s.key for s in cmd.required_secrets
               if s.required and s.is_shown({}) and not {}.get(s.key)]
    assert missing == []
    missing = [s.key for s in cmd.required_secrets
               if s.required and s.is_shown({"EMAIL_PROVIDER": "yahoo"})]
    assert missing == ["IMAP_USERNAME", "IMAP_PASSWORD"]


def test_all_possible_secrets_agree_with_required():
    cmd = mod.EmailCommand()
    possible = {s.key: s.show_when for s in cmd.all_possible_secrets}
    for s in cmd.required_secrets:
        assert possible[s.key] == s.show_when, s.key


def test_presets_unchanged():
    provider = mod.EmailCommand().required_secrets[0]
    assert provider.presets == {
        "yahoo": {"IMAP_HOST": "imap.mail.yahoo.com", "IMAP_PORT": "993",
                  "IMAP_USE_SSL": "true", "SMTP_HOST": "smtp.mail.yahoo.com", "SMTP_PORT": "465"},
        "outlook": {"IMAP_HOST": "outlook.office365.com", "IMAP_PORT": "993",
                    "IMAP_USE_SSL": "true", "SMTP_HOST": "smtp.office365.com", "SMTP_PORT": "587"},
        "fastmail": {"IMAP_HOST": "imap.fastmail.com", "IMAP_PORT": "993",
                     "IMAP_USE_SSL": "true", "SMTP_HOST": "smtp.fastmail.com", "SMTP_PORT": "465"},
        "proton": {"IMAP_HOST": "127.0.0.1", "IMAP_PORT": "1143",
                   "IMAP_USE_SSL": "false", "SMTP_HOST": "127.0.0.1", "SMTP_PORT": "1025"},
    }


def test_setup_guide_leads_with_continue_with_google():
    guide = mod.EmailCommand().setup_guide
    first = guide.strip().splitlines()[0]
    assert "sign in to Google" in first and "Sign in again" in first and "Connect Gmail" not in guide
    opening = guide.split("Outlook")[0]
    assert "IMAP" not in opening and "OAuth" not in opening
    for name in ("Outlook", "Yahoo", "Proton", "Fastmail"):
        assert name in guide


@pytest.mark.parametrize("provider,has_auth", [("gmail", True), ("yahoo", False)])
def test_authentication_only_for_gmail(monkeypatch, provider, has_auth):
    monkeypatch.setattr(mod, "get_email_provider", lambda: provider)
    auth = mod.EmailCommand().authentication
    assert (auth is not None and auth.provider == "google") == has_auth


def test_microsoft_asks_the_shared_sign_in_for_mail_scopes_only(monkeypatch):
    monkeypatch.setattr(mod, "get_email_provider", lambda: "microsoft")
    auth = mod.EmailCommand().authentication
    assert (auth.type, auth.provider) == ("oauth", "microsoft")
    assert auth.scopes == ["Mail.ReadWrite", "Mail.Send"]
    assert auth.client_id is None or auth.client_id == ""  # Jarvis owns the shared client


def test_microsoft_is_an_offered_provider():
    cmd = mod.EmailCommand()
    for secrets in (cmd.required_secrets, cmd.all_possible_secrets):
        assert "microsoft" in secrets[0].enum_values
    assert "sign in to Microsoft" in cmd.setup_guide


def test_gmail_asks_the_shared_google_sign_in_for_gmail_scopes_only(monkeypatch):
    monkeypatch.setattr(mod, "get_email_provider", lambda: "gmail")
    auth = mod.EmailCommand().authentication
    assert (auth.type, auth.provider) == ("oauth", "google")
    assert auth.scopes == ["https://www.googleapis.com/auth/gmail.modify"]
    assert not auth.client_id and not auth.native_redirect_uri  # Jarvis owns the shared client


def test_run_without_any_google_token_says_so(monkeypatch):
    import jarvis_command_sdk
    from unittest.mock import MagicMock
    monkeypatch.setattr(mod, "get_email_provider", lambda: "gmail")
    monkeypatch.setattr(jarvis_command_sdk, "get_access_token", lambda provider: None)
    resp = mod.EmailCommand().run(MagicMock(), action="list")
    assert not resp.success and "Sign in to Google" in resp.error_details


def test_manifest_declares_the_microsoft_and_google_sign_ins():
    import yaml
    from jarvis_command_sdk import validate_sign_ins
    with open(os.path.join(_HERE, "..", "jarvis_package.yaml")) as f:
        manifest = yaml.safe_load(f)
    assert validate_sign_ins(manifest) == []
    assert manifest["sign_ins"] == [
        {"provider": "microsoft", "setting": {"key": "EMAIL_PROVIDER", "value": "microsoft"}},
        {"provider": "google", "setting": {"key": "EMAIL_PROVIDER", "value": "gmail"}},
    ]
    assert manifest["min_sdk_version"] == "0.37.0"


def test_run_without_a_microsoft_sign_in_says_so(monkeypatch):
    import jarvis_command_sdk
    from unittest.mock import MagicMock
    monkeypatch.setattr(mod, "get_email_provider", lambda: "microsoft")
    monkeypatch.setattr(jarvis_command_sdk, "get_access_token", lambda provider: None)
    resp = mod.EmailCommand().run(MagicMock(), action="list")
    assert not resp.success and "Sign in to Microsoft" in resp.error_details
