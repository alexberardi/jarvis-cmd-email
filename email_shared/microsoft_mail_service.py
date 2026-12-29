"""Outlook / Microsoft 365 mail over Microsoft Graph.

Same interface as GoogleGmailService / ImapEmailService. The token comes from the
household's shared "Continue with Microsoft" sign-in (the node's OAuth backend), not
from this package's secrets. Callers pass Gmail-style queries ("is:unread in:inbox
newer_than:1d"); _translate_query turns them into Graph $filter or $search.
"""

import base64
import re
from datetime import datetime, timedelta, timezone
from email.message import Message

import httpx

try:
    from jarvis_log_client import JarvisLogger
    logger = JarvisLogger(service="jarvis-node")
except ImportError:
    import logging
    logger = logging.getLogger("jarvis-cmd-email")

from .email_message import (
    EmailConnectionError,
    EmailMessage,
    extract_email,
    extract_name,
    parse_bulk_headers,
    parse_unsubscribe_headers,
)

BASE_URL = "https://graph.microsoft.com/v1.0"
SCOPES = ["Mail.ReadWrite", "Mail.Send"]

_CONNECT_ERRORS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.ReadTimeout)
_UNREACHABLE = "Couldn't reach Outlook — the network or Microsoft may be down"
_REAUTH = "Microsoft sign-in expired. Reconnect Microsoft in the Jarvis app."
_SELECT = (
    "id,conversationId,subject,from,toRecipients,ccRecipients,receivedDateTime,"
    "isRead,bodyPreview,internetMessageHeaders"
)
_MAX_PAGES = 5  # client-side read/unread filtering pages through $search results; stop somewhere


def microsoft_access_token() -> str | None:
    """The asking person's Microsoft token from the shared sign-in, or None."""
    try:
        from jarvis_command_sdk import get_access_token  # SDK 0.34.0+
    except ImportError:
        return None
    return get_access_token("microsoft")


def _address(recipient: dict | None) -> str:
    e = (recipient or {}).get("emailAddress") or {}
    name, addr = e.get("name") or "", e.get("address") or ""
    return f"{name} <{addr}>" if name and addr and name != addr else (addr or name)


