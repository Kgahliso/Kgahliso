# Integrations

Every integration is per-tenant. Credentials are Fernet-encrypted at rest via
`PUT /v1/tenants/me/credentials` and never returned by any endpoint.

## WhatsApp Business Platform (Cloud API)

Used by the Sales agent and, optionally, Collections.

**What the client needs before onboarding starts** — this is the longest pole in
every onboarding, so start it on day one:

1. A Meta Business account with the business verified.
2. A phone number not already registered to a personal WhatsApp account. This
   catches people out constantly: the owner's own number usually cannot be used.
3. A WhatsApp Business Account (WABA) with the number registered.
4. Message templates submitted and approved (see below).

**The 24-hour customer service window.** A free-form reply is only permitted
within 24 hours of the customer's last inbound message. Outside it, only an
approved template may be sent. We track this on `conversations.last_inbound_at`
and return `requires_template` on every turn, rather than discovering it through
a rejected send.

**Templates to get approved before go-live:**

| Purpose | Category | Notes |
|---|---|---|
| Re-engagement after the window closes | Utility | Referenced by `WHATSAPP_REENGAGE_TEMPLATE` |
| Payment reminder | Utility | Collections outside the window. Must not be worded as marketing or it will be recategorised |
| Quote ready | Utility | Sales follow-up |

Template approval takes days and is frequently rejected on first submission.
Submit during the setup engagement, not the week before launch.

**Opt-in.** Meta requires opt-in for business-initiated messages, and POPIA s69
requires it for electronic direct marketing. A customer messaging the business
first covers a service reply, not a marketing one.

**Webhook security.** Meta signs every webhook with the app secret. The
`Verify Meta signature` node checks it with a timing-safe compare before
anything is processed, and the workflow answers 200 immediately so Meta does not
retry while the agent is still thinking.

**Costs.** Meta bills per message, by category, and the rates change. Model this
into the client's plan during pricing — it is a pass-through cost that can
exceed the subscription on a high-volume tenant if it is ignored.

## Accounting packages

Used by the Collections and Insights agents.

| Package | Approach | Notes |
|---|---|---|
| **Xero** | OAuth 2.0, n8n has a native node | Best supported. 30-minute access tokens, so refresh handling matters |
| **QuickBooks Online** | OAuth 2.0, native n8n node | Straightforward |
| **Sage Business Cloud Accounting** | REST API via HTTP Request node | No native n8n node. Common with SA SMEs, so budget setup time |
| **Zoho Books** | REST API | Occasional |
| **Pastel / Sage 50cloud (desktop)** | CSV export | No usable API for the desktop products. A scheduled CSV drop to S3 is the realistic path, and it is a manual step the client must actually do |
| **Spreadsheet** | CSV upload | The honest default for the smallest clients. Do not pretend otherwise |

The nightly sync (`06-accounting-nightly-sync.json`) **refuses to post an empty
invoice list**. A broken feed must never look like "everything is paid", because
that silently stops the client chasing real money.

Invoices absent from a sync are never deleted — the service marks status from
what it is told and leaves the rest alone.

## Tender sources

Used by the Tender agent.

The service is source-agnostic: it ingests a normalised payload from
`/v1/tenders/ingest`. The collector is operated by Technocede and configured per
client via `TENDER_FEED_URL`.

**This needs commercial and legal attention before launch, and it is the
biggest open item on the product.** Specifically:

- The National Treasury eTenders portal publishes advertised tenders. Confirm
  the terms of use permit automated collection at the frequency we intend, and
  whether an API or bulk feed is offered in preference to scraping.
- Provincial and municipal portals each have their own terms and formats.
- Commercial tender aggregators exist and sell licensed feeds. For a product we
  charge for, a licensed feed is likely the defensible answer even though it is
  a direct cost.

Do not ship the Tender agent to a paying client on an unlicensed scrape. The
service does not care where the data comes from, so this is a commercial
decision, not an engineering one.

**Central Supplier Database (CSD).** A client's CSD supplier number and their
Tax Compliance Status are both hard requirements on public tenders and are
treated as disqualifiers when absent. They are currently entered during
onboarding rather than verified automatically.

## SARS eFiling

Used by the Compliance agent.

**We do not integrate with eFiling, and this is deliberate.** The agent is a
reminder and preparation tool. It does not submit returns, does not hold eFiling
credentials, and does not compute a tax liability. That boundary keeps the
product out of tax-practitioner territory and keeps us away from a client's most
sensitive credential.

Filing is recorded by the client through `POST /v1/compliance/submissions`,
which stops the reminders for that period.

## Notifications

`NOTIFY_WEBHOOK_URL` and `HANDOVER_WEBHOOK_URL` are per-tenant endpoints. In
practice these are:

- WhatsApp to the owner — most SA SME owners live in WhatsApp, so this is the
  default and the one that actually gets read.
- Email via SES — for the weekly brief, where length makes WhatsApp awkward.
- Slack or Teams — only for larger clients who use them.

## Payments

Not integrated. Reconciliation works from bank statement lines supplied to
`/v1/collections/reconcile`, which keeps us out of the payment flow entirely.

If a client wants payment links in reminders, the SA options are PayFast, Yoco,
Ozow, SnapScan and Stitch. Adding one means the agent starts sending payment
instructions, which raises a different risk profile — get it reviewed before
building it.

## Environment variables

Set on the n8n instance, per tenant where relevant:

| Variable | Used by | Purpose |
|---|---|---|
| `TECHNOCEDE_API_BASE` | all | Service base URL |
| `TECHNOCEDE_HMAC_SECRET` | all | Request signing; must match `N8N_HMAC_SECRET` |
| `TECHNOCEDE_TENANT_ID` | all | Tenant UUID or slug |
| `WHATSAPP_ACCESS_TOKEN` | sales, collections | Meta Graph API |
| `WHATSAPP_APP_SECRET` | sales | Webhook signature verification |
| `WHATSAPP_PHONE_NUMBER_ID` | collections | Sending number |
| `WHATSAPP_REENGAGE_TEMPLATE` | sales | Approved template name |
| `TENDER_FEED_URL` | tender | Collector endpoint |
| `ACCOUNTING_INVOICES_URL` | collections | Invoice feed |
| `ACCOUNTING_SOURCE` | collections | `xero` \| `sage` \| `quickbooks` \| `csv` |
| `COLLECTIONS_DAILY_LIMIT` | collections | Messages per day, default 15 |
| `NOTIFY_WEBHOOK_URL` | tender, compliance, insights | Owner notifications |
| `HANDOVER_WEBHOOK_URL` | sales | Escalation to the sales team |

`NODE_FUNCTION_ALLOW_BUILTIN=crypto` must be set or the signing Code nodes fail.
