"""Command line: tracker setup | sync | list | stats | followups | export."""

from __future__ import annotations

import argparse
import csv
import getpass
import os
import sys
from pathlib import Path

from dotenv import load_dotenv, set_key

from .models import Stage, utcnow
from .store import Store


def _store() -> Store:
    return Store(os.getenv("TRACKER_DB", "tracker.db"))


def _gmail():
    from .gmail import GmailClient

    return GmailClient.from_files(
        os.getenv("TRACKER_GMAIL_CREDENTIALS", "credentials.json"),
        os.getenv("TRACKER_GMAIL_TOKEN", "token.json"),
    )


ENV_FILE = Path(".env")


def cmd_setup(args) -> int:
    """Ask for the API key (input hidden) and save it to .env, which git ignores."""
    print("Paste your Anthropic API key (create one in the Claude Console).")
    print("Leave it blank to skip if you signed in with `ant auth login`.")
    key = getpass.getpass("API key: ").strip()
    name = input("Your first name, for follow-up sign-offs (optional): ").strip()
    if not ENV_FILE.exists():
        ENV_FILE.touch(mode=0o600)
    if key:
        set_key(str(ENV_FILE), "ANTHROPIC_API_KEY", key)
    if name:
        set_key(str(ENV_FILE), "TRACKER_NAME", name)
    ENV_FILE.chmod(0o600)
    print(f"Saved to {ENV_FILE.resolve()}. It's in .gitignore, so it stays off GitHub.")
    return 0


NO_KEY = (
    "No Claude credentials found. Run `tracker setup` to paste your API key, "
    "or sign in with `ant auth login`."
)


def _claude_ready() -> bool:
    """Catch a missing key up front, with a message that says where to put it."""
    has_env = os.getenv("ANTHROPIC_API_KEY") or os.getenv("ANTHROPIC_AUTH_TOKEN")
    has_profile = (Path.home() / ".config" / "anthropic").exists()
    if not (has_env or has_profile):
        print(NO_KEY)
        return False
    return True


def cmd_sync(args) -> int:
    import anthropic

    if not _claude_ready():
        return 1
    store = _store()
    try:
        result = _run_sync(args, store)
    except anthropic.AuthenticationError:
        print("Claude rejected the API key. Run `tracker setup` to paste a new one.")
        return 1
    _print_sync(result)
    return 0


def _run_sync(args, store):
    from .classifier import ClaudeClassifier
    from .gmail import DEFAULT_QUERY
    from .pipeline import sync

    return sync(
        _gmail(),
        ClaudeClassifier(),
        store,
        query=args.query or DEFAULT_QUERY,
        limit=args.limit,
        progress=None if args.quiet else lambda line: print(line, file=sys.stderr),
    )


def _print_sync(result) -> None:
    print(
        f"Read {result.fetched} new emails: {result.updates} application updates, "
        f"{result.ignored} unrelated, {len(result.failed)} failed "
        f"({result.skipped_seen} already seen)."
    )
    for line in result.failed:
        print(f"  ! {line}")
    print(f"{len(result.touched)} applications changed.")


def cmd_list(args) -> int:
    apps = _store().applications()
    if not args.all:
        apps = [a for a in apps if not a.stage.is_closed]
    if not apps:
        print("No applications yet. Run `tracker sync` first.")
        return 0
    now = utcnow()
    rows = [("Company", "Role", "Stage", "Days", "Next step")]
    for a in apps:
        rows.append(
            (
                a.company[:22],
                (a.role or "-")[:34],
                a.stage.value,
                str((now - a.applied_at).days),
                (a.next_step or "")[:50],
            )
        )
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    for i, r in enumerate(rows):
        print("  ".join(cell.ljust(w) for cell, w in zip(r, widths, strict=True)).rstrip())
        if i == 0:
            print("  ".join("-" * w for w in widths))
    return 0