class MicrosoftMailService:
    """REST client for the signed-in person's Outlook mailbox."""

    def __init__(self, access_token: str) -> None:
        self.access_token = access_token

    def _request(self, method: str, url: str, *, headers: dict | None = None, **kwargs) -> httpx.Response:
        """One Graph call. Transport failures raise EmailConnectionError, 401 RuntimeError."""
        if not url.startswith("https://"):
            url = BASE_URL + url
        all_headers = {
            "Authorization": f"Bearer {self.access_token}",
            # Immutable ids survive archive/trash moves; plain-text bodies for voice.
            "Prefer": 'IdType="ImmutableId", outlook.body-content-type="text"',
            **(headers or {}),
        }
        kwargs.setdefault("timeout", 15.0)
        try:
            response = httpx.request(method, url, headers=all_headers, **kwargs)
        except _CONNECT_ERRORS as e:
            logger.error("Microsoft Graph unreachable", error=str(e))
            raise EmailConnectionError(_UNREACHABLE) from e
        if response.status_code == 401:
            logger.warning("Microsoft Graph returned 401: the Microsoft sign-in needs reconnecting")
            raise RuntimeError(_REAUTH)
        response.raise_for_status()
        return response

    # -- Search / List ----------------------------------------------------------

    def search(self, query: str, max_results: int = 10) -> list[EmailMessage]:
        """Messages matching a Gmail-style query, newest first."""
        url, params, want_read = self._translate_query(query, max_results)
        emails: list[EmailMessage] = []
        try:
            for _ in range(_MAX_PAGES):
                data = self._request("GET", url, params=params).json()
                for item in data.get("value", []):
                    if want_read is not None and bool(item.get("isRead")) != want_read:
                        continue
                    emails.append(self._parse(item))
                    if len(emails) >= max_results:
                        return emails
                url, params = data.get("@odata.nextLink"), None  # nextLink carries the query
                if not url:
                    break
            return emails
        except (EmailConnectionError, RuntimeError):
            raise
        except Exception as e:
            logger.error("Microsoft Graph search failed", error=str(e))
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status == 403:
                raise RuntimeError(
                    "Jarvis isn't allowed to read this Outlook mailbox. Sign in to Microsoft again "
                    "on the Email add-on's page in Jarvis."
                ) from e
            raise RuntimeError(f"Outlook couldn't search your mail right now (HTTP {status or 'error'}).") from e

    def fetch_unread(self, max_results: int = 10) -> list[EmailMessage]:
        return self.search("is:unread in:inbox", max_results=max_results)

    @staticmethod
    def _translate_query(query: str, max_results: int) -> tuple[str, dict, bool | None]:
        """Gmail-style query -> (url, params, read state to keep client-side).

        Graph can't combine $search with $filter/$orderby, and KQL has no read
        state, so with search terms the read state is filtered client-side.
        """
        want_read: bool | None = None
        inbox = False
        since: datetime | None = None
        terms: list[str] = []
        for token in query.split():
            lower = token.lower()
            if lower == "is:unread":
                want_read = False
            elif lower == "is:read":
                want_read = True
            elif lower == "in:inbox":
                inbox = True
            elif m := re.fullmatch(r"newer_than:(\d+)d", lower):
                since = datetime.now(timezone.utc) - timedelta(days=int(m.group(1)))
            else:
                terms.append(token.replace('"', ""))  # KQL speaks from:/to:/subject: like Gmail

        url = "/me/mailFolders/inbox/messages" if inbox else "/me/messages"
        if terms:
            if since:
                terms.append(f"received>={since.strftime('%Y-%m-%d')}")
            top = 50 if want_read is not None else max_results
            return url, {"$search": f'"{" ".join(terms)}"', "$top": str(top), "$select": _SELECT}, want_read

        # $orderby's property must lead the $filter, or Graph rejects it as inefficient.
        start = since.strftime("%Y-%m-%dT%H:%M:%SZ") if since else "1900-01-01T00:00:00Z"
        filters = [f"receivedDateTime ge {start}"]
        if want_read is not None:
            filters.append(f"isRead eq {'true' if want_read else 'false'}")
        params = {
            "$filter": " and ".join(filters),
            "$orderby": "receivedDateTime desc",
            "$top": str(max_results),
            "$select": _SELECT,
        }
        return url, params, want_read

    # -- Single message ---------------------------------------------------------

    def fetch_message(self, message_id: str, max_body_chars: int = 1000) -> EmailMessage | None:
        try:
            item = self._request("GET", f"/me/messages/{message_id}", params={"$select": _SELECT + ",body"}).json()
            return self._parse(item, max_body_chars)
        except EmailConnectionError:
            raise
        except Exception as e:
            logger.error("Failed to fetch Outlook message", message_id=message_id, error=str(e))
            return None

    def fetch_raw(self, message_id: str) -> bytes | None:
        """The whole RFC 822 message (attachments included)."""
        return self._request("GET", f"/me/messages/{message_id}/$value", timeout=60.0).content or None

    # -- Drafts -----------------------------------------------------------------

    def create_draft(self, msg: Message, thread_id: str = "") -> dict:
        """Save msg (MIME) in Drafts. Never sends. Graph threads it by In-Reply-To itself."""
        if not msg.get("From"):
            del msg["From"]  # Graph fills in the mailbox owner
        response = self._request(
            "POST", "/me/messages",
            content=base64.b64encode(msg.as_bytes()),
            headers={"Content-Type": "text/plain"},
            timeout=60.0,
        )
        return {"id": response.json().get("id", ""), "folder": "Drafts", "status": "draft"}

    # -- Send / Reply -----------------------------------------------------------

    def send(self, to: str, subject: str, body: str) -> dict:
        recipients = [{"emailAddress": {"address": extract_email(a)}} for a in to.split(",") if a.strip()]
        self._request("POST", "/me/sendMail", json={
            "message": {
                "subject": subject,
                "body": {"contentType": "Text", "content": body},
                "toRecipients": recipients,
            },
            "saveToSentItems": True,
        })
        return {"id": "", "status": "sent"}

    def reply(self, message_id: str, thread_id: str, body: str) -> dict:
        """Reply to the sender in the same conversation (Graph sets the threading headers)."""
        self._request("POST", f"/me/messages/{message_id}/reply", json={
            "message": {"body": {"contentType": "Text", "content": body}},
        })
        return {"id": message_id, "status": "sent"}

    # -- Folder / flag management -----------------------------------------------

    def _ok(self, method: str, url: str, payload: dict) -> bool:
        try:
            self._request(method, url, json=payload)
            return True
        except Exception as e:
            logger.error("Outlook message update failed", url=url, error=str(e))
            return False

    def archive(self, message_id: str) -> bool:
        return self._ok("POST", f"/me/messages/{message_id}/move", {"destinationId": "archive"})

    def trash(self, message_id: str) -> bool:
        return self._ok("POST", f"/me/messages/{message_id}/move", {"destinationId": "deleteditems"})

    def star(self, message_id: str) -> bool:
        return self._ok("PATCH", f"/me/messages/{message_id}", {"flag": {"flagStatus": "flagged"}})

    def unstar(self, message_id: str) -> bool:
        return self._ok("PATCH", f"/me/messages/{message_id}", {"flag": {"flagStatus": "notFlagged"}})

    def mark_read(self, message_id: str) -> bool:
        return self._ok("PATCH", f"/me/messages/{message_id}", {"isRead": True})

    def mark_unread(self, message_id: str) -> bool:
        return self._ok("PATCH", f"/me/messages/{message_id}", {"isRead": False})

    # -- Parsing ----------------------------------------------------------------

    @staticmethod
    def _parse(item: dict, max_body_chars: int = 0) -> EmailMessage:
        sender = _address(item.get("from")) or "Unknown"
        headers = {
            (h.get("name") or "").lower(): h.get("value") or ""
            for h in item.get("internetMessageHeaders") or []
        }
        unsub_url, unsub_mailto, one_click = parse_unsubscribe_headers(
            headers.get("list-unsubscribe", ""), headers.get("list-unsubscribe-post", ""),
        )
        try:
            date = datetime.fromisoformat(item["receivedDateTime"].replace("Z", "+00:00"))
        except (KeyError, ValueError, AttributeError):
            date = datetime.now(timezone.utc)
        body = re.sub(r"\n{3,}", "\n\n", ((item.get("body") or {}).get("content") or "")).strip()
        if max_body_chars and len(body) > max_body_chars:
            body = body[:max_body_chars] + "..."
        return EmailMessage(
            id=item.get("id", ""),
            thread_id=item.get("conversationId", ""),
            sender=sender,
            sender_name=extract_name(sender),
            subject=item.get("subject") or "(no subject)",
            snippet=re.sub(r"\s+", " ", item.get("bodyPreview") or "").strip()[:150],
            date=date,
            is_unread=not item.get("isRead", False),
            body=body,
            to=", ".join(_address(r) for r in item.get("toRecipients") or []),
            cc=", ".join(_address(r) for r in item.get("ccRecipients") or []),
            unsubscribe_url=unsub_url,
            unsubscribe_mailto=unsub_mailto,
            unsubscribe_one_click=one_click,
            is_promotional=parse_bulk_headers(headers.get("precedence", ""), headers.get("auto-submitted", "")),
        )
