"""Sync: pull new mail, have Claude sort it, and update the application table."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from .classifier import ClassificationError, Classifier
from .gmail import Mailbox
from .store import Store


@dataclass
class SyncResult:
    fetched: int = 0
    skipped_seen: int = 0
    updates: int = 0
    ignored: int = 0
    failed: list[str] = field(default_factory=list)
    touched: set[int] = field(default_factory=set)


def sync(
    mailbox: Mailbox,
    classifier: Classifier,
    store: Store,
    query: str,
    limit: int = 300,
    progress: Callable[[str], None] | None = None,
) -> SyncResult:
    result = SyncResult()
    new_ids = []
    for message_id in mailbox.search(query, limit):
        if store.is_processed(message_id):
            result.skipped_seen += 1
        else:
            new_ids.append(message_id)

    emails = [mailbox.get(m) for m in new_ids]
    result.fetched = len(emails)
    # Oldest first, so an application's stage moves forward in the order things happened.
    emails.sort(key=lambda e: e.date)

    for i, email in enumerate(emails, 1):
        if progress:
            progress(f"[{i}/{len(emails)}] {email.subject[:70]}")
        try:
            c = classifier.classify(email)
        except ClassificationError as err:
            result.failed.append(str(err))
            continue  # not marked processed, so the next sync tries again
        app_id = store.record(email, c)
        store.mark_processed(email.id, relevant=app_id is not None)
        if app_id is None:
            result.ignored += 1
        else:
            result.updates += 1
            result.touched.add(app_id)
    return result
