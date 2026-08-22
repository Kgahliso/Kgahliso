# Agent 3 — Finance & Collections

Works the debtors book daily without damaging the customer relationships the
client depends on next year.

## The worklist, and the suppression list

`ageing.build_worklist()` returns two lists, and **both are the deliverable**.
A client needs to see that the disputed invoice was skipped on purpose.

Suppressed, with the reason shown:

| Reason | Why |
|---|---|
| Invoice is disputed | Chasing a disputed invoice damages the relationship and weakens the client's position |
| Live promise to pay | They said Friday; chasing on Wednesday breaks trust |
| Contact opted out | POPIA and basic decency |
| Contacted within 5 days | The escalation ladder only works if the steps are spaced |
| Stage already sent | Move up or wait; never repeat a stage |
| Paid, written off, draft, or nothing outstanding | Nothing to chase |
| Not yet due | Outside the courtesy window |

## Prioritisation

`priority_score()` weights value, age and silence, and deliberately **peaks
around 60–90 days rather than rising forever**. A 400-day debt from a customer
who has gone quiet is worth less attention than a 45-day one from a customer
still trading. Optimising for recoverable money, not for the oldest number.

Customer concentration adds a small weight: a debtor who owes a lot in total is
a bigger risk than any one of their invoices suggests.

## The escalation ladder

| Stage | Days overdue | Tone |
|---|---|---|
| `PRE_DUE` | −3 | friendly reminder |
| `DUE` | 0 | friendly |
| `GENTLE` | 7 | polite but direct |
| `FIRM` | 14 | firm and businesslike |
| `FINAL` | 30 | formal, final notice before escalation |
| `HANDOVER` | 60 | formal legal escalation — drafted for a human to send |

**The ladder decides what needs a human, not the model.** `FINAL` and above
always set `requires_human_approval`, whatever the model returned. There is a
test for this.

## What the dunning prompt forbids

At every stage, including the last:

- No threat of legal action, blacklisting, credit-bureau listing or handover to
  debt collectors. It may say the account will be escalated internally for
  review. Threatening a consequence the client will not carry out is both
  ineffective and legally exposed.
- No invented interest, penalties or admin fees.
- No guessed banking details — if none are on file, tell the customer to reply.
- No accusation of bad faith. Assume the invoice was missed.
- Never contact anyone about a disputed invoice.

Every message asks for a **payment date**, because a date is the thing the
client can follow up on.

## Prescription

South African debt prescribes three years after it becomes due (Prescription Act
68 of 1969, s11(d)), unless interrupted by acknowledgement of the debt or service
of process. Warnings fire 180 days out, and a debt past the date is labelled as
apparently prescribed with a note to take legal advice.

A prescribed debt is simply gone, and most SMEs do not track this at all. It is
one of the more quietly valuable things the agent does.

## Customer replies

`interpret_reply()` extracts a promise, a dispute, or a payment-plan request.

- A **dispute** immediately sets the invoice to `DISPUTED`, which stops all
  automated chasing. The prompt explicitly forbids softening a dispute into a
  promise.
- A **promise** is recorded with a resolved date ("end of the month" → the last
  day of that month) and suppresses chasing until it lapses.
- A **payment plan request** is flagged, never granted — that is the owner's
  commercial decision.

`review_promises()` runs nightly and marks promises kept or broken; broken ones
return to the worklist.

## Reconciliation

Matches bank statement lines to invoices. SA payment references are messy —
customers use their own account number, an abbreviated name, or nothing.

**Anything short of an `exact` match is forced to `requires_review`,** whatever
confidence the model reported. Wrongly clearing an invoice stops a client
chasing money they are still owed, which is the most expensive error available
here.

Nothing is written back to the accounting package; matches are proposed and a
human applies them.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/collections/sync` | Upsert the debtors book |
| GET | `/v1/collections/worklist` | Chase list plus suppression list — no model call |
| POST | `/v1/collections/invoices/{id}/draft` | Draft a reminder at the right stage |
| POST | `/v1/collections/invoices/{id}/sent` | Confirm delivery; advances the stage |
| POST | `/v1/collections/invoices/{id}/reply` | Interpret a customer reply |
| POST | `/v1/collections/promises/review` | Nightly promise review |
| POST | `/v1/collections/reconcile` | Match bank lines to invoices |

`sent` is called by the workflow *after* delivery, so `last_contacted_at`
reflects what the customer received rather than what we generated.

## Sync safety

Invoices absent from a sync are never deleted, and the nightly workflow refuses
to post an empty list. A broken feed must never look like "everything is paid".
