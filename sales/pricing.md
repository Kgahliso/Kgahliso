# Pricing

> **Internal.** Figures are ex-VAT in rands. Model costs are estimates computed
> from the method below — recompute them against current API pricing and the
> current exchange rate before quoting a large deal, and against real
> `audit_events` data once a client is live.

## The model: per-agent subscription plus a setup fee

Each agent is sold separately, monthly, on a 12-month term. Onboarding is a
separate once-off fee.

**Why per-agent rather than one bundle.** The five agents solve five different
pains, and no SME feels all five at once. A business bleeding cash feels
collections. A construction firm feels tenders. Selling one agent gets us in at
a price nobody has to think about, and the second agent is a far easier
conversation than the first. A bundle-only offer makes every first sale a
big sale.

**Why a setup fee.** Onboarding is real work — WhatsApp Business verification,
template approval, an accounting connection, the client's catalogue and company
profile, and tuning the agent's voice. Giving it away trains clients to treat
the whole thing as free, attracts the ones who will never activate, and burns
the delivery capacity we need for clients who will. It also filters: a business
that will not pay for setup will not do the work onboarding requires of them.

## Rate card

### 1. Sales & WhatsApp Agent

| Plan | Monthly | Included conversations | Beyond |
|---|---|---|---|
| Starter | R2,500 | 500 | R4 each |
| Growth | R4,500 | 2,000 | R3 each |
| Scale | R8,500 | 6,000 | R2 each |

**Setup: R12,500.** WhatsApp Business verification, template submission,
catalogue load, voice tuning, escalation routing.

A conversation is one customer thread in a calendar month, however many messages
it contains. Priced that way because it is the unit the client understands, and
because it does not punish them for the agent doing its job well.

Meta's per-message charges are a pass-through and are billed at cost. Say so
explicitly in the proposal — a client discovering a Meta invoice they were not
warned about is a churn event.

### 2. Tender Intelligence Agent

| Plan | Monthly | Included | Beyond |
|---|---|---|---|
| Starter | R3,500 | 100 tenders assessed | R25 each |
| Growth | R6,500 | 400 assessed, 5 response drafts | R20 / R750 |
| Scale | R11,000 | 1,200 assessed, 20 response drafts | R15 / R600 |

**Setup: R15,000.** Company profile, CIDB and B-BBEE capture, past-project
library, category and geography configuration, source setup.

The highest price of the five because the value is the least ambiguous: one won
tender pays for several years of subscription. Also the one where saying *no* is
worth most — an owner who stops chasing four unsuitable tenders a month has
bought back a week.

### 3. Finance & Collections Agent

| Plan | Monthly | Included | Beyond |
|---|---|---|---|
| Starter | R2,500 | 150 open invoices | R10 each |
| Growth | R4,500 | 600 open invoices | R7 each |
| Scale | R7,500 | 2,000 open invoices | R5 each |

**Setup: R10,000.** Accounting connection, ageing rules, tone calibration,
approval routing, banking detail verification.

**Not priced on a percentage of recoveries.** It would price better and it
would be a mistake: contingency-based debt recovery moves us toward regulated
debt-collection territory, and it gives us a financial interest in chasing
harder than the client's customer relationship can stand. The product's whole
argument is that it collects without damaging relationships. Do not sell it in
a way that contradicts that.

### 4. SARS & Compliance Agent

| Plan | Monthly | Included |
|---|---|---|
| Starter | R1,500 | Calendar and reminders, one entity |
| Growth | R2,750 | Plus briefings, document checklists, submission tracking |
| Scale | R4,500 | Up to five entities (group structures) |

**Setup: R7,500.** Obligation profiling — year end, VAT category, employee
status, incorporation date — and a review of what is already overdue.

**This is the land offer.** Cheapest, fastest to value, hardest to argue with,
and it produces a result in the first week: a client who onboards mid-year
almost always discovers something already overdue. That moment is what sells
the second agent.

### 5. Executive Insights Agent

| Plan | Monthly |
|---|---|
| Add-on | R2,000 |

