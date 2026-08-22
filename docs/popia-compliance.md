# POPIA

> This document describes how the platform is built and what it does. It is not
> legal advice. Before the first client goes live, it must be reviewed by an
> attorney familiar with the Protection of Personal Information Act 4 of 2013,
> and the operator agreement in `sales/operator-agreement-checklist.md` must be
> signed. Section references are given so a reviewer can check our reasoning,
> not to substitute for their opinion.

## Who is who

Under POPIA, our clients are **responsible parties**: it is their customer data,
they decided to collect it, and they answer to the Information Regulator for it.

Technocede is an **operator** — we process personal information on their behalf,
on their instruction, and for no purpose of our own. That framing drives several
product decisions that would otherwise look over-engineered:

- We do not use client data to train anything, and no client's data is ever
  visible to another client.
- We hold data for as long as the client's retention setting says, not as long
  as it is useful to us.
- Every processing action is logged, because s21 requires the operator to
  establish and maintain the security measures the responsible party relies on,
  and "we log everything" is only a defence if the log exists.

## What personal information the platform holds

| Table | Personal information | Whose | Why | Retention |
|---|---|---|---|---|
| `contacts` | Name, mobile number, email, company | Client's customers | Route conversations, chase invoices | Client-configured; default 365 days after last activity |
| `conversations`, `messages` | Message content, which may contain anything a customer types | Client's customers | Continuity of conversation | `CONVERSATION_RETENTION_DAYS`, default 365 |
| `leads` | Qualification signals, buying intent | Client's customers | Sales pipeline | Life of the subscription |
| `invoices` | Customer name, amounts, payment behaviour | Client's customers | Collections | 5 years — the Companies Act record-keeping period; a client's accountant will need them |
| `collection_actions` | Message content sent to a debtor | Client's customers | Proof of what was sent and when | 5 years, same reason |
| `promises_to_pay` | A commitment made by a named person | Client's customers | Suppress chasing, track kept/broken | With the invoice |
| `tenants` | Company identifiers; owner contact in `profile` | Client | Operate the service | Life of the contract plus 12 months |
| `tenant_credentials` | OAuth tokens, API keys | Client | Integrations | Deleted on disconnection |
| `audit_events` | Actor, action, subject reference, token usage | Both | Accountability under s19 | 3 years |
| `obligation_instances` | Tax reference numbers, filing amounts | Client | Compliance calendar | 5 years |

`tenders`, `tender_assessments`, `kpi_snapshots` and `executive_briefs` hold
business information rather than personal information.

## The eight conditions, and where each is met

**1. Accountability (s8).** `audit_events` records every agent decision and
outbound action with actor, subject and outcome. The client's information
officer can be given a full export of what we did on their behalf.

**2. Processing limitation (s9–12).** `app/redaction.py` strips SA ID numbers,
mobile numbers, email addresses, bank account numbers, Luhn-valid card numbers
and VAT numbers before text is sent to the model. Minimality is not a slogan
here — the agents demonstrably do not need an ID number to answer a price
question.

Names and company names are deliberately *not* redacted: the agents write
customer-facing copy, and stripping the name produces obviously robotic output.
A first name is low-risk relative to an ID number. This is a judgement, and it
is written down here so a reviewer can disagree with it.

Lawful basis is recorded per contact in `contacts.consent_basis`, and it differs
by how the contact arrived:

| How the contact arrived | Basis recorded | Reasoning |
|---|---|---|
| Messaged the client on WhatsApp | `legitimate_interest` | They initiated an enquiry; replying is what they asked for |
| Synced from the accounting package as a debtor | `contract` | Chasing payment on an invoice is performance of a contract |
| Added to a marketing list | `consent` | s69 requires opt-in for electronic direct marketing |

**3. Purpose specification (s13–14).** Each agent's purpose is stated in its
prompt and its documentation, and retention is set per table above.

