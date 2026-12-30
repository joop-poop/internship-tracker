# internship-tracker

Reads your recruiting email, keeps every application's status in one table, tells you how likely you are to hear back, and drafts follow-ups for the ones that have gone quiet.

Built for my own summer internship search: confirmations, online assessments, interview invites and rejections land in Gmail from dozens of different systems (Workday, Greenhouse, Lever, HireVue...). This turns that pile into one up-to-date table.

```
$ tracker list --all
Company      Role        Stage       Days  Next step
-----------  ----------  ----------  ----  ---------
Optiver      SWE Intern  offer       37
Jane Street  SWE Intern  interview   45    Pick an interview slot by Oct 20
HRT          SWE Intern  assessment  40    Finish the CodeSignal test
Two Sigma    SWE Intern  applied     42
...

$ tracker stats
8 applications: 2 applied, 2 assessment, 1 interview, 1 offer, 2 rejected

Rates (posterior mean, 90% credible interval)
  Heard back at all            70%  [45% to 90%]  (6/8)
  Reached an interview         30%  [10% to 55%]  (2/8)
  Offer after an interview     50%  [13% to 86%]  (1/2)

Time to first reply (Kaplan-Meier, 8 applications, 6 replies)
  Median wait: 12 days
  Replied within  7 days: 38%
  Replied within 14 days: 50%
  Replied within 30 days: 62%
```
*(Sample data, not real results.)*

## How it works

```mermaid
flowchart LR
    G[Gmail search] --> N{seen before?}
    N -- no --> C[Claude: structured extraction]
    C -->|company, role, stage, next step| S[(SQLite)]
    S --> L[tracker list / export]
    S --> P[tracker stats]
    S --> F[tracker followups]
    F -->|draft only| D[Gmail Drafts]
```

1. **Sync.** `tracker sync` searches Gmail for recruiting keywords, skips messages it has already handled, and processes the rest oldest first.
2. **Extract.** Each email goes to Claude with a Pydantic schema (`Classification` in `models.py`) as a structured output, so the reply is always valid JSON: is this about one of my applications, which company and role, which stage, what's the next step, is there a deadline. Job alerts and newsletters come back as "not an update" and are ignored.
3. **Merge.** `store.py` matches emails to applications by normalized company and role ("Acme Inc." = "ACME"), and an email that names only the company attaches to that company's one open application. Stages only move forward: a late "thanks for applying" never undoes an interview, and a rejection stays a rejection.
4. **Follow up.** `tracker followups` finds applications with no reply after 14 days, has Claude write a short note in your voice, and saves it to Gmail Drafts for you to review. The Gmail permissions it asks for can read and create drafts, but cannot send.

## The probability part

Small samples are the whole problem with tracking your own job search: 2 interviews out of 8 applications is "25%", but it could easily be 10% or 50%. `stats.py` reports that uncertainty instead of hiding it.

- **Funnel rates** use a Beta-Binomial model. With a uniform Beta(1, 1) prior, *k* successes in *n* applications gives a Beta(1 + *k*, 1 + *n* − *k*) posterior. The table shows its mean and a 90% credible interval (from 20,000 seeded Monte Carlo draws), which visibly narrows as you apply to more places.
- **Time to first reply** uses the **Kaplan-Meier estimator**. Applications still waiting are *right-censored*: you know the wait is at least this long, not how long it will be. Throwing them out would make companies look faster than they are; KM uses them correctly. Applications where the first email seen was already an interview invite are left out, since the apply date is unknown.
- **"Will I hear back this week?"** For each application still waiting, the chance of a reply in the next 7 days given the silence so far is the conditional survival probability 1 − S(age + 7) / S(age). Past your longest wait that ended in a reply, it says so rather than reporting a made-up 0%.

The estimator is about 30 lines of plain Python and is tested against a hand-worked example in `tests/test_stats.py`.

## Setup

Requires Python 3.10+.

```bash
git clone https://github.com/joop-poop/internship-tracker
cd internship-tracker
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
```

**Claude.** Run the setup step and paste your API key when it asks:

```bash
tracker setup
```

It saves the key to a local `.env` file (hidden input, owner-only permissions). `.env` is in `.gitignore`, so the key never goes to GitHub. You can also edit `.env` by hand, using `.env.example` as the template. Create a key in the Claude Console, or skip the key and sign in instead:

```bash
ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart
```

`tracker list` and `tracker stats` work without a key; only `sync` and `followups` call Claude.

The default model is `claude-opus-5-6`, which needs 30-day data retention on your Anthropic organization. Set `TRACKER_MODEL` in `.env` to use another model.

**Gmail.**

1. In [Google Cloud Console](https://console.cloud.google.com/), create a project and enable the **Gmail API**.
2. Under **Google Auth Platform**, set up the consent screen as *External* and add your own Gmail address as a test user.
3. Create an **OAuth client ID** of type *Desktop app*, download the JSON, and save it as `credentials.json` in this folder.
4. The first `tracker sync` opens a browser to sign in, then saves `token.json` so you only do this once.

`credentials.json`, `token.json`, `.env` and `tracker.db` are all in `.gitignore`. Keep them out of git.

## Usage

```bash
tracker setup                     # paste your API key (saved to .env, never committed)
tracker sync                      # read new recruiting email (last 180 days, up to 300 messages)
tracker sync --query 'newer_than:7d'   # or any Gmail search
tracker list                      # open applications
tracker list --all                # include offers and rejections
tracker stats                     # rates, reply times, odds of hearing back
tracker followups --name Jasper   # preview follow-ups for quiet applications
tracker followups --name Jasper --draft   # save them to Gmail Drafts (never sends)
tracker export applications.csv   # for a spreadsheet
```

## Privacy

- Email text is sent to the Claude API to be classified. Nothing else leaves your machine; the table lives in a local SQLite file.
- The tool can read mail and create drafts. It has no permission to send, delete, or label anything.
- The prompt tells Claude to treat email text as data, not instructions, and the only thing Claude can produce is the fixed schema or a draft you read before sending.

## Tests

```bash
pytest          # store merging rules, Kaplan-Meier math, sync pipeline, retry handling
ruff check .
```

The tests use fake Gmail and Claude clients, so they run offline and cost nothing. CI runs them on Python 3.10, 3.12 and 3.13.

## Ideas for later

- `tracker ask "which applications have deadlines this week?"` with Claude calling the store as tools
- Calendar events for interview times and assessment deadlines
- A small web dashboard with the survival curve plotted
