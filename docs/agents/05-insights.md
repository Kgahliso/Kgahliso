# Agent 5 — Executive Business Intelligence

Reads across the other four agents and tells the owner what the numbers mean
together, weekly, in something they will actually read on a phone.

## Metrics are computed, never generated

`kpis.py` computes every metric in SQL or Python and hands it to the model as
fact. The prompt states that these are facts and forbids recomputing, adjusting
or adding to them.

An owner making a decision on a number needs that number to be reproducible.

| Family | Metrics |
|---|---|
| Finance | Invoiced, receivables, overdue value and share, DSO, largest debtor's share of the book |
| Sales | New leads, qualified pipeline, conversations handled, lead conversion, share handled without a human |
| Tender | Tenders assessed, worth bidding, open bid pipeline |

## Only what the client pays for

`InsightsAgent._subscribed()` filters metrics to agents with an active or trial
subscription, and `coverage_note` states what the brief does **not** cover.

Two reasons. A dashboard full of empty panels for unsold agents reads as a
broken product. And a thin week must never be mistaken for a quiet business —
if collections is not running, the brief says so rather than implying there is
nothing owed.

## Alerts fire before the model sees anything

Rule-based, in `KpiEngine.alerts()`:

| Alert | Trigger | Severity |
|---|---|---|
| Statutory submissions overdue | Any overdue obligation instance | critical |
| Over half the book overdue | Overdue share ≥ 50% | critical |
| Debtor concentration | One customer ≥ 40% of receivables | warning |
| Recommended tenders closing | A `bid` tender closing within 7 days | warning |
| Adverse metric movement | A material move in the wrong direction | warning |

The compliance alert names the consequence that actually matters to an SME:
outstanding returns break Tax Compliance Status, which ends tender bidding and
holds up payment from government customers.

## Noise control

A movement under 10% is not surfaced. Manufacturing insight from a 3% wobble
trains the owner to ignore the brief, which costs us the week when something
real happens.

The prompt also requires the agent to say a quiet week was quiet, and to say when
data is thin because an agent has only just been switched on, rather than drawing
conclusions from two data points.

## What the brief is for

Not the numbers — the owner can see numbers. The connection between them:

- Sales rising while receivables rise faster is not growth, it is lending to
  customers.
- High containment with falling conversion means the agent is deflecting work,
  not selling.
- One customer holding 40% of the book is a cash-flow risk long before it is a
  bad debt.

Actions must name the actual customer, invoice, tender or filing. "Improve
collections" is not an action. "Call Sipho at Mahlangu Trading about the R84 000
on invoice 1042, now 62 days over" is.

## Ask your data

`POST /v1/insights/ask` answers a question strictly from computed metrics. When
the data cannot answer it, the agent returns `answerable: false` and names what
would be needed — usually which agent would have to be switched on.

It never estimates from what is typical for a business of that size. The entire
value of the answer is that it came from their records.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/insights/brief` | Weekly or monthly executive brief |
| POST | `/v1/insights/ask` | Question answered from the client's own metrics |
| POST | `/v1/insights/briefs/{id}/delivered` | Mark as delivered |

`kpi_snapshots` stores each period's values so trends survive a data source
being disconnected.

## Sold as an add-on only

Never sold standalone. With fewer than two other agents running it has nothing
to report and will disappoint, which costs the reference. See `sales/pricing.md`.

## Known gap

No cash-flow forecast. The agent reports position, not projection. This is the
most requested thing in every demo and needs bank balance data the platform does
not currently ingest — see `docs/roadmap.md`.
