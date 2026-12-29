"""Factory for constructing the configured email service backend.

Reads ``EMAIL_PROVIDER`` secret to decide between Gmail (REST API, shared Google sign-in),
Microsoft Graph (shared Microsoft sign-in) and IMAP/SMTP. Used by both ``email_command.py`` and ``email_alert_agent.py``
so provider selection is centralized.
"""

from jarvis_command_sdk import JarvisStorage

from .google_gmail_service import GoogleGmailService, google_access_token
from .imap_email_service import ImapEmailService
from .microsoft_mail_service import MicrosoftMailService, microsoft_access_token

_storage = JarvisStorage("email")


def get_email_provider() -> str:
    """Return the configured email provider name (lowercase)."""
    chosen = _storage.get_secret("EMAIL_PROVIDER", scope="user")
    if chosen:
        return chosen.lower()
    # Unset: a member signed in to Microsoft only uses that sign-in (as Calendar does); else Gmail.
    if microsoft_access_token() and not google_access_token():
        return "microsoft"
    return "gmail"


def gmail_access_token() -> str | None:
    """The shared Google sign-in's token, else the legacy package-stored one
    (kept until that member signs in to Google under Accounts)."""
    return google_access_token() or _storage.get_secret("GMAIL_ACCESS_TOKEN", scope="user")


def create_email_service() -> GoogleGmailService | ImapEmailService | MicrosoftMailService:
    """Construct the email service matching ``EMAIL_PROVIDER`` secret.

    Returns:
        A ``GoogleGmailService`` (default) or ``ImapEmailService`` instance.

    Raises:
        ValueError: If required secrets are missing for the chosen provider.
    """
    provider = get_email_provider()

    # Outlook / Microsoft 365 through the shared Microsoft sign-in ("outlook" stays IMAP).
    if provider == "microsoft":
        token = microsoft_access_token()
        if not token:
            raise ValueError("Sign in with Microsoft in the Jarvis app to use Outlook mail")
        return MicrosoftMailService(token)

    # All other non-gmail providers use the IMAP/SMTP code path
    if provider != "gmail":
        username = _storage.get_secret("IMAP_USERNAME", scope="user")
        password = _storage.get_secret("IMAP_PASSWORD", scope="user")
        if not username or not password:
            raise ValueError("IMAP_USERNAME and IMAP_PASSWORD secrets are required for IMAP provider")

        return ImapEmailService(
            imap_host=_storage.get_secret("IMAP_HOST", scope="user") or "localhost",
            imap_port=int(_storage.get_secret("IMAP_PORT", scope="user") or "1143"),
            smtp_host=_storage.get_secret("SMTP_HOST", scope="user") or "localhost",
            smtp_port=int(_storage.get_secret("SMTP_PORT", scope="user") or "1025"),
            username=username,
            password=password,
            use_ssl=(_storage.get_secret("IMAP_USE_SSL", scope="user") or "false").lower() == "true",
            archive_folder=_storage.get_secret("IMAP_ARCHIVE_FOLDER", scope="user") or "Archive",
            trash_folder=_storage.get_secret("IMAP_TRASH_FOLDER", scope="user") or "Trash",
            provider=provider,  # names the server in connection errors ("Proton Mail Bridge")
        )

    # Default: Gmail through the shared Google sign-in
    access_token = gmail_access_token()
    if not access_token:
        raise ValueError("Continue with Google in the Jarvis app to use Gmail")
    return GoogleGmailService(access_token=access_token, refresh_token="", client_id="")
