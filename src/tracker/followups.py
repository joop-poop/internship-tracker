"""Find applications that have gone quiet and draft a short, polite follow-up.

Drafts are saved to Gmail's Drafts folder for you to review and send. Nothing is sent.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from datetime import datetime, timedelta

import anthropic

from .classifier import DEFAULT_MODEL
from .models import Application, Stage, utcnow

_NO_REPLY = re.compile(r"no-?reply|do-?not-?reply|notifications?@|careers@.*workday", re.I)

SYSTEM = """You write short follow-up emails for a college student who applied for an \
internship and hasn't heard back. Write 3 to 5 sentences in the student's own voice: \
polite, specific, and confident, not apologetic. Restate the role, add one line of \
continued interest, and ask whether there is an update on timing. No subject line, no \
placeholders in square brackets, and sign off with the student's first name only."""


@dataclass(frozen=True)
class FollowUp:
    app: Application
    to: str  # empty when the only address we have is a no-reply one
    subject: str
    body: str


def stale(
    apps: list[Application], days: int = 14, now: datetime | None = None
) -> list[Application]:
    """Applications with no reply at all after `days`, and no follow-up drafted yet."""
    now = now or utcnow()
    cutoff = now - timedelta(days=days)
    return [
        a
        for a in apps
        if a.stage == Stage.APPLIED
        and not a.responded
        and a.applied_at <= cutoff
        and a.followup_drafted_at is None
    ]


def reply_address(sender: str | None) -> str:
    if not sender or _NO_REPLY.search(sender):
        return ""
    return sender


class FollowUpWriter:
    def __init__(self, client: anthropic.Anthropic | None = None, model: str | None = None):
        self.client = client or anthropic.Anthropic()
        self.model = model or os.getenv("TRACKER_MODEL", DEFAULT_MODEL)

    def write(self, app: Application, your_name: str, now: datetime | None = None) -> FollowUp:
        now = now or utcnow()
        waited = (now - app.applied_at).days
        prompt = (
            f"Student's name: {your_name}\n"
            f"Company: {app.company}\nRole: {app.role or 'internship'}\n"
            f"Applied: {app.applied_at:%B %d, %Y} ({waited} days ago, no reply yet)"
        )
        response = self.client.beta.messages.create(
            model=self.model,
            max_tokens=2048,
            system=SYSTEM,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": "low"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
        )
        if response.stop_reason != "end_turn":
            raise RuntimeError(f"No draft for {app.company}: {response.stop_reason}")
        body = "".join(b.text for b in response.content if b.type == "text").strip()
        subject = (
            f"Re: {app.last_subject}"
            if app.last_subject and reply_address(app.last_sender)
            else f"Following up on my {app.role or 'internship'} application"
        )
        return FollowUp(app=app, to=reply_address(app.last_sender), subject=subject, body=body)
