from conftest import make_email, update

from tracker.models import Stage


def test_new_application_then_interview(store):
    store.record(make_email(1, 0), update("Acme Inc.", Stage.APPLIED))
    store.record(make_email(2, 9), update("ACME", Stage.INTERVIEW, next_step="Pick a time"))
    [app] = store.applications()
    assert app.company == "Acme Inc."
    assert app.stage == Stage.INTERVIEW
    assert app.next_step == "Pick a time"
    assert (app.first_response_at - app.applied_at).days == 9


def test_stage_never_moves_backwards(store):
    store.record(make_email(1, 0), update("Acme", Stage.INTERVIEW))
    store.record(make_email(2, 1), update("Acme", Stage.ASSESSMENT))
    assert store.applications()[0].stage == Stage.INTERVIEW


def test_closed_application_stays_closed(store):
    store.record(make_email(1, 0), update("Acme", Stage.APPLIED))
    store.record(make_email(2, 5), update("Acme", Stage.REJECTED))
    store.record(make_email(3, 6), update("Acme", Stage.OFFER))
    assert store.applications()[0].stage == Stage.REJECTED


def test_company_only_email_attaches_to_single_open_app(store):
    store.record(make_email(1, 0), update("Citadel", Stage.APPLIED, role="Quant Research Intern"))
    store.record(make_email(2, 3), update("Citadel", Stage.ASSESSMENT, role=None))
    [app] = store.applications()
    assert app.stage == Stage.ASSESSMENT
    assert app.role == "Quant Research Intern"


def test_two_roles_at_one_company_stay_separate(store):
    store.record(make_email(1, 0), update("Jane Street", Stage.APPLIED, role="SWE Intern"))
    store.record(make_email(2, 1), update("Jane Street", Stage.APPLIED, role="Trading Intern"))
    assert len(store.applications()) == 2


def test_irrelevant_email_is_skipped(store):
    from conftest import IRRELEVANT

    assert store.record(make_email(1, 0), IRRELEVANT) is None
    assert store.applications() == []
