# Working in this repository

## What this is

A multi-tenant platform hosting five agent products sold to South African SMEs.
Read `README.md` first, then `docs/architecture.md`.

## Non-negotiables

**1. A model never decides anything a client could be argued with about.**
Preference points, CIDB eligibility, SARS deadlines, ageing buckets, dunning
stages, send permissions — Python, tested, in a `scoring.py` / `ageing.py` /
`deadlines.py` module. If you find yourself asking the model to calculate a
date or a score, stop.

**2. Where a rule and the model disagree, the rule wins and the override is
audited.** See `TenderAgent._recommend` and `CollectionsAgent.draft_message`
for the pattern.

**3. The cached prompt prefix is frozen.** `AGENT_INSTRUCTIONS` must contain no
dates, no tenant names, no request IDs. Per-tenant context is built
deterministically — sorted keys, ordered queries. A `datetime.now()` in a
system prompt costs the prompt cache for every tenant at once and nothing
surfaces until the invoice. There is a test asserting the prefix is
byte-identical across turns; keep it passing.

**4. Money is integer cents in ZAR.** Never a float on a balance.

**5. Every business row carries `tenant_id` and every query filters on it.**

**6. Anything customer-facing or token-spending writes an audit row.**

## Conventions

- Python 3.11+, FastAPI, SQLAlchemy 2.0 typed style, Pydantic v2.
- Structured LLM output via `LLMClient.structured(...)` → a Pydantic model.
  Never parse prose.
- Rulesets that change with legislation live in `app/data/*.yaml`, not in code,
  and carry a review date and owner.
- Timestamps UTC in the database, `Africa/Johannesburg` for presentation.
- Comments explain *why*, particularly where a choice looks odd — the
  suppression rules and the "cannot verify" vs "does not qualify" distinction
  both exist for reasons a reader would otherwise undo.

## Testing

```bash
make test    # needs Postgres; see tests/conftest.py
make check   # lint + tests + workflow and Terraform validation
```

The LLM is always stubbed (`StubLLM` in `conftest.py`). Test orchestration,
guardrails and arithmetic — not the model's prose. When you add an agent
behaviour, add the test for what happens when the model gets it wrong.

## South African domain notes

Deadlines, thresholds and procurement rules change by regulation and gazette.
Anything in `app/data/` that an authority announces annually is flagged
`announced: true` and every output using it is labelled provisional. If you
change a date, update the review date at the top of the file and say what you
checked it against.

Never state a statutory figure from memory in code or in a prompt.
