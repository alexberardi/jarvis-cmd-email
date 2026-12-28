# jarvis-cmd-email

Email management for [Jarvis](https://github.com/alexberardi/jarvis-node-setup). Supports Gmail (shared Google sign-in), Outlook / Microsoft 365 (shared Microsoft sign-in, Microsoft Graph) and IMAP/SMTP.

## Install

```bash
python scripts/command_store.py install --url https://github.com/alexberardi/jarvis-cmd-email
```

## Voice Commands

- "Check my email"
- "Read email 3"
- "Search for receipts"
- "Send an email to john@example.com saying I'll be late"
- "Reply to the first email saying thanks"
- "Archive email 2"
- "Delete the third email"
- "Star the first email"

## Components

| Component | Type | Description |
|-----------|------|-------------|
| email | command | Full email management |
| email_alerts | agent | VIP alerts, urgent detection, daily digest |

## Providers

| Provider | Auth | Setup |
|----------|------|-------|
| Gmail | Shared Google sign-in (gmail.modify); older installs keep their Connect Gmail tokens until they sign in | Continue with Google in Accounts |
| Outlook / Microsoft 365 (`microsoft`) | Shared Microsoft sign-in (Mail.ReadWrite, Mail.Send) | Continue with Microsoft in Accounts |
| IMAP (incl. `outlook` with an app password) | Username/Password | Set IMAP_* secrets |

## Structure

```
commands/email/command.py            # Voice command
agents/email_alerts/agent.py         # Background alert agent
lib/google_gmail_service.py          # Gmail API client
lib/imap_email_service.py            # IMAP/SMTP client
email_shared/microsoft_mail_service.py  # Microsoft Graph client
lib/email_service_factory.py         # Provider factory
lib/email_message.py                 # EmailMessage dataclass
```