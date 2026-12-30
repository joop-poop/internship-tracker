"""Thin wrapper over the Gmail API: search, read, and save drafts. It never sends mail."""

from __future__ import annotations

import base64
import html
import re
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path
from typing import Protocol

from .models import Email

# Read mail, and create drafts. No send scope, so this tool cannot send email.
SCOPES = [
    "https://www.googleapis.com/auth/gmail.readonly",
    "https://www.googleapis.com/auth/gmail.compose",
]

DEFAULT_QUERY = (
    "newer_than:180d -category:promotions -category:social "
    "(application OR applying OR applied OR interview OR assessment OR offer OR "
    "internship OR intern OR candidacy OR recruiting OR hirevue OR codesignal OR "
    'hackerrank OR greenhouse OR lever OR workday OR ashby OR "next steps")'
)


class Mailbox(Protocol):
    def search(self, query: str, limit: int) -> list[str]: ...
    def get(self, message_id: str) -> Email: ...
    def create_draft(
        self, to: str, subject: str, body: str, thread_id: str | None, in_reply_to: str | None
    ) -> str: ...


def _header(headers: list[dict], name: str) -> str:
    for h in headers:
        if h["name"].lower() == name.lower():
            return h["value"]
    return ""


def _decode(data: str) -> str:
    return base64.urlsafe_b64decode(data + "=" * (-len(data) % 4)).decode("utf-8", "replace")


def _strip_html(text: str) -> str:
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</tr>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = html.unescape(text)
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", text)).strip()


def extract_body(payload: dict) -> str:
    """Prefer the text/plain part; fall back to HTML with the tags stripped."""
    plain, rich = [], []

    def walk(part: dict) -> None:
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if data and mime == "text/plain":
            plain.append(_decode(data))
        elif data and mime == "text/html":
            rich.append(_decode(data))
        for child in part.get("parts", []) or []:
            walk(child)

    walk(payload)
    if plain:
        return "\n".join(plain).strip()
    return _strip_html("\n".join(rich))


def parse_message(msg: dict) -> Email:
    headers = msg["payload"].get("headers", [])
    return Email(
        id=msg["id"],
        thread_id=msg["threadId"],
        sender=_header(headers, "From"),
        subject=_header(headers, "Subject") or "(no subject)",
        date=datetime.fromtimestamp(int(msg["internalDate"]) / 1000, tz=timezone.utc),
        body=extract_body(msg["payload"]),
        message_id_header=_header(headers, "Message-ID"),
    )


class GmailClient:
    def __init__(self, service):
        self.service = service

    @classmethod
    def from_files(
        cls, credentials: str | Path = "credentials.json", token: str | Path = "token.json"
    ) -> GmailClient:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build

        token, credentials = Path(token), Path(credentials)
        creds = None
        if token.exists():
            creds = Credentials.from_authorized_user_file(str(token), SCOPES)
        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                creds.refresh(Request())
            else:
                if not credentials.exists():
                    raise FileNotFoundError(
                        f"{credentials} not found. See 'Gmail setup' in the README."
                    )
                flow = InstalledAppFlow.from_client_secrets_file(str(credentials), SCOPES)
                creds = flow.run_local_server(port=0)
            token.write_text(creds.to_json())
        return cls(build("gmail", "v1", credentials=creds, cache_discovery=False))

    def search(self, query: str, limit: int) -> list[str]:
        ids: list[str] = []
        page = None
        while len(ids) < limit:
            resp = (
                self.service.users()
                .messages()
                .list(userId="me", q=query, maxResults=min(100, limit - len(ids)), pageToken=page)
                .execute()
            )
            ids += [m["id"] for m in resp.get("messages", [])]
            page = resp.get("nextPageToken")
            if not page:
                break
        return ids[:limit]

    def get(self, message_id: str) -> Email:
        msg = (
            self.service.users().messages().get(userId="me", id=message_id, format="full").execute()
        )
        return parse_message(msg)

    def create_draft(
        self, to: str, subject: str, body: str, thread_id: str | None, in_reply_to: str | None
    ) -> str:
        mime = EmailMessage()
        if to:
            mime["To"] = to
        mime["Subject"] = subject
        if in_reply_to:
            mime["In-Reply-To"] = in_reply_to
            mime["References"] = in_reply_to
        mime.set_content(body)
        message: dict = {"raw": base64.urlsafe_b64encode(mime.as_bytes()).decode()}
        if thread_id and in_reply_to:
            message["threadId"] = thread_id
        draft = (
            self.service.users().drafts().create(userId="me", body={"message": message}).execute()
        )
        return draft["id"]
