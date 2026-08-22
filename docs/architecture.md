# Architecture

## The decision that shapes everything else

We sell five products to businesses that cannot afford a mistake. The
architecture follows from one rule:

> A model never decides anything a client could be argued with about.

An SME owner signs the tender declaration. They answer to SARS. They have to
keep the customer they just chased for money. When our agent produces a
deadline, a price, a preference-point score or a payment demand, that output has
to be defensible line by line — by us, to them, and by them, to a third party.

So the system is split by *how contestable the output is*, not by technology:

| Kind of work | Where it lives | Why |
|---|---|---|
| "When X happens, call Y, then send Z" | n8n workflow | Visible, editable, a non-engineer can see what runs when |
| Arithmetic, eligibility, deadlines, permissions | Python service | Needs tests, review, and a git history |
| Reading unstructured documents, writing prose, classifying intent | Claude | Genuinely the best tool, and the output is reviewable |

## Why low-code orchestration plus a thin service

The alternative shapes were considered and rejected:

**Everything in n8n.** Fast to a first demo, then it stops. Preference-point
arithmetic in a Code node cannot be unit tested, cannot be reviewed in a diff,
and cannot be reasoned about when a client disputes a number. Five clients in,
every workflow is a fork of every other workflow.

**Everything in Python.** Loses the thing that makes n8n worth having: a
Technocede operator who is not an engineer can look at a client's workflow,
see that the WhatsApp send is failing, and fix the credential. That matters more
than architectural purity when the support burden is real.

**The split we chose** keeps the contestable logic under test and the plumbing
where an operator can see it. The cost is a network hop and a signing scheme,
which is a good trade.

## Request path

```
   Meta / eTenders / Xero / cron
              │
              ▼
      ┌───────────────┐
      │  n8n workflow │   validates provider signatures, shapes the payload
      └───────┬───────┘
              │  X-Tenant-Id + X-Technocede-Timestamp + X-Technocede-Signature
              ▼
      ┌────────────────────────────────────────────┐
      │  agent-services (FastAPI)                  │
      │                                            │
      │  verify_signature  ── HMAC, skew window    │
      │  get_tenant        ── resolve tenant       │
      │  require_agent     ── entitlement check    │
      │        │                                   │
      │        ▼                                   │
      │  deterministic layer  scoring / ageing /   │
      │        │              deadlines            │
      │        ▼                                   │
      │  LLMClient.structured  ─────────────────►  │──► Claude API
      │        │               cached prefix,      │
      │        ▼               Pydantic output     │
      │  guardrail enforcement  (rule beats model) │
      │        │                                   │
      │        ▼                                   │
      │  persist + audit                           │
      └────────────────────┬───────────────────────┘
                           ▼
                  Postgres · Redis
```

Three checks run before any work happens, in this order, and each is a
dependency in the route signature rather than a convention:

1. **`verify_signature`** — HMAC-SHA256 over `{timestamp}.{raw body}`, compared
   in constant time, with a 5-minute skew window so a captured request cannot be
   replayed tomorrow.
2. **`get_tenant`** — resolves `X-Tenant-Id`, accepting a UUID or a slug.
3. **`require_agent(AgentSlug.X)`** — refuses if the tenant has not bought this
   agent, or if the subscription is suspended. Entitlement is in the request
   path, so calling an endpoint directly does not get around it.

## Multi-tenancy

Single database, `tenant_id` on every business row, every query filtered. Not
schema-per-tenant and not database-per-tenant, because:

- The client base is SMEs. Hundreds of tenants at modest volume each. A schema
  per tenant means hundreds of migrations to run and a migration failure that
  affects one client and not the others — worse operationally, not better.
- Cross-tenant queries are needed for our own business (usage, billing, model
  spend per client) and are trivial in one database.

The isolation guarantee therefore rests on the query layer, so it is tested
directly: `test_one_tenants_invoices_are_invisible_to_another`.

Row-level security in Postgres is the obvious hardening step and is on the
roadmap. It is not in place today, and the isolation currently depends on
`TenantContext` being used correctly — which is why every service takes a
`TenantContext` rather than a raw session.

## The LLM layer

`app/llm.py` is the only place the Anthropic SDK is touched. Two things drive it:

**Cost per tenant.** Requests are laid out strictly stable-to-volatile:

```
system[0]  agent instructions   frozen, cached      ← same for every tenant
system[1]  tenant context       cached, 1h TTL      ← changes when the client edits
messages   the actual request   volatile            ← never cached
```

Prompt caching is a prefix match, so any drift in the first two blocks costs the
cache. The tenant block uses a 1-hour TTL because a client's catalogue and
profile change rarely, which pays for itself on low-traffic tenants. A cache
miss on a large request logs a warning, because a silent cache miss is a margin
leak that surfaces only on the invoice.

**Structured output.** Every call returns a validated Pydantic model via
`messages.parse()`. An n8n node branches on `send_allowed` or `decision`; it
never regexes prose.

Refusals are treated as routing, not failure: a `stop_reason == "refusal"`
becomes a 422 with `action: escalate_to_human`, which is exactly what should
happen to a message the model would not write.

## The guardrail pattern

Each agent applies the same shape after the model returns:

| Agent | The model may produce | The rule that overrides it |
|---|---|---|
| Sales | A reply citing a SKU | Unknown SKU → reply replaced with a holding message, escalated, audited |
| Sales | An intent | Opt-out keywords are matched *before* any model call, so an outage cannot break opt-out |
| Tender | A bid recommendation | A disqualifier forces `no_bid` regardless, and the override is audited |
| Collections | `requires_human_approval: false` | Final notice and beyond always require approval |
| Collections | A reconciliation match | Anything short of `exact` is marked for review |
| Compliance | A briefing | The model is given dates and forbidden to compute them |
| Insights | A narrative | Metrics are computed in SQL; the model narrates only |

## Data model notes

- **Money is integer cents in ZAR.** Floats never touch a balance.
- **Timestamps are UTC**, presented in `Africa/Johannesburg`.
- **`audit_events` is append-only** and carries token usage per call, which is
  what lets us price the product and answer "why did the bot say that".
- **`contacts.consent_basis`** records the POPIA lawful basis per contact, and
  differs by agent: a customer who messaged us is `legitimate_interest`, a
  debtor synced from Xero is `contract`. That distinction changes what we are
  allowed to send them.

## What is deliberately absent

- **A queue between n8n and the services.** n8n already retries with backoff and
  keeps execution history. A second queue would add a second place to look when
  something is stuck.
- **A vector store.** No agent needs semantic retrieval yet. The catalogue is
  small enough to put in the cached prefix, and doing so is both cheaper and
  more faithful than retrieving over it.
- **A separate service per agent.** Five deployables for five modules that share
  a database and a tenant model would be cost and ceremony without isolation.
  The split point, if it comes, is the tender document processing — it is the
  only workload with a different resource profile.
