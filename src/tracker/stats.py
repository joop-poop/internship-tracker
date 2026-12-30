"""Probability estimates from your own application history.

Two models, both small enough to read in a minute:

1. Funnel rates with uncertainty. Each rate (response, interview, offer) is a binomial
   proportion with a uniform Beta(1, 1) prior, so the posterior is Beta(1 + k, 1 + n - k).
   With 12 applications a "25% response rate" could easily be 10% or 45%; the credible
   interval says so instead of hiding it.

2. Time to first response, using the Kaplan-Meier estimator. Applications that haven't
   heard back yet are right-censored: we only know the wait is *at least* this long.
   Dropping them would make companies look faster than they are. From the survival curve
   S(t) = P(no reply by day t) we get, for each open application, the chance of a reply
   in the next week given the silence so far: 1 - S(age + 7) / S(age).
"""

from __future__ import annotations

import random
from bisect import bisect_right
from dataclasses import dataclass
from datetime import datetime

from .models import Application, Stage, utcnow


@dataclass(frozen=True)
class Rate:
    name: str
    successes: int
    trials: int
    mean: float
    low: float  # 5th percentile
    high: float  # 95th percentile


def beta_rate(name: str, k: int, n: int, *, samples: int = 20_000, seed: int = 0) -> Rate:
    """Posterior mean and 90% credible interval for k successes in n trials."""
    a, b = 1 + k, 1 + (n - k)
    rng = random.Random(seed)
    draws = sorted(rng.betavariate(a, b) for _ in range(samples))
    return Rate(
        name=name,
        successes=k,
        trials=n,
        mean=a / (a + b),
        low=draws[int(0.05 * samples)],
        high=draws[int(0.95 * samples)],
    )


def funnel(apps: list[Application]) -> list[Rate]:
    def reached(app: Application, stages: set[Stage]) -> bool:
        return app.stage in stages or any(s in stages for _, s in app.events)

    later = {Stage.INTERVIEW, Stage.OFFER}
    interviewed = [a for a in apps if reached(a, later)]
    return [
        beta_rate("Heard back at all", sum(a.responded for a in apps), len(apps)),
        beta_rate("Reached an interview", len(interviewed), len(apps)),
        beta_rate(
            "Offer after an interview",
            sum(a.stage == Stage.OFFER for a in interviewed),
            len(interviewed),
        ),
    ]


class KaplanMeier:
    """Survival curve for 'days until the first reply'."""

    def __init__(self, durations: list[float], observed: list[bool]):
        if len(durations) != len(observed):
            raise ValueError("durations and observed must be the same length")
        self.n = len(durations)
        self.events = sum(observed)
        pairs = sorted(zip(durations, observed, strict=True))
        self.times: list[float] = []
        self.survival: list[float] = []
        at_risk, s, i = len(pairs), 1.0, 0
        while i < len(pairs):
            t = pairs[i][0]
            deaths = removed = 0
            while i < len(pairs) and pairs[i][0] == t:
                deaths += pairs[i][1]
                removed += 1
                i += 1
            if deaths:
                s *= 1 - deaths / at_risk
                self.times.append(t)
                self.survival.append(s)
            at_risk -= removed

    def s(self, t: float) -> float:
        """P(no reply by day t). Flat after the last observed reply."""
        idx = bisect_right(self.times, t)
        return 1.0 if idx == 0 else self.survival[idx - 1]

    def median(self) -> float | None:
        for t, s in zip(self.times, self.survival, strict=True):
            if s <= 0.5:
                return t
        return None  # fewer than half have heard back so far

    def p_reply_within(self, age: float, horizon: float) -> float | None:
        """P(reply in the next `horizon` days | no reply after `age` days).

        None when `age` is past the longest wait that ended in a reply: the curve has no
        information there, and reporting 0% would overstate what we know.
        """
        now = self.s(age)
        if now <= 0 or not self.times or age > self.times[-1]:
            return None
        return 1 - self.s(age + horizon) / now


def _days(a: datetime, b: datetime) -> float:
    return (b - a).total_seconds() / 86_400


def response_curve(apps: list[Application], now: datetime | None = None) -> KaplanMeier:
    """Fit on applications whose first email was the application itself.

    If the first email we saw was already an interview invite, we don't know when you
    applied, so that application can't tell us how long companies take.
    """
    now = now or utcnow()
    durations, observed = [], []
    for app in apps:
        if not app.events or app.events[0][1] != Stage.APPLIED:
            continue
        if app.first_response_at is not None:
            durations.append(max(0.0, _days(app.applied_at, app.first_response_at)))
            observed.append(True)
        else:
            durations.append(max(0.0, _days(app.applied_at, now)))
            observed.append(False)
    return KaplanMeier(durations, observed)


def waiting_odds(
    apps: list[Application], horizon_days: float = 7, now: datetime | None = None
) -> list[tuple[Application, float, float | None]]:
    """For each application still waiting on a first reply: (app, days waited, P(reply soon))."""
    now = now or utcnow()
    km = response_curve(apps, now)
    out = []
    for app in apps:
        if app.responded or app.stage.is_closed:
            continue
        age = _days(app.applied_at, now)
        p = km.p_reply_within(age, horizon_days) if km.events else None
        out.append((app, age, p))
    return sorted(out, key=lambda row: row[1])
