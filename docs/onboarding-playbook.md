# Onboarding playbook

From signed proposal to a live agent. Four weeks is realistic for one agent;
two is possible for Compliance, which touches nothing external.

The single most common failure is not technical. It is that the client does not
do their part, and we let the project drift while waiting. Every week below has
a named client deliverable and a stop condition.

## Week 0 — before kick-off

| Task | Owner |
|---|---|
| Countersigned proposal and operator agreement | Commercial |
| Setup fee invoiced | Commercial |
| Tenant provisioned, subscription activated | Delivery |
| Kick-off booked with the person who will actually own this internally | Delivery |

> **If the client cannot name an internal owner, stop.** An agent with nobody
> on the other end of an escalation fails in front of their customers.

```bash
python3 scripts/call_api.py POST /v1/tenants --data '{...}'
python3 scripts/call_api.py POST /v1/tenants/me/subscriptions --tenant <slug> --data '{...}'
```

## Week 1 — connect and capture

**Start WhatsApp verification on day one if it is in scope.** Meta's business
verification and template approval take days, are outside our control, and are
the reason most onboardings slip. Nothing else is on the critical path.

By agent:

| Agent | What we do | What the client must give us |
|---|---|---|
| Sales | WhatsApp Business setup, templates submitted, catalogue loaded | Meta Business account, an eligible phone number, current price list |
| Tender | Company profile, CIDB and B-BBEE capture, past-project library | CIDB certificate, B-BBEE certificate or affidavit, CSD number, 3–5 completed projects with values and dates |
| Collections | Accounting connection, banking details verified | Xero/Sage/QuickBooks access, correct banking details, who approves final notices |
| Compliance | Obligation profile | Year end, VAT category, employee status, incorporation date, tax reference numbers |
| Insights | Nothing — depends on the others | — |

**Verify the banking details out loud, on a call, against a document.** Not by
email. Business email compromise in South Africa overwhelmingly targets exactly
this, and the agent will put those details in front of the client's customers.

**Compliance profiling** deserves a real conversation. Get the VAT category
right — A, B or C changes every VAT deadline for the year. Confirm against an
actual VAT201, not from memory.

## Week 2 — configure and dry run

Run each agent against the client's real data with nothing sent.

**Sales.** Load the catalogue, then test the guardrail deliberately: ask about a
product they do not sell and confirm the reply is a holding message and an
escalation, not an invented price. Show the client that happening. It is the
most reassuring thing in the whole onboarding.

```bash
python3 scripts/call_api.py PUT /v1/sales/catalogue --tenant <slug> --data-file catalogue.json
```

**Tender.** Run a backfill over recent adverts and go through the results with
the client. Ask them directly: "would you have bid on these?" Disagreements are
how you find that their profile is wrong — usually a missing category or an
understated maximum contract value.

**Collections.** Generate the worklist and review it line by line with whoever
currently chases. Pay attention to the *suppressed* list: if they say "that one
is not really in dispute", the accounting data is wrong and you have found it
before a customer did.

```bash
python3 scripts/call_api.py GET /v1/collections/worklist --tenant <slug>
```

**Compliance.** Generate the calendar with lookback on and go through it with
the client and, ideally, their accountant. Expect to find something overdue.
Handle that conversation carefully — it is the product working, but it can feel
like an accusation.

```bash
python3 scripts/call_api.py GET /v1/compliance/calendar --tenant <slug>
```

**Tone calibration.** Draft five messages, let the client rewrite them, and put
what they change into `profile.tone_of_voice` and
`profile.collections_do_not_say`. Clients have strong opinions about how they
sound to their own customers, and this is where they get to have them.

## Week 3 — client review

The client reviews real output before a single message reaches a customer.

- Sales: 10–20 drafted replies to real enquiries.
- Collections: the full worklist plus drafted messages at each escalation stage.
- Tender: a week of assessments.
- Compliance: the calendar and one briefing.

Two questions, and write down both answers:

1. Would you have sent this?
2. What is missing that you would have said?

Adjust the profile and re-run. Do not proceed on a maybe.

## Week 4 — go live

Activate **one workflow at a time**, in this order:

1. **Compliance** — only messages the owner. Zero customer risk.
2. **Insights** — same.
3. **Tender** — messages the owner, higher volume.
4. **Collections** — reaches customers, but with approval gates on anything
   serious. Set `COLLECTIONS_DAILY_LIMIT` low for the first week.
5. **Sales** — reaches customers in real time. Last, and watched.

For the Sales agent's first two days, put a person on the escalation channel
watching every conversation. Not as a formality — as the thing that catches the
one case nobody thought of.

**Day-one checks:**

```bash
curl -fsS https://<alb>/healthz
```

```sql
-- What has the agent actually done today?
SELECT agent, action, outcome, count(*)
FROM audit_events
WHERE tenant_id = '<uuid>' AND created_at > current_date
GROUP BY agent, action, outcome
ORDER BY count DESC;

-- Anything blocked? Grounding violations here mean the catalogue is incomplete.
SELECT * FROM audit_events
WHERE tenant_id = '<uuid>' AND outcome != 'ok'
ORDER BY created_at DESC LIMIT 20;
```

## Week 5–8 — the part that decides renewal

**Week 5 call.** What has it done, what has it got wrong, what do you want
changed. Expect a list. Act on it that week — the speed of the first fix sets
the client's expectation for the whole relationship.

**Week 8 review.** Bring numbers from `audit_events` and the agent's own output:
enquiries handled, escalation rate, invoices chased, promises captured, filings
made on time. Compare against the number *they* gave you in discovery.

This is also when you sell the second agent — not before. A client with one
agent working is a warm conversation; a client with one agent half-configured is
not.

## Health signals

| Signal | What it means | Do |
|---|---|---|
| Escalation rate above ~40% | Catalogue or profile is thin | Review grounding violations; fill the gaps |
| Grounding violations recurring | Catalogue is missing products customers ask for | Add them; this is free product research |
| Collections suppressions dominated by "disputed" | Their accounting data is wrong, or they dispute-tag to avoid chasing | Conversation with the bookkeeper |
| Compliance calendar never marked submitted | They are not using it | Call them in week 5, not month 6 |
| Prompt cache hit rate near zero | Prefix drift; margin leaking | See `docs/deployment.md` |
| Client forwards every enquiry to a human anyway | They do not trust it | Find out why now — this is the churn signal |
