# Operator agreement — drafting checklist

> **Not a contract and not legal advice.** This is the list of points the
> agreement must cover, for the attorney drafting it. POPIA s20 and s21 require
> a written contract between the responsible party (the client) and the operator
> (Technocede). Do not go live without one.

## Must be in the agreement

**1. The roles, named.** The client is the responsible party; Technocede is the
operator. Say it explicitly — it decides who answers to the Information
Regulator.

**2. Purpose and instruction.** We process personal information only on the
client's documented instruction and for the purposes of delivering the
subscribed agents. No other purpose. Specifically: no training of models on
their data, no use for our own product development, no sharing with other
clients.

**3. What is processed.** Categories of data subject (the client's customers,
debtors, employees where payroll obligations are tracked) and categories of
personal information. `docs/popia-compliance.md` has the table — attach it.

**4. Security measures (s21(1)).** The agreement must state that we maintain the
safeguards required by s19. Attach or summarise: af-south-1 residency, KMS
encryption at rest, TLS in transit, Fernet-encrypted credentials, HMAC-signed
service calls, network isolation, role separation, and the PII redaction applied
before text reaches the model.

**5. Cross-border transfer (s72).** *This is the clause most likely to be
queried by the client's own attorney — get it right first time.* The model call
to the Anthropic API leaves South Africa. The agreement must disclose it and
state the s72 basis relied on. Which basis applies is counsel's call. Do not
paper over it.

**6. Breach notification (s22).** We notify the client immediately on
discovering a compromise. Fix a period — 24 hours is defensible. The obligation
to notify the Information Regulator and affected data subjects is the client's,
as responsible party; say so, so nobody assumes we are doing it.

**7. Sub-operators.** Name them: AWS (af-south-1) and Anthropic. Require our
notice before adding another, and give the client a right to object.

**8. Data subject requests.** We assist the client in responding within a fixed
period. Note the two documented exceptions where we will not delete: records the
client must retain by law (tax invoices), and the audit trail, which can be
pseudonymised instead.

**9. Retention and return.** Retention periods per `docs/popia-compliance.md`.
On termination, the client's data is exported to them and deleted from our
systems within a stated period, minus anything another law requires us to keep.

**10. Audit.** The client may request evidence of our safeguards. Define the
form — a written report is proportionate at this scale; an on-site audit right
for an SME contract is not, and agreeing to one we cannot service is worse than
declining it.

**11. Liability.** Counsel's territory. Note for them: the agents produce
operational output — reminders, drafts, scores — that the client acts on. The
agreement should reflect that the client remains responsible for their own tax
filings, their tender submissions, and their communications with their
customers, and that the product is not tax, legal or financial advice.

## Also confirm during onboarding

These are the client's obligations, not ours, but going live without them
creates a problem that lands on us:

- [ ] The client has registered an **Information Officer** with the Information
      Regulator.
- [ ] The client's **privacy notice** discloses that an automated agent handles
      enquiries and that an operator is used.
- [ ] For any marketing use, the client holds **s69 opt-in consent** for the
      contacts involved. Service replies to an inbound enquiry are a different
      basis; make sure the client understands the distinction rather than
      assuming they do.
- [ ] The client has confirmed which **contact channels** the agents may use.

## Draft privacy-notice wording for the client

Offer this; it removes an excuse to delay.

> We use an automated assistant to respond to enquiries and to manage
> communication about your account. Messages you send us may be processed by
> that system, and by a third-party artificial intelligence service, in order to
> respond to you. Personal identifiers such as identity and bank account numbers
> are removed before any message is processed by that service. Your information
> is stored in South Africa. You may ask us at any time what information we hold
> about you, ask us to correct it, or ask us to stop contacting you — reply
> "STOP" to any message, or contact us at [CLIENT CONTACT].
