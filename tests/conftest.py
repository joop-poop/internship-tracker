from datetime import datetime, timedelta, timezone

import pytest

from tracker.models import Classification, Email, Stage
from tracker.store import Store

T0 = datetime(2026, 9, 1, 12, tzinfo=timezone.utc)


def make_email(
    i: int, days: float, subject: str = "", sender: str = "recruiting@acme.com"
) -> Email:
    return Email(
        id=f"m{i}",
        thread_id=f"t{i}",
        sender=sender,
        subject=subject or f"Email {i}",
        date=T0 + timedelta(days=days),
        body="...",
        message_id_header=f"<m{i}@mail>",
    )


def update(company: str, stage: Stage, role: str | None = "SWE Intern", **kw) -> Classification:
    return Classification(is_application_update=True, company=company, role=role, stage=stage, **kw)


IRRELEVANT = Classification(is_application_update=False)


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "t.db")
    yield s
    s.close()
