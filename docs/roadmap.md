# What is not done

Written down so it is not discovered by a client.

## Before the first paying client

| Item | Why it blocks | Owner |
|---|---|---|
| **Attorney review of the POPIA position** | `docs/popia-compliance.md` is our reasoning, not counsel's. The s72 cross-border basis for the model call in particular | Commercial |
| **Signed operator agreement** | s20/21 require it. Template checklist in `sales/operator-agreement-checklist.md` | Commercial |
| **Tender source licensing** | Do not ship the Tender agent on an unlicensed scrape. See `docs/integrations.md` | Commercial |
| **Alembic migrations** | `create_all` cannot alter a live table. The first schema change after go-live has nowhere to go | Engineering |
| **Restore rehearsal** | Backups that have never been restored are a hope, not a control | Engineering |
| **WhatsApp template approval** | Takes days, often rejected first time. Start on day one of onboarding | Delivery |
| **Fernet key escrow** | Losing it means every client reconnects every integration | Engineering |

## Before the second client

| Item | Why |
|---|---|
| **Retention deletion job** | Retention is currently a stated policy, not a running mechanism |
| **Postgres row-level security** | Defence in depth behind the tested query-layer isolation |
| **Per-tenant model spend alerting** | `audit_events` has the data; nothing watches it. A runaway loop on one tenant should page us, not surprise us on the invoice |
| **Workflow templating** | Six workflows × N clients edited by hand does not scale past a handful. Parameterise by tenant |

## Known product gaps

- **The Sales agent cannot see stock levels in real time.** The catalogue is
  synced, so "in stock" is as fresh as the last sync. Say this to clients rather
  than letting them discover it.
- **The Tender agent does not read attached bid documents automatically.**
  `document_text` must be supplied. PDF extraction is the obvious next step and
  is where most of the remaining value in that agent sits.
- **Reconciliation does not write back to the accounting package.** It proposes
  matches; a human applies them.
- **The Insights agent has no cash-flow forecast.** It reports position, not
  projection. This is the most requested thing in every demo, and it needs bank
  balance data we do not currently ingest.
- **No client-facing dashboard.** Everything is delivered through WhatsApp,
  email and the API. That is a deliberate first-version choice — SME owners live
  in WhatsApp, not in another login — but it will be asked for.

## Deliberately not doing

- **Submitting to SARS eFiling on a client's behalf.** Keeps us out of
  tax-practitioner territory and away from their most sensitive credential.
- **Holding payment card data or moving money.** Reconciliation works from
  statement lines supplied to us.
- **Debt collection as a regulated activity.** The agent drafts reminders. It
  does not threaten, list, or hand over, and the final-notice stage always needs
  a human.
