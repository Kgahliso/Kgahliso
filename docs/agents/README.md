# Agent reference

One document per agent: what it does, the deterministic rules it enforces, the
prompts, the endpoints, and what it deliberately will not do.

| Agent | Doc | Code |
|---|---|---|
| Sales & WhatsApp | [`01-sales.md`](01-sales.md) | `app/agents/sales` |
| Tender Intelligence | [`02-tender.md`](02-tender.md) | `app/agents/tender` |
| Finance & Collections | [`03-collections.md`](03-collections.md) | `app/agents/collections` |
| SARS & Compliance | [`04-compliance.md`](04-compliance.md) | `app/agents/compliance` |
| Executive Insights | [`05-insights.md`](05-insights.md) | `app/agents/insights` |

Each follows the same internal shape:

```
schemas.py   Pydantic contracts — the interface between the model and the workflow
prompts.py   Frozen instructions (cached) + per-tenant context builder (cached)
<logic>.py   Deterministic rules: scoring.py, ageing.py, deadlines.py
service.py   Orchestration — runs the rules, calls the model, enforces guardrails
```

The rule that holds across all five: **the deterministic layer decides, the
model explains.** Where they disagree, the rule wins and the override is written
to `audit_events`.
