from datetime import timedelta
from types import SimpleNamespace

import pytest
from conftest import IRRELEVANT, T0, make_email, update

from tracker.classifier import ClassificationError, ClaudeClassifier
from tracker.followups import reply_address, stale
from tracker.gmail import extract_body
from tracker.models import Stage
from tracker.pipeline import sync


class FakeMailbox:
    def __init__(self, emails):
        self.emails = {e.id: e for e in emails}

    def search(self, query, limit):
        # Gmail returns newest first
        return sorted(self.emails, key=lambda i: self.emails[i].date, reverse=True)[:limit]

    def get(self, message_id):
        return self.emails[message_id]


class FakeClassifier:
    def __init__(self, answers):
        self.answers = answers
        self.calls = 0

    def classify(self, email):
        self.calls += 1
        answer = self.answers[email.id]
        if isinstance(answer, Exception):
            raise answer
        return answer


def test_sync_processes_oldest_first_and_skips_seen(store):
    emails = [make_email(1, 0), make_email(2, 7), make_email(3, 8), make_email(4, 9)]
    answers = {
        "m1": update("Acme", Stage.APPLIED),
        "m2": update("Acme", Stage.INTERVIEW),
        "m3": IRRELEVANT,
        "m4": ClassificationError("refusal"),
    }
    clf = FakeClassifier(answers)
    r = sync(FakeMailbox(emails), clf, store, query="q")
    assert (r.fetched, r.updates, r.ignored, len(r.failed)) == (4, 2, 1, 1)
    assert store.applications()[0].stage == Stage.INTERVIEW

    r2 = sync(FakeMailbox(emails), clf, store, query="q")
    assert r2.skipped_seen == 3 and r2.fetched == 1  # only the failed one is retried


def test_stale_followups(store):
    store.record(make_email(1, 0, sender="no-reply@myworkday.com"), update("Old", Stage.APPLIED))
    store.record(make_email(2, 18), update("New", Stage.APPLIED))
    store.record(make_email(3, 0), update("Heard", Stage.APPLIED))
    store.record(make_email(4, 3), update("Heard", Stage.INTERVIEW))
    due = stale(store.applications(), days=14, now=T0 + timedelta(days=20))
    assert [a.company for a in due] == ["Old"]
    assert reply_address(due[0].last_sender) == ""
    assert reply_address("Ana <ana@acme.com>") == "Ana <ana@acme.com>"


def test_extract_body_prefers_plain_text():
    import base64

    def enc(s):
        return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")

    payload = {
        "mimeType": "multipart/alternative",
        "parts": [
            {"mimeType": "text/html", "body": {"data": enc("<p>Hi <b>there</b></p>")}},
            {"mimeType": "text/plain", "body": {"data": enc("Hi there")}},
        ],
    }
    assert extract_body(payload) == "Hi there"
    payload["parts"].pop()
    assert extract_body(payload) == "Hi there"


def _client(responses):
    calls = []

    def parse(**kwargs):
        calls.append(kwargs)
        return responses.pop(0)

    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(parse=parse)))
    return client, calls


def test_classifier_retries_once_on_schema_failure():
    good = update("Acme", Stage.OFFER)
    client, calls = _client(
        [
            SimpleNamespace(stop_reason="schema_enforcement_failed", parsed_output=None),
            SimpleNamespace(stop_reason="end_turn", parsed_output=good),
        ]
    )
    assert ClaudeClassifier(client, model="m").classify(make_email(1, 0)) == good
    assert len(calls) == 2
    assert calls[0]["output_config"] == {"effort": "low"}
    assert "<email_body>" in calls[0]["messages"][0]["content"]


def test_classifier_raises_on_refusal():
    client, calls = _client([SimpleNamespace(stop_reason="refusal", parsed_output=None)])
    with pytest.raises(ClassificationError):
        ClaudeClassifier(client, model="m").classify(make_email(1, 0))
    assert len(calls) == 1