**Setup: R5,000.**

**Only sold alongside at least two other agents.** On its own it has nothing to
report and will disappoint — the brief is only as good as the data the other
agents produce. Refusing to sell it standalone protects the reference.

### Suite

All five at Growth tier: **R16,500/month** against a list of R20,250 — an 18%
discount. Setup **R35,000** against a list of R50,000.

Sell this to a client who has already run one agent successfully. Leading with
it makes the first conversation about R18,000 instead of R1,500.

## Discounting

| Lever | Limit | Note |
|---|---|---|
| Annual prepayment | 10% | Cash up front is worth it at this stage |
| Second agent | 10% off the lower-priced one | The expansion play |
| Third agent onward | 15% off | |
| Reference client (named, case study, reference calls) | Up to 25% for 12 months | First three clients only, and get the commitment in writing |
| Setup fee | Never to zero | Discount to 50% at most. Free setup attracts clients who never activate |

Floor: **R1,200/month** on any single agent. Below that the support cost of an
SME client exceeds the revenue.

## Unit economics

Model cost per agent per month, computed from the method below. **These are
estimates for planning.** Recompute before quoting a large deal.

Assumptions: Claude Opus 5 at $5/MTok input, $25/MTok output, cached reads at
0.1× input. Prompt cache holding on the frozen instruction block and the
per-tenant context. Exchange rate **R18.50/USD — verify the current rate.**

**Worked example, Sales agent on the Growth plan (2,000 conversations):**

| Component | Per model call |
|---|---|
| Cached prefix (~6,000 tokens at $0.50/MTok) | $0.0030 |
| Uncached input (~500 tokens at $5/MTok) | $0.0025 |
| Output (~400 tokens at $25/MTok) | $0.0100 |
| **Total** | **≈ $0.0155** |

At roughly 3 model calls per conversation, 2,000 conversations ≈ 6,000 calls
≈ **$93/month ≈ R1,720**. Against R4,500 revenue, that is roughly 62% gross
margin on model cost alone, before infrastructure and support.

| Agent | Plan | Est. model cost/month | Revenue | Gross margin |
|---|---|---|---|---|
| Sales | Growth | ~R1,720 | R4,500 | ~62% |
| Tender | Growth | ~R2,400 | R6,500 | ~63% |
| Collections | Growth | ~R900 | R4,500 | ~80% |
| Compliance | Growth | ~R120 | R2,750 | ~96% |
| Insights | Add-on | ~R200 | R2,000 | ~90% |

Tender is the most expensive to run — bid documents are long — and the shape of
its plan reflects that: response drafts are metered separately because a single
16,000-token draft costs more than a month of the Compliance agent.

Compliance is nearly pure margin because most of it is arithmetic, not model
calls. That is why it can be the land offer.

**Shared infrastructure** (af-south-1: Fargate, RDS Multi-AZ, ElastiCache, ALB,
two NAT gateways) is a fixed monthly cost independent of client count at this
scale. Spread across the first ten clients it is material; across fifty it is
noise. Model it as a fixed cost when setting the floor price, not as a per-client
charge.

**Verifying margin per client**, once live:

```sql
SELECT tenant_id, agent,
       count(*)                          AS calls,
       sum(input_tokens)                 AS uncached_in,
       sum(cached_tokens)                AS cached_in,
       sum(output_tokens)                AS out
FROM audit_events
WHERE llm_model IS NOT NULL
  AND created_at >= date_trunc('month', now())
GROUP BY tenant_id, agent;
```

Multiply by current rates. If a client's cost is running above a third of their
subscription, look at the cache hit rate before looking at the price.

## What to watch

- **Cache hit rate is the margin.** An agent whose prompt prefix drifts costs
  several times more to run. `docs/deployment.md` has the query.
- **The Tender response drafts are the cost tail.** Meter them; never include
  them "unlimited" in a plan.
- **A client who forwards every WhatsApp enquiry to a human anyway** is paying
  for a Starter plan and getting nothing. That is a churn signal to act on in
  month two, not a revenue stream to protect.
