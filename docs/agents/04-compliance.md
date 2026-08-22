# Agent 4 — SARS & Compliance Intelligence

Builds a South African SME's statutory calendar and explains it in language the
owner can act on.

## No model ever produces a date

This is the whole design. `deadlines.py` computes every date from
`app/data/sars_obligations.yaml` and the tenant's own circumstances. The model
is handed those dates and explicitly forbidden — in the prompt — to calculate,
recall or adjust one.

A plausible invented deadline is the failure mode that would cost a client money
and us the account.

## Public holidays are computed, not tabulated

`holidays.py` derives the calendar for any year:

- Fixed dates from the Public Holidays Act 36 of 1994.
- Good Friday and Family Day from the Gregorian computus. Verified against known
  Easter dates for 2024–2027.
- The **s2(1) Sunday rule**: a public holiday falling on a Sunday makes the
  following Monday a public holiday too. Women's Day 2026 falls on a Sunday, so
  Monday 10 August 2026 is not a business day — and CIPC's 30-business-day count
  steps over it.

Once-off proclaimed holidays (election days, days of mourning) are added through
`EXTRA_HOLIDAYS` at deploy time; they cannot be computed.

## Obligations covered

| Code | Rule | Applies when |
|---|---|---|
| `EMP201` | 7th of the following month, rolled back to the previous business day | Has employees |
| `VAT201` | Last business day of the month after the period, Category A/B/C | VAT registered |
| `EMP501` | Interim and annual reconciliations | Has employees |
| `IRP6_1` | Last day of the sixth month of the year of assessment | Provisional taxpayer |
| `IRP6_2` | Last day of the year of assessment | Provisional taxpayer |
| `IRP6_3` | Six months after year end — **seven for a February year end** | Optional |
| `ITR14` | Twelve months after year end | Always |
| `CIPC_AR` | 30 business days after the incorporation anniversary | Always |
| `COIDA_ROE` | Annual Return of Earnings | Has employees |

Worked example, a February year end with Category B VAT and employees:

```
2026-06-05  EMP201  2026-05    (the 7th is a Sunday)
2026-07-31  VAT201  2026-06    (last business day of July)
2026-08-27  CIPC_AR 2026       (30 business days after 15 July, skipping 10 Aug)
2026-08-31  IRP6_1  FY2027     (sixth month of the year of assessment)
2026-09-30  IRP6_3  FY2026     (February year end → seven months)
2027-02-26  IRP6_2  FY2027     (28 Feb is a Sunday)
```

## Derived versus announced dates

Two classes, and the distinction is surfaced to the client:

**Derived** dates follow from statute and the client's own dates. They are
computed and presented as fact.

**Announced** dates — the EMP501 reconciliation windows, the COIDA filing
season, the ITR14 filing season — are published annually by the authority and
have moved. These carry `announced: true` in the ruleset. The engine still
computes a date so the client is never left without a reminder, but every output
labels it provisional and says to confirm it against the current official
notice.

Presenting an announced date as certain would be the easy thing to do and the
wrong one.

## What it is not

It does not integrate with eFiling, does not hold eFiling credentials, does not
submit anything, and does not compute a tax liability. That boundary keeps the
product out of tax-practitioner territory and away from the client's most
sensitive credential.

Every calendar carries the disclaimer that it is not tax advice, and the
briefing prompt routes anything needing judgement to the client's accountant.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/v1/compliance/calendar` | The calendar — pure arithmetic, no model call |
| POST | `/v1/compliance/calendar/preview` | What-if against a supplied profile, used during onboarding |
| POST | `/v1/compliance/briefing` | Plain-English briefing built strictly from the calendar |
| GET | `/v1/compliance/reminders` | Which obligations the cadence says to nudge today |
| POST | `/v1/compliance/submissions` | Record a filing; stops reminders for that period |

Lookback is on by default (90 days) so a client onboarding mid-year sees what
they have already missed. In practice most clients discover something overdue in
week one, and that moment is what sells the second agent.

## Ruleset maintenance

`app/data/sars_obligations.yaml` carries a review date and a named owner.

**Review procedure**, annually before the tax year opens on 1 March, and
whenever SARS publishes a change:

1. Check the SARS external guides for each obligation's due-date rule. The rules
   themselves change rarely; the announced windows change often.
2. Confirm the current EMP501 interim and annual reconciliation windows, and the
   COIDA filing season, then update those variants.
3. Confirm the VAT category period-end months.
4. Add any newly proclaimed public holiday to `EXTRA_HOLIDAYS`.
5. Update `Last reviewed` and record what was checked against.

Never change a date from memory. If a rule cannot be confirmed, mark the
obligation `announced: true` so its output is labelled provisional rather than
presented as fact.
