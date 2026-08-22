# Agent 1 — Sales & WhatsApp

Answers a client's customers on WhatsApp, qualifies buying intent, and hands a
warm lead to a person with the context already gathered.

## Guardrails

These are enforced in `service.py` after the model returns, not merely requested
in the prompt.

**Catalogue grounding.** Every price, availability and lead-time claim must come
from `catalogue_items`. The model returns `referenced_skus`; `_enforce_grounding`
checks each one against the tenant's catalogue. Any unknown SKU and the reply is
replaced with a holding message, the conversation is escalated, and a
`reply.grounding_violation` audit row is written naming the invented SKUs.

An invented price is a contract dispute an SME cannot afford. This is the single
most important thing the agent does.

**Opt-out before anything else.** `is_opt_out_keyword()` matches STOP,
unsubscribe, "los uit", "yekela" and others *before* any model call. Opt-out
cannot depend on the model being available, so a rate limit or an outage can
never cause us to keep messaging someone who said stop.

**Human ownership.** A conversation in state `HUMAN` is recorded but not
answered. No double-replying over a salesperson mid-negotiation.

**The 24-hour window.** Meta permits free-form replies only within 24 hours of
the customer's last inbound message. `conversations.last_inbound_at` tracks it
and every response carries `requires_template`, so the workflow switches to a
paid approved template rather than discovering the limit through a rejected send.

**Redaction both ways.** The incoming message *and* the replayed conversation
history are redacted before reaching the model. The database keeps the true
transcript — it is the client's record — but the prompt does not.

## Language

Replies in the customer's detected language across the eleven official
languages. The instruction includes an explicit fallback: if the model is not
confident it can write fluently in the detected language, reply in simple
English. Bad isiXhosa is worse for the client's brand than plain English.

## Lead scoring

The model scores 0–100 against a published rubric (`prompts.AGENT_INSTRUCTIONS`).
`_upsert_lead` maps that onto pipeline stage: a quote request goes to `QUOTED`,
60 or above to `QUALIFIED`. Spam, opt-outs and small talk create no lead at all.

## Endpoints

| Method | Path | Purpose |
|---|---|---|
| POST | `/v1/sales/inbound` | Process one customer message; returns the draft plus send guardrails |
| POST | `/v1/sales/conversations/{id}/summary` | Roll up a long thread |
| POST | `/v1/sales/conversations/{id}/takeover` | A human claims the thread |
| POST | `/v1/sales/conversations/{id}/release` | Hand it back |
| PUT | `/v1/sales/catalogue` | Sync the catalogue |

The workflow must honour `send_allowed` and `requires_template`. The service
drafts; it does not send.

## Catalogue sync

`PUT /v1/sales/catalogue` upserts. Items absent from the payload are
**deactivated, not deleted**, so a broken sync cannot silently erase a client's
price list — and cannot silently make the agent unable to answer anything.

## Tenant configuration

`tenant.profile` keys the agent reads:

| Key | Effect |
|---|---|
| `tone_of_voice` | How it sounds |
| `business_hours`, `service_areas`, `payment_methods`, `delivery_policy` | Facts it may state |
| `escalation_contact` | Named in the handover |
| `high_value_threshold_cents` | Enquiries above this always escalate |
| `faqs` | Extra grounded answers |
| `do_not_discuss` | Topics it must refuse |

Editing the profile invalidates that tenant's prompt cache once. That is the
intended trade for letting a client change their voice without a deploy.

## What it will not do

Quote a price not in the catalogue. Offer a discount, terms, or free delivery.
Negotiate. Handle a complaint. Give advice that is legal, medical, financial or
safety-related. Argue with someone who asked to be left alone.
