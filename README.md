# Technocede Agent Platform

Five AI agents built to be sold as subscription products to South African SMEs,
not delivered as one-off automation projects.

| # | Agent | What the client buys | Code |
|---|---|---|---|
| 1 | **Sales & WhatsApp** | Answers customers on WhatsApp in their own language, qualifies the lead, hands a warm one to a person | `app/agents/sales` |
| 2 | **Tender Intelligence** | Watches public procurement and says which tenders are worth bidding — and which are not | `app/agents/tender` |
| 3 | **Finance & Collections** | Works the debtors book daily without wrecking customer relationships | `app/agents/collections` |
| 4 | **SARS & Compliance** | A statutory calendar the owner actually reads, with nothing invented | `app/agents/compliance` |
| 5 | **Executive Insights** | One weekly brief that says what the numbers mean together | `app/agents/insights` |

## The shape of the thing

Orchestration lives in **n8n**. Judgement, arithmetic and guardrails live in a
**thin FastAPI service**. That split is deliberate:

- A workflow canvas is the right place for "when a WhatsApp message arrives,
  call this, then send that" — it is visible, editable, and a non-engineer can
  see what runs when.
- It is the wrong place for preference-point arithmetic, SARS deadline
  calculation, prompt construction, or POPIA controls. Those need tests, review
  and a git history.

```
WhatsApp ─┐
eTenders ─┤
Xero    ──┼──►  n8n workflows  ──HMAC-signed──►  agent-services (FastAPI)
Schedule ─┘     (orchestration)                   │  prompts + caching
                                                  │  scoring & deadline maths
                                                  │  POPIA redaction + audit
                                                  ▼
                                          Postgres · Redis · Claude API
```

Everything runs in **AWS af-south-1 (Cape Town)**. Client personal information
stays in South Africa, which is the shortest answer to the first question every
prospect's accountant asks.

## The rule that runs through all five agents

**A model never decides anything a client could be argued with about.**

Preference points, CIDB eligibility, SARS deadlines, ageing buckets, which
invoice to chase, whether a message may be sent at all — all computed in Python,
all tested. The model reads unstructured documents, writes prose, and classifies
intent. Where the two disagree, the rule wins and the override is written to the
audit log.

That is not caution for its own sake. It is what makes the product sellable to a
business owner who has to sign the tender declaration, answer to SARS, and keep
the customer.

## Getting started

```bash
make setup      # virtualenv and dependencies
make up         # Postgres, Redis, agent-services and n8n locally
make schema     # create the tables
make check      # lint, tests, workflow and Terraform validation
```

Then import `n8n/workflows/*.json` into the n8n editor at http://localhost:5678.

Tests need a Postgres — the schema uses JSONB, native enums and UUID columns, so
a SQLite stand-in would pass things production fails.

## Where to look next

| I want to... | Read |
|---|---|
| Understand the architecture and its trade-offs | [`docs/architecture.md`](docs/architecture.md) |
| Answer a client's POPIA questions | [`docs/popia-compliance.md`](docs/popia-compliance.md) |
| Connect WhatsApp, Xero or a tender feed | [`docs/integrations.md`](docs/integrations.md) |
| Deploy to af-south-1 | [`docs/deployment.md`](docs/deployment.md) |
| Onboard a paying client | [`docs/onboarding-playbook.md`](docs/onboarding-playbook.md) |
| Understand one agent in depth | [`docs/agents/`](docs/agents/) |
| Price, pitch or propose | [`sales/`](sales/) |

## Repository layout

```
services/agent-services/   FastAPI service — the five agents and the platform core
  app/agents/<agent>/        schemas, prompts, deterministic logic, orchestration
  app/data/                  editable rulesets (SARS obligations, tender rules)
  tests/                     180 tests, run against real Postgres
n8n/workflows/             importable workflow JSON, one per agent flow
n8n/snippets/              the shared HMAC signing Code node
infra/terraform/           AWS af-south-1 topology
docs/                      architecture, POPIA, integrations, deployment, per-agent
sales/                     pricing, one-pagers, discovery script, objections, proposal
scripts/                   CI helpers
```

## Status

The service, the five agents, the workflows and the infrastructure are written
and tested. What is **not** done, and is tracked in
[`docs/roadmap.md`](docs/roadmap.md): live provider credentials, the tender
collector's source agreements, Alembic migrations (the schema is currently
created from the models), and a first client's data.
