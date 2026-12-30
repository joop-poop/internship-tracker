import math
from datetime import timedelta

from conftest import T0, make_email, update

from tracker.models import Stage
from tracker.stats import KaplanMeier, beta_rate, funnel, response_curve, waiting_odds


def test_kaplan_meier_matches_hand_calculation():
    # Times 2, 3(censored), 5, 5, 8(censored). At t=2: 4/5. At t=5: 4/5 * (1 - 2/3).
    km = KaplanMeier([2, 3, 5, 5, 8], [True, False, True, True, False])
    assert km.s(1) == 1.0
    assert math.isclose(km.s(2), 0.8)
    assert math.isclose(km.s(4), 0.8)
    assert math.isclose(km.s(5), 0.8 / 3)
    assert km.median() == 5


def test_conditional_reply_odds():
    km = KaplanMeier([2, 3, 5, 5, 8], [True, False, True, True, False])
    # Waited 3 days: S(3)=0.8, S(10)=0.8/3, so P(reply within 7) = 1 - 1/3.
    assert math.isclose(km.p_reply_within(3, 7), 2 / 3)
    assert km.p_reply_within(6, 7) is None  # past the last observed reply


def test_beta_rate_interval_contains_mean_and_narrows_with_data():
    small = beta_rate("x", 3, 10)
    big = beta_rate("x", 300, 1000)
    assert small.low < small.mean < small.high
    assert math.isclose(small.mean, 4 / 12)
    assert (big.high - big.low) < (small.high - small.low)


def test_funnel_and_curve_from_store(store):
    store.record(make_email(1, 0), update("A", Stage.APPLIED))
    store.record(make_email(2, 4), update("A", Stage.INTERVIEW))
    store.record(make_email(3, 6), update("A", Stage.OFFER))
    store.record(make_email(4, 0), update("B", Stage.APPLIED))
    store.record(make_email(5, 10), update("B", Stage.REJECTED))
    store.record(make_email(6, 0), update("C", Stage.APPLIED))
    store.record(make_email(7, 2), update("D", Stage.INTERVIEW))  # no confirmation seen
    apps = store.applications()

    heard, interviewed, offer = funnel(apps)
    assert (heard.successes, heard.trials) == (3, 4)
    assert (interviewed.successes, interviewed.trials) == (2, 4)
    assert (offer.successes, offer.trials) == (1, 2)

    now = T0 + timedelta(days=20)
    km = response_curve(apps, now)
    assert km.n == 3  # D is left out: we never saw when it was applied to
    assert km.events == 2
    [(app, age, p)] = waiting_odds(apps, now=now)
    assert app.company == "C" and round(age) == 20