**4. Further processing limitation (s15).** Data collected by one agent is used
by another only where the purposes are compatible and the client subscribes to
both — the Insights agent reports only on agents the tenant actually pays for
(`InsightsAgent._subscribed`), so a cancelled agent's data stops feeding the
brief.

**5. Information quality (s16).** Grounding enforcement means the sales agent
cannot state a price the client's catalogue does not contain. The compliance
agent is forbidden to compute a date and is given them. Where we cannot verify
something we say "cannot verify" rather than guessing — the CIDB check returns
three states, not two, for exactly this reason.

**6. Openness (s17–18).** The client's own privacy notice must disclose that an
automated agent handles enquiries and that a processor is used. Draft wording is
in `sales/operator-agreement-checklist.md`. This is the client's obligation and
we should not let them go live without it.

**7. Security safeguards (s19–22).**

| Control | Implementation |
|---|---|
| Data residency | AWS af-south-1 (Cape Town). Enforced by a Terraform variable validation rule, not by convention |
| Encryption at rest | KMS on RDS, ElastiCache, S3, CloudWatch Logs; customer-managed key with rotation |
| Encryption in transit | TLS 1.2+ at the ALB; TLS to Redis; TLS to the Anthropic API |
| Tenant credentials | Fernet-encrypted before storage; the key is in Secrets Manager, so a database snapshot is not a credential breach |
| Service authentication | HMAC-SHA256 per request with a replay window |
| Network | Datastores in isolated subnets with no internet route; n8n editor reachable only from allowlisted ranges |
| Access | Separate ECS execution and task roles, so compromising the application does not grant secret-reading |
| Breach notification | s22 requires notification to the Regulator and data subjects. As operator we must notify the client immediately — the obligation to notify the Regulator is theirs |

**8. Data subject participation (s23–25).** A data subject may ask what is held
and require correction or deletion. The mechanics are below.

## Data subject requests

Requests come to the client, who is the responsible party. We support them:

**Access.** Everything about a person is reachable from `contacts.id`:
`conversations`, `messages`, `leads`, `invoices`, `collection_actions`,
`promises_to_pay`, and their `audit_events` by `subject_ref`.

**Correction.** Contact fields are editable through the tenant API.

**Deletion.** `ON DELETE CASCADE` from `contacts` removes conversations,
messages and leads. Two deliberate exceptions:

- **Invoices and collection actions are not deleted on request.** A tax invoice
  is a record the client is required to keep, and s14(6)/(7) permits retention
  where another law requires it. We tell the client this rather than silently
  refusing.
- **The audit trail is not deleted.** It records what we did, not who the person
  is, and deleting it would destroy the accountability record that protects both
  parties. The `subject_ref` can be pseudonymised on request.

**Objection to direct marketing (s69).** Handled by opt-out, and this is the one
control that must never depend on the model — `is_opt_out_keyword()` matches
before any model call, so a rate limit or outage cannot cause us to keep
messaging someone who said stop. `contacts.opted_out_at` is then checked on
every send path.

## Cross-border transfer (s72)

Storage and processing are in South Africa. The one flow that leaves the country
is the **model call to the Anthropic API**, which carries the redacted prompt.

This must be disclosed to the client and covered in the operator agreement.
Section 72 permits transfer where the recipient is subject to a law or agreement
upholding adequate protection, or where the transfer is necessary for the
performance of a contract with the data subject. Which of those we rely on is a
question for the reviewing attorney, and the answer belongs in the agreement
before the first client goes live. Do not let this slide — it is the single
most likely thing to be raised by a client's own legal review.

## Known gaps

Written down here rather than discovered later:

1. **No attorney review yet.** Everything above is our reasoning, not counsel's.
2. **Postgres row-level security is not enabled.** Isolation currently rests on
   the query layer and is tested, but defence in depth would add RLS.
3. **Retention is enforced by configuration, not by a running job.** The
   deletion job is on the roadmap; until it ships, retention is a policy we
   state rather than a mechanism that runs.
4. **The information officer registration** required of the client is their
   obligation. We should check it during onboarding, and currently we do not.