def cmd_stats(args) -> int:
    from .stats import funnel, response_curve, waiting_odds

    apps = _store().applications()
    if not apps:
        print("No applications yet. Run `tracker sync` first.")
        return 0
    by_stage = {s: sum(a.stage == s for a in apps) for s in Stage}
    print(
        f"{len(apps)} applications: "
        + ", ".join(f"{n} {s.value}" for s, n in by_stage.items() if n)
    )
    print("\nRates (posterior mean, 90% credible interval)")
    for r in funnel(apps):
        if r.trials:
            print(
                f"  {r.name:<26} {r.mean:5.0%}  [{r.low:.0%} to {r.high:.0%}]"
                f"  ({r.successes}/{r.trials})"
            )
    km = response_curve(apps)
    if km.events:
        med = km.median()
        print(f"\nTime to first reply (Kaplan-Meier, {km.n} applications, {km.events} replies)")
        print(
            f"  Median wait: {med:.0f} days"
            if med is not None
            else "  Median wait: not reached yet (under half have replied)"
        )
        for d in (7, 14, 30):
            print(f"  Replied within {d:>2} days: {1 - km.s(d):.0%}")
    waiting = waiting_odds(apps, horizon_days=args.horizon)
    if waiting:
        print(f"\nStill waiting: chance of a first reply in the next {args.horizon} days")
        for app, age, p in waiting:
            odds = f"{p:.0%}" if p is not None else "n/a: longer than any reply so far"
            print(f"  {app.company[:24]:<24} {age:4.0f} days  {odds}")
    if km.events < 10:
        print("\nFewer than 10 replies so far, so treat these numbers as rough.")
    return 0


def cmd_followups(args) -> int:
    from .followups import FollowUpWriter, stale

    store = _store()
    due = stale(store.applications(), days=args.days)
    if not due:
        print(
            f"Nothing to follow up on: every application has a reply or is under {args.days} days."
        )
        return 0
    name = args.name or os.getenv("TRACKER_NAME")
    if not name:
        print("Pass --name or set TRACKER_NAME so the drafts can sign off as you.")
        return 1
    if not _claude_ready():
        return 1
    writer = FollowUpWriter()
    gmail = _gmail() if args.draft else None
    for app in due:
        f = writer.write(app, name)
        print(f"\n=== {app.company}: {app.role or 'internship'} ===")
        to = f.to or "(add the recruiter yourself; the last email came from a no-reply address)"
        print(f"To: {to}")
        print(f"Subject: {f.subject}\n\n{f.body}")
        if gmail:
            gmail.create_draft(
                f.to,
                f.subject,
                f.body,
                thread_id=app.thread_id if f.to else None,
                in_reply_to=store.message_id_header(app.id) if f.to else None,
            )
            store.mark_followup_drafted(app.id)
            print("-> saved to Gmail Drafts (not sent)")
    if not args.draft:
        print("\nPreview only. Run with --draft to save these to Gmail Drafts.")
    return 0


def cmd_export(args) -> int:
    apps = _store().applications()
    with open(args.path, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["company", "role", "stage", "applied", "first_reply", "next_step", "deadline"])
        for a in apps:
            w.writerow(
                [
                    a.company,
                    a.role,
                    a.stage.value,
                    a.applied_at.date(),
                    a.first_response_at.date() if a.first_response_at else "",
                    a.next_step or "",
                    a.deadline or "",
                ]
            )
    print(f"Wrote {len(apps)} applications to {args.path}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="tracker", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("setup", help="paste your API key and name into .env")
    s.set_defaults(func=cmd_setup)

    s = sub.add_parser("sync", help="read new recruiting email and update the table")
    s.add_argument("--query", help="Gmail search query (default: recruiting keywords, 180 days)")
    s.add_argument("--limit", type=int, default=300, help="max emails to look at")
    s.add_argument("--quiet", action="store_true")
    s.set_defaults(func=cmd_sync)

    s = sub.add_parser("list", help="show open applications")
    s.add_argument("--all", action="store_true", help="include offers and rejections")
    s.set_defaults(func=cmd_list)

    s = sub.add_parser("stats", help="response rates and odds of hearing back")
    s.add_argument("--horizon", type=int, default=7, help="days ahead for reply odds")
    s.set_defaults(func=cmd_stats)

    s = sub.add_parser("followups", help="draft follow-ups for quiet applications")
    s.add_argument("--days", type=int, default=14, help="days of silence before following up")
    s.add_argument("--name", help="your first name, for the sign-off")
    s.add_argument("--draft", action="store_true", help="save drafts to Gmail (never sends)")
    s.set_defaults(func=cmd_followups)

    s = sub.add_parser("export", help="write the table to a CSV file")
    s.add_argument("path", nargs="?", default="applications.csv")
    s.set_defaults(func=cmd_export)
    return p


def main(argv: list[str] | None = None) -> int:
    load_dotenv()
    # An empty key copied from .env.example would hide an `ant auth login` profile.
    for var in ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN"):
        if os.environ.get(var) == "":
            del os.environ[var]
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
